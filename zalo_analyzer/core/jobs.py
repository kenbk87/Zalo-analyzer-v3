"""Các công việc chạy trong tiến trình nền. Mỗi hàm nhận (reporter, params: dict) và trả về dict NHỎ.

Dữ liệu lớn (hàng triệu tin nhắn) không đi qua pickle: được ghi vào case DB (xem core/store/case_store.py).
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from pathlib import Path

from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.extractor import extract_archive
from zalo_analyzer.core.evidence.integrity import AuditLog, sha256_file
from zalo_analyzer.core.reporter import Reporter
from zalo_analyzer.core.services.analysis_service import AnalysisService
from zalo_analyzer.core.services.export_service import ExportService
from zalo_analyzer.core.services.report_service import ReportService
from zalo_analyzer.core.thumbnails import make_thumbnail, source_identity, thumb_key, thumb_path
from zalo_analyzer.core.store.case_store import CaseStore, attachments_from_meta, update_meta, write_case
from zalo_analyzer.core.timeutil import format_tz


def _case_path(source: Path, case_dir: Path) -> Path:
    stem = re.sub(r"[^\w.-]+", "_", source.stem or source.name or "case")
    return case_dir / f"{stem}_{datetime.now():%Y%m%d_%H%M%S}.zalocase.sqlite"


def _hash_async(path: Path):
    box: dict = {}

    def run() -> None:
        try:
            box["sha"] = sha256_file(path)
        except Exception as exc:  # noqa: BLE001
            box["err"] = exc

    t = threading.Thread(target=run, daemon=True)  # hashlib nhả GIL nên song song với phân tích
    t.start()
    return t, box


def analyze_job(rp: Reporter, p: dict) -> dict:
    """p: source, work_dir, case_dir, full_extract, recover."""
    source, recover = Path(p["source"]), bool(p.get("recover"))
    audit = AuditLog()
    hasher = box = None
    extracted: str | None = None
    if source.is_file():
        rp.log("Đang tính SHA-256 file ảnh (chạy song song)...")
        hasher, box = _hash_async(source)
    try:
        svc = AnalysisService(rp, audit)
        if source.is_dir():
            result = svc.run(source, recover)
        elif p.get("full_extract"):
            folder = extract_archive(source, p["work_dir"], rp)
            extracted = str(folder)
            audit.add("extract", {"archive": str(source), "to": extracted})
            result = svc.run(folder, recover)
        else:
            result, folder = svc.run_archive(source, p["work_dir"], recover)
            extracted = str(folder)
        rp.log("Đang ghi kết quả vào cơ sở dữ liệu...")
        rp.progress(0)
        case = _case_path(source, Path(p["case_dir"]))
        # free_messages=True: giải phóng tin nhắn theo từng khối đã ghi -> lúc tạo chỉ mục không còn giữ cả tập trong RAM
        write_case(case, result, rp, free_messages=True)
    finally:
        if hasher:
            hasher.join()
    sha = ""
    if box is not None:
        if "err" in box:
            raise box["err"]
        sha = box["sha"]
        audit.add("evidence_hash", {"file": str(source), "sha256": sha})
        rp.log(f"SHA-256 file ảnh: {sha}")
    audit.add("case_db", str(case))
    update_meta(case, {"sha256": sha, "audit": audit.entries, "extracted_dir": extracted})
    return {"case_path": str(case)}


def export_job(rp: Reporter, p: dict) -> dict:
    """p: case_path, fmt, dest, with_attachments, tz, audit (các mục hiện có)."""
    store = CaseStore(p["case_path"])
    try:
        meta = store.meta()
        rp.log("Đang đọc dữ liệu từ cơ sở dữ liệu kết quả...")
        df = store.to_dataframe(p["tz"])
    finally:
        store.close()
    before = len(p["audit"])
    audit = AuditLog.from_entries(p["audit"])
    svc = ExportService(audit, rp)
    info = {
        "Công cụ": "Zalo Analyzer", "Nền tảng": meta.get("platform", ""), "Múi giờ hiển thị": format_tz(p["tz"]),
        "SHA-256 file ảnh": meta.get("sha256") or "(phân tích từ thư mục, không có hash)",
        "Số tin nhắn": len(df), "Số hội thoại": meta.get("conversation_count", 0),
        "Tin nhắn phục hồi": meta.get("recovered_total", 0),
    }
    links = store_links = None
    if p.get("with_attachments"):
        store = CaseStore(p["case_path"])
        try:
            store_links = store.attachment_links()
        finally:
            store.close()
    out = svc.export_messages(df, p["dest"], p["fmt"], info, links=store_links)
    attachments = attachments_from_meta(meta)
    if p.get("with_attachments") and attachments:
        n = svc.copy_attachments(attachments, p["dest"])
        rp.log(f"Đã sao chép {n} tệp đính kèm")
    audit.write(Path(p["dest"]) / "audit_log.json")
    rp.log("Đã trích xuất xong")
    return {"dest": p["dest"], "file": str(out), "audit_new": audit.entries[before:]}


def extract_file_job(rp: Reporter, p: dict) -> dict:
    """p: archive, member (đường dẫn trong archive), dest (tệp đích). Dùng để mở một tệp đính kèm trực tiếp từ ảnh nén."""
    rp.log(f"Đang trích xuất tệp đính kèm: {p['member']}")
    if not ArchiveReader(p["archive"]).extract_member(p["member"], p["dest"]):
        raise FileNotFoundError(f"Không thấy tệp trong ảnh: {p['member']}")
    return {"file": str(p["dest"])}


def thumbs_job(rp: Reporter, p: dict) -> dict:
    """p: items [(id, chỉ_số_nguồn, đường_dẫn_tương_đối)], sources (meta['attachments']), cache_dir, size.

    Tạo PNG thu nhỏ vào cache_dir/<khóa>.png. Ảnh nén: các tệp cần thiết được trích xuất trong MỘT lượt duyệt."""
    import shutil
    import tempfile
    size, cache = int(p["size"]), Path(p["cache_dir"])
    sources: list[dict] = p["sources"]
    todo: dict[int, list[tuple[str, Path]]] = {}          # chỉ số nguồn -> [(đường dẫn tương đối, tệp thumb)]
    for _id, idx, rel in p["items"]:
        dest = thumb_path(cache, thumb_key(source_identity(sources[idx]), rel, size))
        if not dest.is_file():
            todo.setdefault(idx, []).append((rel, dest))
    made = 0
    for idx, entries in todo.items():
        src = sources[idx]
        if src.get("path"):
            for rel, dest in entries:
                f = Path(src["path"]) / rel
                if f.is_file():
                    make_thumbnail(f, dest, size)
                    made += 1
            continue
        tmp = Path(tempfile.mkdtemp(prefix="zalo_thumbs_"))
        try:
            wanted = {f"{src['archive_prefix']}/{rel}": tmp / f"{n}{Path(rel).suffix}" for n, (rel, _d) in enumerate(entries)}
            ArchiveReader(src["archive"]).extract_members(wanted)
            for n, (rel, dest) in enumerate(entries):
                f = tmp / f"{n}{Path(rel).suffix}"
                if f.is_file():
                    # giữ đúng đuôi tệp gốc để nhận diện loại; tên tạm không ảnh hưởng ảnh thu nhỏ
                    make_thumbnail(f, dest, size)
                    made += 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return {"made": made}


def report_job(rp: Reporter, p: dict) -> dict:
    """p: case_path, template, output, tz."""
    store = CaseStore(p["case_path"])
    try:
        meta = store.meta()
    finally:
        store.close()
    svc = ReportService(p["template"])
    svc.create(svc.build_context_from_meta(meta, p["tz"]), p["output"])
    return {"output": p["output"]}


# ---- công việc tự kiểm tra (dùng trong test và để chẩn đoán) ----
def selftest_job(rp: Reporter, p: dict) -> dict:
    for i in range(int(p.get("steps", 5))):
        time.sleep(float(p.get("delay", 0.05)))
        rp.log(f"bước {i + 1}")
        rp.progress((i + 1) / int(p.get("steps", 5)) * 100)
    if p.get("fail"):
        raise RuntimeError("lỗi giả lập")
    return {"ok": True, "echo": p.get("echo")}

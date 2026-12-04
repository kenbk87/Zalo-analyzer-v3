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
from zalo_analyzer.core.evidence.integrity import AuditLog, sha256_file
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage
from zalo_analyzer.core.reporter import Reporter
from zalo_analyzer.core.services.analysis_service import AnalysisService
from zalo_analyzer.core.services.export_service import ExportService
from zalo_analyzer.core.services.report_service import ReportService
from zalo_analyzer.core.thumbnails import make_thumbnail, source_identity, thumb_key, thumb_path
from zalo_analyzer.core.store.case_store import (
    CaseStore, CaseWriter, Query, add_sample_images, attachments_from_meta,
    update_meta,
)
from zalo_analyzer.core.timeutil import format_ms, format_tz


SMALL_EXPORT = 200_000     # tới ngưỡng này thì xuất qua DataFrame (giữ định dạng đầy đủ), trên nữa thì ghi theo lô
DATASETS = ("messages", "contacts", "profile", "calls", "conversations", "logs")


def rows_in_pages(store: CaseStore, tz: float, size: int = 5000):
    """Sinh từng trang dòng hiển thị để xuất dần: bộ nhớ chỉ còn một trang thay vì cả bảng."""
    offset = 0
    while True:
        page = store.page(Query(), offset, size, tz)
        if not page:
            return
        yield [row for _row_id, row in page]
        offset += len(page)


def _case_path(source: Path, case_dir: Path, case_name: str = "") -> Path:
    label = (case_name or "").strip() or source.stem or source.name or "case"
    stem = re.sub(r"[^\w.-]+", "_", label).strip("._") or "case"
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
    """p: source, work_dir, case_dir, full_extract, recover, thông tin hồ sơ."""
    source, recover = Path(p["source"]), bool(p.get("recover"))
    backup_password = str(p.get("backup_password") or "")
    case_name = str(p.get("case_name") or "").strip()
    tags = p.get("tags") or []
    if isinstance(tags, str):
        tags = tags.split(",")
    case_info = {
        "case_name": case_name or source.stem or source.name or "Hồ sơ",
        "case_number": str(p.get("case_number") or "").strip(),
        "owner": str(p.get("owner") or "").strip(),
        "device": str(p.get("device") or "").strip(),
        "officer": str(p.get("officer") or "").strip(),
        "note": str(p.get("note") or "").strip(),
        "tags": [str(tag).strip() for tag in tags if str(tag).strip()],
        "priority": str(p.get("priority") or "normal").strip().lower(),
    }
    if case_info["priority"] not in ("normal", "high", "urgent"):
        case_info["priority"] = "normal"
    audit = AuditLog()
    hasher = box = None
    extracted: str | None = None
    case = _case_path(source, Path(p["case_dir"]), case_info["case_name"])
    writer = CaseWriter(case, rp)      # ghi từng hội thoại ngay khi đọc xong, không gom hết vào RAM
    if source.is_file():
        rp.log("Đang tính SHA-256 file ảnh (chạy song song)...")
        hasher, box = _hash_async(source)
    try:
        svc = AnalysisService(rp, audit)
        result, folder = svc.run_source(source, p["work_dir"], recover,
                                        bool(p.get("full_extract")), sink=writer.add,
    backup_password=backup_password)
        if svc.last_source_kind in ("archive", "android_backup", "itunes_backup"):
            extracted = str(folder)
        rp.log("Đang sắp xếp tin nhắn theo thời gian và tạo chỉ mục tra cứu...")
        with rp.stage("Sắp xếp tin nhắn và tạo chỉ mục tra cứu", 72, 100):
            meta = writer.finish(
                result, {"evidence_source": str(source), **case_info})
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
    sample_images = [Path(item) for item in (p.get("sample_images") or [])]
    if sample_images:
        rp.status("Lưu ảnh mẫu cần giám định")
        try:
            stored = add_sample_images(case, sample_images,
                                       added_at=str(meta.get("created_utc") or ""))
            if stored:
                update_meta(case, {"sample_images": stored})
                meta = dict(meta or {})
                meta["sample_images"] = stored
                audit.add("case_images_add", {
                    "count": len(stored),
                    "images": [item["name"] for item in stored],
                })
        except Exception as exc:  # noqa: BLE001 - không làm mất kết quả phân tích
            audit.add("case_images_error", {"error": str(exc)})
            rp.log("Không lưu được ảnh mẫu: " + str(exc))
    audit.add("case_db", str(case))
    rp.status("Lưu thông tin vụ việc")
    values = {"sha256": sha, "audit": audit.entries, "extracted_dir": extracted,
              "evidence_source": str(source)}
    update_meta(case, values)
    meta = dict(meta or {})
    meta.update(values)
    try:
        from zalo_analyzer.core.evidence.manifest import write_case_manifest
        target = write_case_manifest(case, meta, source_sha256=sha)
        audit.add("manifest", {"path": str(target), "version": 1})
        meta["audit"] = audit.entries
        update_meta(case, {"audit": audit.entries, "manifest_path": str(target)})
        write_case_manifest(case, meta, source_sha256=sha)
    except Exception as exc:  # noqa: BLE001 - manifest lỗi không được làm mất case DB
        audit.add("manifest_error", {"error": str(exc)})
        update_meta(case, {"audit": audit.entries})
        rp.log(f"Không ghi được manifest toàn vẹn: {exc}")
    return {"case_path": str(case)}


def export_job(rp: Reporter, p: dict) -> dict:
    """Xuất dữ liệu của TAB đang xem: messages / contacts / calls / conversations / logs.

    p: case_path, fmt, dest, with_attachments, tz, audit (các mục hiện có), dataset, log_text (tab Nhật ký), user.
    """
    dataset = p.get("dataset") or "messages"
    if dataset not in DATASETS:
        raise ValueError(f"Loại dữ liệu không hỗ trợ: {dataset}")
    before = len(p["audit"])
    audit = AuditLog.from_entries(p["audit"])
    svc = ExportService(audit, rp)
    tz = p["tz"]
    store = CaseStore(p["case_path"])
    try:
        meta = store.meta()
        common = {
            "Công cụ": "Zalo Analyzer", "Nền tảng": meta.get("platform", ""), "Múi giờ hiển thị": format_tz(tz),
            "SHA-256 file ảnh": meta.get("sha256") or "(phân tích từ thư mục, không có hash)",
            "Số hội thoại": meta.get("conversation_count", 0),
            "Trạng thái hồ sơ": ("Đã đóng" if (meta.get("state") or "active")
                                  in ("closed", "archived") else "Đang mở"),
            "Lý do đóng": meta.get("close_reason") or "",
            "Người đóng": meta.get("closed_by") or "",
            "Thời điểm đóng": meta.get("closed_at") or "",
            "Người xuất": p.get("user") or "(chưa đăng nhập)",
        }
        if meta.get("recovery"):
            common.update(RecoveryCoverage.from_meta(meta["recovery"]).info_pairs())
        if dataset == "messages":
            rp.log("Đang đếm bản ghi trong cơ sở dữ liệu kết quả...")
            total = store.count(Query(), tz)
            headers = ["STT", *store.labels(tz)]     # page() đã kèm số thứ tự ở đầu mỗi dòng
            # Vụ việc lớn: ghi theo lô để RAM chỉ còn một trang; nhỏ: dựng DataFrame để giữ định dạng đầy đủ.
            df = store.to_dataframe(tz) if total <= SMALL_EXPORT else None
            links = store.attachment_links() if p.get("with_attachments") else None
            info = {**common, "Số tin nhắn": total, "Tin nhắn phục hồi": meta.get("recovered_total", 0)}
            if df is not None:
                out = svc.export_messages(df, p["dest"], p["fmt"], info, links=links)
            else:
                rp.log(f"{total} tin nhắn: xuất theo từng lô để không dùng hết bộ nhớ...")
                out = svc.export_by_batches(headers, rows_in_pages(store, tz), p["dest"], p["fmt"], info, links=links)
        elif dataset == "contacts":
            rows = store.contacts(tz, limit=None, raw=True)
            headers = ["Zalo ID", "Tên", "Điện thoại", "Tin nhắn", "Đã gửi", "Tin cuối", "Nguồn"]
            info = {**common, "Số liên hệ": len(rows)}
            out = svc.export_by_batches(headers, [rows], p["dest"], p["fmt"], info, stem="Zalo contacts")
        elif dataset == "calls":
            rows = [row[1:] for row in store.calls(tz, limit=None)]     # bỏ msg_id nội bộ
            headers = ["Thời gian", "Hướng", "Liên hệ", "Zalo ID", "Loại", "Thời lượng", "Kết quả", "Nguồn"]
            info = {**common, "Số cuộc gọi": len(rows)}
            out = svc.export_by_batches(headers, [rows], p["dest"], p["fmt"], info, stem="Zalo calls")
        elif dataset == "profile":
            uid = str(p.get("profile_uid") or "")
            profile = store.contact_profile(uid, tz)
            if profile is None:
                raise ValueError("Không tìm thấy liên hệ cần xuất hồ sơ")
            events = store.contact_timeline(uid, tz, limit=None)
            headers = ["Thời gian", "Loại", "Chiều", "Nội dung", "Chi tiết", "Nguồn"]
            rows = [(e.get("time", ""), e.get("kind_label", ""), e.get("direction", ""),
                     e.get("title", ""), e.get("detail", ""), e.get("source", "")) for e in events]
            info = {**common, "Liên hệ": profile.get("name") or "(chưa có tên)", "Zalo ID": uid,
                    "Điện thoại": profile.get("phone") or "—", "Tin nhắn": profile.get("messages", 0),
                    "Đã gửi": profile.get("sent", 0), "Đã nhận": profile.get("received", 0),
                    "Cuộc gọi": profile.get("calls", 0), "Gọi nhỡ": profile.get("calls_missed", 0),
                    "Tệp đính kèm": profile.get("attachments", 0),
                    "Từ": profile.get("first") or "—", "Đến": profile.get("last") or "—"}
            safe_uid = re.sub(r"[^\w.-]+", "_", uid).strip("_") or "contact"
            stem = f"Zalo profile {safe_uid}"
            out = svc.export_by_batches(headers, [rows], p["dest"], p["fmt"], info, stem=stem)
        elif dataset == "conversations":
            summary = meta.get("summary") or []
            rows = [(str(cid), name or "", count, format_ms(first, tz), format_ms(last, tz))
                    for cid, name, count, first, last in summary]
            headers = ["Zalo ID", "Hội thoại", "Số tin nhắn", "Bắt đầu", "Kết thúc"]
            info = {**common, "Số hội thoại": len(rows)}
            out = svc.export_by_batches(headers, [rows], p["dest"], p["fmt"], info, stem="Zalo conversations")
        else:  # logs: xuất đúng những dòng đang thấy ở tab Nhật ký
            lines = (p.get("log_text") or "").splitlines()
            while lines and not lines[-1].strip():
                lines.pop()
            if not lines:       # gọi trực tiếp không có log_text: dựng từ audit đã lưu
                lines = [f"{e.get('time_utc', '')} {e.get('action', '')}: {e.get('detail', '')}"
                         for e in (p.get("audit") or [])]
            rows = [(i, line) for i, line in enumerate(lines, 1)]
            headers = ["STT", "Nội dung nhật ký"]
            info = {**common, "Số dòng nhật ký": len(rows)}
            out = svc.export_by_batches(headers, [rows], p["dest"], p["fmt"], info, stem="Zalo audit_log")
    finally:
        store.close()
    attachments = attachments_from_meta(meta)
    if dataset == "messages" and p.get("with_attachments") and attachments:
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

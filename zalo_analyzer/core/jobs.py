"""Các công việc chạy trong tiến trình nền. Mỗi hàm nhận (reporter, params: dict) và trả về dict NHỎ.

Dữ liệu lớn (hàng triệu tin nhắn) không đi qua pickle: được ghi vào case DB (xem core/store/case_store.py).
"""
from __future__ import annotations

import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.integrity import AuditLog, sha256_file
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage
from zalo_analyzer.core.reporter import Reporter
from zalo_analyzer.core.services.analysis_service import AnalysisService
from zalo_analyzer.core.services.export_service import ExportService
from zalo_analyzer.core.store.case_store import (
    CaseStore,
    CaseWriter,
    Query,
    add_sample_images,
    attachments_from_meta,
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


def _join_hash(hasher: threading.Thread, box: dict, reporter: Reporter) -> None:
    """Chờ luồng băm xong; trong lúc chờ, đẩy phần trăm băm sang thanh tiến độ của luồng chính.

    Thanh tiến độ chỉ được cập nhật từ luồng chính (Reporter không có khóa), nên luồng băm ghi phần trăm
    vào `box` và nơi đây đọc lại — nhờ vậy thanh không nhảy lên 100 % khi ảnh vẫn đang được băm.
    """
    with reporter.stage("Tính SHA-256 ảnh gốc", 88, 100):
        while hasher.is_alive():
            reporter.emit(float(box.get("pct", 0.0)))
            hasher.join(0.5)
    reporter.emit(100.0)


def _case_path(source: Path, case_dir: Path, case_name: str = "") -> Path:
    label = (case_name or "").strip() or source.stem or source.name or "case"
    stem = re.sub(r"[^\w.-]+", "_", label).strip("._") or "case"
    return case_dir / f"{stem}_{datetime.now():%Y%m%d_%H%M%S}.zalocase.sqlite"


def _hash_async(path: Path, reporter: Reporter | None = None):
    """Băm SHA-256 trên luồng phụ, báo tiến độ để ảnh hàng chục GB không bị "đứng" ở 0 %.

    hashlib nhả GIL nên việc băm chạy song song được với bước sắp xếp. Chỉ gọi reporter.status/log
    (hai hàm này đẩy sự kiện sang luồng giao diện), không dùng reporter.emit của luồng chính.
    """
    box: dict = {}
    last = [-1]
    milestone = [0]

    def run() -> None:
        try:
            def progress(pct: float) -> None:
                box["pct"] = float(pct)      # luồng chính đọc để đẩy thanh tiến độ
                step = int(pct // 5) * 5
                if step == last[0] or reporter is None:
                    return
                last[0] = step
                reporter.status(f"Đang tính SHA-256 ảnh: {step} % (song song với bước sắp xếp và tạo chỉ mục)")
                while milestone[0] + 25 <= step:   # mốc lớn: ghi cả vào nhật ký để còn dấu vết
                    milestone[0] += 25
                    reporter.log(f"Đã băm {milestone[0]} % ảnh gốc")

            box["sha"] = sha256_file(path, progress)
            box["pct"] = 100.0
            if reporter is not None:
                reporter.status("Đã tính xong SHA-256 ảnh, chờ kết quả phân tích")
        except Exception as exc:  # noqa: BLE001
            box["err"] = exc

    t = threading.Thread(target=run, daemon=True, name="evidence-hash")
    t.start()
    return t, box


def analyze_job(rp: Reporter, p: dict) -> dict:
    """p: source, work_dir, case_dir, full_extract, recover, thông tin hồ sơ.

    desktop_uin (nếu có) là khóa UIN của Zalo Desktop: chỉ truyền thẳng cho parser, không ghi log/lưu lại.
    """
    source, recover = Path(p["source"]), bool(p.get("recover"))
    backup_password = str(p.get("backup_password") or "")
    desktop_uin = str(p.get("desktop_uin") or "")
    case_name = str(p.get("case_name") or "").strip()
    tags = p.get("tags") or []
    if isinstance(tags, str):
        tags = tags.split(",")
    case_info: dict[str, Any] = {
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
    try:
        svc = AnalysisService(rp, audit)
        result, folder = svc.run_source(source, p["work_dir"], recover,
                                        bool(p.get("full_extract")), sink=writer.add,
                                        backup_password=backup_password, secret=desktop_uin)
        if svc.last_source_kind in ("archive", "android_backup", "itunes_backup", "desktop_image"):
            extracted = str(folder)
        # Băm sau khi trích xuất: ảnh 70 GB phải duyệt hàng trăm nghìn mục bằng đọc ngẫu nhiên, nếu chạy
        # song song với luồng băm đọc tuần tự cả ảnh thì hai luồng giành đĩa và bước quét chậm gấp hàng
        # chục lần (quan sát thực tế: liệt kê ảnh 73,5 GB mất ~11 phút khi băm chạy cùng, 15 giây khi đĩa
        # rảnh). Băm chạy trong lúc sắp xếp tin nhắn và tạo chỉ mục nên vẫn không lãng phí thời gian.
        if source.is_file():
            size_gb = source.stat().st_size / 1024 ** 3
            rp.log(f"Đang tính SHA-256 file ảnh ({size_gb:,.1f} GB, chạy song song với bước sắp xếp)...")
            hasher, box = _hash_async(source, rp)
        rp.log("Đang sắp xếp tin nhắn theo thời gian và tạo chỉ mục tra cứu...")
        with rp.stage("Sắp xếp tin nhắn và tạo chỉ mục tra cứu", 72, 88):
            meta = writer.finish(
                result, {"evidence_source": str(source), **case_info})
        if hasher is not None:
            _join_hash(hasher, box or {}, rp)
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



"""Manifest bằng chứng và kiểm tra toàn vẹn hồ sơ.

Manifest ghi lại ảnh gốc, SHA-256, thời điểm phân tích và số mục audit. Nó
được tạo ngay sau khi đóng gói case DB; người dùng có thể kiểm tra lại bất cứ
lúc nào để phát hiện ảnh gốc bị đổi hoặc chuỗi audit bị sửa.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from zalo_analyzer.config.constants import APP_NAME, APP_VERSION
from zalo_analyzer.core.evidence.integrity import AuditLog, sha256_file

MANIFEST_SUFFIX = ".manifest.json"
MANIFEST_VERSION = 1
# Phiên bản cấu trúc case DB (bảng/cột trong zalo_analyzer/core/store/case_store.py).
# Tăng khi cấu trúc đổi; mỗi lần tăng phải thêm bước bổ sung tương ứng vào
# case_store._upgrade_store_schema() và một test trong tests/test_case_schema.py.
# case_store.check_case_schema() dùng số này để cảnh báo (tệp cũ hơn) hoặc từ
# chối đọc (tệp mới hơn, cấu trúc có thể khác).
CASE_SCHEMA_VERSION = 5


def manifest_path(case: str | Path) -> Path:
    path = Path(case)
    return path.with_name(path.name + MANIFEST_SUFFIX)


def _source_path(meta: dict) -> str:
    return str(meta.get("evidence_source") or meta.get("source_dir") or "")


def _source_kind(path: Path) -> str:
    if path.is_dir():
        return "folder"
    return "file"


def build_manifest(case: str | Path, meta: dict,
                   source_sha256: str = "") -> dict:
    """Dựng manifest từ metadata đã hoàn tất (không đụng tới ảnh gốc)."""
    case_path = Path(case)
    source_text = _source_path(meta)
    source = Path(source_text) if source_text else None
    source_info: dict = {"path": source_text, "kind": ""}
    expected = (source_sha256 or str(meta.get("sha256") or "")).strip()
    if source is not None and source.exists():
        source_info["kind"] = _source_kind(source)
        if source.is_file():
            source_info["size_bytes"] = source.stat().st_size
            source_info["sha256"] = expected
    else:
        source_info["missing"] = bool(source_text)
    if expected:
        source_info["sha256"] = expected
    return {
        "manifest_version": MANIFEST_VERSION,
        "case_schema": CASE_SCHEMA_VERSION,
        "tool": f"{APP_NAME} {APP_VERSION}",
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "case_path": str(case_path),
        "source": source_info,
        "platform": meta.get("platform") or "",
        "message_count": int(meta.get("message_count") or 0),
        "recovered_total": int(meta.get("recovered_total") or 0),
        "conversation_count": int(meta.get("conversation_count") or 0),
        "contacts_total": int(meta.get("contacts_total") or meta.get("contact_count") or 0),
        "call_total": int(meta.get("call_total") or meta.get("call_count") or 0),
        "audit_entries": len(meta.get("audit") or []),
        "state": meta.get("state") or "active",
    }


def write_case_manifest(case: str | Path, meta: dict | None = None,
                        source_sha256: str = "") -> Path:
    """Ghi manifest cạnh case DB; trả về đường dẫn đã ghi."""
    case_path = Path(case)
    if meta is None:
        from zalo_analyzer.core.store.case_store import CaseStore
        store = CaseStore(case_path)
        try:
            meta = store.meta()
        finally:
            store.close()
    target = manifest_path(case_path)
    payload = build_manifest(case_path, meta, source_sha256=source_sha256)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
                   encoding="utf-8")
    tmp.replace(target)
    return target


def read_manifest(case: str | Path) -> dict:
    path = manifest_path(case)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _hash_file(path: Path, progress: Callable[[float], None] | None = None) -> str:
    return sha256_file(path, progress)


def verify_case_manifest(case: str | Path,
                         progress: Callable[[float], None] | None = None) -> dict:
    """Kiểm tra manifest, ảnh gốc và chuỗi hash audit.

    Trả về dict ổn định để UI hiển thị: status, ok, message, các hash liên quan.
    `progress` (nếu có) nhận phần trăm (0..100) của bước băm ảnh gốc.
    Không bao giờ ném lỗi vì một hồ sơ hỏng không được làm sập ứng dụng.
    """
    case_path = Path(case)
    result = {
        "ok": False, "status": "error", "message": "",
        "manifest": str(manifest_path(case_path)), "manifest_exists": False,
        "source": "", "expected_sha256": "", "actual_sha256": "",
        "audit_ok": False, "audit_message": "",
    }
    try:
        from zalo_analyzer.core.store.case_store import CaseStore
        store = CaseStore(case_path)
        try:
            meta = store.meta()
        finally:
            store.close()
    except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
        result["message"] = f"Không đọc được hồ sơ: {exc}"
        return result

    entries = list(meta.get("audit") or [])
    audit_ok, audit_message = AuditLog.verify(entries)
    result.update({"audit_ok": audit_ok, "audit_message": audit_message})

    manifest = read_manifest(case_path)
    result["manifest_exists"] = bool(manifest)
    if not manifest:
        source_text = _source_path(meta)
        expected = str(meta.get("sha256") or "")
        result.update({"source": source_text, "expected_sha256": expected})
        if source_text and Path(source_text).is_file() and expected:
            try:
                actual = _hash_file(Path(source_text), progress)
            except OSError as exc:
                result["message"] = f"Không băm được ảnh gốc: {exc}"
                return result
            result["actual_sha256"] = actual
            if actual != expected:
                result.update({"status": "changed", "ok": False,
                               "message": "Ảnh gốc đã thay đổi so với SHA-256 đã lưu."})
                return result
            result.update({"status": "legacy_hash_ok", "ok": audit_ok,
                           "message": "Hồ sơ cũ chưa có manifest; SHA-256 ảnh gốc khớp."})
            return result
        result.update({"status": "legacy", "ok": audit_ok,
                       "message": "Hồ sơ cũ chưa có manifest; chỉ kiểm tra được audit."})
        return result

    source_info = manifest.get("source") or {}
    source_text = str(source_info.get("path") or "")
    expected = str(source_info.get("sha256") or meta.get("sha256") or "")
    result.update({"source": source_text, "expected_sha256": expected})
    if not source_text:
        result.update({"status": "no_source", "ok": False,
                       "message": "Manifest không ghi ảnh gốc."})
        return result
    source = Path(source_text)
    if not source.exists():
        result.update({"status": "source_missing", "ok": False,
                       "message": "Không tìm thấy ảnh gốc tại đường dẫn đã lưu."})
        return result
    if source.is_dir():
        result.update({"status": "folder", "ok": audit_ok,
                       "message": "Ảnh gốc là thư mục; chỉ kiểm tra được audit."})
        return result
    try:
        actual = _hash_file(source, progress)
    except OSError as exc:
        result["message"] = f"Không băm được ảnh gốc: {exc}"
        return result
    result["actual_sha256"] = actual
    if expected and actual != expected:
        result.update({"status": "changed", "ok": False,
                       "message": "Ảnh gốc đã thay đổi so với SHA-256 trong manifest."})
        return result
    if not audit_ok:
        result.update({"status": "audit_broken", "ok": False,
                       "message": "Ảnh gốc khớp nhưng chuỗi audit bị sửa: " + audit_message})
        return result
    result.update({"status": "ok", "ok": True,
                   "message": "Manifest, ảnh gốc và chuỗi audit đều khớp."})
    return result


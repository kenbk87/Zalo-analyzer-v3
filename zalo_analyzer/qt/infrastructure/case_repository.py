"""CaseRepository: truy vấn case DB do core/jobs.analyze_job tạo ra.

Case DB chứa:
- meta : bảng thông tin vụ việc (sha, platform, accounts, summary...)
- messages, contacts, calls
- audit_log

Repository này KHÔNG gọi analyze_job (việc đó do JobRunner lo); nó chỉ mở
case DB đã có để phục vụ UI. Mọi truy vấn đều qua API của CaseStore — không
viết SQL trực tiếp — để giữ logic phân trang / lọc / sort ở core.
"""
from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from zalo_analyzer.config.constants import DEFAULT_TZ_HOURS
from zalo_analyzer.core.evidence.extractor import EXTRACT_MARKER, default_work_root
from zalo_analyzer.core.evidence.integrity import AuditLog
from zalo_analyzer.core.store.case_store import (
    CaseSchemaError,
    CaseStore,
    Query,
    SchemaCheck,
    make_preview_png,
)
from zalo_analyzer.core.store.case_store import (
    add_sample_images as _store_add_sample_images,
)
from zalo_analyzer.core.store.case_store import (
    delete_sample_images as _store_delete_sample_images,
)
from zalo_analyzer.core.timeutil import format_iso

from ..domain.entities import (
    CallRow,
    CaseSummary,
    ContactRow,
    DashboardStats,
    PageResult,
)


def _now_iso() -> str:
    # Lưu UTC có múi giờ; giao diện chuyển sang múi giờ đang chọn khi hiển thị.
    return datetime.now(UTC).isoformat(timespec="seconds")

# Các trường người dùng sửa được của hồ sơ (lưu trong meta case DB).
CASE_INFO_FIELDS = ("case_name", "case_number", "owner", "device",
                    "officer", "note", "tags", "priority")
PRIORITIES = ("normal", "high", "urgent")

#: Khoá đếm trạng thái của từ vựng hiện hành <- các khoá cũ cùng nghĩa (hồ sơ schema <= 3).
_LEGACY_COUNTERS = {"recovered_changed": ("recovered_sent", "recovered_seen", "recovered_attr")}


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


@lru_cache(maxsize=64)
def _cached_first_preview(case_text: str, identity: str,
                          max_width: int, max_height: int) -> bytes:
    # Chỉ đọc/giải mã ảnh gốc của hồ sơ đang được chọn; đệm theo SHA-256 ảnh đầu.
    try:
        store = CaseStore(Path(case_text))
        try:
            data = store.first_sample_image_bytes()
        finally:
            store.close()
        return make_preview_png(data, max_width, max_height) if data else b""
    except Exception:  # noqa: BLE001 - hồ sơ hỏng chỉ làm trống ảnh xem lớn
        return b""


@lru_cache(maxsize=256)
def _cached_first_thumbnail(case_text: str, identity: str) -> bytes:
    # Đệm ảnh đại diện theo (đường dẫn, SHA-256 ảnh đầu) để bảng không đọc
    # BLOB lớn lặp lại mỗi lần làm mới; case DB cũ chưa có thumb vẫn dùng được.
    try:
        store = CaseStore(Path(case_text))
        try:
            return store.first_sample_thumbnail() or b""
        finally:
            store.close()
    except Exception:  # noqa: BLE001 - thiếu ảnh/hồ sơ hỏng chỉ làm trống ô Ảnh
        return b""


def _platform_label(value: str) -> str:
    v = (value or "").lower()
    if "ios" in v:
        return "iOS"
    if "android" in v:
        return "Android"
    if "desktop" in v:
        return "Zalo Desktop"
    return value or ""


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


class CaseRepository:
    """CaseRepository triển khai trên CaseStore (core cũ)."""

    DEFAULT_TZ = float(DEFAULT_TZ_HOURS)

    def __init__(self, root_dir: Path | None = None,
                 root_provider: Callable[[], Path | None] | None = None) -> None:
        # root_dir: thư mục chứa các case DB. Nếu None, repository không tự
        # liệt kê case mà chỉ truy vấn theo đường dẫn được truyền vào.
        self._fixed_root = Path(root_dir) if root_dir else None
        self._root_provider = root_provider
        # Case mở từ ngoài thư mục chuẩn (ví dụ sau khi phân tích xong) vẫn
        # phải hiện trong dashboard / danh sách cho tới khi khởi động lại.
        self._known: dict[Path, None] = {}

    @property
    def _root(self) -> Path | None:
        """Thư mục case hiện tại (có thể đổi theo tài khoản đang đăng nhập)."""
        if self._root_provider is None:
            return self._fixed_root
        try:
            root = self._root_provider()
        except Exception:  # noqa: BLE001 - lỗi lấy thư mục coi như chưa có
            return None
        return Path(root) if root else None

    def clear_known(self) -> None:
        """Xóa danh sách case mở từ bên ngoài (dùng khi đổi tài khoản)."""
        self._known.clear()

    def register_case(self, path: Path,
                      tz_hours: float = DEFAULT_TZ_HOURS) -> CaseSummary | None:
        """Ghi nhớ một case DB nằm ngoài thư mục case mặc định."""
        path = Path(path)
        summary = self.open_case(path, tz_hours)
        if summary is not None:
            self._known[path] = None
        return summary

    # ------------------------------------------------------------------ list
    def list_cases(self, tz_hours: float = DEFAULT_TZ_HOURS) -> list[CaseSummary]:
        if self._root is None or not self._root.is_dir():
            return []
        dbs = list(self._root.glob("*.zalocase.sqlite"))
        if self._known:
            seen = {p.resolve() for p in dbs}
            for extra in list(self._known):
                if not extra.is_file():
                    self._known.pop(extra, None)  # case đã bị xoá
                elif extra.resolve() not in seen:
                    dbs.append(extra)
                    seen.add(extra.resolve())
        dbs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        out: list[CaseSummary] = []
        for db in dbs:
            try:
                store = CaseStore(db)
                try:
                    meta = store.meta()
                    out.append(self._to_summary(db, meta, tz_hours, store.schema))
                finally:
                    store.close()
            except CaseSchemaError as exc:
                # Vẫn liệt kê để người dùng thấy hồ sơ và biết vì sao không mở được.
                out.append(CaseSummary(case_path=db,
                                       name=db.stem.replace("_", " "),
                                       schema_state=exc.check.state,
                                       schema_warning=exc.check.summary))
            except Exception:  # noqa: BLE001 - case hỏng không chặn case khác
                continue
        return out

    def dashboard_stats(self, tz_hours: float = DEFAULT_TZ_HOURS) -> DashboardStats:
        cases = self.list_cases(tz_hours)
        active = sum(1 for c in cases if c.state not in ("closed", "archived"))
        closed = len(cases) - active
        messages = sum(c.messages for c in cases)
        recovered = sum(c.recovered for c in cases)
        contacts = sum(c.contacts for c in cases)
        calls = sum(c.calls for c in cases)
        last = [
            {"name": c.name, "updated_at": c.updated_at, "state": c.state,
             "messages": c.messages, "recovered": c.recovered,
             "path": str(c.case_path)}
            for c in cases[:8]
        ]
        msgs7, calls7 = self._sparkline(
            cases[0].case_path if cases else None, tz_hours)
        return DashboardStats(
            total_cases=len(cases),
            active_cases=active,
            closed_cases=closed,
            total_messages=messages,
            recovered_messages=recovered,
            total_calls=calls,
            total_contacts=contacts,
            messages_7d=msgs7,
            calls_7d=calls7,
            last_activities=last,
        )

    def _sparkline(self, case: Path | None,
                   tz_hours: float = DEFAULT_TZ_HOURS) -> tuple[list[int], list[int]]:
        """7 ngày gần nhất: số tin nhắn / cuộc gọi theo ngày của case mới nhất."""
        from collections import Counter

        empty = ([0] * 7, [0] * 7)
        if case is None:
            return empty
        try:
            store = CaseStore(case)
        except Exception:  # noqa: BLE001
            return empty
        msgs: Counter[str] = Counter()
        calls: Counter[str] = Counter()
        try:
            # tối đa 5000 dòng gần nhất cho biểu đồ; không phải dữ liệu chính thức
            q = Query(sort_key="time", ascending=False)
            for _id, row in store.page(q, 0, 5000, tz_hours):
                day = _day_of(row[1] if len(row) > 1 else "")
                if day:
                    msgs[day] += 1
            for row in store.calls(tz_hours, limit=5000):
                day = _day_of(row[1])
                if day:
                    calls[day] += 1
        except Exception:  # noqa: BLE001 - biểu đồ không được làm hỏng dashboard
            return empty
        finally:
            store.close()
        days = [d.date().isoformat() for d in _last_n_days(7, tz_hours)]
        return [msgs.get(d, 0) for d in days], [calls.get(d, 0) for d in days]

    # ------------------------------------------------------------------ paging
    def labels(self, case: Path, tz_hours: float = DEFAULT_TZ_HOURS) -> list[str]:
        """Nhãn cột bảng tin nhắn (chỉ các cột thật sự có dữ liệu trong case)."""
        store = CaseStore(case)
        try:
            return store.labels(tz_hours)
        finally:
            store.close()

    def messages_page(self, case: Path, offset: int, limit: int,
                      text: str = "", status: str | None = None,
                      tz_hours: float = DEFAULT_TZ_HOURS,
                      direction: str | None = None) -> PageResult:
        store = CaseStore(case)
        try:
            q = Query(text=text, status=status, direction=direction,
                      sort_key="time", ascending=True)
            rows = store.page(q, offset, limit, tz_hours)
            total = store.count(q, tz_hours)
            keys = store.visible_keys()
        finally:
            store.close()
        # CaseStore.page trả ((id, (id_text, <giá trị các cột visible>))): bỏ id_text
        out: list[tuple] = []
        for row_id, values in rows:
            d = dict(zip(keys, values[1:], strict=False))
            out.append((
                row_id,
                d.get("time", ""),
                d.get("direction", ""),
                d.get("status", ""),
                d.get("sender_name", ""),
                d.get("receiver_name", ""),
                d.get("content", ""),
                d.get("attachment", ""),
                d.get("note", ""),
                d.get("conversation_name", ""),
                d.get("sender_id", ""),
                d.get("origin", ""),
            ))
        return PageResult(rows=out, total=total, offset=offset)

    def contacts_page(self, case: Path, offset: int, limit: int,
                      text: str = "", tz_hours: float = DEFAULT_TZ_HOURS) -> PageResult:
        store = CaseStore(case)
        try:
            # raw=True: số đếm giữ dạng int; UI tự định dạng
            rows = store.contacts(tz_hours, text=text, limit=offset + limit, raw=True)
            slice_ = rows[offset:offset + limit]
            total = self._count_contacts(store, text)
        finally:
            store.close()
        items = []
        for row in slice_:
            # row: (uid, name, phone, messages, sent, last_ts, source)
            items.append(ContactRow(
                uid=str(row[0]),
                name=row[1] or "",
                phone=row[2] or "",
                messages=_int(row[3]),
                sent=_int(row[4]),
                last_ts=row[5] or "",
                source=row[6] or "",
            ))
        return PageResult(rows=[(m.uid, m.name, m.phone, m.messages, m.sent,
                                 m.last_ts, m.source) for m in items],
                          total=total, offset=offset)

    def web_storage_page(self, case: Path, offset: int, limit: int, text: str = "",
                         kind: str = "", flag: str = "") -> PageResult:
        """Đọc bảng kho LevelDB của hồ sơ; hồ sơ cũ chưa có bảng thì trả về rỗng."""
        store = CaseStore(case)
        try:
            where: list[str] = []
            args: list = []
            needle = (text or "").strip().lower()
            if needle:
                where.append("(lower(key) LIKE ? OR lower(value) LIKE ? OR lower(origin) LIKE ?)")
                args += [f"%{needle}%"] * 3
            if kind:
                where.append("kind = ?")
                args.append(kind)
            if flag == "token":
                where.append("category = 'token'")
            elif flag == "deleted":
                where.append("deleted = 1")
            clause = (" WHERE " + " AND ".join(where)) if where else ""
            total = int(store.con.execute(
                "SELECT COUNT(*) FROM web_storage" + clause, args).fetchone()[0])
            rows = store.con.execute(
                "SELECT kind, origin, key, value, category, seq, deleted, source FROM web_storage"
                + clause + " ORDER BY (category <> 'token'), kind, id LIMIT ? OFFSET ?",
                [*args, limit, offset]).fetchall()
        except Exception:  # noqa: BLE001 - hồ sơ schema cũ chưa có bảng web_storage
            store.close()
            return PageResult(rows=[], total=0, offset=offset)
        store.close()
        return PageResult(rows=[tuple(row) for row in rows], total=total, offset=offset)
    @staticmethod
    def _count_contacts(store: CaseStore, text: str) -> int:
        """Đếm liên hệ khớp bộ lọc — CaseStore chỉ có contact_count() tổng."""
        needle = text.strip().lower()
        try:
            if not needle:
                return int(store.con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0])
            return int(store.con.execute(
                "SELECT COUNT(*) FROM contacts WHERE lower(name) LIKE ? OR CAST(uid AS TEXT) LIKE ?",
                (f"%{needle}%", f"%{needle}%")).fetchone()[0])
        except Exception:  # noqa: BLE001 - bảng contacts có thể không tồn tại
            return 0

    @staticmethod
    def _count_calls(store: CaseStore, text: str) -> int:
        """Đếm cuộc gọi khớp bộ lọc — call_count() không nhận tham số text."""
        if not text.strip():
            return store.call_count()
        needle = f"%{text.strip().lower()}%"
        if store._has_calls():
            try:
                return int(store.con.execute(
                    "SELECT COUNT(*) FROM calls WHERE COALESCE(peer_name_l, '') LIKE ?"
                    " OR COALESCE(peer_id, '') LIKE ? OR COALESCE(call_type_l, '') LIKE ?"
                    " OR COALESCE(outcome_l, '') LIKE ?",
                    (needle, needle, needle, needle)).fetchone()[0])
            except Exception:  # noqa: BLE001
                return 0
        return store.call_count()

    def calls_page(self, case: Path, offset: int, limit: int,
                   text: str = "", tz_hours: float = DEFAULT_TZ_HOURS) -> PageResult:
        store = CaseStore(case)
        try:
            rows = store.calls(tz_hours, text=text, limit=offset + limit)
            slice_ = rows[offset:offset + limit]
            total = self._count_calls(store, text)
        finally:
            store.close()
        items = []
        for row in slice_:
            # (msg_id, thời gian, hướng, tên, Zalo ID, loại, thời lượng, kết quả, nguồn)
            items.append(CallRow(
                ts=row[1] or "",
                direction=row[2] or "",
                peer_name=row[3] or "",
                peer_id=str(row[4]) if row[4] not in (None, "") else "",
                call_type=row[5] or "",
                duration=row[6] or "",
                outcome=row[7] or "",
                source=row[8] or "",
            ))
        return PageResult(rows=[(c.ts, c.direction, c.peer_name, c.peer_id,
                                 c.call_type, c.duration, c.outcome, c.source)
                                for c in items],
                          total=total, offset=offset)

    def message_count(self, case: Path, text: str = "",
                      status: str | None = None,
                      tz_hours: float = DEFAULT_TZ_HOURS) -> int:
        store = CaseStore(case)
        try:
            return store.count(Query(text=text, status=status), tz_hours)
        finally:
            store.close()

    def _editable_meta(self, path: Path) -> dict:
        # Chặn sửa metadata (kể cả thêm/xóa ảnh mẫu) khi hồ sơ đã đóng và khóa.
        meta = self.meta(path)
        if meta.get("edit_locked") and (meta.get("state") or "active") in ("closed", "archived"):
            raise PermissionError(
                "Hồ sơ đã đóng và được khóa sửa. Mở lại hồ sơ trước khi sửa thông tin.")
        return meta

    def update_case_info(self, case: Path, values: dict,
                         actor: str = "",
                         add_sample_images: list[Path] | None = None,
                         remove_sample_image_ids: list[int] | None = None,
                         tz_hours: float = DEFAULT_TZ_HOURS) -> CaseSummary:
        # Sửa tên/thông tin/ghi chú của hồ sơ: chỉ ghi vào meta, không đụng
        # tới dữ liệu bằng chứng hay kết quả phân tích; mọi thay đổi vào audit.
        path = Path(case)
        if not path.is_file():
            raise FileNotFoundError("Không tìm thấy hồ sơ: " + str(path))
        meta = self._editable_meta(path)
        clean: dict = {}
        for key, value in values.items():
            if key not in CASE_INFO_FIELDS:
                continue
            if key == "tags":
                if isinstance(value, str):
                    value = value.split(",")
                clean[key] = [str(tag or "").strip() for tag in value
                              if str(tag or "").strip()]
            elif key == "priority":
                priority = str(value or "normal").strip().lower()
                clean[key] = priority if priority in PRIORITIES else "normal"
            else:
                clean[key] = str(value or "").strip()
        if "case_name" in clean and not clean["case_name"]:
            raise ValueError("Tên hồ sơ không được để trống.")
        changed = {key: value for key, value in clean.items()
                   if (meta.get(key) if meta.get(key) is not None else
                       ([] if key == "tags" else "normal" if key == "priority" else "")
                       ) != value}
        add_images = [Path(item) for item in (add_sample_images or [])]
        remove_ids = sorted({int(item) for item in (remove_sample_image_ids or [])})
        if not changed and not add_images and not remove_ids:
            return self._to_summary(path, meta, tz_hours)

        audit = AuditLog.from_entries(meta.get("audit") or [])
        if changed:
            action = "case_clean" if set(changed) == {"note"} else "case_edit"
            detail = {
                "fields": sorted(changed),
                "before": {key: meta.get(key) or "" for key in changed},
                "after": {key: changed[key] for key in changed},
            }
            if actor:
                detail["actor"] = actor
            audit.add(action, detail)

        images = list(meta.get("sample_images") or [])
        image_changed = False
        if add_images:
            stored = _store_add_sample_images(path, add_images, added_at=_utc_iso())
            if stored:
                images.extend(stored)
                image_changed = True
                detail = {"count": len(stored),
                          "images": [item["name"] for item in stored]}
                if actor:
                    detail["actor"] = actor
                audit.add("case_images_add", detail)
        if remove_ids:
            removed = _store_delete_sample_images(path, remove_ids)
            if removed:
                remove_set = set(remove_ids)
                images = [item for item in images
                          if int(item.get("id") or 0) not in remove_set]
                image_changed = True
                detail = {"count": removed, "ids": remove_ids}
                if actor:
                    detail["actor"] = actor
                audit.add("case_images_remove", detail)

        if not changed and not image_changed:
            return self._to_summary(path, meta, tz_hours)
        values_to_write = dict(changed)
        if image_changed:
            values_to_write["sample_images"] = images
        values_to_write["updated_at"] = _now_iso()
        values_to_write["audit"] = audit.entries
        from zalo_analyzer.core.store.case_store import update_meta
        update_meta(path, values_to_write)
        meta.update(values_to_write)
        return self._to_summary(path, meta, tz_hours)

    def close_case(self, case: Path, reason: str = "", actor: str = "",
                   lock_edit: bool = False) -> CaseSummary:
        # Đánh dấu hồ sơ đã hoàn tất; dữ liệu vẫn giữ nguyên để tra cứu/xuất.
        return self._set_case_state(case, "closed", reason=reason, actor=actor,
                                    lock_edit=lock_edit)

    def reopen_case(self, case: Path, reason: str = "",
                    actor: str = "") -> CaseSummary:
        # Đưa hồ sơ đã đóng trở lại nhóm đang mở (không phân tích lại).
        return self._set_case_state(case, "active", reason=reason, actor=actor)

    def _set_case_state(self, case: Path, state: str, reason: str = "",
                        actor: str = "", lock_edit: bool = False) -> CaseSummary:
        if state not in ("active", "closed"):
            raise ValueError("Trạng thái hồ sơ không hợp lệ: " + str(state))
        reason = (reason or "").strip()
        path = Path(case)
        if not path.is_file():
            raise FileNotFoundError("Không tìm thấy hồ sơ: " + str(path))
        meta = self.meta(path)
        old = meta.get("state") or "active"
        if old == state:
            return self._to_summary(path, meta)
        action = "case_close" if state == "closed" else "case_reopen"
        now = _utc_iso()
        history = list(meta.get("state_history") or [])
        history.append({
            "time_utc": now, "from": old, "to": state, "action": action,
            "reason": reason, "actor": actor,
        })
        audit = AuditLog.from_entries(meta.get("audit") or [])
        audit.add(action, {"from": old, "to": state, "reason": reason,
                           "actor": actor, "lock_edit": bool(lock_edit)})
        values = {"state": state, "updated_at": _now_iso(),
                  "audit": audit.entries, "state_history": history}
        if state == "closed":
            values.update({"closed_at": now, "closed_by": actor,
                           "close_reason": reason, "edit_locked": bool(lock_edit)})
        else:
            values.update({"closed_at": "", "closed_by": "",
                           "close_reason": "", "edit_locked": False})
        from zalo_analyzer.core.store.case_store import update_meta
        update_meta(path, values)
        meta.update(values)
        return self._to_summary(path, meta)

    def audit_entries(self, case: Path) -> list[dict]:
        """Nhật ký thao tác đầy đủ (cũ nhất trước) để hiển thị/kiểm tra."""
        return list(self.meta(Path(case)).get("audit") or [])

    def verify_integrity(self, case: Path,
                         progress: Callable[[float], None] | None = None) -> dict:
        """Đối chiếu manifest, SHA-256 ảnh gốc và chuỗi hash audit."""
        from zalo_analyzer.core.evidence.manifest import verify_case_manifest
        return verify_case_manifest(Path(case), progress=progress)

    def append_audit(self, case: Path, entries: list[dict]) -> None:
        """Ghi tiếp các mục audit của lần xuất vào meta case DB."""
        if not entries:
            return
        from zalo_analyzer.core.store.case_store import update_meta

        current = list(self.meta(case).get("audit") or [])
        current.extend(entries)
        update_meta(case, {"audit": current})

    def meta(self, case: Path) -> dict:
        store = CaseStore(case)
        try:
            meta = store.meta()
        finally:
            store.close()
        # Hồ sơ cũ (schema <= 3) đếm trạng thái theo bộ nhãn cũ; gộp vào khoá "Đổi thuộc tính" mới.
        for key, legacy in _LEGACY_COUNTERS.items():
            if key not in meta:
                meta[key] = sum(_int(meta.get(k)) for k in legacy)
        return meta

    def open_case(self, path: Path,
                  tz_hours: float = DEFAULT_TZ_HOURS) -> CaseSummary | None:
        """Mở hồ sơ; trả về None nếu tệp hỏng.

        Ném CaseSchemaError khi tệp do bản mới hơn tạo ra: giao diện cần hiện
        thông báo rõ ràng thay vì mở ra một hồ sơ đọc sai.
        """
        try:
            store = CaseStore(path)
            try:
                return self._to_summary(path, store.meta(), tz_hours, store.schema)
            finally:
                store.close()
        except CaseSchemaError:
            raise
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _to_summary(path: Path, meta: dict,
                    tz_hours: float = DEFAULT_TZ_HOURS,
                    schema: SchemaCheck | None = None) -> CaseSummary:
        accounts = meta.get("accounts") or []
        owners = ", ".join(a.get("name", "") for a in accounts if a.get("name"))
        name = (meta.get("case_name") or owners or path.stem.replace("_", " "))
        history = []
        for item in meta.get("state_history") or ():
            if isinstance(item, dict):
                converted = dict(item)
                converted["time_utc"] = format_iso(
                    item.get("time_utc"), tz_hours)
                history.append(converted)
        images = tuple(item for item in (meta.get("sample_images") or ())
                       if isinstance(item, dict))
        thumbnail = b""
        if images:
            identity = str(images[0].get("sha256") or images[0].get("id") or "")
            thumbnail = _cached_first_thumbnail(str(path), identity)
        return CaseSummary(
            case_path=path,
            name=name,
            platform=_platform_label(meta.get("platform", "")),
            messages=_int(meta.get("message_count")),
            recovered=_int(meta.get("recovered_total")),
            conversations=_int(meta.get("conversation_count")),
            contacts=_int(meta.get("contacts_total") or meta.get("contact_count")),
            calls=_int(meta.get("call_total") or meta.get("call_count")),
            sha256=meta.get("sha256") or "",
            created_at=format_iso(meta.get("created_utc") or meta.get("created_at"),
                                  tz_hours),
            updated_at=format_iso(meta.get("updated_at") or _file_time(path),
                                  tz_hours),
            state=meta.get("state") or "active",
            note=meta.get("note") or "",
            officer=meta.get("officer") or "",
            case_number=meta.get("case_number") or "",
            device=meta.get("device") or "",
            owner=meta.get("owner") or "",
            closed_at=format_iso(meta.get("closed_at"), tz_hours),
            closed_by=meta.get("closed_by") or "",
            close_reason=meta.get("close_reason") or "",
            edit_locked=bool(meta.get("edit_locked")),
            state_history=tuple(history),
            tags=tuple(meta.get("tags") or ()),
            priority=str(meta.get("priority") or "normal"),
            sample_images=images,
            thumbnail=thumbnail,
            schema_state=schema.state if schema else "ok",
            schema_warning=(schema.summary if schema and schema.needs_upgrade else ""),
        )

    def sample_preview(self, case: CaseSummary, max_width: int = 720,
                       max_height: int = 520) -> bytes:
        """PNG xem lớn của ảnh mẫu đầu tiên, dùng cho panel chi tiết bên phải."""
        images = tuple(item for item in (case.sample_images or ())
                       if isinstance(item, dict))
        if not images:
            return b""
        identity = str(images[0].get("sha256") or images[0].get("id") or "")
        return _cached_first_preview(
            str(case.case_path), identity, int(max_width), int(max_height))

    def extract_attachment(self, case: Path, row_id: int,
                           dest_dir: Path) -> Path | None:
        """Trích một tệp đính kèm ra thư mục tạm để mở bằng trình xem của hệ điều hành."""
        try:
            store = CaseStore(Path(case))
            try:
                return store.extract_attachment(int(row_id), Path(dest_dir))
            finally:
                store.close()
        except (OSError, ValueError):
            return None

    def delete_case(self, path: Path) -> dict:
        """Xóa hồ sơ cùng dữ liệu do công cụ tạo ra cho hồ sơ đó.

        Chỉ xóa case DB (kèm -wal/-shm/-journal) và thư mục giải nén có dấu
        EXTRACT_MARKER nằm trong thư mục làm việc; không đụng tới ảnh bằng chứng
        gốc hay đường dẫn lạ do meta bị sửa. Trả về thống kê để UI báo kết quả.
        """
        case = Path(path)
        if not case.is_file():
            raise FileNotFoundError("Không tìm thấy hồ sơ: " + str(case))
        meta: dict = {}
        try:
            store = CaseStore(case)
            try:
                meta = store.meta()
            finally:
                store.close()
        except Exception:  # noqa: BLE001 - vẫn xóa được case hỏng
            meta = {}
        extracted_raw = str(meta.get("extracted_dir") or "")
        errors: list[str] = []
        for target in (case, Path(str(case) + "-journal"),
                       Path(str(case) + "-wal"), Path(str(case) + "-shm")):
            try:
                target.unlink(missing_ok=True)
            except OSError as exc:
                errors.append(f"{target.name}: {exc}")
        extracted_removed = False
        if extracted_raw:
            extracted_removed = self._remove_extracted(Path(extracted_raw))
            if not extracted_removed:
                errors.append("Không xóa được thư mục giải nén: " + extracted_raw)
        for key in (case, case.resolve()):
            self._known.pop(key, None)
        return {
            "case_path": str(case),
            "extracted_dir": extracted_raw,
            "extracted_removed": extracted_removed,
            "errors": errors,
        }

    def _remove_extracted(self, path: Path) -> bool:
        """Chỉ xóa thư mục giải nén do công cụ tạo, nằm trong vùng làm việc."""
        try:
            target = Path(path).resolve()
        except OSError:
            return False
        if not target.exists():
            return True
        if not target.is_dir() or not (target / EXTRACT_MARKER).is_file():
            return False
        roots: list[Path] = []
        if self._root is not None:
            roots.append(self._root.parent / "work")
        roots.append(default_work_root())
        allowed = False
        for root in roots:
            try:
                root = Path(root).resolve()
            except OSError:
                continue
            if target == root or root in target.parents:
                allowed = True
                break
        if not allowed:
            return False
        shutil.rmtree(target, ignore_errors=True)
        return not target.exists()


def _file_time(path: Path) -> str:
    try:
        return datetime.fromtimestamp(
            path.stat().st_mtime, tz=UTC).isoformat(timespec="seconds")
    except OSError:
        return _now_iso()


def _day_of(value: str) -> str:
    """Lấy YYYY-MM-DD từ chuỗi thời gian hiển thị (dd/mm/yyyy hoặc ISO)."""
    s = str(value or "").strip()
    if not s:
        return ""
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    if len(s) >= 10 and s[2] == "/" and s[5] == "/":
        return f"{s[6:10]}-{s[3:5]}-{s[0:2]}"
    return ""


def _last_n_days(n: int,
                 tz_hours: float = DEFAULT_TZ_HOURS) -> list[datetime]:
    now = datetime.now(UTC).astimezone(
        timezone(timedelta(hours=float(tz_hours))))
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return [today - timedelta(days=n - 1 - i) for i in range(n)]

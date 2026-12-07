"""Phân tích dữ liệu Zalo trên Android (data/data/com.zing.zalo)."""
from __future__ import annotations

import json
from pathlib import Path

from zalo_analyzer.config.constants import (
    ANDROID_CONTACT_BIN_FILES,
    ANDROID_DATABASES_DIR,
    ANDROID_MAIN_DB_NAME,
    ANDROID_MEDIA_ROOTS,
    SQLITE_SUFFIXES,
)
from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource, is_sqlite_file
from zalo_analyzer.core.models import Account, AttachmentSource, Message, ParseResult
from zalo_analyzer.core.platforms.base import ParserError, ZaloParser
from zalo_analyzer.core.platforms.common import read_conversation_dbs
from zalo_analyzer.core.platforms.contacts import discover_phones, normalize_phone, recover_contacts
from zalo_analyzer.core.platforms.tables import convert_rows, emit_messages, load_table, recovered_messages
from zalo_analyzer.core.platforms.values import (
    conversation_id_from_filename,
    relative_source,
    resolve_receiver,
    safe_query,
    to_int,
    to_text,
    ts_to_ms,
)
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage

# Khóa có thể chứa số điện thoại trong hai tệp .bin (JSON) của danh bạ máy; bản Zalo đặt tên khác nhau.
_BIN_PHONE_KEYS = ("phoneNumber", "phoneNumbers", "phone", "phone_number", "phoneNum", "msisdn", "mobile",
                   "mobilePhone", "contactPhone", "tel")
_BIN_LIST_KEYS = ("data", "contacts", "items", "list", "result", "friends")


def _phone_value(value) -> str:
    """Số trong một giá trị .bin: chuỗi, danh sách hoặc dict con ({"number": "..."})."""
    if isinstance(value, dict):
        keys = (*_BIN_PHONE_KEYS, "number", "value", "phoneNumber")
        return next((normalize_phone(value.get(k)) for k in keys if normalize_phone(value.get(k))), "")
    if isinstance(value, (list, tuple)):
        return next((_phone_value(v) for v in value if _phone_value(v)), "")
    return normalize_phone(value)


def _bin_phone(item: dict) -> str:
    """Số điện thoại trong một mục của phonecontactlist.bin (giá trị có thể là chuỗi, danh sách hoặc dict)."""
    for key in _BIN_PHONE_KEYS:
        phone = _phone_value(item.get(key))
        if phone:
            return phone
    return ""


def _bin_items(data, depth: int = 0):
    """Các mục liên hệ trong tệp .bin: mảng, một dict, hoặc dict bọc {"data": [...]}/{"contacts": [...]}."""
    if depth > 3:
        return
    if isinstance(data, list):
        for item in data:
            yield from _bin_items(item, depth + 1)
    elif isinstance(data, dict):
        for key in _BIN_LIST_KEYS:
            value = data.get(key)
            if isinstance(value, (list, dict)):
                yield from _bin_items(value, depth + 1)
        yield data


class AndroidParser(ZaloParser):
    """Hai biến thể schema:
    * per_conversation_db: databases/<owner_id>/*.db, mỗi hội thoại một DB (ChatContent)
    * single_db: tin nhắn nằm trong bảng chat_content của DB 'zalo' (bản Zalo cũ)

    Ảnh có thể có cả hai (một số bản Zalo ghi chat_content vào DB chính trong lúc vẫn tạo DB hội thoại),
    nên chỉ khi DB hội thoại không cho tin nhắn nào mới đọc tiếp DB chính - tránh nhân đôi dữ liệu.
    """
    platform = "android"

    def parse(self) -> ParseResult:
        rp = self.reporter
        result = ParseResult(platform=self.platform, source_dir=self.base_dir)
        coverage = RecoveryCoverage()

        main_db = self._find_main_db()
        bin_files = [p for name in ANDROID_CONTACT_BIN_FILES
                     for p in self.index.files_named(name, under=self.base_dir)]
        # Bản Zalo/ROM khác đặt tên tệp danh bạ khác: nhận thêm .bin có 'phone'/'contact' trong tên.
        bin_files += [p for p in self.index.files_ending(".bin", under=self.base_dir)
                      if p not in bin_files and any(k in p.name.lower() for k in ("phone", "contact"))]
        bin_files = list(dict.fromkeys(bin_files))
        with rp.stage("Đọc danh bạ Zalo", 0, 10):
            result.contacts, result.group_ids, result.phones = self._load_contacts(
                main_db, bin_files, coverage)
        rp.log(f"Danh bạ: {len(result.contacts):,} mục ({len(result.group_ids):,} nhóm)"
               + (f", {len(result.phones):,} số điện thoại" if result.phones else "")
               + (f", {len(bin_files)} tệp .bin" if bin_files else ""))

        account_dirs = self._find_account_dirs()
        loose = self._loose_conversation_dbs(main_db)     # DB rời vẫn đọc dù có hay không thư mục tài khoản
        with rp.stage("Đọc tin nhắn Zalo", 10, 92):
            if account_dirs:
                rp.log(f"Có {len(account_dirs)} tài khoản Zalo (thư mục databases/<id>)")
            if loose:
                rp.log(f"Đọc thêm {len(loose)} DB hội thoại rời trong thư mục databases")
            produced = self._parse_per_conversation(result, account_dirs, loose, coverage)
            # Chưa có tin nào từ DB hội thoại -> thử bảng chat_content của DB 'zalo' (bản Zalo cũ).
            # Dùng số tin đã đọc chứ không dùng message_count: khi ghi thẳng xuống case DB (sink),
            # tin nhắn đã chuyển sang writer nên message_count luôn bằng 0.
            if not produced:
                rp.log("Đọc tin nhắn từ bảng chat_content của DB 'zalo'")
                if not self._parse_single_db(result, main_db, coverage) and not (account_dirs or loose):
                    raise ParserError("DB 'zalo' không có bảng chat_content và cũng không có DB hội thoại")

        with rp.stage("Tìm thư mục tệp đính kèm", 92, 100):
            for label, path in self._media_dirs():
                result.attachments.append(AttachmentSource(label, path))
                rp.log(f"Thư mục tệp đính kèm: {label} -> {path}")
        result.recovery = coverage.to_meta()
        return result

    # -- tìm file ------------------------------------------------------------
    def _find_main_db(self) -> Path:
        # Một số bản ROM/bản sao lưu đổi tên thành zalo.db hoặc zalo.sqlite
        names = [ANDROID_MAIN_DB_NAME] + [ANDROID_MAIN_DB_NAME + s for s in SQLITE_SUFFIXES]
        candidates = [p for name in names for p in self.index.files_named(name, under=self.base_dir)
                      if is_sqlite_file(p)]
        candidates.sort(key=lambda p: p.parent.name != ANDROID_DATABASES_DIR)  # ưu tiên thư mục databases
        if not candidates:
            raise ParserError("Không tìm thấy database danh bạ 'zalo' trong ứng dụng Zalo")
        return candidates[0]

    _CONTACT_DB_HINTS = ("contact", "friend", "profile", "buddy", "user", "phone", "zalo_contact")

    def _contact_dbs(self, main_db: Path) -> list[Path]:
        """CSDL phụ có thể chứa danh bạ (zalo.db, contact.db, friend.db...).

        Bản Zalo/ROM khác có thể tách danh bạ sang DB riêng; chỉ mở tệp có tên gợi ý và giới hạn kích
        thước để không quét nhầm hàng trăm DB hội thoại.
        """
        main = main_db.resolve()
        out: list[Path] = []
        for suffix in SQLITE_SUFFIXES:
            for path in self.index.files_ending(suffix, under=self.base_dir):
                try:
                    if path.resolve() == main or path.stat().st_size > 128 * 1024 * 1024:
                        continue
                except OSError:
                    continue
                low = path.name.lower()
                if any(hint in low for hint in self._CONTACT_DB_HINTS) and is_sqlite_file(path):
                    out.append(path)
        return sorted(set(out), key=lambda p: str(p).lower())[:20]

    def _find_account_dirs(self) -> list[Path]:
        dirs: list[Path] = []
        for databases in self.index.dirs_ending(f"com.zing.zalo/{ANDROID_DATABASES_DIR}", under=self.base_dir):
            dirs.extend(d for d in self.index.child_dirs(databases) if d.name.isdigit())
        return sorted(set(dirs))

    def _loose_conversation_dbs(self, main_db: Path) -> list[tuple[int | None, Path]]:
        """DB hội thoại nằm NGAY trong thư mục databases (không theo thư mục tài khoản).

        Chỉ nhận tệp có tên là số hội thoại (123.db, group_123.db) để không thử đọc mọi DB hệ thống.
        """
        out: list[tuple[int | None, Path]] = []
        for databases in self.index.dirs_ending(f"com.zing.zalo/{ANDROID_DATABASES_DIR}", under=self.base_dir):
            for suffix in SQLITE_SUFFIXES:
                for path in self.index.files_ending(suffix, under=databases):
                    if path.parent != databases or path == main_db:
                        continue
                    if conversation_id_from_filename(path) is None or not is_sqlite_file(path):
                        continue
                    out.append((None, path))
        return sorted(set(out), key=lambda job: str(job[1]).lower())

    def _media_dirs(self) -> list[tuple[str, Path]]:
        """Mọi thư mục ảnh/tệp đính kèm của Zalo trong ảnh (Pictures/Zalo, Zalo/Pictures, files...)."""
        out: list[tuple[str, Path]] = []
        seen: set[str] = set()
        labels: set[str] = set()
        for label, suffix in ANDROID_MEDIA_ROOTS:
            for path in self.index.dirs_ending(suffix):
                key = str(path).lower()
                if key in seen:
                    continue
                seen.add(key)
                name, n = label, 2
                while name.lower() in labels:
                    name, n = f"{label} ({n})", n + 1
                labels.add(name.lower())
                out.append((name, path))
        return out

    # -- danh bạ -------------------------------------------------------------
    def _load_contacts(self, main_db: Path, bin_files: list[Path],
                       coverage: RecoveryCoverage | None = None) -> tuple[dict[int, str], set[int], dict[int, str]]:
        contacts: dict[int, str] = {}
        groups: set[int] = set()
        phones: dict[int, str] = {}

        def add(uid, name) -> None:
            uid = to_int(uid)
            name = to_text(name).strip()
            if not uid:  # None hoặc 0
                return
            if uid not in contacts or (not contacts[uid] and name):
                contacts[uid] = name

        def add_phone(uid, phone) -> None:
            uid, phone = to_int(uid), normalize_phone(phone)
            if uid and phone and not phones.get(uid):      # giữ số đầu tiên gặp được
                phones[uid] = phone

        # 1) các tệp .bin (JSON) - kể cả tệp bọc {"data": [...]} và số nằm trong dict con
        for path in bin_files:
            try:
                data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
                for item in _bin_items(data):
                    add(item.get("zaloUid"), item.get("displayName"))
                    add_phone(item.get("zaloUid"), _bin_phone(item))
            except (OSError, ValueError) as exc:
                self.reporter.log(f"Không đọc được {path.name}: {exc}")

        # 2) các bảng trong DB 'zalo' (thứ tự ưu tiên giống bản cũ)
        sources = [
            ("contact_profile_5", "SELECT uid, dpn FROM contact_profile_5 WHERE trim(uid) <> ''"),
            ("chat_content", "SELECT senderUid, senderName FROM chat_content WHERE trim(senderUid) <> ''"),
            ("contact_profile_zalo", "SELECT uid, dpn FROM contact_profile_zalo WHERE trim(uid) <> ''"),
            ("group_info_v6", "SELECT id, name FROM group_info_v6"),
        ]
        with SQLiteSource(main_db) as db:
            for label, sql in sources:
                for uid, name in safe_query(db, sql, self.reporter, label):
                    add(uid, name)
            # 3) số điện thoại: quét MỌI bảng (cột tên quen thuộc + giá trị trông như số điện thoại),
            #    bảng danh bạ quen thuộc xét trước để số ở đó thắng khi một uid có nhiều số.
            for uid, phone in discover_phones(db, self.reporter, preferred=(
                    "contact_profile_5", "contact_profile_zalo", "friend_list", "chat_content")):
                add_phone(uid, phone)
            for (gid,) in safe_query(db, "SELECT id FROM group_info_v6", self.reporter, "nhóm"):
                gid = to_int(gid)
                if gid:
                    groups.add(gid)

        # 4) DB danh bạ phụ (zalo.db / contact.db / friend.db...)
        extra_dbs = self._contact_dbs(main_db)
        if extra_dbs:
            self.reporter.log(f"Quét thêm {len(extra_dbs):,} tệp CSDL danh bạ: "
                              + ", ".join(p.name for p in extra_dbs[:5]) + ("..." if len(extra_dbs) > 5 else ""))
        for path in extra_dbs:
            try:
                with SQLiteSource(path) as db:
                    for uid, phone in discover_phones(db, self.reporter):
                        add_phone(uid, phone)
            except (SQLiteReadError, OSError, ValueError) as exc:
                self.reporter.log(f"Không đọc được danh bạ trong {path.name}: {exc}")

        # 5) liên hệ đã xóa: số điện thoại có thể còn trong WAL, journal hoặc vùng trống của trang
        if self.recover:
            for path in [main_db, *extra_dbs]:
                for uid, name, phone in recover_contacts(path, self.reporter, coverage=coverage):
                    add(uid, name)
                    add_phone(uid, phone)
        return contacts, groups, phones

    # -- biến thể 1: mỗi hội thoại một DB ----------------------------------
    def _parse_per_conversation(self, result: ParseResult, account_dirs: list[Path],
                                extra_jobs: list[tuple[int | None, Path]] | None = None,
                                coverage: RecoveryCoverage | None = None) -> int:
        """Đọc các DB hội thoại; trả về số tin nhắn đã đọc (0 nếu không có DB nào)."""
        jobs: list[tuple[int | None, Path]] = list(extra_jobs or [])
        for acct_dir in account_dirs:
            owner = int(acct_dir.name)
            result.accounts.append(Account(owner, result.name_of(owner), acct_dir))
            for suffix in SQLITE_SUFFIXES:
                jobs += [(owner, p) for p in self.index.files_ending(suffix, under=acct_dir) if is_sqlite_file(p)]
        if not jobs:
            return 0
        msgs, result.conversation_count, produced = read_conversation_dbs(
            jobs, self.base_dir, self.reporter, self.recover, sink=self.sink, coverage=coverage)
        emit_messages(result, msgs, self.sink)
        return produced

    # -- biến thể 2: một DB duy nhất ---------------------------------------
    def _parse_single_db(self, result: ParseResult, main_db: Path,
                         coverage: RecoveryCoverage | None = None) -> bool:
        rp = self.reporter
        with SQLiteSource(main_db) as db:
            if not db.has_table("chat_content"):
                return False
            owner_rows = db.query("SELECT currentUserUid FROM chat_content WHERE currentUserUid IS NOT NULL LIMIT 1")
            owner = to_int(owner_rows[0][0]) if owner_rows else None
            cols = ["senderUid", "message", "ownerId", "timestamp", "localpath"]
            table = load_table(db, "chat_content", cols)

        if owner is not None and all(a.id != owner for a in result.accounts):
            result.accounts.append(Account(owner, result.name_of(owner), main_db.parent))
        src = relative_source(main_db, self.base_dir)
        if coverage is not None:
            coverage.scanned(str(main_db))

        def make(vals, status: str = "", origin: str = "", note: str = "") -> Message:
            sender, content, owner_ref, ts, local_path = vals
            sid = to_int(sender)
            ref = to_text(owner_ref)
            conv = to_int(ref.split("_", 1)[1] if "group" in ref and "_" in ref else ref)
            return Message(
                sender_id=sid, conversation_id=conv, receiver_id=resolve_receiver(sid, conv, owner),
                timestamp_ms=ts_to_ms(ts), content=to_text(content), local_path=to_text(local_path),
                source_file=src, account_id=owner, status=status, origin=origin, note=note,
            )

        recovered = (recovered_messages(main_db, table, "timestamp", rp, make, "message", {
            "senderUid": "Người gửi", "message": "Nội dung", "ownerId": "Hội thoại",
            "timestamp": "Thời gian", "localpath": "Đường dẫn"},
            coverage=coverage) if self.recover else [])
        msgs = convert_rows(table.live_rows, table.pick, make)
        msgs.extend(recovered)
        emit_messages(result, msgs, self.sink)
        result.conversation_count = len({m.conversation_id for m in msgs})
        rp.emit(100)
        return True

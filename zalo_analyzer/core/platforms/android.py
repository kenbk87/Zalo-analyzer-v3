"""Phân tích dữ liệu Zalo trên Android (data/data/com.zing.zalo)."""
from __future__ import annotations

import json
from pathlib import Path

from zalo_analyzer.config.constants import (
    ANDROID_CONTACT_BIN_FILES, ANDROID_DATABASES_DIR, ANDROID_MAIN_DB_NAME, ANDROID_MEDIA_SUFFIX,
)
from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource, is_sqlite_file
from zalo_analyzer.core.models import Account, AttachmentSource, Message, ParseResult
from zalo_analyzer.core.platforms.base import ParserError, ZaloParser
from zalo_analyzer.core.platforms.common import (
    convert_rows, emit_messages, load_table, read_conversation_dbs, recovered_messages, relative_source, resolve_receiver,
    safe_query, to_int, to_text, ts_to_ms,
)


class AndroidParser(ZaloParser):
    """Hai biến thể schema:
    * per_conversation_db: databases/<owner_id>/*.db, mỗi hội thoại một DB (ChatContent)
    * single_db: tin nhắn nằm trong bảng chat_content của DB 'zalo' (bản Zalo cũ)
    """
    platform = "android"

    def parse(self) -> ParseResult:
        rp = self.reporter
        result = ParseResult(platform=self.platform, source_dir=self.base_dir)

        main_db = self._find_main_db()
        bin_files = [p for name in ANDROID_CONTACT_BIN_FILES
                     for p in self.index.files_named(name, under=self.base_dir)]
        result.contacts = self._load_contacts(main_db, bin_files)
        rp.log(f"Danh bạ: {len(result.contacts)} mục")

        account_dirs = self._find_account_dirs()
        rp.log(f"Có {len(account_dirs)} tài khoản Zalo (thư mục databases/<id>)")
        if account_dirs:
            self._parse_per_conversation(result, account_dirs)
        else:
            rp.log("Không có thư mục tài khoản, đọc tin nhắn từ bảng chat_content của DB 'zalo'")
            self._parse_single_db(result, main_db)

        media = self.index.dirs_ending(ANDROID_MEDIA_SUFFIX, contains="media")
        if media:
            result.attachments.append(AttachmentSource("Pictures/Zalo", media[0]))
        return result

    # -- tìm file ------------------------------------------------------------
    def _find_main_db(self) -> Path:
        candidates = [p for p in self.index.files_named(ANDROID_MAIN_DB_NAME, under=self.base_dir)
                      if is_sqlite_file(p)]
        candidates.sort(key=lambda p: p.parent.name != ANDROID_DATABASES_DIR)  # ưu tiên thư mục databases
        if not candidates:
            raise ParserError("Không tìm thấy database danh bạ 'zalo' trong ứng dụng Zalo")
        return candidates[0]

    def _find_account_dirs(self) -> list[Path]:
        dirs = []
        for databases in self.index.dirs_ending(f"com.zing.zalo/{ANDROID_DATABASES_DIR}", under=self.base_dir):
            dirs.extend(d for d in self.index.child_dirs(databases) if d.name.isdigit())
        return sorted(set(dirs))

    # -- danh bạ -------------------------------------------------------------
    def _load_contacts(self, main_db: Path, bin_files: list[Path]) -> dict[int, str]:
        contacts: dict[int, str] = {}

        def add(uid, name) -> None:
            uid = to_int(uid)
            name = to_text(name).strip()
            if not uid:  # None hoặc 0
                return
            if uid not in contacts or (not contacts[uid] and name):
                contacts[uid] = name

        # 1) hai file .bin (JSON)
        for path in bin_files:
            try:
                data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
                for item in data if isinstance(data, list) else [data]:
                    if isinstance(item, dict):
                        add(item.get("zaloUid"), item.get("displayName"))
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
        return contacts

    # -- biến thể 1: mỗi hội thoại một DB ----------------------------------
    def _parse_per_conversation(self, result: ParseResult, account_dirs: list[Path]) -> None:
        jobs: list[tuple[int, Path]] = []
        for acct_dir in account_dirs:
            owner = int(acct_dir.name)
            result.accounts.append(Account(owner, result.name_of(owner), acct_dir))
            jobs += [(owner, p) for p in self.index.files_ending(".db", under=acct_dir) if is_sqlite_file(p)]

        msgs, result.conversation_count = read_conversation_dbs(jobs, self.base_dir, self.reporter, self.recover,
                                                               sink=self.sink)
        emit_messages(result, msgs, self.sink)

    # -- biến thể 2: một DB duy nhất ---------------------------------------
    def _parse_single_db(self, result: ParseResult, main_db: Path) -> None:
        rp = self.reporter
        with SQLiteSource(main_db) as db:
            if not db.has_table("chat_content"):
                raise ParserError("DB 'zalo' không có bảng chat_content và cũng không có DB hội thoại")
            owner_rows = db.query("SELECT currentUserUid FROM chat_content WHERE currentUserUid IS NOT NULL LIMIT 1")
            owner = to_int(owner_rows[0][0]) if owner_rows else None
            cols = ["senderUid", "message", "ownerId", "timestamp", "localpath"]
            table = load_table(db, "chat_content", cols)

        if owner is not None:
            result.accounts.append(Account(owner, result.name_of(owner), main_db.parent))
        src = relative_source(main_db, self.base_dir)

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
            "timestamp": "Thời gian", "localpath": "Đường dẫn"}) if self.recover else [])
        msgs = convert_rows(table.live_rows, table.pick, make)
        msgs.extend(recovered)
        emit_messages(result, msgs, self.sink)
        result.conversation_count = len({m.conversation_id for m in msgs})
        rp.progress(100)

"""Phân tích dữ liệu Zalo trên iOS."""
from __future__ import annotations

from pathlib import Path

from zalo_analyzer.config.constants import (
    IOS_APP_STATE_DB,
    IOS_CHAT_DB,
    IOS_CHAT_DBS_DIR,
    IOS_CHATGROUP_DB,
    IOS_MEDIA_DIRS,
    IOS_PROFILE_DB,
    IOS_ZALO_BUNDLE_ID,
    SQLITE_SUFFIXES,
)
from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource, is_sqlite_file
from zalo_analyzer.core.models import Account, AttachmentSource, Message, ParseResult
from zalo_analyzer.core.parsers.binnet import render_binnet
from zalo_analyzer.core.parsers.bplist import BPlistError, parse_bplist
from zalo_analyzer.core.platforms.base import ParserError, ZaloParser
from zalo_analyzer.core.platforms.common import read_conversation_dbs
from zalo_analyzer.core.platforms.contacts import discover_phones, normalize_phone, recover_contacts
from zalo_analyzer.core.platforms.tables import convert_rows, emit_messages, load_table, recovered_messages
from zalo_analyzer.core.platforms.values import (
    conversation_id_from_filename,
    relative_source,
    safe_query,
    to_int,
    to_text,
    ts_to_ms,
)
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage

_PROFILE_CONTACT_SQL = (
    "SELECT zaloid, displayname FROM BuddyEntity WHERE zaloid NOT IN (SELECT userid FROM ProfileEntity) "
    "UNION ALL SELECT zaloid, displayname FROM ExtFriendRequestEntity "
    "WHERE zaloid NOT IN (SELECT userid FROM ProfileEntity) AND zaloid NOT IN (SELECT zaloid FROM BuddyEntity) "
    "UNION ALL SELECT userid, displayname FROM ProfileEntity"
)


class IOSParser(ZaloParser):
    """base_dir = .../private/var/mobile/Library/FrontBoard

    Hai biến thể schema:
    * per_conversation_db: Documents/chat_dbs/<owner_id>/*.db
    * single_db: Documents/chat.sqlite + Documents/chatgroup.sqlite
    """
    platform = "ios"

    def parse(self) -> ParseResult:
        app_dir = self._locate_app_dir()
        self.reporter.log(f"Thư mục ứng dụng Zalo: {app_dir}")
        result = ParseResult(platform=self.platform, source_dir=app_dir)
        coverage = RecoveryCoverage()
        with self.reporter.stage("Đọc danh bạ Zalo", 0, 10):
            result.contacts, result.group_ids, result.phones = self._load_contacts(app_dir, coverage)
        self.reporter.log(f"Danh bạ: {len(result.contacts):,} mục ({len(result.group_ids):,} nhóm)"
                         + (f", {len(result.phones):,} số điện thoại" if result.phones else ""))

        account_dirs = self._find_account_dirs(app_dir)
        loose = self._loose_conversation_dbs(app_dir)
        with self.reporter.stage("Đọc tin nhắn Zalo", 10, 92):
            produced = 0
            if account_dirs or loose:
                produced = self._parse_per_conversation(result, app_dir, account_dirs, loose, coverage)
            # Có ảnh vừa có chat_dbs vừa có chat.sqlite: chỉ đọc tiếp bản một-file khi bản kia không cho tin nhắn.
            # Dùng số tin đã đọc chứ không dùng message_count: khi ghi thẳng xuống case DB (sink),
            # tin nhắn đã chuyển sang writer nên message_count luôn bằng 0.
            if not produced and (not account_dirs or self._has_single_db(app_dir)):
                self.reporter.log("Đọc từ chat.sqlite / chatgroup.sqlite")
                self._parse_single_db(result, app_dir, coverage)

        with self.reporter.stage("Tìm thư mục tệp đính kèm", 92, 100):
            for acct in result.accounts:
                for d in self.index.dirs_ending(f"documents/{acct.id}", under=app_dir):
                    result.attachments.append(AttachmentSource(f"Documents/{acct.id}", d))
                    self.reporter.log(f"Thư mục tệp đính kèm: Documents/{acct.id} -> {d}")
            self._add_media_dirs(result, app_dir, [a.id for a in result.accounts])
        result.recovery = coverage.to_meta()
        return result

    def _add_media_dirs(self, result: ParseResult, app_dir: Path, owners: list[int]) -> None:
        """Thêm nguồn đính kèm là thư mục ảnh/video/tệp mà chính Zalo chép về (Documents/<uid>/image...).

        LocalPath trong DB trỏ tới đúng tệp trong các thư mục này. Chưa đọc được mã tài khoản nào thì vẫn phải
        chép: thiếu nguồn này, mọi LocalPath đều bị coi là "không có trong ảnh" và hồ sơ mất tệp đính kèm.
        """
        found: list[tuple[str, Path]] = []
        for name in IOS_MEDIA_DIRS:
            for d in self.index.dirs_ending(name, under=app_dir):
                # Đường dẫn tương đối dạng Documents/<uid>/image: nhãn lấy đúng phần này để dễ đọc báo cáo.
                rel = d.relative_to(app_dir).as_posix()
                label = rel if len(rel.split("/")) == 3 else f"Documents/{d.name}"
                found.append((label, d))
        if not found:
            return
        keys = {str(d).lower() for _label, d in found}
        result.attachments = [s for s in result.attachments if str(s.path).lower() not in keys]
        for label, d in found:
            if all(s.path != d for s in result.attachments):
                result.attachments.append(AttachmentSource(label, d))
                self.reporter.log(f"Thư mục tệp đính kèm: {label} -> {d}")

    def _has_single_db(self, app_dir: Path) -> bool:
        return bool(self.index.files_ending(f"documents/{IOS_CHAT_DB}", under=app_dir)
                    or self.index.files_ending(f"documents/{IOS_CHATGROUP_DB}", under=app_dir))

    # -- định vị thư mục ứng dụng qua applicationState.db -------------------
    def _locate_app_dir(self) -> Path:
        image_root = self.base_dir.parents[4]  # cha của 'private'
        dbs = self.index.files_named(IOS_APP_STATE_DB, under=self.base_dir)
        sandboxes: list[str] = []
        for db_path in dbs:
            try:
                with SQLiteSource(db_path) as db:
                    ids = db.query("SELECT id FROM application_identifier_tab WHERE application_identifier = ?",
                                   (IOS_ZALO_BUNDLE_ID,))
                    if not ids:   # mã gói khác nhau giữa các bản Zalo: chấp nhận mọi mã có chứa 'zalo'
                        ids = db.query("SELECT id FROM application_identifier_tab"
                                       " WHERE lower(application_identifier) LIKE '%zalo%'")
                        if ids:
                            self.reporter.log(f"{db_path.name}: không thấy {IOS_ZALO_BUNDLE_ID}, dùng mã gói chứa 'zalo'")
                    if not ids:
                        others = ", ".join(str(r[0]) for r in db.query(
                            "SELECT application_identifier FROM application_identifier_tab LIMIT 6")) or "(trống)"
                        self.reporter.log(f"{db_path.name}: không có ứng dụng Zalo trong danh sách ({others})")
                        continue
                    rows = []
                    for (app_id,) in ids:
                        rows += db.query("SELECT value FROM kvs WHERE application_identifier = ? AND key = 1",
                                         (app_id,))
            except SQLiteReadError as exc:
                self.reporter.log(f"Lỗi đọc {db_path.name}: {exc}")
                continue
            for (blob,) in rows:
                try:
                    plist = parse_bplist(blob)
                except BPlistError as exc:
                    self.reporter.log(str(exc))
                    continue
                if not isinstance(plist, dict):
                    self.reporter.log(f"plist có kiểu gốc không hỗ trợ: {type(plist).__name__}")
                    continue
                self.reporter.log(f"bundleIdentifier: {plist.get('bundleIdentifier', '')}")
                self.reporter.log(f"bundlePath: {plist.get('bundlePath', '')}")
                sandbox = plist.get("sandboxPath", "")
                self.reporter.log(f"sandboxPath: {sandbox}")
                if sandbox:
                    sandboxes.append(str(sandbox))
                    candidate = image_root / str(sandbox).lstrip("/\\")
                    if candidate.is_dir():
                        return candidate
                    self.reporter.log(f"Không thấy thư mục này trong ảnh: {candidate}")

        guessed = self._guess_app_dir()
        if guessed is not None:
            self.reporter.log(f"applicationState.db không chỉ ra được thư mục Zalo; dùng thư mục đoán theo dữ liệu: {guessed}")
            return guessed
        top = ", ".join(p.name for p in self.index.child_dirs(image_root)[:12]) or "(trống)"
        raise ParserError(
            "Không tìm thấy dữ liệu ứng dụng Zalo trong ảnh iOS."
            f"{chr(10)}- applicationState.db: {len(dbs)} tệp"
            + (f"{chr(10)}- sandboxPath đọc được: {', '.join(sandboxes)}" if sandboxes else "")
            + f"{chr(10)}- Thư mục gốc của ảnh: {top}"
            + f"{chr(10)}- Cần có thư mục Documents/chat_dbs hoặc Documents/chat.sqlite của Zalo trong ảnh.")

    def _guess_app_dir(self) -> Path | None:
        """Định vị thư mục ứng dụng theo chính dữ liệu Zalo, dùng khi applicationState.db không có blob kvs.

        Bản trích xuất/bản sao lưu bị cắt thường thiếu blob này (hoặc iOS đổi schema), khi đó sandboxPath rỗng
        và cách duy nhất là tìm thư mục chứa Documents/chat_dbs, chat.sqlite, chatgroup.sqlite, profile.sqlite.
        """
        hits: list[Path] = []
        for name in (IOS_CHAT_DB, IOS_CHATGROUP_DB, IOS_PROFILE_DB):
            for p in self.index.files_named(name):
                if p.parent.name.lower() == "documents":
                    hits.append(p.parent.parent)              # <app>/Documents/<tệp>
        for p in self.index.dirs_ending(IOS_CHAT_DBS_DIR):     # <app>/Documents/chat_dbs
            if p.parent.name.lower() == "documents":
                hits.append(p.parent.parent)
        if not hits:
            return None
        counts: dict[Path, int] = {}
        for h in hits:
            counts[h] = counts.get(h, 0) + 1
        return max(counts, key=lambda d: (counts[d], -len(str(d))))

    # -- danh bạ -------------------------------------------------------------
    _CONTACT_DB_HINTS = ("contact", "friend", "profile", "buddy", "user", "phone")

    def _contact_dbs(self, app_dir: Path, skip: set[Path]) -> list[Path]:
        """CSDL phụ có thể chứa danh bạ (contact.sqlite, friend.db...), bỏ DB hội thoại/hệ thống."""
        out: list[Path] = []
        blocked = {IOS_CHAT_DB, IOS_CHATGROUP_DB, IOS_APP_STATE_DB}
        for suffix in SQLITE_SUFFIXES:
            for path in self.index.files_ending(suffix, under=app_dir):
                if path in skip or path.name in blocked:
                    continue
                try:
                    if path.stat().st_size > 128 * 1024 * 1024:
                        continue
                except OSError:
                    continue
                if any(hint in path.name.lower() for hint in self._CONTACT_DB_HINTS) and is_sqlite_file(path):
                    out.append(path)
        return sorted(set(out), key=lambda p: str(p).lower())[:20]

    def _load_contacts(self, app_dir: Path,
                       coverage: RecoveryCoverage | None = None) -> tuple[dict[int, str], set[int], dict[int, str]]:
        contacts: dict[int, str] = {}
        groups: set[int] = set()
        phones: dict[int, str] = {}

        def add(uid, name) -> None:
            uid = to_int(uid)
            name = to_text(name).strip()
            if uid and (uid not in contacts or (not contacts[uid] and name)):
                contacts[uid] = name

        def add_phone(uid, phone) -> None:
            uid, phone = to_int(uid), normalize_phone(phone)
            if uid and phone and not phones.get(uid):
                phones[uid] = phone

        profiles = self.index.files_named(IOS_PROFILE_DB, under=app_dir)
        if not profiles:
            self.reporter.log("Không tìm thấy dữ liệu danh bạ (profile.sqlite)")
        for path in profiles:
            with SQLiteSource(path) as db:
                for uid, name in safe_query(db, _PROFILE_CONTACT_SQL, self.reporter, "danh bạ iOS"):
                    add(uid, name)
                # Số điện thoại: quét mọi bảng của profile.sqlite (cột tên quen thuộc + giá trị trông như số),
                # các bảng hồ sơ/bạn bè xét trước để số ở đó thắng khi một uid có nhiều số.
                for uid, phone in discover_phones(db, self.reporter, preferred=(
                        "ProfileEntity", "BuddyEntity", "ExtFriendRequestEntity")):
                    add_phone(uid, phone)
            # Liên hệ đã xóa: số còn trong WAL / journal / vùng trống của trang
            if self.recover:
                for uid, name, phone in recover_contacts(path, self.reporter, coverage=coverage):
                    add(uid, name)
                    add_phone(uid, phone)

        # CSDL danh bạ phụ (bản Zalo/iOS khác tách danh bạ sang tệp riêng)
        extra_dbs = self._contact_dbs(app_dir, set(profiles))
        for path in extra_dbs:
            try:
                with SQLiteSource(path) as db:
                    for uid, phone in discover_phones(db, self.reporter):
                        add_phone(uid, phone)
            except (SQLiteReadError, OSError, ValueError) as exc:
                self.reporter.log(f"Không đọc được danh bạ trong {path.name}: {exc}")
            if self.recover:
                for uid, name, phone in recover_contacts(path, self.reporter, coverage=coverage):
                    add(uid, name)
                    add_phone(uid, phone)

        for path in self.index.files_named(IOS_CHATGROUP_DB, under=app_dir):
            with SQLiteSource(path) as db:
                rows = safe_query(db, "SELECT groupid, name FROM GroupEntity", self.reporter, "danh sách nhóm")
                for gid, name in rows:
                    add(gid, name)
                    gid = to_int(gid)
                    if gid:
                        groups.add(gid)
                if rows:
                    break
        return contacts, groups, phones

    # -- biến thể 1 -----------------------------------------------------------
    def _find_account_dirs(self, app_dir: Path) -> list[Path]:
        dirs = []
        for chat_dbs in self.index.dirs_ending(IOS_CHAT_DBS_DIR, under=app_dir):
            for child in self.index.child_dirs(chat_dbs):
                if any(is_sqlite_file(p) for p in self.index.files_ending(".db", under=child)):
                    dirs.append(child)
        return sorted(set(dirs))

    def _loose_conversation_dbs(self, app_dir: Path) -> list[tuple[int | None, Path]]:
        """DB hội thoại nằm NGAY trong Documents/chat_dbs (bản sao lưu không giữ thư mục tài khoản)."""
        out: list[tuple[int | None, Path]] = []
        for chat_dbs in self.index.dirs_ending(IOS_CHAT_DBS_DIR, under=app_dir):
            for suffix in SQLITE_SUFFIXES:
                for path in self.index.files_ending(suffix, under=chat_dbs):
                    if path.parent != chat_dbs or not is_sqlite_file(path):
                        continue
                    if conversation_id_from_filename(path) is None:
                        continue
                    out.append((None, path))
        return sorted(set(out), key=lambda job: str(job[1]).lower())

    def _parse_per_conversation(self, result: ParseResult, app_dir: Path, account_dirs: list[Path],
                                loose: list[tuple[int | None, Path]],
                                coverage: RecoveryCoverage | None = None) -> int:
        """Đọc các DB hội thoại; trả về số tin nhắn đã đọc (0 nếu không có DB nào)."""
        jobs = list(loose)
        for acct_dir in account_dirs:
            owner = to_int(acct_dir.name)
            result.accounts.append(Account(owner or 0, result.name_of(owner), acct_dir))
            for suffix in SQLITE_SUFFIXES:
                jobs += [(owner, p) for p in self.index.files_ending(suffix, under=acct_dir) if is_sqlite_file(p)]
        msgs, result.conversation_count, produced = read_conversation_dbs(
            jobs, app_dir, self.reporter, self.recover, sink=self.sink, coverage=coverage)
        emit_messages(result, msgs, self.sink)
        return produced

    # -- biến thể 2 -----------------------------------------------------------
    def _parse_single_db(self, result: ParseResult, app_dir: Path,
                         coverage: RecoveryCoverage | None = None) -> None:
        chat = next(iter(self.index.files_ending(f"documents/{IOS_CHAT_DB}", under=app_dir)), None)
        group = next(iter(self.index.files_ending(f"documents/{IOS_CHATGROUP_DB}", under=app_dir)), None)
        if chat is None and group is None:
            raise ParserError("Không tìm thấy dữ liệu tin nhắn (chat_dbs hoặc chat.sqlite/chatgroup.sqlite)")

        owner = None
        if chat is not None:
            with SQLiteSource(chat) as db:
                rows = safe_query(db, "SELECT userid FROM ChatEntity LIMIT 1", self.reporter, "chủ tài khoản")
                owner = to_int(rows[0][0]) if rows else None
        if owner is not None and all(a.id != owner for a in result.accounts):
            result.accounts.append(Account(owner, result.name_of(owner), app_dir))

        convs: set[int | None] = set()
        cols = ["fuid", "tuid", "message", "ts", "metadata"]
        for path, table, is_group in ((chat, "ChatEntity", False), (group, "ChatGroupEntity", True)):
            if path is None:
                continue
            src = relative_source(path, app_dir)
            if coverage is not None:
                coverage.scanned(src)
            try:
                with SQLiteSource(path) as db:
                    data = load_table(db, table, cols)
            except SQLiteReadError as exc:
                self.reporter.log(f"Lỗi đọc {table}: {exc}")
                continue

            def make(vals, status: str = "", origin: str = "", note: str = "", _src=src, _group=is_group) -> Message:
                fuid, tuid, message, ts, meta = vals
                sender, receiver = to_int(fuid), to_int(tuid)
                conv = receiver if (_group or sender == owner) else sender
                return Message(
                    sender_id=sender, conversation_id=conv, receiver_id=receiver,
                    timestamp_ms=ts_to_ms(ts), content=to_text(message), metadata=render_binnet(meta),
                    source_file=_src, account_id=owner, status=status, origin=origin, note=note,
                )

            recovered = (recovered_messages(path, data, "ts", self.reporter, make, "message", {
                "fuid": "Người gửi", "tuid": "Người nhận", "message": "Nội dung", "ts": "Thời gian",
                "metadata": "Metadata"}, coverage=coverage) if self.recover else [])
            msgs = convert_rows(data.live_rows, data.pick, make)
            msgs.extend(recovered)
            emit_messages(result, msgs, self.sink)
            convs.update(m.conversation_id for m in msgs)
        result.conversation_count += len(convs)
        self.reporter.emit(100)

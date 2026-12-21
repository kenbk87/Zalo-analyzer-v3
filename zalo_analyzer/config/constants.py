"""Hằng số dùng chung: tên bảng, tên file, đường dẫn tương đối, nhãn cột."""
from __future__ import annotations

import sys
from pathlib import Path

APP_NAME = "Zalo Analyzer"
APP_VERSION = "3.0.0"
APP_AUTHOR = "K3n"

# Thư mục gốc của project (hoặc thư mục chứa file .exe khi đóng gói bằng PyInstaller)
if getattr(sys, "frozen", False):
    PROJECT_ROOT = Path(sys.executable).resolve().parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parents[2]

FIREBASE_CONFIG_FILE = PROJECT_ROOT / "config" / "firebase_config.json"
REPORT_TEMPLATE = PROJECT_ROOT / "Report.docx"

# --------------------------------------------------------------------------- #
# Đường dẫn nhận diện (so khớp trên đường dẫn đã chuẩn hóa: '/', chữ thường)
# --------------------------------------------------------------------------- #
ANDROID_ZALO_SUFFIXES = ("data/data/com.zing.zalo", "data/user/0/com.zing.zalo")
ANDROID_DATABASES_DIR = "databases"
ANDROID_MAIN_DB_NAME = "zalo"
# Mọi thư mục có thể chứa ảnh/tệp đính kèm của Zalo: (nhãn trong thư mục xuất, đuôi đường dẫn chữ thường).
# KHÔNG chỉ có Pictures/Zalo: bản Zalo cũ để ảnh ở /sdcard/Pictures/Zalo, bản mới ở
# /sdcard/Android/media/com.zing.zalo/Pictures/Zalo, một số bản dùng /sdcard/Zalo/Pictures, còn ảnh trong
# chat thì nằm trong thư mục files của ứng dụng. Thứ tự quan trọng: cụ thể trước, tổng quát sau - khi hai
# thư mục có tệp cùng tên thì vị trí đầu tiên được dùng (và chỉ thư mục có tệp được nhắc tới mới được xuất).
ANDROID_MEDIA_ROOTS = (
    ("Pictures/Zalo", "pictures/zalo"),
    ("Movies/Zalo", "movies/zalo"),
    ("DCIM/Zalo", "dcim/zalo"),
    ("Zalo/Pictures", "zalo/pictures"),
    ("Zalo/Movies", "zalo/movies"),
    ("Zalo/Voice", "zalo/voice"),
    ("Zalo/Files", "zalo/files"),
    ("Downloads/Zalo", "download/zalo"),
    # Zalo tự tải ảnh/video về bộ nhớ ngoài: có máy để ở /sdcard/zalo/video (ảnh chụp ảnh vụ việc),
    # có máy để ở /sdcard/Download/Zalo (tên thư mục THẬT trên đĩa là "Downloads" số nhiều).
    ("Zalo/Video", "zalo/video"),
    ("Zalo/Images", "zalo/images"),
    ("Zalo/Audio", "zalo/audio"),
    ("Android/data/files", "android/data/com.zing.zalo/files"),
    ("Android/media", "android/media/com.zing.zalo"),
    ("Files", "com.zing.zalo/files"),
)
# Thư mục chứa ảnh/tệp đính kèm của Zalo PC (Windows/macOS): ZaloData/media/<UIN>/ZaloDownloads/...
# Kiểm chứng trên ảnh thật (C of Ken.E01): 10.648 tệp / 7,37 GB, gồm picture, video, fileNoise, richThumb,
# resource, Cache. Tên tệp là nơi mã hóa liên kết với tin nhắn (`z<msgId>_<mã băm>.jxl`, video đặt tên bằng
# chính msgId), KHÔNG phải tên thư mục con; DB lưu sẵn tên tệp ở cột `attachment`.
# So khớp theo cả tên đầy đủ và phần gốc tên: DB ghi "...jpg" còn đĩa giữ ảnh nén "...jxl" cùng gốc.
DESKTOP_MEDIA_ROOTS = (("ZaloData/media", "media"),)
# Database của Zalo có thể có đuôi khác .db tùy bản ROM/bản sao lưu
SQLITE_SUFFIXES = (".db", ".sqlite", ".sqlite3")
ANDROID_CONTACT_BIN_FILES = ("phone_contact_list_server_version.bin", "phonecontactlist.bin")

IOS_FRONTBOARD_SUFFIX = "private/var/mobile/Library/FrontBoard"
IOS_APP_STATE_DB = "applicationState.db"
IOS_ZALO_BUNDLE_ID = "vn.com.vng.zingalo"
IOS_CHAT_DBS_DIR = "chat_dbs"
IOS_PROFILE_DB = "profile.sqlite"
IOS_CHAT_DB = "chat.sqlite"
IOS_CHATGROUP_DB = "chatgroup.sqlite"
# Zalo iOS tự chép ảnh/video/tệp nhận được vào hộp cát của ứng dụng: Documents/<uid>/{image,video,file}/...
# (có bản đặt tên số nhiều: Images/Videos/Files). Đây là nơi tệp đính kèm thật sự nằm; thư mục Documents/<uid>
# chỉ chứa DB nên trước đây không nguồn nào khớp với LocalPath và báo cáo mất hết tệp đính kèm.
IOS_MEDIA_DIRS = ("image", "images", "video", "videos", "file", "files")

# --------------------------------------------------------------------------- #
# Đọc database
# --------------------------------------------------------------------------- #
# True: sao chép DB (+ -wal/-shm) sang thư mục tạm rồi mới đọc -> không bao giờ
# chạm vào file gốc và vẫn áp dụng được dữ liệu trong WAL.
SNAPSHOT_DATABASES = True

# --------------------------------------------------------------------------- #
# Hiển thị
# --------------------------------------------------------------------------- #
DEFAULT_TZ_HOURS = 7.0  # Việt Nam. Có thể đổi trên giao diện; dữ liệu gốc luôn lưu UTC.
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

# Thứ tự cột = thứ tự hiển thị: các cột cần đọc nhất (thời gian, người gửi/nhận, nội dung) nằm bên trái
COLUMN_LABELS = {
    "time": "Thời gian",
    "direction": "Chiều",
    "status": "Trạng thái",
    "sender_name": "Tên người gửi",
    "receiver_name": "Tên người nhận",
    "content": "Nội dung",
    "attachment": "File đính kèm",
    "note": "Giải thích phục hồi",
    "conversation_name": "Tên hội thoại",
    "sender_id": "ID người gửi",
    "conversation_id": "ID hội thoại",
    "local_path": "Đường dẫn",
    "binnet": "Dữ liệu BinNet",
    "metadata": "Metadata",
    "origin": "Nguồn phục hồi",
    "source": "Nguồn dữ liệu",
}
# ẩn nếu toàn bộ rỗng
OPTIONAL_COLUMNS = ("direction", "status", "attachment", "note", "local_path", "binnet", "metadata", "origin")
# Tham số kỹ thuật của BinNet không còn là cột của bảng; xem trong hộp thoại chi tiết (nhấp đúp dòng)
BINNET_DETAIL_LABEL = "BinNet - tham số"

# --------------------------------------------------------------------------- #
# Nguồn bằng chứng ngoài ảnh Full File System
# --------------------------------------------------------------------------- #
# Android Backup (adb backup): tar nằm sau header "ANDROID BACKUP", đường dẫn trong tar có dạng
# apps/<gói>/<miền>/..., với miền db=databases, sp=shared_prefs, f=files, r=thư mục gốc, ef=external files.
ANDROID_BACKUP_MAGIC = b"ANDROID BACKUP"
ANDROID_BACKUP_PACKAGES = ("com.zing.zalo",)
ANDROID_BACKUP_DOMAINS = {
    "db": "databases",
    "sp": "shared_prefs",
    "f": "files",
    "r": "",
    "ef": "sdcard/Android/data/com.zing.zalo/files",
    "no_backup": "no_backup",
}

# iTunes / Finder backup: Manifest.db liệt kê tệp theo domain; file vật lý tên là SHA-1.
BACKUP_MANIFEST_DB = "Manifest.db"
BACKUP_MANIFEST_PLIST = "Manifest.plist"
BACKUP_STATUS_FILE = "Status.plist"
BACKUP_INFO_FILE = "Info.plist"

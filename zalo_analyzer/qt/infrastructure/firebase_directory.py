"""Đồng bộ danh bạ tài khoản lên Firestore của Firebase (REST, chỉ thư viện chuẩn).

- Chỉ cần `projectId` trong config/firebase_config.json (đã có sẵn khi tạo web app).
- Gửi kèm ID token Firebase của tài khoản đang đăng nhập:
  `Authorization: Bearer <idToken>`.
- Dữ liệu nằm ở một tài liệu duy nhất: zalo_accounts/directory, trường `payload`
  là JSON của toàn bộ danh sách tài khoản (giống users.json).
- Yêu cầu tự đăng ký chờ duyệt nằm ở bộ sưu tập zalo_pending (mỗi email một tài liệu).
- Quyền ghi do Firestore Rules quyết định: chỉ quản trị viên được ghi danh sách;
  người dùng chỉ được ghi yêu cầu chờ duyệt của chính mình.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from zalo_analyzer.config.constants import FIREBASE_CONFIG_FILE

from ..domain.protocols import AccountError

__all__ = ["DirectorySyncError", "FirestoreDirectoryStore"]


class DirectorySyncError(AccountError):
    """Lỗi đồng bộ danh bạ tài khoản với Firebase."""


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class FirestoreDirectoryStore:
    """Đọc/ghi một tài liệu Firestore chứa danh sách tài khoản và vai trò."""

    COLLECTION = "zalo_accounts"
    DOCUMENT = "directory"
    PENDING_COLLECTION = "zalo_pending"
    PRESENCE_COLLECTION = "zalo_presence"
    HISTORY_COLLECTION = "zalo_history"
    MESSAGES_COLLECTION = "zalo_messages"

    def __init__(self, config_file: Path | str = FIREBASE_CONFIG_FILE,
                 timeout: float = 10.0,
                 token_provider: Callable[[], str] | None = None) -> None:
        self.config_file = Path(config_file)
        self.timeout = timeout
        self._token_provider = token_provider or (lambda: "")
        self._project_id = ""
        self._config_error = ""
        self._load_config()

    # ------------------------------------------------------------ cấu hình
    def _load_config(self) -> None:
        if not self.config_file.is_file():
            self._config_error = (
                "Thiếu cấu hình Firebase. Hãy chép config/firebase_config.example.json "
                "thành config/firebase_config.json và điền projectId."
            )
            return
        try:
            data = json.loads(self.config_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self._config_error = f"Không đọc được cấu hình Firebase: {exc}"
            return
        project_id = str(data.get("projectId") or "").strip()
        if not project_id or project_id == "YOUR_PROJECT_ID":
            self._config_error = "Chưa điền projectId trong config/firebase_config.json"
            return
        self._project_id = project_id

    @property
    def configured(self) -> bool:
        return bool(self._project_id)

    @property
    def config_error(self) -> str:
        return self._config_error

    def set_token_provider(self, provider: Callable[[], str]) -> None:
        self._token_provider = provider

    def _token(self) -> str:
        try:
            return str(self._token_provider() or "").strip()
        except Exception:  # noqa: BLE001 - thiếu token coi như chưa đăng nhập
            return ""

    def _url(self) -> str:
        project = urllib.parse.quote(self._project_id, safe="")
        return (f"https://firestore.googleapis.com/v1/projects/{project}"
                f"/databases/(default)/documents/{self.COLLECTION}/{self.DOCUMENT}")

    # ------------------------------------------------------------ HTTP
    def _require_ready(self) -> str:
        if not self.configured:
            raise DirectorySyncError(self._config_error or "Chưa cấu hình Firebase")
        token = self._token()
        if not token:
            raise DirectorySyncError("Cần đăng nhập để đồng bộ danh sách tài khoản")
        return token

    @staticmethod
    def _http_error(exc: urllib.error.HTTPError, action: str) -> DirectorySyncError:
        message = ""
        try:
            data = json.loads(exc.read().decode("utf-8"))
            message = str(data.get("error", {}).get("message") or "")
        except (ValueError, AttributeError, TypeError):
            message = ""
        lowered = message.lower()
        if exc.code == 401:
            return DirectorySyncError(
                "Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại để đồng bộ tài khoản.")
        if exc.code == 403:
            return DirectorySyncError(
                f"Không có quyền {action} danh sách tài khoản trên Firebase. "
                "Kiểm tra Rules của Firestore: người đã đăng nhập được đọc, "
                "chỉ quản trị viên được ghi zalo_accounts/directory.")
        if exc.code == 404 and "database" in lowered and "does not exist" in lowered:
            return DirectorySyncError(
                "Firebase chưa có Firestore database. Vào Firebase Console > Firestore "
                "Database và tạo database trước khi đồng bộ tài khoản.")
        detail = f" ({message[:160]})" if message else ""
        return DirectorySyncError(
            f"Firebase từ chối {action} danh sách tài khoản (HTTP {exc.code}){detail}")

    def pull(self) -> dict | None:
        """Tải danh sách từ Firebase; trả None nếu chưa có tài liệu."""
        token = self._require_ready()
        req = urllib.request.Request(
            self._url(), headers={"Authorization": f"Bearer {token}",
                                  "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                doc = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and "does not exist" not in exc.reason.lower():
                # Chưa có tài liệu là lần đồng bộ đầu tiên.
                return None
            raise self._http_error(exc, "đọc") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DirectorySyncError(
                "Không kết nối được Firebase để đồng bộ tài khoản. Kiểm tra mạng rồi thử lại."
            ) from exc
        except ValueError as exc:
            raise DirectorySyncError("Firebase trả về dữ liệu tài khoản không hợp lệ") from exc
        return self._parse_document(doc)

    @staticmethod
    def _parse_document(doc: object) -> dict | None:
        if not isinstance(doc, dict):
            return None
        fields = doc.get("fields")
        if not isinstance(fields, dict):
            return None
        payload = fields.get("payload")
        raw = payload.get("stringValue") if isinstance(payload, dict) else None
        if not isinstance(raw, str) or not raw.strip():
            return None
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise DirectorySyncError(
                "Dữ liệu danh sách tài khoản trên Firebase không hợp lệ") from exc
        return data if isinstance(data, dict) else None

    def _collection_url(self, collection: str, doc_id: str = "") -> str:
        project = urllib.parse.quote(self._project_id, safe="")
        base = (f"https://firestore.googleapis.com/v1/projects/{project}"
                f"/databases/(default)/documents/{collection}")
        if doc_id:
            base += "/" + urllib.parse.quote(doc_id.strip().lower(), safe="@.-_")
        return base

    def _pending_url(self, email: str = "") -> str:
        return self._collection_url(self.PENDING_COLLECTION, email)

    def _patch_payload(self, url: str, row: dict, action: str) -> None:
        """Ghi một tài liệu dạng PATCH với trường payload là JSON của `row`."""
        token = self._require_ready()
        body = {"fields": {
            "payload": {"stringValue": json.dumps(row, ensure_ascii=False)},
            "updated_at": {"stringValue": _now_iso()},
        }}
        req = urllib.request.Request(
            url, data=json.dumps(body).encode("utf-8"), method="PATCH",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json",
                     "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout):
                return
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc, action) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DirectorySyncError(
                f"Không kết nối được Firebase để {action}. Kiểm tra mạng rồi thử lại.") from exc

    def _list_payloads(self, url: str, action: str) -> list[dict]:
        """Đọc mọi tài liệu trong một bộ sưu tập, trả về danh sách JSON payload."""
        token = self._require_ready()
        req = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {token}",
                          "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                doc = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return []
            raise self._http_error(exc, action) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DirectorySyncError(
                f"Không kết nối được Firebase để {action}. Kiểm tra mạng rồi thử lại.") from exc
        except ValueError as exc:
            raise DirectorySyncError(
                "Firebase trả về dữ liệu không hợp lệ") from exc
        docs = doc.get("documents") if isinstance(doc, dict) else []
        if not isinstance(docs, list):
            return []
        rows: list[dict] = []
        for item in docs:
            parsed = self._parse_document(item)
            if parsed is not None:
                rows.append(parsed)
        return rows

    def push_pending(self, row: dict) -> None:
        """Ghi yêu cầu chờ duyệt của một tài khoản tự đăng ký (mỗi email một tài liệu)."""
        token = self._require_ready()
        email = str(row.get("email") or "").strip().lower()
        if not email:
            raise DirectorySyncError("Thiếu email để gửi yêu cầu duyệt")
        body = {"fields": {
            "payload": {"stringValue": json.dumps(row, ensure_ascii=False)},
            "updated_at": {"stringValue": _now_iso()},
        }}
        req = urllib.request.Request(
            self._pending_url(email), data=json.dumps(body).encode("utf-8"),
            method="PATCH", headers={"Authorization": f"Bearer {token}",
                                    "Content-Type": "application/json",
                                    "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout):
                return
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc, "gửi yêu cầu duyệt") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DirectorySyncError(
                "Không kết nối được Firebase để gửi yêu cầu duyệt tài khoản. "
                "Kiểm tra mạng rồi thử lại.") from exc

    def list_pending(self) -> list[dict]:
        """Danh sách yêu cầu tự đăng ký đang chờ duyệt trên Firebase."""
        token = self._require_ready()
        req = urllib.request.Request(
            self._pending_url(),
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                doc = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return []
            raise self._http_error(exc, "đọc") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DirectorySyncError(
                "Không kết nối được Firebase để đọc yêu cầu duyệt tài khoản."
            ) from exc
        except ValueError as exc:
            raise DirectorySyncError(
                "Firebase trả về dữ liệu yêu cầu duyệt không hợp lệ") from exc
        docs = doc.get("documents") if isinstance(doc, dict) else []
        if not isinstance(docs, list):
            return []
        rows: list[dict] = []
        for item in docs:
            parsed = self._parse_document(item)
            if parsed is not None:
                rows.append(parsed)
        return rows

    def delete_pending(self, email: str) -> None:
        """Xóa yêu cầu chờ duyệt sau khi quản trị viên đã duyệt hoặc bỏ tài khoản."""
        token = self._require_ready()
        key = str(email or "").strip().lower()
        if not key:
            return
        req = urllib.request.Request(
            self._pending_url(key), method="DELETE",
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout):
                return
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return
            raise self._http_error(exc, "xóa") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DirectorySyncError(
                "Không kết nối được Firebase để xóa yêu cầu duyệt tài khoản."
            ) from exc

    def push_presence(self, row: dict) -> None:
        """Ghi trạng thái trực tuyến của một tài khoản (mỗi email một tài liệu)."""
        email = str(row.get("email") or "").strip().lower()
        if not email:
            raise DirectorySyncError("Thiếu email để ghi trạng thái trực tuyến")
        self._patch_payload(self._collection_url(self.PRESENCE_COLLECTION, email),
                            row, "ghi trạng thái trực tuyến")

    def list_presence(self) -> list[dict]:
        """Trạng thái trực tuyến của mọi tài khoản trên Firebase."""
        return self._list_payloads(self._collection_url(self.PRESENCE_COLLECTION),
                                   "đọc trạng thái trực tuyến")

    def push_history(self, email: str, rows: list[dict]) -> None:
        """Ghi lịch sử phân tích của một tài khoản (mỗi email một tài liệu)."""
        key = str(email or "").strip().lower()
        if not key:
            return
        self._patch_payload(self._collection_url(self.HISTORY_COLLECTION, key),
                            {"email": key, "entries": rows},
                            "ghi lịch sử phân tích")

    def list_history(self) -> list[dict]:
        """Lịch sử phân tích của mọi tài khoản trên Firebase."""
        return self._list_payloads(self._collection_url(self.HISTORY_COLLECTION),
                                   "đọc lịch sử phân tích")

    def push_messages(self, email: str, rows: list[dict]) -> None:
        """Ghi hội thoại giữa quản trị viên và một tài khoản (mỗi email một tài liệu)."""
        key = str(email or "").strip().lower()
        if not key:
            return
        self._patch_payload(self._collection_url(self.MESSAGES_COLLECTION, key),
                            {"email": key, "messages": rows},
                            "gửi tin nhắn")

    def list_messages(self) -> list[dict]:
        """Hội thoại của mọi tài khoản trên Firebase."""
        return self._list_payloads(self._collection_url(self.MESSAGES_COLLECTION),
                                   "đọc tin nhắn")

    def push(self, payload: dict) -> None:
        """Ghi toàn bộ danh sách lên Firebase (chỉ quản trị viên, theo Rules)."""
        token = self._require_ready()
        body = {
            "fields": {
                "payload": {"stringValue": json.dumps(payload, ensure_ascii=False)},
                "updated_at": {"stringValue": _now_iso()},
            }
        }
        req = urllib.request.Request(
            self._url(), data=json.dumps(body).encode("utf-8"), method="PATCH",
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/json",
                     "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout):
                return
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc, "ghi") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DirectorySyncError(
                "Không kết nối được Firebase để lưu danh sách tài khoản. Kiểm tra mạng rồi thử lại."
            ) from exc

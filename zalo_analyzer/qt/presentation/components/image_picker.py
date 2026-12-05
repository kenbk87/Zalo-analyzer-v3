"""SampleImagePicker: chọn nhiều ảnh mẫu cần giám định cho hồ sơ."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout,
                               QLabel, QListWidget, QListWidgetItem,
                               QPushButton, QVBoxLayout, QWidget)

IMAGE_FILTER = ("Ảnh mẫu (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff);;"
                "Tất cả tệp (*.*)")


def _human_size(size: int) -> str:
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:,.1f} {unit}".replace(",", ".")
        value /= 1024
    return f"{value:,.1f} TB".replace(",", ".")


class SampleImagePicker(QWidget):
    """Danh sách ảnh mẫu đã lưu và ảnh mới chờ lưu cùng hồ sơ.

    Ảnh mới chỉ được ghi vào case DB khi hộp thoại được chấp nhận; bấm Hủy
    không làm thay đổi hồ sơ. Ảnh đã lưu chỉ bị xóa khi lưu thay đổi.
    """

    changed = Signal()

    def __init__(self, existing=(), parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._existing = [dict(item) for item in (existing or ())
                          if isinstance(item, dict)]
        self._new_paths: list[Path] = []
        self._removed_ids: set[int] = set()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        hint = QLabel("Ảnh chụp hoặc ảnh mẫu cần đối chiếu. Có thể thêm nhiều ảnh; "
                      "ảnh được lưu ngay trong hồ sơ.")
        hint.setObjectName("PageSubtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setMinimumHeight(108)
        layout.addWidget(self.list)

        row = QHBoxLayout()
        self.btn_add = QPushButton("Thêm ảnh…")
        self.btn_add.clicked.connect(self.pick_images)
        self.btn_remove = QPushButton("Xóa ảnh")
        self.btn_remove.clicked.connect(self.remove_selected)
        row.addWidget(self.btn_add)
        row.addWidget(self.btn_remove)
        row.addStretch(1)
        self.summary = QLabel("")
        self.summary.setObjectName("PageSubtitle")
        row.addWidget(self.summary)
        layout.addLayout(row)
        self._rebuild()

    # ------------------------------------------------------------------ API
    def add_paths(self, paths) -> None:
        """Thêm ảnh từ đường dẫn (dùng cho kiểm thử và kéo-thả sau này)."""
        known = {str(path.resolve()) for path in self._new_paths}
        for raw in paths or ():
            path = Path(raw)
            if not path.is_file():
                raise FileNotFoundError("Không tìm thấy ảnh mẫu: " + str(path))
            key = str(path.resolve())
            if key in known:
                continue
            known.add(key)
            self._new_paths.append(path)
        self._rebuild()
        self.changed.emit()

    def pick_images(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "Chọn ảnh mẫu cần giám định", "", IMAGE_FILTER)
        if files:
            try:
                self.add_paths(files)
            except OSError as exc:  # noqa: BLE001 - báo lỗi ngay trên hộp thoại
                self.summary.setText(str(exc))

    def remove_selected(self) -> None:
        for item in self.list.selectedItems():
            payload = item.data(Qt.UserRole) or {}
            if payload.get("kind") == "existing":
                self._removed_ids.add(int(payload.get("id") or 0))
            elif payload.get("kind") == "new":
                target = Path(str(payload.get("path") or ""))
                self._new_paths = [path for path in self._new_paths
                                   if path.resolve() != target.resolve()]
        self._rebuild()
        self.changed.emit()

    def new_paths(self) -> list[Path]:
        return list(self._new_paths)

    def removed_ids(self) -> list[int]:
        return sorted(self._removed_ids)

    def count(self) -> int:
        return len(self._existing) - len(self._removed_ids) + len(self._new_paths)

    # ------------------------------------------------------------- internal
    def _rebuild(self) -> None:
        self.list.clear()
        shown = 0
        for image in self._existing:
            image_id = int(image.get("id") or 0)
            if image_id in self._removed_ids:
                continue
            name = str(image.get("name") or "Ảnh mẫu")
            size = _human_size(int(image.get("size_bytes") or 0))
            item = QListWidgetItem(f"{name}  ·  {size}")
            item.setData(Qt.UserRole, {"kind": "existing", "id": image_id})
            item.setToolTip("Ảnh đã lưu trong hồ sơ")
            self.list.addItem(item)
            shown += 1
        for path in self._new_paths:
            try:
                size = _human_size(path.stat().st_size)
            except OSError:
                size = "?"
            item = QListWidgetItem(f"{path.name}  ·  {size}")
            item.setData(Qt.UserRole, {"kind": "new", "path": str(path)})
            item.setToolTip(str(path))
            self.list.addItem(item)
            shown += 1
        self.summary.setText(f"{shown} ảnh" if shown else "Chưa có ảnh mẫu")

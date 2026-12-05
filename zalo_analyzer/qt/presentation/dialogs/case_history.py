"""CaseHistoryDialog: lịch sử thao tác, chuyển trạng thái và kiểm tra audit."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ...domain.entities import case_state_label
from zalo_analyzer.core.timeutil import format_iso, format_tz


ACTION_LABELS = {
    "start": "Khởi động công cụ",
    "evidence_hash": "Băm ảnh gốc",
    "case_db": "Tạo case DB",
    "manifest": "Tạo manifest",
    "manifest_error": "Lỗi manifest",
    "extract": "Giải nén",
    "case_close": "Đóng hồ sơ",
    "case_reopen": "Mở lại hồ sơ",
    "case_edit": "Sửa thông tin hồ sơ",
    "case_clean": "Sửa ghi chú hồ sơ",
    "export": "Xuất dữ liệu",
    "report": "Tạo báo cáo",
    "delete": "Xóa hồ sơ",
}

FIELD_LABELS = {
    "case_name": "Tên hồ sơ",
    "case_number": "Số hồ sơ",
    "owner": "Chủ thiết bị",
    "device": "Thiết bị",
    "officer": "Giám định viên",
    "note": "Ghi chú",
}


def _short(value: Any, limit: int = 120) -> str:
    text = str(value or "").replace("\n", " ")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _detail_text(detail: Any) -> str:
    if not isinstance(detail, dict):
        return _short(detail)
    if "from" in detail and "to" in detail:
        parts = [case_state_label(str(detail.get("from"))) + " → " +
                 case_state_label(str(detail.get("to")))]
        if detail.get("reason"):
            parts.append("Lý do: " + _short(detail["reason"]))
        if detail.get("actor"):
            parts.append("Người thực hiện: " + _short(detail["actor"]))
        if detail.get("lock_edit"):
            parts.append("Đã khoá sửa thông tin")
        return " · ".join(parts)
    fields = detail.get("fields")
    if isinstance(fields, list):
        before = detail.get("before") if isinstance(detail.get("before"), dict) else {}
        after = detail.get("after") if isinstance(detail.get("after"), dict) else {}
        parts = []
        for key in fields:
            label = FIELD_LABELS.get(key, key)
            old = _short(before.get(key), 60)
            new = _short(after.get(key), 60)
            parts.append(label + ": " + repr(old) + " → " + repr(new))
        if detail.get("actor"):
            parts.append("Người thực hiện: " + _short(detail["actor"]))
        return " · ".join(parts)
    if detail.get("error"):
        return "Lỗi: " + _short(detail["error"])
    if detail.get("path"):
        return _short(detail["path"])
    if detail.get("file"):
        return _short(detail["file"])
    return _short(json.dumps(detail, ensure_ascii=False, default=str))


class CaseHistoryDialog(QDialog):
    """Bảng lịch sử audit (mới nhất trước) và trạng thái chuỗi hash."""

    def __init__(self, case_name: str, entries: list[dict], integrity: dict,
                 parent: QWidget | None = None,
                 tz_hours: float = 7.0) -> None:
        super().__init__(parent)
        self.setWindowTitle("Lịch sử hồ sơ")
        self.resize(860, 560)
        self.setObjectName("PageRoot")
        self._entries = list(entries)
        self._tz_hours = float(tz_hours)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("Lịch sử hồ sơ")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel(case_name)
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setText(str(integrity.get("message") or ""))
        self.status.setStyleSheet(
            "color: #15803d;" if integrity.get("ok") else "color: #b91c1c;")
        layout.addWidget(self.status)

        if integrity.get("expected_sha256"):
            sha = QLabel("SHA-256 ảnh gốc: " + str(integrity["expected_sha256"]))
            sha.setTextInteractionFlags(Qt.TextSelectableByMouse)
            sha.setObjectName("PageSubtitle")
            layout.addWidget(sha)

        self.table = QTableWidget(len(entries), 3, self)
        self.table.setHorizontalHeaderLabels(
            ["Thời gian (" + format_tz(self._tz_hours) + ")",
             "Thao tác", "Chi tiết"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setAlternatingRowColors(True)
        for row, entry in enumerate(reversed(entries)):
            action = str(entry.get("action") or "")
            cells = [format_iso(entry.get("time_utc"), self._tz_hours),
                     ACTION_LABELS.get(action, action),
                     _detail_text(entry.get("detail"))]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, col, item)
        layout.addWidget(self.table, 1)

        bar = QHBoxLayout()
        self.btn_copy = QPushButton("Sao chép JSON")
        self.btn_copy.clicked.connect(self._copy)
        self.btn_export = QPushButton("Xuất nhật ký…")
        self.btn_export.clicked.connect(self._export)
        self.btn_close = QPushButton("Đóng")
        self.btn_close.setObjectName("PrimaryButton")
        self.btn_close.clicked.connect(self.accept)
        bar.addWidget(self.btn_copy)
        bar.addWidget(self.btn_export)
        bar.addStretch(1)
        bar.addWidget(self.btn_close)
        layout.addLayout(bar)

    def _payload(self) -> str:
        return json.dumps(self._entries, ensure_ascii=False, indent=2, default=str)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self._payload())

    def _export(self) -> None:
        target, _ = QFileDialog.getSaveFileName(
            self, "Xuất nhật ký hồ sơ", "nhat_ky_ho_so.json",
            "JSON (*.json);;Tất cả tệp (*)")
        if not target:
            return
        try:
            Path(target).write_text(self._payload(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Không xuất được", str(exc))
            return
        QMessageBox.information(self, "Đã xuất", "Đã lưu nhật ký hồ sơ.")

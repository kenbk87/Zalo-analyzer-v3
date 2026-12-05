"""Dashboard: 4 thẻ thống kê + biểu đồ + bảng hồ sơ gần đây + nhật ký."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QHeaderView,
                                QLabel, QPushButton, QTableWidget,
                                QTableWidgetItem, QVBoxLayout, QWidget)

from ..components.cards import InfoBanner, Panel, StatCard
from ..components.charts import ActivityChart, BarChart, DonutChart, _Slice
from ..components.table import SimpleTable
from ...domain.entities import case_state_label
from zalo_analyzer.core.timeutil import format_iso

if TYPE_CHECKING:
    from ...context import AppContext



def _format_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")


class DashboardPage(QWidget):
    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        # Tiêu đề
        title = QLabel("Tổng quan")
        title.setObjectName("PageTitle")
        subtitle = QLabel("Theo dõi nhanh các vụ việc, dữ liệu và hoạt động gần đây.")
        subtitle.setObjectName("PageSubtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        # Banner
        self.banner = InfoBanner()
        layout.addWidget(self.banner)

        # 4 thẻ số liệu
        self.cards_grid = QGridLayout()
        self.cards_grid.setHorizontalSpacing(12)
        self.cards_grid.setVerticalSpacing(12)
        self.card_cases = StatCard("Tổng hồ sơ", "0")
        self.card_active = StatCard("Đang mở", "0")
        self.card_messages = StatCard("Tổng tin nhắn", "0")
        self.card_recovered = StatCard("Phục hồi", "0")
        self.cards_grid.addWidget(self.card_cases, 0, 0)
        self.cards_grid.addWidget(self.card_active, 0, 1)
        self.cards_grid.addWidget(self.card_messages, 0, 2)
        self.cards_grid.addWidget(self.card_recovered, 0, 3)
        # khi cửa sổ nhỏ hơn 1120 px sẽ chuyển 4 cột -> 2 cột (xem resizeEvent)
        self._two_cols = False
        layout.addLayout(self.cards_grid)

        # Hàng biểu đồ
        chart_row = QHBoxLayout()
        chart_row.setSpacing(12)

        self.activity_panel = Panel("Tin nhắn 7 ngày qua")
        self.activity_chart = ActivityChart()
        self.activity_panel.add(self.activity_chart)
        chart_row.addWidget(self.activity_panel, 2)

        self.donut_panel = Panel("Trạng thái hồ sơ")
        self.donut = DonutChart()
        self.donut_panel.add(self.donut)
        chart_row.addWidget(self.donut_panel, 1)
        layout.addLayout(chart_row)

        # Bảng hồ sơ gần đây + nhật ký
        bottom = QHBoxLayout()
        bottom.setSpacing(12)

        cases_panel = Panel("Hồ sơ gần đây")
        headers = ["Tên", "Cập nhật", "Tin nhắn", "Phục hồi", "Trạng thái"]
        self.cases_table = SimpleTable(headers)
        self.cases_table.set_column_widths({0: 200, 1: 140, 2: 96, 3: 96, 4: 110})
        self.cases_table.rowActivated.connect(self._on_case_activated)
        cases_panel.add(self.cases_table)
        bottom.addWidget(cases_panel, 2)

        log_panel = Panel("Nhật ký hoạt động")
        self.log_table = QTableWidget(0, 2)
        self.log_table.setHorizontalHeaderLabels(["Thời gian", "Sự kiện"])
        self.log_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.log_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.log_table.verticalHeader().setVisible(False)
        self.log_table.setShowGrid(False)
        self.log_table.setAlternatingRowColors(True)
        log_panel.add(self.log_table)
        bottom.addWidget(log_panel, 1)
        layout.addLayout(bottom, 1)

        self.refresh()

    # ----------------------------------------------------------------- API
    def refresh(self) -> None:
        try:
            stats = self._ctx.use_dashboard.execute(
                self._ctx.tz_hours)
        except Exception as exc:  # noqa: BLE001
            self.banner.setText(f"Không lấy được thống kê: {exc}")
            self.banner.setVisible(True)
            return
        self.banner.setVisible(False)

        self.card_cases.set_value(_format_int(stats.total_cases),
                                  f"{stats.active_cases} đang mở / {stats.closed_cases} đã đóng")
        self.card_active.set_value(_format_int(stats.active_cases),
                                   f"{stats.closed_cases} đã đóng")
        self.card_messages.set_value(_format_int(stats.total_messages),
                                     f"{stats.total_contacts:,} liên hệ".replace(",", "."))
        self.card_recovered.set_value(_format_int(stats.recovered_messages),
                                       "tin nhắn phục hồi")

        self.card_cases.set_sparkline(stats.messages_7d or [0] * 7)
        self.card_active.set_sparkline(stats.calls_7d or [0] * 7)

        # activity chart: 7 ngày gần nhất theo múi giờ đang chọn
        tz = timezone(timedelta(hours=float(self._ctx.tz_hours)))
        today = datetime.now(timezone.utc).astimezone(tz).replace(
            hour=0, minute=0, second=0, microsecond=0)
        labels = [(today - timedelta(days=i)).strftime("%d/%m") for i in range(6, -1, -1)]
        self.activity_chart.set_data(labels, stats.messages_7d or [0] * 7)

        # donut
        slices = [
            _Slice("Đang mở", float(stats.active_cases), "accent"),
            _Slice("Đã đóng", float(stats.closed_cases), "success"),
        ]
        self.donut.set_slices(slices)
        self.donut.set_center(str(stats.total_cases))

        # bảng hồ sơ gần đây
        rows: list[tuple] = []
        for a in stats.last_activities:
            rows.append((
                a.get("name") or "",
                a.get("updated_at") or "",
                _format_int(int(a.get("messages", 0) or 0)),
                _format_int(int(a.get("recovered", 0) or 0)),
                case_state_label(a.get("state") or ""),
            ))
        self.cases_table.set_rows(rows)

        # nhật ký: tổng hợp các hoạt động vừa rồi
        log_rows = self._ctx.evidence_repo.list_evidence()
        self.log_table.setRowCount(len(log_rows))
        for r, ev in enumerate(log_rows[:20]):
            ts = format_iso(ev.added_at, self._ctx.tz_hours)
            label = ev.path.name if ev.path else ""
            self.log_table.setItem(r, 0, QTableWidgetItem(ts))
            self.log_table.setItem(r, 1, QTableWidgetItem(
                f"{label} ({ev.kind})" if label else ""))
        self.log_table.resizeRowsToContents()

    # ----------------------------------------------------------------- resize
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        w = self.width()
        two = w < 1120
        if two != self._two_cols:
            self._two_cols = two
            # xếp lại lưới 4 thẻ: 2 cột thay vì 4 cột
            for i in reversed(range(self.cards_grid.count())):
                item = self.cards_grid.itemAt(i)
                if item:
                    self.cards_grid.removeItem(item)
            cols = 2 if two else 4
            order = [self.card_cases, self.card_active,
                     self.card_messages, self.card_recovered]
            for i, w in enumerate(order):
                self.cards_grid.addWidget(w, i // cols, i % cols)

    # ----------------------------------------------------------------- signals
    case_open_requested = Signal(str)

    def _on_case_activated(self, row: int) -> None:
        stats = self._ctx.use_dashboard.execute(self._ctx.tz_hours)
        if 0 <= row < len(stats.last_activities):
            path = stats.last_activities[row].get("path")
            if path:
                self.case_open_requested.emit(path)

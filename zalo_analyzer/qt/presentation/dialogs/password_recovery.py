"""Hộp thoại dò mật khẩu giải mã ảnh sao lưu bằng danh sách/mẫu ứng viên."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from threading import Event, Thread

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from zalo_analyzer.config.constants import APP_AUTHOR, APP_NAME
from zalo_analyzer.core.evidence.gpu_search import (
    GpuSnapshot,
    find_hashcat,
    is_bundled_hashcat,
)
from zalo_analyzer.core.evidence.password_search import (
    COMMON_PASSWORDS,
    PasswordSearchOptions,
    charset_space_size,
    count_wordlist,
    mask_space_size,
    pin_space_size,
)

from ..theme.tokens import COLOR, FONT_SIZE

__all__ = ["PasswordRecoveryDialog"]

Finder = Callable[[PasswordSearchOptions, Callable[[int, float], None], Event,
                   Callable[[GpuSnapshot], None]], object]
_GPU_SETTING = "gpu/hashcat_path"


class _SearchSignals(QObject):
    progress = Signal(int, float)
    gpu = Signal(object)  # GpuSnapshot
    finished = Signal(object, object)  # (PasswordSearchResult, lỗi)


class PasswordRecoveryDialog(QDialog):
    """Dò mật khẩu trong phạm vi người dùng chọn; không ghi mật khẩu ra log."""

    _MAX_LIMIT = 50_000_000

    def __init__(self, finder: Finder, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._finder = finder
        self._thread: Thread | None = None
        self._stop = Event()
        self.password = ""
        self._max_attempts = 200_000
        self._busy = False
        self._syncing_length = False
        self._length_presets = ((1, 4), (4, 6), (6, 8), (8, 12))
        self._estimate_total = 0
        self._wordlist_cache: dict[tuple[str, int, int], int] = {}
        self._estimate_timer = QTimer(self)
        self._estimate_timer.setSingleShot(True)
        self._estimate_timer.setInterval(180)
        self._estimate_timer.timeout.connect(self._refresh_estimate)
        self._settings = QSettings(APP_AUTHOR, APP_NAME)
        saved_hashcat = str(self._settings.value(_GPU_SETTING, "") or "")
        if saved_hashcat and Path(saved_hashcat).is_file():
            self._hashcat_path = saved_hashcat
        else:
            # Bản kèm sẵn vẫn dùng được dù đường dẫn cũ đã bị xóa/di chuyển.
            self._hashcat_path = find_hashcat() or ""

        self.setWindowTitle("Dò mật khẩu giải mã")
        self.setMinimumWidth(900)
        screen = self.screen()
        if screen is not None:
            available = screen.availableGeometry()
            available_w, available_h = available.width(), available.height()
        else:
            available_w, available_h = 1200, 900
        self.resize(min(1080, max(900, available_w - 120)),
                    min(800, max(700, available_h - 70)))
        self.setObjectName("PageRoot")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        title = QLabel("Dò mật khẩu giải mã")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        note = QLabel(
            "Các nguồn bên dưới được ghép nối tiếp thành một danh sách ứng viên duy nhất. "
            "Bật càng nhiều nguồn thì phạm vi càng rộng; giới hạn tổng lượt thử nằm ngay bên dưới.")
        note.setObjectName("PageSubtitle")
        note.setWordWrap(True)
        layout.addWidget(note)

        # Giới hạn là biến toàn cục của lượt dò, không phải của từng nguồn.
        self.limit_panel = QFrame()
        self.limit_panel.setObjectName("Panel")
        limit_layout = QVBoxLayout(self.limit_panel)
        limit_layout.setContentsMargins(14, 10, 14, 10)
        limit_layout.setSpacing(5)
        limit_head = QHBoxLayout()
        limit_title = QLabel("Giới hạn tổng lượt thử")
        limit_title.setObjectName("FieldLabel")
        limit_head.addWidget(limit_title)
        limit_head.addStretch(1)
        limit_badge = QLabel("Áp dụng cho toàn bộ phạm vi")
        limit_badge.setObjectName("CardCaption")
        limit_head.addWidget(limit_badge)
        limit_layout.addLayout(limit_head)

        limit_row = QHBoxLayout()
        limit_row.setSpacing(8)
        limit_caption = QLabel("Số lần thử tối đa")
        limit_caption.setObjectName("CardCaption")
        limit_row.addWidget(limit_caption)
        self.max_edit = QSpinBox()
        self.max_edit.setRange(1, self._MAX_LIMIT)
        self.max_edit.setSingleStep(10_000)
        self.max_edit.setValue(self._max_attempts)
        self.max_edit.setGroupSeparatorShown(True)
        self.max_edit.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.max_edit.setMinimumWidth(150)
        self.max_edit.setToolTip(
            "Giới hạn tổng số mật khẩu sẽ thử trong cả lượt dò. "
            "Nếu nhỏ hơn phạm vi, ứng dụng dừng khi đạt giới hạn.")
        self.max_edit.valueChanged.connect(self._schedule_estimate)
        limit_row.addWidget(self.max_edit)
        self.btn_match_scope = QPushButton("Theo phạm vi")
        self.btn_match_scope.setObjectName("SmallButton")
        self.btn_match_scope.setToolTip(
            "Đặt giới hạn bằng số ứng viên ước tính của phạm vi đang chọn.")
        self.btn_match_scope.clicked.connect(self._limit_to_scope)
        limit_row.addWidget(self.btn_match_scope)
        limit_row.addStretch(1)
        limit_layout.addLayout(limit_row)

        self.limit_help = QLabel(
            "Áp dụng cho toàn bộ danh sách, không phải cho từng nguồn; "
            "phạm vi càng lớn càng lâu.")
        self.limit_help.setObjectName("CardCaption")
        self.limit_help.setWordWrap(True)
        limit_layout.addWidget(self.limit_help)
        self.limit_summary_lbl = QLabel()
        self.limit_summary_lbl.setObjectName("CardCaption")
        self.limit_summary_lbl.setWordWrap(True)
        limit_layout.addWidget(self.limit_summary_lbl)
        layout.addWidget(self.limit_panel)

        # Bố trí hai cột ngang: phạm vi/từ điển bên trái, độ dài/GPU bên phải.
        # Cửa sổ thấp hơn, các nhóm tùy chọn nhìn thấy cùng lúc.
        scope_panel = QFrame()
        scope_panel.setObjectName("Panel")
        scope_layout = QVBoxLayout(scope_panel)
        scope_layout.setContentsMargins(14, 12, 14, 12)
        scope_layout.setSpacing(6)
        scope_title = QLabel("Phạm vi thử")
        scope_title.setObjectName("FieldLabel")
        scope_layout.addWidget(scope_title)
        scope_desc = QLabel(
            "Chọn các nguồn bên dưới hoặc nhập Từ điển / Mẫu / Bộ ký tự. "
            "Mọi nguồn đang dùng được cộng dồn vào cùng một danh sách ứng viên.")
        scope_desc.setObjectName("CardCaption")
        scope_desc.setWordWrap(True)
        scope_layout.addWidget(scope_desc)

        common_row = QHBoxLayout()
        common_row.setSpacing(6)
        self.cb_common = QCheckBox("Mật khẩu phổ biến")
        self.cb_common.setChecked(True)
        self.cb_common.toggled.connect(self._schedule_estimate)
        common_row.addWidget(self.cb_common, 1)
        self.common_count_lbl = QLabel()
        self.common_count_lbl.setObjectName("CardCaption")
        self.common_count_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        common_row.addWidget(self.common_count_lbl)
        scope_layout.addLayout(common_row)

        pin_row = QHBoxLayout()
        pin_row.setSpacing(6)
        self.cb_pin = QCheckBox("PIN 4–6 số")
        self.cb_pin.setChecked(True)
        self.cb_pin.toggled.connect(self._schedule_estimate)
        pin_row.addWidget(self.cb_pin, 1)
        self.pin_count_lbl = QLabel()
        self.pin_count_lbl.setObjectName("CardCaption")
        self.pin_count_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        pin_row.addWidget(self.pin_count_lbl)
        scope_layout.addLayout(pin_row)

        self.scope_total_lbl = QLabel()
        self.scope_total_lbl.setObjectName("FieldLabel")
        self.scope_total_lbl.setWordWrap(True)
        scope_layout.addWidget(self.scope_total_lbl)
        scope_order = QLabel(
            "Thứ tự ghép: Từ điển → Mẫu → Bộ ký tự → Phổ biến → PIN. "
            "Ước tính có thể trùng giữa các nguồn.")
        scope_order.setObjectName("CardCaption")
        scope_order.setWordWrap(True)
        scope_layout.addWidget(scope_order)

        left_form = QFormLayout()
        left_form.setSpacing(8)
        left_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        left_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        left_form.addRow(scope_panel)

        word_row = QHBoxLayout()
        self.wordlist_edit = QLineEdit()
        self.wordlist_edit.setPlaceholderText("Tệp từ điển, mỗi dòng một mật khẩu (tùy chọn)…")
        self.wordlist_edit.textChanged.connect(self._schedule_estimate)
        self.btn_browse = QPushButton("Chọn tệp…")
        self.btn_browse.clicked.connect(self._browse_wordlist)
        word_row.addWidget(self.wordlist_edit, 1)
        word_row.addWidget(self.btn_browse)
        left_form.addRow("Từ điển", word_row)
        self.wordlist_hint = QLabel("Chưa chọn tệp — nguồn này đang tắt.")
        self.wordlist_hint.setObjectName("CardCaption")
        self.wordlist_hint.setWordWrap(True)
        left_form.addRow(self.wordlist_hint)

        self.cb_variants = QCheckBox("Biến thể + 123, 2024…")
        self.cb_variants.setToolTip(
            "Thêm biến thể hoa/thường và hậu tố 123, 2024… cho từng từ trong từ điển.")
        self.cb_variants.setChecked(True)
        self.cb_variants.toggled.connect(self._schedule_estimate)
        left_form.addRow(self.cb_variants)

        self.cb_rules = QCheckBox("Mở rộng từ điển bằng rules (chỉ GPU)")
        self.cb_rules.setToolTip(
            "Dùng hashcat -r để thử các biến thể của bộ quy tắc best66.rule. "
            "Chỉ áp dụng khi dò bằng GPU; nếu chuyển sang CPU, phần mở rộng này được bỏ qua.")
        self.cb_rules.setChecked(False)
        self.cb_rules.toggled.connect(self._schedule_estimate)
        left_form.addRow(self.cb_rules)

        self.suffix_edit = QLineEdit()
        self.suffix_edit.setPlaceholderText("VD: ?d?d?d?d  →  them1234 (tùy chọn)")
        self.suffix_edit.setToolTip(
            "Ghép mỗi từ với một hậu tố sinh từ mask này (hybrid). Áp dụng cho cả CPU lẫn GPU.")
        self.suffix_edit.textChanged.connect(self._schedule_estimate)
        left_form.addRow("Hậu tố (hybrid)", self.suffix_edit)

        self.mask_edit = QLineEdit()
        self.mask_edit.setPlaceholderText("VD: ?u?l?l?l?d?d  →  Abcd12")
        self.mask_edit.textChanged.connect(self._schedule_estimate)
        left_form.addRow("Mẫu (mask)", self.mask_edit)
        mask_help = QLabel("?d = số · ?l = chữ thường · ?u = chữ hoa · ?a = chữ + số · ?s = ký tự đặc biệt")
        mask_help.setObjectName("CardCaption")
        mask_help.setWordWrap(True)
        left_form.addRow("", mask_help)
        self.mask_hint = QLabel("Chưa dùng — nguồn này đang tắt.")
        self.mask_hint.setObjectName("CardCaption")
        self.mask_hint.setWordWrap(True)
        left_form.addRow(self.mask_hint)

        self.charset_edit = QLineEdit()
        self.charset_edit.setPlaceholderText("Bộ ký tự tùy chọn, VD: abc123 (để trống nếu không dùng)")
        self.charset_edit.textChanged.connect(self._schedule_estimate)
        left_form.addRow("Bộ ký tự", self.charset_edit)

        left_col = QVBoxLayout()
        left_col.setSpacing(8)
        left_col.addLayout(left_form)
        left_col.addStretch(1)

        self.length_panel = QFrame()
        self.length_panel.setObjectName("Panel")
        length_layout = QVBoxLayout(self.length_panel)
        length_layout.setContentsMargins(14, 12, 14, 12)
        length_layout.setSpacing(8)

        length_head = QHBoxLayout()
        length_title = QLabel("Độ dài cho Bộ ký tự")
        length_title.setObjectName("FieldLabel")
        length_head.addWidget(length_title)
        length_head.addStretch(1)
        self.length_summary = QLabel("Chưa dùng")
        self.length_summary.setObjectName("CardCaption")
        length_head.addWidget(self.length_summary)
        length_layout.addLayout(length_head)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        preset_caption = QLabel("Chọn nhanh")
        preset_caption.setObjectName("CardCaption")
        preset_row.addWidget(preset_caption)
        self._length_group = QButtonGroup(self)
        self._length_group.setExclusive(True)
        for index, (lo, hi) in enumerate(self._length_presets):
            button = QPushButton(f"{lo}–{hi}")
            button.setObjectName("LengthPreset")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            self._length_group.addButton(button, index)
            preset_row.addWidget(button)
        preset_row.addStretch(1)
        self._length_group.idClicked.connect(self._apply_length_preset)
        length_layout.addLayout(preset_row)

        range_row = QHBoxLayout()
        range_row.setSpacing(10)
        min_col = QVBoxLayout()
        min_col.setSpacing(2)
        min_caption = QLabel("Tối thiểu")
        min_caption.setObjectName("CardCaption")
        min_col.addWidget(min_caption)
        self.len_min = QSpinBox()
        self.len_min.setRange(1, 16)
        self.len_min.setValue(1)
        self.len_min.setSuffix(" ký tự")
        self.len_min.setAlignment(Qt.AlignCenter)
        self.len_min.setButtonSymbols(QSpinBox.NoButtons)
        self.len_min.setToolTip("Nhập số hoặc dùng cuộn chuột để đổi độ dài.")
        self.len_min.setMinimumWidth(120)
        self.len_min.setMaximumWidth(160)
        min_col.addWidget(self.len_min)
        range_row.addLayout(min_col)

        arrow = QLabel("→")
        arrow.setObjectName("CardCaption")
        arrow.setAlignment(Qt.AlignCenter)
        range_row.addWidget(arrow, 0, Qt.AlignBottom)

        max_col = QVBoxLayout()
        max_col.setSpacing(2)
        max_caption = QLabel("Tối đa")
        max_caption.setObjectName("CardCaption")
        max_col.addWidget(max_caption)
        self.len_max = QSpinBox()
        self.len_max.setRange(1, 16)
        self.len_max.setValue(4)
        self.len_max.setSuffix(" ký tự")
        self.len_max.setAlignment(Qt.AlignCenter)
        self.len_max.setButtonSymbols(QSpinBox.NoButtons)
        self.len_max.setToolTip("Nhập số hoặc dùng cuộn chuột để đổi độ dài.")
        self.len_max.setMinimumWidth(120)
        self.len_max.setMaximumWidth(160)
        max_col.addWidget(self.len_max)
        range_row.addLayout(max_col)
        range_row.addStretch(1)
        length_layout.addLayout(range_row)

        self.length_hint = QLabel(
            "Nhập Bộ ký tự bên trái để dùng khoảng độ dài này. Mẫu (mask) tự quy định độ dài.")
        self.length_hint.setObjectName("CardCaption")
        self.length_hint.setWordWrap(True)
        length_layout.addWidget(self.length_hint)

        self.len_min.valueChanged.connect(self._on_length_changed)
        self.len_max.valueChanged.connect(self._on_length_changed)
        self.charset_edit.textChanged.connect(self._sync_length_state)
        self._length_group.button(0).setChecked(True)
        self._sync_length_state()

        self.gpu_panel = QFrame()
        self.gpu_panel.setObjectName("Panel")
        gpu_layout = QVBoxLayout(self.gpu_panel)
        gpu_layout.setContentsMargins(14, 12, 14, 12)
        gpu_layout.setSpacing(5)

        gpu_head = QHBoxLayout()
        gpu_title = QLabel("Tăng tốc GPU")
        gpu_title.setObjectName("FieldLabel")
        gpu_head.addWidget(gpu_title)
        gpu_head.addSpacing(8)
        self.cb_gpu = QCheckBox("Dùng GPU")
        self.cb_gpu.setChecked(True)
        self.cb_gpu.setToolTip(
            "Dùng hashcat trên GPU cho danh sách ứng viên lớn; tự quay lại CPU nếu "
            "không có hashcat hoặc GPU.")
        self.cb_gpu.toggled.connect(self._sync_rules_state)
        gpu_head.addWidget(self.cb_gpu)
        gpu_head.addStretch(1)
        self.btn_hashcat = QPushButton("Chọn hashcat…")
        self.btn_hashcat.setObjectName("GhostButton")
        self.btn_hashcat.clicked.connect(self._browse_hashcat)
        gpu_head.addWidget(self.btn_hashcat)
        gpu_layout.addLayout(gpu_head)

        self.gpu_path_lbl = QLabel()
        self.gpu_path_lbl.setObjectName("CardCaption")
        self.gpu_path_lbl.setWordWrap(True)
        gpu_layout.addWidget(self.gpu_path_lbl)

        self.gpu_backend_lbl = QLabel("Chưa kiểm tra GPU")
        self.gpu_backend_lbl.setObjectName("FieldLabel")
        gpu_layout.addWidget(self.gpu_backend_lbl)
        self.gpu_metrics_lbl = QLabel("Thông số GPU sẽ hiện khi bắt đầu dò.")
        self.gpu_metrics_lbl.setObjectName("CardCaption")
        self.gpu_metrics_lbl.setWordWrap(True)
        gpu_layout.addWidget(self.gpu_metrics_lbl)
        self._sync_gpu_path()

        right_form = QFormLayout()
        right_form.setSpacing(8)
        right_form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        right_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        right_form.addRow(self.length_panel)
        right_form.addRow(self.gpu_panel)

        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        right_col.addLayout(right_form)
        right_col.addStretch(1)

        columns = QHBoxLayout()
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(22)
        columns.addLayout(left_col, 1)
        columns.addLayout(right_col, 1)

        form_host = QWidget()
        form_host.setObjectName("PageRoot")
        form_host.setLayout(columns)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setWidget(form_host)
        layout.addWidget(self.scroll, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, self._max_attempts)
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.status_lbl = QLabel("Chọn phạm vi rồi bấm Bắt đầu dò.")
        self.status_lbl.setObjectName("DialogStatus")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        found_row = QHBoxLayout()
        self.found_edit = QLineEdit()
        self.found_edit.setReadOnly(True)
        self.found_edit.setEchoMode(QLineEdit.Password)
        self.found_edit.setPlaceholderText("Mật khẩu tìm được sẽ hiện ở đây")
        self.cb_show = QCheckBox("Hiện")
        self.cb_show.toggled.connect(self._toggle_echo)
        found_row.addWidget(self.found_edit, 1)
        found_row.addWidget(self.cb_show)
        layout.addLayout(found_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_stop = QPushButton("Dừng")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._stop_search)
        buttons.addWidget(self.btn_stop)
        self.btn_start = QPushButton("Bắt đầu dò")
        self.btn_start.setObjectName("PrimaryButton")
        self.btn_start.clicked.connect(self._start)
        buttons.addWidget(self.btn_start)
        self.btn_use = QPushButton("Dùng mật khẩu này")
        self.btn_use.setEnabled(False)
        self.btn_use.clicked.connect(self.accept)
        buttons.addWidget(self.btn_use)
        self.btn_close = QPushButton("Đóng")
        self.btn_close.clicked.connect(self.reject)
        buttons.addWidget(self.btn_close)
        layout.addLayout(buttons)

        self._signals = _SearchSignals(self)
        self._signals.progress.connect(self._on_progress)
        self._signals.gpu.connect(self._on_gpu)
        self._signals.finished.connect(self._on_finished)
        self._refresh_estimate()

    # ------------------------------------------------------------- public
    @property
    def busy(self) -> bool:
        return self._thread is not None

    # ---------------------------------------------------------- internals
    def _schedule_estimate(self, *_args) -> None:
        """Gộp các thay đổi liên tiếp, tránh đọc lại từ điển ở mỗi phím bấm."""
        self._estimate_timer.start()

    def _limit_to_scope(self) -> None:
        if self._estimate_total <= 0:
            return
        self.max_edit.setValue(min(self._estimate_total, self._MAX_LIMIT))
        self._refresh_estimate()

    def _rules_file(self) -> str:
        """Đường dẫn best66.rule cạnh hashcat, rỗng nếu bản hashcat không kèm rules."""
        if not self._hashcat_path:
            return ""
        path = Path(self._hashcat_path).parent / "rules" / "best66.rule"
        return str(path) if path.is_file() else ""

    def _sync_rules_state(self, *_args) -> None:
        """Chỉ cho bật rules khi có tệp quy tắc và đang dùng GPU."""
        available = bool(self._rules_file()) and self.cb_gpu.isChecked() and not self._busy
        self.cb_rules.setEnabled(available)
        if not available:
            if self.cb_rules.isChecked():
                self.cb_rules.setChecked(False)
            self.cb_rules.setToolTip(
                "Cần hashcat kèm rules/best66.rule và bật GPU để dùng rules.")
        else:
            self.cb_rules.setToolTip(
                "Dùng hashcat -r để thử các biến thể của bộ quy tắc best66.rule. "
                "Chỉ áp dụng khi dò bằng GPU; nếu chuyển sang CPU, phần mở rộng này được bỏ qua.")

    def _wordlist_count(self) -> tuple[int, str]:
        raw = self.wordlist_edit.text().strip()
        if not raw:
            return 0, ""
        path = Path(raw)
        try:
            stat = path.stat()
        except OSError:
            return 0, "Không đọc được tệp từ điển này."
        if not path.is_file():
            return 0, "Đường dẫn từ điển không phải là tệp."
        key = (str(path), stat.st_mtime_ns, stat.st_size)
        if key not in self._wordlist_cache:
            if len(self._wordlist_cache) >= 16:
                self._wordlist_cache.clear()
            try:
                self._wordlist_cache[key] = count_wordlist(path)
            except ValueError as exc:
                return 0, str(exc)
        return self._wordlist_cache[key], ""

    def _refresh_estimate(self) -> None:
        """Cập nhật số ứng viên và mối liên hệ với giới hạn tổng."""
        if not hasattr(self, "scope_total_lbl"):
            return
        common = len(COMMON_PASSWORDS) if self.cb_common.isChecked() else 0
        pin = pin_space_size(4, 6) if self.cb_pin.isChecked() else 0
        word_count, word_error = self._wordlist_count()
        variants = 60 if self.cb_variants.isChecked() else 1
        suffix_total = mask_space_size(self.suffix_edit.text().strip())
        rules = 66 if (self.cb_rules.isChecked() and self.cb_gpu.isChecked()) else 1
        if suffix_total:
            # rules và hậu tố chạy thành hai lượt riêng; biến thể không dùng khi có hậu tố.
            per_word = suffix_total + (rules if rules > 1 else 0)
        else:
            per_word = rules if rules > 1 else variants
        word_total = word_count * per_word
        mask_text = self.mask_edit.text().strip()
        mask_total = mask_space_size(mask_text)
        charset_total = charset_space_size(
            self.charset_edit.text(), int(self.len_min.value()),
            int(self.len_max.value()))
        total = common + pin + word_total + mask_total + charset_total
        self._estimate_total = total

        self.common_count_lbl.setText(
            f"{common:,} mật khẩu" if common else "tắt")
        self.common_count_lbl.setToolTip(
            f"{common:,} mật khẩu phổ biến" if common else "Nguồn đang tắt")
        self.pin_count_lbl.setText(
            f"{self._format_count(pin)} PIN" if pin else "tắt")
        self.pin_count_lbl.setToolTip(
            f"{pin:,} PIN từ 4 đến 6 chữ số" if pin else "Nguồn đang tắt")

        if word_error:
            self.wordlist_hint.setText(word_error)
        elif word_count:
            details = []
            if suffix_total:
                details.append(f"{self._format_count(suffix_total)} hậu tố/dòng")
            if rules > 1:
                details.append(f"×{rules} rules")
            elif variants > 1 and not suffix_total:
                details.append(f"tối đa {variants} biến thể/dòng")
            extra = " · ".join(details)
            self.wordlist_hint.setText(
                f"≈ {word_count:,} dòng"
                + (f" · {extra}" if extra else "")
                + f" → ≈ {self._format_count(word_total)} ứng viên")
        elif self.wordlist_edit.text().strip():
            self.wordlist_hint.setText("Tệp không có dòng mật khẩu hợp lệ.")
        else:
            self.wordlist_hint.setText("Chưa chọn tệp — nguồn này đang tắt.")

        if mask_total:
            self.mask_hint.setText(
                f"≈ {self._format_count(mask_total)} mẫu ứng viên từ mask này.")
        else:
            self.mask_hint.setText("Chưa dùng — nguồn này đang tắt.")

        sources = sum(bool(value) for value in (
            self.wordlist_edit.text().strip(), mask_text,
            self.charset_edit.text().strip(), common, pin))
        if sources:
            self.scope_total_lbl.setText(
                f"Đang bật {sources} nguồn · ước tính ~{self._format_count(total)} ứng viên")
        else:
            self.scope_total_lbl.setText(
                "Chưa bật nguồn nào — hãy chọn ít nhất một nguồn.")
        self.scope_total_lbl.setToolTip(
            f"{total:,} ứng viên ước tính; có thể trùng giữa các nguồn.")

        limit = int(self.max_edit.value())
        if not sources or total <= 0:
            summary = "Chưa có ứng viên nào để thử — kiểm tra nguồn hoặc tệp từ điển."
            warning = True
        elif total <= limit:
            summary = (f"Phạm vi ~{self._format_count(total)} ≤ giới hạn "
                       f"{self._format_count(limit)} → dò hết phạm vi rồi dừng.")
            warning = False
        else:
            summary = (f"Phạm vi ~{self._format_count(total)} > giới hạn "
                       f"{self._format_count(limit)} → dừng ở {self._format_count(limit)} lượt; "
                       "các nguồn phía sau có thể chưa được thử.")
            warning = True
        self.limit_summary_lbl.setText(summary)
        self._set_hint_tone(self.limit_summary_lbl, warning)
        self.btn_match_scope.setEnabled(not self._busy and total > 0)

    @staticmethod
    def _set_hint_tone(label: QLabel, warning: bool) -> None:
        name = "LockHint" if warning else "CardCaption"
        if label.objectName() == name:
            return
        label.setObjectName(name)
        label.style().unpolish(label)
        label.style().polish(label)

    def _browse_wordlist(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn từ điển mật khẩu", "",
                                              "Tệp văn bản (*.txt *.lst *.dic);;Tất cả (*)")
        if path:
            self.wordlist_edit.setText(path)

    def _browse_hashcat(self) -> None:
        start = str(Path(self._hashcat_path).parent) if self._hashcat_path else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn hashcat.exe", start,
            "hashcat (hashcat.exe hashcat);;Tất cả (*)")
        if not path:
            return
        self._hashcat_path = path
        self._settings.setValue(_GPU_SETTING, path)
        self._settings.sync()
        self._sync_gpu_path()
        self.gpu_backend_lbl.setText("Sẵn sàng kiểm tra GPU khi bắt đầu dò")
        self.gpu_metrics_lbl.setText("Thông số GPU sẽ hiện khi bắt đầu dò.")

    def _sync_gpu_path(self) -> None:
        path = self._hashcat_path.strip()
        if path and Path(path).is_file():
            if is_bundled_hashcat(path):
                self.gpu_path_lbl.setText("hashcat: bản kèm sẵn")
            else:
                self.gpu_path_lbl.setText("hashcat: " + Path(path).name)
            self.gpu_path_lbl.setToolTip(path)
            self.btn_hashcat.setText("Đổi…")
            self._sync_rules_state()
            return
        if path:
            self.gpu_path_lbl.setText(
                "Không thấy hashcat tại đường dẫn đã lưu — đang dùng CPU.")
            self.gpu_path_lbl.setToolTip(path)
        else:
            self.gpu_path_lbl.setText(
                "Không tìm thấy hashcat kèm sẵn — đang dùng CPU.")
            self.gpu_path_lbl.setToolTip(
                "Bản cài đặt đầy đủ có sẵn hashcat trong thư mục tools/hashcat.")
        self.btn_hashcat.setText("Chọn hashcat…")
        self._sync_rules_state()

    def _on_gpu(self, snapshot: GpuSnapshot | None) -> None:
        if snapshot is None:
            return
        if snapshot.backend.upper() == "GPU":
            self.gpu_backend_lbl.setText("GPU · " + (snapshot.device or "đang chạy"))
            if not (self._hashcat_path and Path(self._hashcat_path).is_file()):
                self.gpu_path_lbl.setText("hashcat: đang dùng bản tự phát hiện")
                self.gpu_path_lbl.setToolTip(
                    "Ứng dụng tìm thấy hashcat qua HASHCAT_PATH hoặc PATH.")
        else:
            self.gpu_backend_lbl.setText("CPU · không dùng GPU")
        load: list[str] = []
        if snapshot.utilization is not None:
            load.append(f"Sử dụng {snapshot.utilization}%")
        if snapshot.temperature is not None:
            load.append(f"{snapshot.temperature}°C")
        if snapshot.fan is not None:
            load.append(f"Quạt {snapshot.fan}%")
        if snapshot.memory_used is not None or snapshot.memory_total is not None:
            used = snapshot.memory_used if snapshot.memory_used is not None else 0
            total = snapshot.memory_total if snapshot.memory_total is not None else 0
            if total:
                load.append(f"VRAM {used / 1024:.1f}/{total / 1024:.1f} GB")
            else:
                load.append(f"VRAM {used / 1024:.1f} GB")
        clock: list[str] = []
        if snapshot.core_clock is not None:
            clock.append(f"Core {snapshot.core_clock} MHz")
        if snapshot.memory_clock is not None:
            clock.append(f"Mem {snapshot.memory_clock} MHz")
        if snapshot.power is not None:
            clock.append(f"{snapshot.power:.0f} W")
        if snapshot.speed is not None:
            clock.append(self._format_speed(snapshot.speed))
        lines = [" · ".join(items) for items in (load, clock) if items]
        if snapshot.note:
            lines.append(snapshot.note)
        self.gpu_metrics_lbl.setText("\n".join(lines) if lines else "Chưa có thông số.")

    @staticmethod
    def _format_speed(speed: float) -> str:
        if speed >= 1_000_000:
            return f"{speed / 1_000_000:.2f} MH/s"
        if speed >= 1_000:
            return f"{speed / 1_000:.1f} kH/s"
        return f"{speed:.0f} H/s"

    def _sync_length_state(self) -> None:
        # Vẫn cho chỉnh trước; phần tóm tắt sẽ báo "Chưa dùng" nếu Bộ ký tự trống.
        self.length_panel.setEnabled(not self._busy)
        self._update_length_summary()

    def _on_length_changed(self, _value: int) -> None:
        if self._syncing_length:
            return
        low, high = self.len_min.value(), self.len_max.value()
        if low > high:
            # Kéo theo đầu còn lại để khoảng luôn hợp lệ, tránh người dùng phải sửa hai ô.
            self._syncing_length = True
            try:
                if self.sender() is self.len_min:
                    self.len_max.setValue(low)
                else:
                    self.len_min.setValue(high)
            finally:
                self._syncing_length = False
        self._clear_length_preset()
        self._update_length_summary()
        self._schedule_estimate()

    def _apply_length_preset(self, index: int) -> None:
        if not 0 <= index < len(self._length_presets):
            return
        low, high = self._length_presets[index]
        self._syncing_length = True
        try:
            self.len_min.setValue(low)
            self.len_max.setValue(high)
        finally:
            self._syncing_length = False
        self._update_length_summary()
        self._schedule_estimate()

    def _clear_length_preset(self) -> None:
        button = self._length_group.checkedButton()
        if button is None:
            return
        self._length_group.setExclusive(False)
        button.setChecked(False)
        self._length_group.setExclusive(True)

    def _update_length_summary(self) -> None:
        charset = "".join(dict.fromkeys(self.charset_edit.text()))
        if not charset:
            self.length_summary.setText("Chưa dùng")
            self.length_summary.setToolTip("Nhập Bộ ký tự để bật dò theo độ dài.")
            self.length_hint.setText(
                "Nhập Bộ ký tự bên trái để dùng khoảng độ dài này. Mẫu (mask) tự quy định độ dài.")
            return
        low, high = self.len_min.value(), self.len_max.value()
        if low > high:
            self.length_summary.setText("Khoảng chưa hợp lệ")
            self.length_hint.setText("Độ dài tối thiểu phải nhỏ hơn hoặc bằng độ dài tối đa.")
            return
        total = sum(len(charset) ** length for length in range(low, high + 1))
        self.length_summary.setText("≈ " + self._format_count(total) + " tổ hợp")
        self.length_summary.setToolTip(f"{total:,} tổ hợp")
        self.length_hint.setText(
            f"{len(charset)} ký tự · độ dài {low}–{high} · chỉ áp dụng cho Bộ ký tự.")

    @staticmethod
    def _format_count(total: int) -> str:
        for divisor, unit in ((1_000_000_000_000, "nghìn tỷ"),
                              (1_000_000_000, "tỷ"),
                              (1_000_000, "triệu"),
                              (1_000, "nghìn")):
            if total >= divisor:
                value = f"{total / divisor:.1f}".rstrip("0").rstrip(".")
                return value + " " + unit
        return f"{total:,}"

    def _options(self) -> PasswordSearchOptions:
        wordlist = self.wordlist_edit.text().strip()
        if wordlist and not Path(wordlist).is_file():
            raise ValueError("Tệp từ điển không tồn tại.")
        self._max_attempts = int(self.max_edit.value())
        return PasswordSearchOptions(
            wordlist_path=wordlist,
            use_common=self.cb_common.isChecked(),
            use_pin=self.cb_pin.isChecked(),
            variants=self.cb_variants.isChecked(),
            mask=self.mask_edit.text().strip(),
            charset=self.charset_edit.text(),
            charset_min=int(self.len_min.value()),
            charset_max=int(self.len_max.value()),
            rules=(self._rules_file() if self.cb_rules.isChecked() else ""),
            suffix_mask=self.suffix_edit.text().strip(),
            max_attempts=self._max_attempts,
            use_gpu=self.cb_gpu.isChecked(),
            hashcat_path=self._hashcat_path)

    def _start(self) -> None:
        if self.busy:
            return
        try:
            options = self._options()
        except ValueError as exc:
            self._note(str(exc), error=True)
            return
        if (not options.use_common and not options.use_pin and not options.wordlist_path
                and not options.mask and not options.charset):
            self._note("Hãy chọn ít nhất một phạm vi dò.", error=True)
            return
        if options.charset_min > options.charset_max:
            self._note("Độ dài nhỏ hơn phải không lớn hơn độ dài lớn hơn.", error=True)
            return
        self._stop.clear()
        self.found_edit.clear()
        self.cb_show.setChecked(False)
        self.progress.setRange(0, options.max_attempts)
        self.progress.setValue(0)
        self.btn_use.setEnabled(False)
        self._set_busy(True)
        if options.use_gpu:
            self.gpu_backend_lbl.setText("Đang kiểm tra GPU…")
            self.gpu_metrics_lbl.setText(
                "Sẽ dùng hashcat nếu tìm thấy GPU phù hợp; nếu không, tự dùng CPU.")
        else:
            self.gpu_backend_lbl.setText("CPU · không dùng GPU")
            self.gpu_metrics_lbl.setText("Đã tắt tăng tốc GPU cho lượt dò này.")
        self._note("Đang dò mật khẩu…")
        thread = Thread(target=self._run, args=(options,), daemon=True,
                        name="backup-password-search")
        self._thread = thread
        thread.start()

    def _run(self, options: PasswordSearchOptions) -> None:
        try:
            result = self._finder(
                options,
                lambda n, t: self._signals.progress.emit(int(n), float(t)),
                self._stop,
                lambda snapshot: self._signals.gpu.emit(snapshot))
        except Exception as exc:  # noqa: BLE001 - báo lỗi qua tín hiệu, không lộ mật khẩu
            self._signals.finished.emit(None, str(exc))
            return
        self._signals.finished.emit(result, None)

    def _on_progress(self, attempts: int, elapsed: float) -> None:
        self.progress.setValue(min(attempts, self.progress.maximum()))
        rate = attempts / elapsed if elapsed > 0 else 0.0
        self.status_lbl.setText(
            f"Đã thử {attempts:,} mật khẩu · {elapsed:,.1f} giây · {rate:,.0f} lần/giây")

    def _on_finished(self, result, error) -> None:
        self._thread = None
        self._set_busy(False)
        if error:
            self._note("Không dò được mật khẩu: " + str(error), error=True)
            return
        if result is None:
            self._note("Không có kết quả dò.", error=True)
            return
        if result.found:
            self.password = result.password
            self.found_edit.setText(result.password)
            self.btn_use.setEnabled(True)
            self._note(f"Đã tìm thấy sau {result.attempts:,} lần thử. "
                       "Bấm Dùng mật khẩu này để nạp vào hộp thoại giải mã.", success=True)
            return
        if result.stopped:
            self._note(f"Đã dừng sau {result.attempts:,} lần thử.", error=True)
        elif (result.attempts >= self._max_attempts
              and self._estimate_total > self._max_attempts):
            self._note(
                f"Đã đạt giới hạn {self._max_attempts:,} lượt nhưng chưa tìm thấy. "
                f"Phạm vi ước tính ~{self._format_count(self._estimate_total)}; "
                "tăng giới hạn hoặc bấm Theo phạm vi để thử tiếp.", error=True)
        else:
            self._note(f"Đã thử hết {result.attempts:,} ứng viên nhưng chưa tìm thấy. "
                       "Hãy thử từ điển khác, mẫu cụ thể hơn hoặc tăng số lần thử.", error=True)

    def _stop_search(self) -> None:
        if self.busy:
            self._stop.set()
            self.btn_stop.setEnabled(False)
            self.status_lbl.setText("Đang dừng…")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.btn_start.setEnabled(not busy)
        self.btn_stop.setEnabled(busy)
        self.btn_close.setEnabled(not busy)
        self.cb_common.setEnabled(not busy)
        self.cb_pin.setEnabled(not busy)
        self.cb_variants.setEnabled(not busy)
        self.cb_rules.setEnabled(not busy and bool(self._rules_file()) and self.cb_gpu.isChecked())
        self.suffix_edit.setEnabled(not busy)
        self.wordlist_edit.setEnabled(not busy)
        self.btn_browse.setEnabled(not busy)
        self.mask_edit.setEnabled(not busy)
        self.charset_edit.setEnabled(not busy)
        self.max_edit.setEnabled(not busy)
        self.btn_match_scope.setEnabled(not busy and self._estimate_total > 0)
        self.cb_gpu.setEnabled(not busy)
        self.btn_hashcat.setEnabled(not busy)
        self._sync_length_state()
        if not busy:
            self._refresh_estimate()

    def _toggle_echo(self, show: bool) -> None:
        self.found_edit.setEchoMode(QLineEdit.Normal if show else QLineEdit.Password)

    def _note(self, message: str, error: bool = False, success: bool = False) -> None:
        self.status_lbl.setText(message)
        key = "danger" if error else ("success" if success else "text_secondary")
        color = COLOR[self._theme()][key]
        self.status_lbl.setStyleSheet(
            f"color: {color}; font-size: {FONT_SIZE['sm']}px; background: transparent;")

    def _theme(self) -> str:
        parent = self.parent()
        theme = getattr(parent, "theme", "")
        return theme if theme in COLOR else "light"

    # --------------------------------------------------------------- close
    def reject(self) -> None:
        if self.busy:
            self._note("Đang dò mật khẩu… hãy bấm Dừng trước khi đóng.", error=True)
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if self.busy:
            event.ignore()
            self._note("Đang dò mật khẩu… hãy bấm Dừng trước khi đóng.", error=True)
            return
        super().closeEvent(event)

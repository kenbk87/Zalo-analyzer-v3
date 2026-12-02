"""Pages: các màn hình chức năng.

Mỗi page là một QWidget độc lập. Page lấy AppContext qua hàm tạo; page không
biết về page khác — chỉ giao tiếp qua context hoặc tín hiệu.
"""
from .analyze_page import AnalyzePage
from .cases_page import CasesPage
from .dashboard_page import DashboardPage
from .evidence_page import EvidencePage
from .explorer_page import ExplorerPage
from .extract_page import ExtractPage
from .recovery_page import RecoveryPage
from .reports_page import ReportsPage
from .settings_page import SettingsPage

__all__ = [
    "AnalyzePage", "CasesPage", "DashboardPage", "EvidencePage",
    "ExplorerPage", "ExtractPage", "RecoveryPage", "ReportsPage",
    "SettingsPage",
]

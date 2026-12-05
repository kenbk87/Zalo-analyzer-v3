"""Pages: các màn hình chức năng.

Mỗi page là một QWidget độc lập. Page lấy AppContext qua hàm tạo; page không
biết về page khác — chỉ giao tiếp qua context hoặc tín hiệu.
"""
from .analyze import AnalyzePage
from .cases import CasesPage
from .dashboard import DashboardPage
from .evidence import EvidencePage
from .explorer import ExplorerPage
from .recovery import RecoveryPage
from .reports import ReportsPage
from .settings import SettingsPage

__all__ = [
    "AnalyzePage", "CasesPage", "DashboardPage", "EvidencePage",
    "ExplorerPage", "RecoveryPage", "ReportsPage", "SettingsPage",
]

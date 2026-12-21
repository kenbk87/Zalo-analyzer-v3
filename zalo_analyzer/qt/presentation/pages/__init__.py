"""Pages: các màn hình chức năng.

Mỗi page là một QWidget độc lập. Page lấy AppContext qua hàm tạo; page không
biết về page khác — chỉ giao tiếp qua context hoặc tín hiệu.
"""
from .accounts import AccountsPage
from .analyze import AnalyzePage
from .cases import CasesPage
from .dashboard import DashboardPage
from .desktop import DesktopPage
from .evidence import EvidencePage
from .explorer import ExplorerPage
from .messages import MessagesPage
from .recovery import RecoveryPage
from .reports import ReportsPage
from .settings import SettingsPage
from .web_storage import WebStoragePage

__all__ = [
    "AccountsPage", "AnalyzePage", "CasesPage", "DashboardPage", "DesktopPage", "EvidencePage",
    "ExplorerPage", "MessagesPage", "RecoveryPage", "ReportsPage", "SettingsPage", "WebStoragePage",
]

import sys
import tempfile
import types
import unittest
from pathlib import Path


def _import_widgets():
    """widgets.py import tkinter; thay bằng module giả chỉ để nạp được các hàm thuần (môi trường test không có Tk)."""
    if "tkinter" not in sys.modules:
        class W:
            def __init__(self, *a, **k): pass
        tk = types.ModuleType("tkinter")
        ttk = types.ModuleType("tkinter.ttk")
        for n in ("Frame", "Toplevel", "Text", "Canvas", "StringVar", "BooleanVar"):
            setattr(tk, n, type(n, (W,), {}))
        for n in ("Frame", "Label", "Entry", "Button", "Combobox", "Checkbutton", "LabelFrame", "PanedWindow",
                  "Treeview", "Scrollbar", "Style"):
            setattr(ttk, n, type(n, (W,), {}))
        tk.ttk = ttk
        sys.modules.update({"tkinter": tk, "tkinter.ttk": ttk})
    from zalo_analyzer.app import widgets
    return widgets


class PercentLabelTests(unittest.TestCase):
    def setUp(self):
        self.w = _import_widgets()

    def test_percent_label(self):
        f = self.w.percent_label
        self.assertEqual(f(37.4, True, True), "37%")
        self.assertEqual(f(37.5, True, True), "38%")
        self.assertEqual(f(0, True, True), "0%")
        self.assertEqual(f(100, True, True), "100%")
        self.assertEqual(f(250, True, True), "100%")            # kẹp trong 0..100
        self.assertEqual(f(-5, True, True), "0%")
        self.assertEqual(f(50, True, False), "Đang xử lý…")      # chưa biết tiến độ
        self.assertEqual(f(50, False, True), "")                 # rảnh: không hiện gì

    def test_filter_conversations(self):
        rows = [[100, "Nhóm Gia đình", 50, 0, 0], [101, "Nguyễn Văn Á", 30, 0, 0], [102, None, 5, 0, 0]]
        f = self.w.filter_conversations
        self.assertEqual(f(rows, "")[1], 3)
        self.assertEqual([r[0] for r in f(rows, "nguyễn")[0]], [101])        # tiếng Việt, không phân biệt hoa/thường
        self.assertEqual([r[0] for r in f(rows, "102")[0]], [102])           # tìm theo ID khi không có tên
        self.assertEqual(f(rows, "xyz"), ([], 0))
        shown, total = f(rows, "", limit=2)
        self.assertEqual((len(shown), total), (2, 3))                        # giới hạn hiển thị nhưng báo tổng số khớp


class SafeOpenTests(unittest.TestCase):
    def test_only_safe_types_open_directly(self):
        from zalo_analyzer.app.system import is_safe_to_open
        for ok in ("a.JPG", "b.png", "c.mp4", "d.pdf", "e.amr", "x/y/z.Mov"):
            self.assertTrue(is_safe_to_open(ok), ok)
        for bad in ("a.exe", "b.bat", "c.js", "d.html", "e.apk", "f.lnk", "g.ps1", "h.scr", "noext", "i.jpg.exe", "j.svg"):
            self.assertFalse(is_safe_to_open(bad), bad)


class OpenAttachmentControllerTests(unittest.TestCase):
    """Logic mở tệp đính kèm của controller (không cần giao diện)."""

    def test_folder_source_opens_directly_and_unsafe_is_revealed(self):
        from unittest import mock
        from zalo_analyzer.app import controller as ctl
        from zalo_analyzer.core.models import Account, AttachmentSource, Message, ParseResult
        from zalo_analyzer.core.store.case_store import write_case

        with tempfile.TemporaryDirectory() as d:
            media = Path(d) / "media"
            media.mkdir()
            (media / "a.jpg").write_bytes(b"x")
            (media / "evil.exe").write_bytes(b"x")
            msgs = [Message(1, 2, 2, 1_700_000_000_000, "ảnh", "/p/a.jpg", account_id=1),
                    Message(1, 2, 2, 1_700_000_001_000, "mã", "/p/evil.exe", account_id=1),
                    Message(1, 2, 2, 1_700_000_002_000, "mất", "/p/none.jpg", account_id=1)]
            result = ParseResult("android", Path(d), [Account(1)], {}, msgs, 1, [AttachmentSource("Pictures/Zalo", path=media)])
            from zalo_analyzer.core.services.attachments import build_directory_index
            result.attachment_files = build_directory_index(result.attachments)
            case = Path(d) / "c.sqlite"
            write_case(case, result)

            class View:
                warnings, errors = [], []
                def show_warning(self, m): self.warnings.append(m)
                def show_error(self, m): self.errors.append(m)
                def append_logs(self, l): pass
                def set_tasks(self, *a): pass

            c = ctl.AppController(View())
            c.case_path = str(case)
            with mock.patch.object(ctl, "open_attachment_file", return_value=True) as op:
                c.open_attachment(1)
                op.assert_called_once_with(media / "a.jpg")
            with mock.patch("zalo_analyzer.app.system.reveal_in_folder") as rev, \
                    mock.patch("zalo_analyzer.app.system.open_with_default_app") as opn:
                c.open_attachment(2)
                rev.assert_called_once()
                opn.assert_not_called()                                    # .exe không bao giờ được mở trực tiếp
            self.assertIn("không được mở trực tiếp", View.warnings[-1])
            c.open_attachment(3)                                           # không có trong ảnh
            self.assertIn("không có trong ảnh", View.warnings[-1])


class PumpTests(unittest.TestCase):
    """Vòng làm mới giao diện (~100 ms) phải sống sót khi một callback ném lỗi: nếu chết thì app đứng im
    hoặc biến mất mà không có traceback, kết quả phân tích không bao giờ hiện lên bảng."""

    class View:
        def __init__(self):
            self.logs, self.errors, self.progress = [], [], []

        def append_logs(self, lines): self.logs.extend(lines)
        def show_error(self, m): self.errors.append(m)
        def show_warning(self, m): pass
        def set_tasks(self, *a): pass
        def set_progress(self, p): self.progress.append(p)

    def test_a_failing_callback_does_not_stop_the_loop(self):
        from zalo_analyzer.app import controller as ctl

        v = self.View()
        c = ctl.AppController(v)
        c.events.put(lambda: 1 / 0)
        ran = []
        c.events.put(lambda: ran.append("ok"))
        c.pump()                     # không được ném lỗi ra ngoài
        c.pump()                     # lượt sau mới đẩy phần log đã gom
        self.assertEqual(ran, ["ok"])
        self.assertTrue(any("ZeroDivisionError" in line for line in v.logs))

    def test_open_case_reports_bad_file_instead_of_crashing(self):
        from zalo_analyzer.app import controller as ctl

        v = self.View()
        c = ctl.AppController(v)
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "khong_phai_case.sqlite"
            bad.write_text("không phải cơ sở dữ liệu", encoding="utf-8")
            c.open_case(str(bad))     # phải hiện hộp thoại lỗi, không ném ra ngoài
        self.assertTrue(v.errors)


class FilterLoopTests(unittest.TestCase):
    """Thanh hội thoại và bảng lọc lẫn nhau: mỗi sự kiện chọn phải dừng lại, không được lặp vô hạn.

    Lỗi cũ: select() của chương trình cũng làm Tk phát <<TreeviewSelect>>; xử lý như người dùng bấm thì
    xóa lọc -> truy vấn -> đồng bộ lại -> chọn lại -> sự kiện... Giao diện chạy 100% CPU vĩnh viễn ngay khi
    nạp xong kết quả phân tích (kết quả không bao giờ hiện lên bảng)."""

    def setUp(self):
        self.w = _import_widgets()

    def _sidebar(self):
        sb = self.w.ConversationSidebar.__new__(self.w.ConversationSidebar)
        calls = []
        sb.on_select = calls.append
        sb._programmatic, sb._expect = False, "__all__"

        class Tree:
            sel: tuple = ()

            def selection(self):
                return self.sel

        sb.tree = Tree()
        return sb, calls

    def test_event_from_programmatic_selection_is_ignored(self):
        sb, calls = self._sidebar()
        sb.tree.sel = ("__all__",)
        sb._on_tree_select()                      # do select() của chương trình phát ra
        self.assertEqual(calls, [])

    def test_user_selection_is_applied(self):
        sb, calls = self._sidebar()
        sb.tree.sel = ("c7",)
        sb._on_tree_select()
        self.assertEqual(calls, ["7"])
        self.assertIsNone(sb._expect)

    def test_mouse_click_counts_even_on_the_same_item(self):
        sb, calls = self._sidebar()
        sb._on_click()                            # chuột chạy trước lớp ttk đổi lựa chọn
        sb.tree.sel = ("__all__",)
        sb._on_tree_select()
        self.assertEqual(calls, [None])

    def _table(self, query):
        w = self.w
        t = w.ResultTable.__new__(w.ResultTable)

        class Var:
            def __init__(self, value):
                self.value = value

            def get(self):
                return self.value

            def set(self, value):
                self.value = value

        t.query_var, t.column_var, t.status_var = Var(""), Var(w.ALL_COLUMNS), Var(w.ALL_MESSAGES)
        t._suspend, t._after_id, t.page_index = False, None, 0
        t._keys, t.tz, t.query = ["content", "conversation_id"], 7.0, query
        t.store = types.SimpleNamespace(labels=lambda tz: ["Nội dung", "Mã hội thoại"])
        t._label_to_key = lambda label: None
        t._status_filter = lambda: None
        requests = []
        t._request = lambda: requests.append(1)
        return t, requests

    def test_clear_filter_when_already_clean_does_not_query(self):
        t, requests = self._table(self.w.Query())
        t.clear_filter()
        self.assertEqual(requests, [])            # không truy vấn lại -> không có vòng lặp sự kiện

    def test_clear_filter_drops_an_active_filter(self):
        t, requests = self._table(self.w.Query("abc", "content"))
        t.clear_filter()
        self.assertEqual(requests, [1])
        self.assertEqual(t.query.filter_key(), ("", None, False, None))

    def test_apply_same_filter_again_does_not_query(self):
        t, requests = self._table(self.w.Query("7", "conversation_id", True))
        t.apply_filter("7", "conversation_id", exact=True)
        self.assertEqual(requests, [])


if __name__ == "__main__":
    unittest.main()

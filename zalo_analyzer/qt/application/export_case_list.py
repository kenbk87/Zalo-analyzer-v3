"""Use case: xuất danh sách hồ sơ đang hiển thị ra CSV ở luồng nền."""
from __future__ import annotations

import csv
from pathlib import Path


class ExportCaseListUseCase:
    """Ghi các hồ sơ đang hiển thị (đã lọc/tìm kiếm) ra CSV."""

    HEADERS = ["Tên", "Nền tảng", "Tin nhắn", "Phục hồi", "Hội thoại", "Liên hệ",
               "Cuộc gọi", "Trạng thái", "Ưu tiên", "Nhãn", "Cập nhật", "Đường dẫn"]

    def __init__(self, runner=None) -> None:
        self._runner = runner

    @staticmethod
    def write(rows, path: str | Path) -> dict:
        target = Path(path)
        with open(target, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(ExportCaseListUseCase.HEADERS)
            for case in rows:
                writer.writerow([
                    case.display_name, case.platform, case.messages,
                    case.recovered, case.conversations, case.contacts,
                    case.calls, case.state_label, case.priority_label,
                    ", ".join(case.tags), case.updated_at,
                    str(case.case_path),
                ])
        return {"path": str(target), "count": len(rows)}

    def execute_async(self, rows, path: str | Path, listener) -> int:
        if self._runner is None:
            raise RuntimeError("ExportCaseListUseCase cần JobRunner để chạy nền")

        def work(rp) -> dict:
            rp.status("Đang xuất danh sách hồ sơ…")
            result = self.write(rows, path)
            rp.progress(100)
            return result

        return self._runner.task("Xuất danh sách hồ sơ", "export_list", work, listener)

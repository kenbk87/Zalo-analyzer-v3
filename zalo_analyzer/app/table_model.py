"""Mô hình bảng kết quả (lọc / sắp xếp / phân trang) - thuần pandas, không phụ thuộc Tkinter."""
from __future__ import annotations

import pandas as pd

ALL_COLUMNS = "(Tất cả cột)"


def _cell(v) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return ""
    return str(v)


class ResultModel:
    def __init__(self, df: pd.DataFrame):
        self.source = df
        self._view = df
        self.index_name = df.index.name or "STT"
        self.columns: list[str] = list(df.columns)
        self.sort_column: str | None = None
        self.ascending = True

    # -- thông tin -------------------------------------------------------------
    @property
    def total(self) -> int:
        return len(self.source)

    @property
    def count(self) -> int:
        return len(self._view)

    def page_count(self, size: int) -> int:
        return max(1, -(-self.count // size))

    # -- lọc / sắp xếp ----------------------------------------------------------
    def set_filter(self, text: str, column: str | None = None, exact: bool = False,
                   require_nonempty: str | None = None) -> None:
        """Lọc theo văn bản (tùy chọn: khớp chính xác / trong một cột) và/hoặc chỉ giữ dòng có `require_nonempty` khác rỗng."""
        text = (text or "").strip()
        mask = None
        if text:
            cols = [column] if column and column != ALL_COLUMNS else self.columns
            for c in cols:
                ser = self.source[c]
                m = ser.eq(text) if exact else ser.str.contains(text, case=False, regex=False, na=False)
                mask = m if mask is None else (mask | m)
        if require_nonempty and require_nonempty in self.source.columns:
            nonempty = self.source[require_nonempty].ne("")
            mask = nonempty if mask is None else (mask & nonempty)
        self._view = self.source if mask is None else self.source[mask]
        self._apply_sort()

    def set_sort(self, column: str | None, ascending: bool = True) -> None:
        self.sort_column, self.ascending = column, ascending
        self._apply_sort()

    def _apply_sort(self) -> None:
        col = self.sort_column
        if col is None:
            return
        if col == self.index_name:
            self._view = self._view.sort_index(ascending=self.ascending)
        else:
            self._view = self._view.sort_values(col, ascending=self.ascending, kind="stable")

    # -- dữ liệu hiển thị --------------------------------------------------------
    def page(self, number: int, size: int) -> list[tuple[int, tuple[str, ...]]]:
        """[(vị trí trong view, (STT, giá trị các cột...))] của một trang."""
        start = number * size
        chunk = self._view.iloc[start:start + size]
        idx = chunk.index.tolist()
        values = chunk.to_numpy(dtype=object)
        return [(start + i, (str(idx[i]), *[_cell(v) for v in values[i]])) for i in range(len(chunk))]

    def row(self, position: int) -> dict[str, str]:
        r = self._view.iloc[position]
        out = {self.index_name: str(self._view.index[position])}
        out.update({c: _cell(r[c]) for c in self.columns})
        return out

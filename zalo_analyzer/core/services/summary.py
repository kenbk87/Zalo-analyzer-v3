"""Thống kê tổng quan theo hội thoại."""
from __future__ import annotations

import pandas as pd

from zalo_analyzer.config.constants import COLUMN_LABELS

SUMMARY_COLUMNS = ["ID hội thoại", "Tên hội thoại", "Số tin nhắn", "Tin đầu tiên", "Tin cuối cùng"]


def time_column(df: pd.DataFrame) -> str | None:
    return next((c for c in df.columns if c.startswith(COLUMN_LABELS["time"])), None)


def conversation_summary(df: pd.DataFrame) -> pd.DataFrame:
    tcol = time_column(df)
    if df.empty or tcol is None:
        return pd.DataFrame(columns=SUMMARY_COLUMNS)
    tmp = pd.DataFrame({
        "id": df[COLUMN_LABELS["conversation_id"]].to_numpy(),
        "name": df[COLUMN_LABELS["conversation_name"]].to_numpy(),
        "t": df[tcol].where(df[tcol] != "").to_numpy(),
    })
    out = tmp.groupby(["id", "name"], sort=False).agg(
        n=("t", "size"), first=("t", "min"), last=("t", "max")).reset_index()
    out = out.sort_values("n", ascending=False, kind="stable")
    out.columns = SUMMARY_COLUMNS
    return out.fillna("").reset_index(drop=True)

"""Chuyển dữ liệu chuẩn hóa sang DataFrame để hiển thị/xuất (chỉ ở lớp trình bày).

Thời gian được định dạng theo kiểu vector hóa của pandas (nhanh gấp nhiều lần vòng lặp từng dòng).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from zalo_analyzer.config.constants import COLUMN_LABELS, DEFAULT_TZ_HOURS, OPTIONAL_COLUMNS
from zalo_analyzer.core.models import ParseResult
from zalo_analyzer.core.services.attachments import direction_of, resolve_attachment
from zalo_analyzer.core.timeutil import format_tz


def time_label(tz_hours: float) -> str:
    return f"{COLUMN_LABELS['time']} ({format_tz(tz_hours)})"


def format_times(ts_ms: np.ndarray, tz_hours: float) -> np.ndarray:
    """Mili-giây UTC (NaN = không có) -> chuỗi 'YYYY-MM-DD HH:MM:SS' theo múi giờ. Vector hóa bằng numpy
    (nhanh hơn Series.dt.strftime của pandas khoảng 20 lần)."""
    if len(ts_ms) == 0:
        return np.array([], dtype=object)
    valid = ~np.isnan(ts_ms)
    shifted = np.where(valid, ts_ms + tz_hours * 3_600_000, 0).astype("int64")
    text = np.datetime_as_string(shifted.astype("datetime64[ms]"), unit="s")
    text = np.char.replace(text, "T", " ")
    return np.where(valid, text, "").astype(object)


def _ids(values: list) -> list[str]:
    return ["" if v is None else str(v) for v in values]


def build_dataframe(result: ParseResult, tz_hours: float = DEFAULT_TZ_HOURS) -> pd.DataFrame:
    msgs = result.messages
    ts = np.array([np.nan if m.timestamp_ms is None else m.timestamp_ms for m in msgs], dtype="float64")
    # Sắp xếp ổn định theo thời gian; tin nhắn không có thời gian (NaN) xếp cuối
    order = np.argsort(ts, kind="stable")
    msgs = [msgs[i] for i in order]
    ts = ts[order]

    contacts = result.contacts
    have_sources = bool(result.attachments)
    senders = [m.sender_id for m in msgs]
    convs = [m.conversation_id for m in msgs]
    receivers = [m.receiver_id for m in msgs]

    df = pd.DataFrame({
        "sender_id": _ids(senders),
        "sender_name": [contacts.get(i, "") if i is not None else "" for i in senders],
        "conversation_id": _ids(convs),
        "conversation_name": [contacts.get(i, "") if i is not None else "" for i in convs],
        "receiver_name": [contacts.get(i, "") if i is not None else "" for i in receivers],
        "time": format_times(ts, tz_hours),
        "content": [m.content for m in msgs],
        "local_path": [m.local_path for m in msgs],
        "binnet": [m.binnet for m in msgs],
        "metadata": [m.metadata for m in msgs],
        "status": [m.status for m in msgs],
        "note": [m.note for m in msgs],
        "direction": [direction_of(m) for m in msgs],
        "attachment": [resolve_attachment(m.local_path, result.attachment_files, have_sources)[0] for m in msgs],
        "origin": [m.origin for m in msgs],
        "source": [m.source_file for m in msgs],
    }, columns=list(COLUMN_LABELS))

    df = df.drop(columns=[c for c in OPTIONAL_COLUMNS if df[c].eq("").all()])
    df = df.rename(columns=dict(COLUMN_LABELS, time=time_label(tz_hours)))
    df.index = pd.RangeIndex(1, len(df) + 1, name="STT")
    return df

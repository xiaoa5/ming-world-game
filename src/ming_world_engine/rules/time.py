"""Time helpers for event-rule windows."""

from __future__ import annotations

from typing import Protocol


class TimeWindowLike(Protocol):
    start_year: int | None
    start_month: int | None
    end_year: int | None
    end_month: int | None


def month_index_to_year_month(
    month_index: int,
    start_year: int = 1627,
    start_month: int = 10,
) -> tuple[int, int]:
    """Convert a zero-based sketch month index into an absolute year/month."""

    if month_index < 0:
        raise ValueError("month_index must be >= 0")
    if not 1 <= start_month <= 12:
        raise ValueError("start_month must be between 1 and 12")

    month_zero = (start_month - 1) + month_index
    return start_year + month_zero // 12, month_zero % 12 + 1


def is_time_window_open(
    month_index: int,
    window: TimeWindowLike | None,
    start_year: int = 1627,
    start_month: int = 10,
) -> bool:
    """Return whether the absolute date for ``month_index`` is inside ``window``."""

    if window is None:
        return True

    year, month = month_index_to_year_month(month_index, start_year, start_month)
    current = year * 12 + month

    if window.start_year is not None:
        start = window.start_year * 12 + (window.start_month or 1)
        if current < start:
            return False

    if window.end_year is not None:
        end = window.end_year * 12 + (window.end_month or 12)
        if current > end:
            return False

    return True

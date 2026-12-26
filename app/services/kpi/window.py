"""KPI 判定窗口：取最近两天，并保证至少包含 8 个周期。"""

from __future__ import annotations

from datetime import timedelta

from app.services.kpi.reader import UnitRow

WINDOW_DAYS = 2
MINIMUM_PERIODS = 8


def select_window(rows: list[UnitRow], period_minutes: int) -> list[UnitRow]:
    """选择最新时间往回两天的行；不足 8 周期时往前补满可用行。"""
    ordered = sorted((row for row in rows if row.start_at is not None), key=lambda row: (row.start_at, row.start_time))
    if not ordered:
        return []
    latest = ordered[-1].start_at
    # “最近两天”按最新周期回推 48 小时后的首个周期开始；避免 48 小时边界多包含一个周期。
    lower = latest - timedelta(days=WINDOW_DAYS)
    window = [row for row in ordered if row.start_at > lower]
    if len(window) < MINIMUM_PERIODS:
        window = ordered[-min(MINIMUM_PERIODS, len(ordered)) :]
    return window


__all__ = ["WINDOW_DAYS", "MINIMUM_PERIODS", "select_window"]

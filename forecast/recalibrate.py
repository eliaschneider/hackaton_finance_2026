"""Owner: Person A.

Daily recalibration of the 80% range. For delivery day D the two half-widths (q50 - q10 and
q90 - q50) are rescaled so that, over the trailing window of days whose outcome is known at
11:00 ET on D-1 (days D-lag-window+1 .. D-lag, lag = 2), 10% of outcomes would have fallen below
q10 and 10% above q90. The median is not moved. Days with too little history keep their widths.

This uses only past outcomes of the same model, so it is leak-free, and it lets the range widen
within days when the model starts missing (a storm) instead of staying fixed at training-time widths.
"""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from contracts.schemas import MARKET_TZ, ForecastRow

ET = ZoneInfo(MARKET_TZ)
WINDOW_DAYS = 28
LAG_DAYS = 2
MIN_DAYS = 7
CLIP = (0.5, 5.0)


def _day(r: ForecastRow) -> date:
    return r.hour.astimezone(ET).date()


def multipliers(history: list[ForecastRow]) -> tuple[float, float]:
    """(lower, upper) width multipliers that would have put 10% of `history` outside each side."""
    lo, hi = [], []
    for r in history:
        if r.actual is None:
            continue
        w_lo, w_hi = r.q50 - r.q10, r.q90 - r.q50
        if w_lo > 0:
            lo.append((r.q50 - r.actual) / w_lo)
        if w_hi > 0:
            hi.append((r.actual - r.q50) / w_hi)
    if not lo or not hi:
        return 1.0, 1.0
    m_lo, m_hi = float(np.quantile(lo, 0.9)), float(np.quantile(hi, 0.9))
    return float(np.clip(m_lo, *CLIP)), float(np.clip(m_hi, *CLIP))


def recalibrate(
    rows: list[ForecastRow], window: int = WINDOW_DAYS, lag: int = LAG_DAYS, min_days: int = MIN_DAYS
) -> tuple[list[ForecastRow], dict[date, tuple[float, float]]]:
    """Rescale each day's range from the base rows of earlier days. Returns the new rows and the
    multipliers used per day. Multipliers are always fitted on the BASE rows, so they do not compound."""
    by_day: dict[date, list[ForecastRow]] = {}
    for r in rows:
        by_day.setdefault(_day(r), []).append(r)
    out: list[ForecastRow] = []
    used: dict[date, tuple[float, float]] = {}
    for d in sorted(by_day):
        last = d - timedelta(days=lag)
        hist_days = [x for x in by_day if last - timedelta(days=window - 1) <= x <= last]
        m = (1.0, 1.0)
        if len(hist_days) >= min_days:
            m = multipliers([r for x in hist_days for r in by_day[x]])
        used[d] = m
        for r in by_day[d]:
            out.append(dataclasses.replace(r, q10=r.q50 - m[0] * (r.q50 - r.q10), q90=r.q50 + m[1] * (r.q90 - r.q50)))
    return sorted(out, key=lambda r: r.hour), used

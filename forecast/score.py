"""Owner: Person A.

Scores for ForecastRows: per-day sums (DayScore, read by governor.tiers), pinball loss, and the
BacktestResult summary (coverage, MAPE vs PJM's MAPE, skill vs PJM).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from zoneinfo import ZoneInfo

import numpy as np

from contracts.schemas import BacktestResult, ForecastRow
from governor.types import DayScore

ET = ZoneInfo("America/New_York")
SIGMA_DIVISOR = 2.56  # q90 - q10 of a normal is 2.56 sigma


def _scored(rows: list[ForecastRow]) -> list[ForecastRow]:
    return [r for r in rows if r.actual is not None]


def _day(r: ForecastRow) -> date:
    return r.hour.astimezone(ET).date()


def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


def day_scores(rows: list[ForecastRow], min_ratio: float = 1.0) -> list[DayScore]:
    """One DayScore per delivery day (ET date of hour), hours with an actual only, sorted by day."""
    by_day: dict[date, list[ForecastRow]] = defaultdict(list)
    for r in _scored(rows):
        by_day[_day(r)].append(r)
    out = []
    for d in sorted(by_day):
        rs = by_day[d]
        sign_n = sign_hits = 0
        for r in rs:
            s = (r.q90 - r.q10) / SIGMA_DIVISOR
            if s > 0 and abs(r.q50 - r.pjm_forecast) / s >= min_ratio:
                sign_n += 1
                sign_hits += _sign(r.q50 - r.pjm_forecast) == _sign(r.actual - r.pjm_forecast)
        out.append(DayScore(
            day=d, n_hours=len(rs),
            n_inside=sum(r.q10 <= r.actual <= r.q90 for r in rs),
            abs_err_ours=float(sum(abs(r.actual - r.q50) for r in rs)),
            abs_err_pjm=float(sum(abs(r.actual - r.pjm_forecast) for r in rs)),
            sign_hits=int(sign_hits), sign_n=sign_n,
        ))
    return out


def pinball(rows: list[ForecastRow]) -> float:
    """Mean pinball loss (MW) over q10, q50, q90 and all hours with an actual."""
    losses = []
    for r in _scored(rows):
        for a, q in ((0.1, r.q10), (0.5, r.q50), (0.9, r.q90)):
            u = r.actual - q
            losses.append(max(a * u, (a - 1) * u))
    return float(np.mean(losses)) if losses else float("nan")


def backtest_result(rows: list[ForecastRow], model_id: str) -> BacktestResult:
    rs = _scored(rows)
    if not rs:
        raise ValueError("no rows with actuals to score")
    y = np.array([r.actual for r in rs])
    q10 = np.array([r.q10 for r in rs])
    q50 = np.array([r.q50 for r in rs])
    q90 = np.array([r.q90 for r in rs])
    pjm = np.array([r.pjm_forecast for r in rs])
    mae_ours, mae_pjm = np.mean(np.abs(y - q50)), np.mean(np.abs(y - pjm))
    return BacktestResult(
        model_id=model_id,
        pinball_loss=pinball(rs),
        coverage_80=float(np.mean((q10 <= y) & (y <= q90))),
        mape=float(np.mean(np.abs(y - q50) / np.abs(y))),
        pjm_mape=float(np.mean(np.abs(y - pjm) / np.abs(y))),
        skill_vs_pjm=float(1 - mae_ours / mae_pjm) if mae_pjm > 0 else 0.0,
        n_days=len({_day(r) for r in rs}),
    )

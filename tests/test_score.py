"""Hand-computed scores on four rows."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from contracts.schemas import ForecastRow
from forecast.score import backtest_result, day_scores, pinball

ET = ZoneInfo("America/New_York")


def _row(day: int, hour: int, q10: float, q50: float, q90: float, pjm: float, actual: float | None) -> ForecastRow:
    h = datetime(2026, 1, day, hour, tzinfo=ET)
    made = datetime(2026, 1, day, 10, 45, tzinfo=ET) - timedelta(days=1)
    return ForecastRow(h, made, q10, q50, q90, pjm, actual, "t")


# s = (q90 - q10) / 2.56
ROWS = [
    _row(5, 0, 74.4, 100, 125.6, 90, 105),   # s=20, d=10 -> ratio 0.5 (no signal); inside
    _row(5, 1, 74.4, 100, 125.6, 70, 80),    # s=20, d=30 -> ratio 1.5; sign + / +: hit; inside
    _row(5, 23, 97.44, 100, 102.56, 110, 120),  # s=2, d=-10 -> ratio 5; sign - vs +: miss; outside
    _row(6, 0, 100, 100, 100, 100, 90),      # s=0: no signal; outside
    _row(6, 1, 0, 1, 2, 1, None),            # no actual: skipped
]


def test_day_scores() -> None:
    d5, d6 = day_scores(ROWS)
    assert d5.day == date(2026, 1, 5) and d6.day == date(2026, 1, 6)
    assert (d5.n_hours, d5.n_inside, d5.sign_n, d5.sign_hits) == (3, 2, 2, 1)
    assert d5.abs_err_ours == pytest.approx(5 + 20 + 20)
    assert d5.abs_err_pjm == pytest.approx(35)
    assert (d6.n_hours, d6.n_inside, d6.sign_n, d6.sign_hits) == (1, 0, 0, 0)
    assert d6.abs_err_ours == pytest.approx(10)


def test_pinball() -> None:
    rows = [_row(5, 0, 80, 100, 120, 100, 110)]
    # q10: 0.1*30=3; q50: 0.5*10=5; q90: (0.9-1)*(-10)=1 -> mean 3
    assert pinball(rows) == pytest.approx(3.0)


def test_backtest_result() -> None:
    res = backtest_result(ROWS, "t")
    assert res.coverage_80 == pytest.approx(2 / 4)
    assert res.skill_vs_pjm == pytest.approx(1 - (55 / 4) / (45 / 4))
    assert res.mape == pytest.approx((5 / 105 + 20 / 80 + 20 / 120 + 10 / 90) / 4)
    assert res.n_days == 2

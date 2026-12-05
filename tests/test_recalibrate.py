"""Person A: daily recalibration of the range is leak-free and moves coverage toward 80%."""
import dataclasses
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np

from contracts.schemas import ForecastRow
from forecast.recalibrate import multipliers, recalibrate

ET = ZoneInfo("America/New_York")


def rows(days=40, sigma=2000.0, width=1000.0, seed=0):
    """Median is right, but the range is far too narrow for the real noise."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(days * 24):
        hour = datetime(2026, 1, 1, tzinfo=ET) + timedelta(hours=i)
        made = (hour - timedelta(days=1)).replace(hour=10, minute=45)
        out.append(ForecastRow(hour, made, 100_000 - width, 100_000, 100_000 + width, 100_000, 100_000 + rng.normal(0, sigma), "m"))
    return out


def coverage(rs):
    return float(np.mean([r.q10 <= r.actual <= r.q90 for r in rs]))


def test_multipliers_hand_computed():
    base = rows(days=1)[:10]
    hist = [dataclasses.replace(r, actual=100_000 + 300 * i) for i, r in enumerate(base)]   # 0 .. 2700 above the median
    lo, hi = multipliers(hist)
    assert abs(hi - np.quantile([0.3 * i for i in range(10)], 0.9)) < 1e-9
    assert lo == 0.5                                                                         # never below: clipped at the floor


def test_recalibration_restores_coverage_after_warmup():
    base = rows()
    new, used = recalibrate(base)
    late = [r for r in new if r.hour.date() >= datetime(2026, 1, 15).date()]
    assert coverage(base) < 0.5 and 0.72 <= coverage(late) <= 0.88
    first = min(used)
    assert used[first] == (1.0, 1.0)                                                         # no history yet: widths untouched
    assert all(a.q50 == b.q50 for a, b in zip(sorted(base, key=lambda r: r.hour), new))      # the median never moves


def test_day_d_ignores_outcomes_from_the_day_before_delivery_onward():
    base = rows()
    d = datetime(2026, 1, 30).date()
    changed = [dataclasses.replace(r, actual=0.0) if r.hour.date() >= d - timedelta(days=1) else r for r in base]
    pick = lambda rs: [(r.q10, r.q90) for r in rs if r.hour.date() == d]
    assert pick(recalibrate(base)[0]) == pick(recalibrate(changed)[0])

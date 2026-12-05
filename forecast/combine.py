"""Owner: Person A.

Score and trade against PJM's own forecast (pjm_real) where we have it, and combine with it.

Our LightGBM model is trained on the EIA forecast series, which covers the training years. PJM's
own forecast history is only on hand from December 2025. So for those days:
- the benchmark in each ForecastRow becomes pjm_real (the run PJM issued at 09:45 ET the day before);
- our median becomes the equal-weight average of the model's median and pjm_real. Equal weight is
  the standard choice when there is no history to fit a weight on; it is not tuned to the results;
- the range keeps the model's widths around the new median (daily recalibration then adjusts them).
"""

from __future__ import annotations

import dataclasses
from datetime import datetime

import pandas as pd

from contracts.schemas import ForecastRow

WEIGHT = 0.5  # share of our model in the median; the rest is PJM's own forecast


def pjm_real_by_hour(hourly: pd.DataFrame) -> dict[datetime, float]:
    """UTC-naive hour -> PJM's own forecast, for hours where the hourly table has one."""
    if "pjm_real" not in hourly.columns:
        return {}
    h = hourly.dropna(subset=["pjm_real"])
    keys = pd.to_datetime(h["hour"], utc=True).dt.tz_localize(None)
    return dict(zip(keys.dt.to_pydatetime(), h["pjm_real"].astype(float)))


def _key(r: ForecastRow) -> datetime:
    return pd.Timestamp(r.hour).tz_convert("UTC").tz_localize(None).to_pydatetime()


def with_pjm_benchmark(rows: list[ForecastRow], pjm_real: dict[datetime, float], weight: float = WEIGHT) -> list[ForecastRow]:
    """Rows for hours that have PJM's own forecast, re-based on it. Other hours are dropped."""
    out = []
    for r in rows:
        real = pjm_real.get(_key(r))
        if real is None:
            continue
        q50 = real + weight * (r.q50 - real)
        shift = q50 - r.q50
        out.append(dataclasses.replace(r, q10=r.q10 + shift, q50=q50, q90=r.q90 + shift, pjm_forecast=real))
    return out

"""Owner: Person A.

Challenger "pjm-band-v1": PJM's forecast with error bars. q50 = pjm_forecast + median training error
for that hour of day; q10 / q90 from the 10th / 90th percentile of training error for that hour.
The honest baseline (TEAM-PLAN fix 17). Same fit / predict signatures as forecast.champion.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from contracts.schemas import ForecastRow
from forecast.champion import quantiles_to_rows, select_days

MODEL_ID = "pjm-band-v1"


@dataclass
class BandModel:
    table: pd.DataFrame  # index hour_of_day 0..23, columns q10, q50, q90 (error, MW)
    model_id: str = MODEL_ID


def fit(features: pd.DataFrame, train_end: date, calib_days: int = 28, n_estimators: int = 0) -> BandModel:
    """calib_days and n_estimators are accepted for signature parity and ignored."""
    train = features[(features["day"] <= train_end) & features["err"].notna()]
    g = train.groupby("hour_of_day")["err"]
    table = pd.DataFrame({"q10": g.quantile(0.1), "q50": g.quantile(0.5), "q90": g.quantile(0.9)})
    overall = train["err"].quantile([0.1, 0.5, 0.9]).to_numpy()
    table = table.reindex(range(24))
    for i, c in enumerate(("q10", "q50", "q90")):
        table[c] = table[c].fillna(overall[i])
    return BandModel(table)


def predict(model: BandModel, features: pd.DataFrame, start: date, end: date, actuals: bool = True) -> list[ForecastRow]:
    sel = select_days(features, start, end)
    if sel.empty:
        return []
    e = model.table.loc[sel["hour_of_day"].astype(int)].to_numpy()
    q = sel["pjm_forecast"].to_numpy()[:, None] + e
    return quantiles_to_rows(sel, np.asarray(q, dtype=float), model.model_id, actuals)

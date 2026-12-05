"""No leakage: features for delivery day D must not move when anything known only from D-1 on changes."""

from __future__ import annotations

from datetime import time, timedelta

import pandas as pd

from forecast import challenger, champion
from forecast.features import FEATURES, build_features
from tests.test_forecast import synthetic_hourly

TZ = "America/New_York"


def _day_features(hourly: pd.DataFrame, d) -> pd.DataFrame:
    f = build_features(hourly)
    return f.loc[f["day"] == d, ["hour"] + FEATURES].reset_index(drop=True)


def test_features_ignore_actuals_from_d_minus_1() -> None:
    hourly = synthetic_hourly(gaps=False)
    days = sorted(pd.to_datetime(hourly["hour"]).dt.tz_convert(TZ).dt.date.unique())
    for d in (days[30], days[90]):
        before = _day_features(hourly, d)
        bad = hourly.copy()
        cutoff = pd.Timestamp(d - timedelta(days=1)).tz_localize(TZ)
        late = bad["hour"] >= cutoff
        bad.loc[late, "load_mw"] = 9e9
        bad.loc[late, "da_lmp"] = -9e9
        bad.loc[late, "rt_lmp"] = 9e9
        after = _day_features(bad, d)
        assert len(before) == 24
        pd.testing.assert_frame_equal(before, after)


def test_made_at_before_cutoff() -> None:
    feats = build_features(synthetic_hourly())
    days = sorted(feats["day"].unique())
    for mod in (champion, challenger):
        model = mod.fit(feats, days[-11], n_estimators=30)
        rows = mod.predict(model, feats, days[-10], days[-1])
        assert rows
        for r in rows:
            hour = r.hour.astimezone(champion.ET)
            made = r.made_at.astimezone(champion.ET)
            assert made.date() == hour.date() - timedelta(days=1)
            assert made.time() < time(11, 0)

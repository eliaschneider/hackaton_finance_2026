"""Forecast models on a synthetic hourly table (the real data is pulled separately)."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from contracts.schemas import BacktestResult
from forecast import backtest, challenger, champion
from forecast.features import FEATURES, build_features
from forecast.score import backtest_result

CITIES = ["philadelphia", "washington", "baltimore", "richmond", "pittsburgh", "columbus", "chicago"]
N_TREES = 60


def synthetic_hourly(days: int = 120, start: str = "2025-10-01", seed: int = 2, gaps: bool = True) -> pd.DataFrame:
    """Hourly table shaped like data.loaders.load_all. load = pjm + error that depends on temperature
    and on recent errors, plus noise. A few missing hours and NaNs, like real data."""
    rng = np.random.default_rng(seed)
    hour = pd.date_range(start, periods=days * 24, freq="h", tz="America/New_York")
    n = len(hour)
    h = hour.hour.to_numpy()
    t = np.arange(n)
    temp_mean = 45 + 12 * np.sin(2 * np.pi * t / (24 * 9)) + 8 * np.sin(2 * np.pi * (h - 9) / 24) + rng.normal(0, 2, n)
    temps = {f"temp_{c}": temp_mean + rng.normal(0, 2, n) for c in CITIES}
    pjm = 90_000 + 15_000 * np.sin(2 * np.pi * (h - 6) / 24) + 400 * np.maximum(65 - temp_mean, 0)
    pjm = pjm - 5_000 * (hour.dayofweek.to_numpy() >= 5)
    ar = np.zeros(n)
    shocks = rng.normal(0, 600, n)
    for i in range(1, n):
        ar[i] = 0.97 * ar[i - 1] + shocks[i] * 0.25
    err = 120 * np.maximum(45 - temp_mean, 0) + ar + rng.normal(0, 700, n)
    load = pjm + err
    df = pd.DataFrame({
        "hour": hour, "load_mw": load, "pjm_forecast": pjm,
        "pjm_published_at": hour.floor("D") - pd.Timedelta(hours=14),
        "da_lmp": 40 + rng.normal(0, 5, n), "rt_lmp": 40 + rng.normal(0, 10, n),
        **temps, "temp_mean": temp_mean,
    })
    if gaps:
        drop = rng.choice(n, size=n // 100, replace=False)
        df = df.drop(index=drop)
        df.loc[df.sample(frac=0.01, random_state=seed).index, "temp_chicago"] = np.nan
        df.loc[df.sample(frac=0.005, random_state=seed + 1).index, "load_mw"] = np.nan
    return df.reset_index(drop=True)


@pytest.fixture(scope="module")
def feats() -> pd.DataFrame:
    return build_features(synthetic_hourly())


def test_features_shape(feats: pd.DataFrame) -> None:
    assert set(FEATURES) <= set(feats.columns)
    assert {"hour", "day", "err"} <= set(feats.columns)
    assert feats["hour"].is_monotonic_increasing


@pytest.mark.parametrize("mod", [champion, challenger])
def test_fit_predict_rows(feats: pd.DataFrame, mod) -> None:
    days = sorted(feats["day"].unique())
    train_end, start, end = days[-15], days[-14], days[-1]
    model = mod.fit(feats, train_end, n_estimators=N_TREES)
    rows = mod.predict(model, feats, start, end)
    per_day = Counter(r.hour.date() for r in rows)
    full = [d for d in per_day if len(feats[feats["day"] == d]) == 24]
    assert full and all(per_day[d] == 24 for d in full)
    assert all(r.q10 <= r.q50 <= r.q90 for r in rows)
    assert {r.model_id for r in rows} == {mod.MODEL_ID}
    assert champion.frame_to_rows(champion.rows_to_frame(rows)) == rows


def test_champion_calibrated_coverage(feats: pd.DataFrame) -> None:
    days = sorted(feats["day"].unique())
    start = days[-30]
    model = champion.fit(feats, start - timedelta(days=1), n_estimators=N_TREES)
    rows = champion.predict(model, feats, start, days[-1])
    res = backtest_result(rows, champion.MODEL_ID)
    print(res, model.mult_lo, model.mult_hi)
    assert 0.65 <= res.coverage_80 <= 0.95
    assert model.mult_lo != 1.0 or model.mult_hi != 1.0  # calibration ran


def test_predict_without_actuals(feats: pd.DataFrame) -> None:
    days = sorted(feats["day"].unique())
    model = challenger.fit(feats, days[-3])
    rows = challenger.predict(model, feats, days[-2], days[-1], actuals=False)
    assert rows and all(r.actual is None for r in rows)


@pytest.mark.parametrize("name", ["lgbm", "pjm-band"])
def test_backtest_cli(tmp_path, name: str) -> None:
    data = tmp_path / "hourly.parquet"
    synthetic_hourly().to_parquet(data)
    out = tmp_path / "results.json"
    backtest.main(["--model", name, "--data", str(data), "--out", str(out), "--n-estimators", str(N_TREES)])
    res = BacktestResult.read(out)
    assert res.n_days == 62
    assert 0 <= res.coverage_80 <= 1


def test_backtest_cli_too_little_data(tmp_path) -> None:
    data = tmp_path / "hourly.parquet"
    synthetic_hourly(days=20).to_parquet(data)
    with pytest.raises(SystemExit, match="too little data"):
        backtest.main(["--model", "pjm-band", "--data", str(data), "--out", str(tmp_path / "r.json")])

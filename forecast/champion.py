"""Owner: Person A.

Champion "lgbm-v1": LightGBM quantile regression (q10/q50/q90) on PJM's error (load - pjm_forecast),
with conformal-style width scaling from a held-out calibration window. Produces ForecastRow.

python -m forecast.champion --data PATH --train-end 2025-11-30 --start 2025-12-01 --end 2026-01-30 \
    --out out/forecasts_lgbm-v1.parquet
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import lightgbm as lgb
import numpy as np
import pandas as pd

from contracts.schemas import ForecastRow
from forecast.features import FEATURES, build_features

MODEL_ID = "lgbm-v1"
ALPHAS = (0.1, 0.5, 0.9)
ET = ZoneInfo("America/New_York")
MIN_CALIB_TRAIN_DAYS = 45
ROW_FIELDS = ["hour", "made_at", "q10", "q50", "q90", "pjm_forecast", "actual", "model_id"]


@dataclass
class Model:
    boosters: dict[float, lgb.LGBMRegressor]
    mult_lo: float = 1.0
    mult_hi: float = 1.0
    model_id: str = MODEL_ID
    meta: dict = field(default_factory=dict)


def _train(features: pd.DataFrame, n_estimators: int) -> dict[float, lgb.LGBMRegressor]:
    df = features.dropna(subset=["err"])
    out = {}
    for a in ALPHAS:
        m = lgb.LGBMRegressor(
            objective="quantile", alpha=a, n_estimators=n_estimators, learning_rate=0.05,
            num_leaves=31, min_child_samples=40, random_state=0, deterministic=True, verbose=-1,
        )
        out[a] = m.fit(df[FEATURES], df["err"])
    return out


def _raw_quantiles(boosters: dict[float, lgb.LGBMRegressor], X: pd.DataFrame) -> np.ndarray:
    """Predicted error quantiles, shape (n, 3), sorted along each row."""
    return np.sort(np.column_stack([boosters[a].predict(X[FEATURES]) for a in ALPHAS]), axis=1)


def _multipliers(raw: np.ndarray, err: np.ndarray) -> tuple[float, float]:
    """Width multipliers so ~10% of outcomes fall below q10 and ~10% above q90."""
    lo_w = np.maximum(raw[:, 1] - raw[:, 0], 1e-6)
    hi_w = np.maximum(raw[:, 2] - raw[:, 1], 1e-6)
    m_lo = float(np.quantile((raw[:, 1] - err) / lo_w, 0.9))
    m_hi = float(np.quantile((err - raw[:, 1]) / hi_w, 0.9))
    return float(np.clip(m_lo, 0.5, 5.0)), float(np.clip(m_hi, 0.5, 5.0))


def fit(features: pd.DataFrame, train_end: date, calib_days: int = 28, n_estimators: int = 300) -> Model:
    """Train on days <= train_end - calib_days, calibrate widths on the last calib_days, refit on all."""
    train = features[(features["day"] <= train_end) & features["err"].notna()]
    m_lo = m_hi = 1.0
    cut = train_end - timedelta(days=calib_days)
    first = train[train["day"] <= cut]
    if calib_days > 0 and first["day"].nunique() >= MIN_CALIB_TRAIN_DAYS:
        held = train[train["day"] > cut]
        if len(held):
            raw = _raw_quantiles(_train(first, n_estimators), held)
            m_lo, m_hi = _multipliers(raw, held["err"].to_numpy())
    return Model(_train(train, n_estimators), m_lo, m_hi, meta={"train_end": train_end.isoformat()})


def made_at_for(day: date) -> datetime:
    """10:45 ET on the day before delivery."""
    return datetime.combine(day - timedelta(days=1), time(10, 45), tzinfo=ET)


def quantiles_to_rows(sel: pd.DataFrame, q: np.ndarray, model_id: str, actuals: bool) -> list[ForecastRow]:
    """q: (n, 3) load quantiles (MW) aligned with sel's rows; sorted here."""
    q = np.sort(q, axis=1)
    rows = []
    for (_, r), (q10, q50, q90) in zip(sel.iterrows(), q):
        act = r["load_mw"] if actuals and pd.notna(r["load_mw"]) else None
        rows.append(ForecastRow(
            hour=r["hour"].to_pydatetime(), made_at=made_at_for(r["day"]),
            q10=float(q10), q50=float(q50), q90=float(q90), pjm_forecast=float(r["pjm_forecast"]),
            actual=None if act is None else float(act), model_id=model_id,
        ))
    return rows


def select_days(features: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    return features[(features["day"] >= start) & (features["day"] <= end)]


def predict(model: Model, features: pd.DataFrame, start: date, end: date, actuals: bool = True) -> list[ForecastRow]:
    """ForecastRows for every hour of days start..end (inclusive) present in features."""
    sel = select_days(features, start, end)
    if sel.empty:
        return []
    raw = _raw_quantiles(model.boosters, sel)
    mid = raw[:, 1]
    lo = mid - model.mult_lo * (mid - raw[:, 0])
    hi = mid + model.mult_hi * (raw[:, 2] - mid)
    pjm = sel["pjm_forecast"].to_numpy()
    q = np.column_stack([pjm + lo, pjm + mid, pjm + hi])
    return quantiles_to_rows(sel, q, model.model_id, actuals)


def rows_to_frame(rows: list[ForecastRow]) -> pd.DataFrame:
    """ForecastRows as a DataFrame with tz-aware timestamps (parquet-friendly)."""
    df = pd.DataFrame([{f: getattr(r, f) for f in ROW_FIELDS} for r in rows], columns=ROW_FIELDS)
    for c in ("hour", "made_at"):
        df[c] = pd.to_datetime(df[c], utc=True).dt.tz_convert(ET)
    df["actual"] = df["actual"].astype(float)
    return df


def frame_to_rows(df: pd.DataFrame) -> list[ForecastRow]:
    rows = []
    for r in df.to_dict("records"):
        act = r["actual"]
        rows.append(ForecastRow(
            hour=pd.Timestamp(r["hour"]).to_pydatetime(), made_at=pd.Timestamp(r["made_at"]).to_pydatetime(),
            q10=float(r["q10"]), q50=float(r["q50"]), q90=float(r["q90"]),
            pjm_forecast=float(r["pjm_forecast"]),
            actual=None if act is None or pd.isna(act) else float(act), model_id=str(r["model_id"]),
        ))
    return rows


def read_hourly(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    return pd.read_csv(p, parse_dates=["hour"]) if p.suffix == ".csv" else pd.read_parquet(p)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Fit lgbm-v1 and write forecast rows.")
    ap.add_argument("--data", required=True)
    ap.add_argument("--train-end", required=True, type=date.fromisoformat)
    ap.add_argument("--start", required=True, type=date.fromisoformat)
    ap.add_argument("--end", required=True, type=date.fromisoformat)
    ap.add_argument("--out", default=f"out/forecasts_{MODEL_ID}.parquet")
    ap.add_argument("--static", action="store_true", help="skip the daily recalibration of the range")
    a = ap.parse_args(argv)
    feats = build_features(read_hourly(a.data))
    model = fit(feats, a.train_end)
    rows = predict(model, feats, a.start, a.end)
    from forecast.combine import pjm_real_by_hour, with_pjm_benchmark

    real = pjm_real_by_hour(read_hourly(a.data))
    if real:
        rows = with_pjm_benchmark(rows, real)
    note = ""
    if not a.static:
        from forecast.recalibrate import recalibrate

        rows, used = recalibrate(rows)
        lo, hi = zip(*used.values())
        note = f"; daily recalibration x{min(lo):.2f}..{max(lo):.2f} below, x{min(hi):.2f}..{max(hi):.2f} above"
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    rows_to_frame(rows).to_parquet(a.out, index=False)
    print(f"{MODEL_ID}: {len(rows)} rows, training widths x{model.mult_lo:.2f}/x{model.mult_hi:.2f}{note} -> {a.out}")


if __name__ == "__main__":
    main()

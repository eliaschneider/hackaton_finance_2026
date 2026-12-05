"""Owner: Person A.

Features for the forecast of delivery day D, made at 10:45 ET on D-1 (no leakage):
- pjm_forecast and temp_* for day D's hours (forecasts issued before the cutoff; the loader ensures it),
- calendar features,
- actual load (and so PJM's error) only from days <= D-2.
load_mw, da_lmp and rt_lmp from D-1 or D are never used. No closure-index feature (TEAM-PLAN fix 8).

Lags join on local wall-clock time minus N days, never on row shifts, so gaps cannot misalign them.
"""

from __future__ import annotations

import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar

TZ = "America/New_York"
TEMPS = [
    "temp_philadelphia", "temp_washington", "temp_baltimore", "temp_richmond",
    "temp_pittsburgh", "temp_columbus", "temp_chicago", "temp_mean",
]
ERR_LAGS = (2, 3, 7)
LOAD_LAGS = (2, 7)

FEATURES: list[str] = (
    ["pjm_forecast", "hour_of_day", "day_of_week", "is_weekend", "is_holiday"]
    + TEMPS
    + ["hdd"]
    + [f"err_lag{n}" for n in ERR_LAGS]
    + ["err_day_mean_d2", "err_mean_d2_d8"]
    + [f"load_lag{n}" for n in LOAD_LAGS]
    + ["pjm_minus_load_d2", "temp_minus_temp_d2", "pjm_day_max", "pjm_day_mean"]
)


def _base(hourly: pd.DataFrame) -> pd.DataFrame:
    """Rows with an hour and a PJM forecast; local wall-clock key; target err."""
    df = hourly.dropna(subset=["hour", "pjm_forecast"]).copy()
    df["hour"] = pd.to_datetime(df["hour"])
    if df["hour"].dt.tz is None:
        df["hour"] = df["hour"].dt.tz_localize(TZ, ambiguous="NaT", nonexistent="NaT")
    df["hour"] = df["hour"].dt.tz_convert(TZ)
    df = df.dropna(subset=["hour"]).sort_values("hour")
    df["local"] = df["hour"].dt.tz_localize(None)
    df = df.drop_duplicates("local", keep="first").reset_index(drop=True)  # DST fall-back hour
    df["day"] = df["local"].dt.date
    for c in TEMPS + ["load_mw"]:
        if c not in df:
            df[c] = float("nan")
    if df["temp_mean"].isna().all():
        df["temp_mean"] = df[TEMPS[:-1]].mean(axis=1)
    df["err"] = df["load_mw"] - df["pjm_forecast"]
    return df


def _lag(df: pd.DataFrame, cols: list[str], days: int) -> pd.DataFrame:
    """Values of `cols` at the same local hour `days` days earlier, aligned to df's rows."""
    src = df[["local"] + cols].copy()
    src["local"] = src["local"] + pd.Timedelta(days=days)
    return df[["local"]].merge(src, on="local", how="left")[cols]


def _daily_err(df: pd.DataFrame) -> pd.DataFrame:
    """Per delivery day: mean PJM error on D-2 and over D-8..D-2 (calendar days, gaps allowed)."""
    g = df.dropna(subset=["err"]).groupby("day")["err"].agg(["sum", "count"])
    days = pd.date_range(min(df["day"]), max(df["day"]), freq="D").date
    g = g.reindex(days, fill_value=0.0)
    s, n = g["sum"], g["count"]
    d2 = (s / n.where(n > 0)).shift(2)
    d2_d8 = (s.rolling(7, min_periods=1).sum() / n.rolling(7, min_periods=1).sum().where(lambda x: x > 0)).shift(2)
    return pd.DataFrame({"err_day_mean_d2": d2, "err_mean_d2_d8": d2_d8}, index=days)


def build_features(hourly: pd.DataFrame) -> pd.DataFrame:
    """One row per hour with a PJM forecast: hour, day, err (NaN when load unknown), and FEATURES."""
    df = _base(hourly)
    loc = df["local"]
    df["hour_of_day"] = loc.dt.hour
    df["day_of_week"] = loc.dt.dayofweek
    df["is_weekend"] = (df["day_of_week"] >= 5).astype(int)
    hol = USFederalHolidayCalendar().holidays(loc.min().normalize(), loc.max().normalize())
    df["is_holiday"] = loc.dt.normalize().isin(hol).astype(int)
    df["hdd"] = (65.0 - df["temp_mean"]).clip(lower=0)

    for n in ERR_LAGS:
        df[f"err_lag{n}"] = _lag(df, ["err"], n)["err"].to_numpy()
    for n in LOAD_LAGS:
        df[f"load_lag{n}"] = _lag(df, ["load_mw"], n)["load_mw"].to_numpy()
    d2 = _lag(df, ["load_mw", "temp_mean"], 2)
    df["pjm_minus_load_d2"] = df["pjm_forecast"].to_numpy() - d2["load_mw"].to_numpy()
    df["temp_minus_temp_d2"] = df["temp_mean"].to_numpy() - d2["temp_mean"].to_numpy()

    daily = _daily_err(df)
    df["err_day_mean_d2"] = df["day"].map(daily["err_day_mean_d2"])
    df["err_mean_d2_d8"] = df["day"].map(daily["err_mean_d2_d8"])
    by_day = df.groupby("day")["pjm_forecast"]
    df["pjm_day_max"] = by_day.transform("max")
    df["pjm_day_mean"] = by_day.transform("mean")

    out = df[["hour", "day", "err", "load_mw"] + [f for f in FEATURES if f not in ("pjm_forecast",)] + ["pjm_forecast"]]
    return out.astype({f: float for f in FEATURES}).reset_index(drop=True)

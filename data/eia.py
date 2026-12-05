"""Owner: Person A.

Keyless source for PJM hourly demand and PJM's day-ahead demand forecast: the EIA-930 six-month
bulk files (https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/). Used because a PJM API
key was not available on the day.

Limits to state in the demo:
- EIA gives one day-ahead forecast per hour and no publish time. We ASSUME it was available before
  11:00 ET on the day before delivery and stamp pjm_published_at = 10:00 ET D-1. Not verified.
- EIA "demand" is the balancing authority's reported demand, not PJM's metered settlement load.
- EIA's forecast series runs about 1.4 GW below its demand series in every month, which looks like
  a difference in definition, not a forecasting miss. `debias` removes it: pjm_forecast = EIA
  forecast + mean (demand - forecast) over the 28 days ending two days before delivery (known at
  11:00 ET on D-1). The untouched series is kept as pjm_forecast_raw. Without this, "skill against
  PJM" and every trade would mostly be that offset.

Where a PJM Data Miner export of load_frcstd_hist is supplied (December 2025 on), the table also
carries pjm_real: PJM's own forecast with its real issue time. forecast/combine.py then scores and
trades against pjm_real; the EIA series stays as a model input because it covers the training years.

Prices are not in EIA. Western Hub day-ahead and real-time prices come from two CSV exports of
PJM Data Miner (feeds da_hrl_lmps and rt_hrl_lmps, pnode WESTERN HUB), read by `prices_from_csv`.

    python -m data.eia --start 2024-11-01 --end 2026-01-31 [--da-csv PATH --rt-csv PATH]
writes data/cache/hourly_eia_<start>_<end>.parquet with the same columns as loaders.load_all.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from data import loaders as L

EIA_URL = "https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_{year}_{half}.csv"
EIA_DIR = L.CACHE / "eia"
ASSUMED_PUBLISH_HOUR = 10  # ET on D-1; an assumption, see module docstring


def _halves(start: str, end: str) -> list[tuple[int, str]]:
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    out, y, h = [], s.year, ("Jan_Jun" if s.month <= 6 else "Jul_Dec")
    while (y, 0 if h == "Jan_Jun" else 1) <= (e.year, 0 if e.month <= 6 else 1):
        out.append((y, h))
        y, h = (y, "Jul_Dec") if h == "Jan_Jun" else (y + 1, "Jan_Jun")
    return out


def _file(year: int, half: str) -> Path:
    path = EIA_DIR / f"EIA930_BALANCE_{year}_{half}.csv"
    if not path.exists():
        import requests

        EIA_DIR.mkdir(parents=True, exist_ok=True)
        r = requests.get(EIA_URL.format(year=year, half=half), timeout=300)
        r.raise_for_status()
        path.write_bytes(r.content)
    return path


def parse_eia(raw: pd.DataFrame, ba: str = "PJM") -> pd.DataFrame:
    """EIA-930 balance rows -> hour (hour beginning, ET), load_mw, pjm_forecast, pjm_published_at."""
    df = raw[raw["Balancing Authority"] == ba]
    end_utc = pd.to_datetime(df["UTC Time at End of Hour"], format="%m/%d/%Y %I:%M:%S %p").dt.tz_localize("UTC")
    num = lambda c: pd.to_numeric(df[c].astype(str).str.replace(",", ""), errors="coerce")
    out = pd.DataFrame({
        "hour": (end_utc - pd.Timedelta(hours=1)).dt.tz_convert(L.TZ),
        "load_mw": num("Demand (MW)"),
        "pjm_forecast": num("Demand Forecast (MW)"),
    })
    out["pjm_published_at"] = out["hour"].dt.normalize() - pd.Timedelta(days=1) + pd.Timedelta(hours=ASSUMED_PUBLISH_HOUR)
    return out.drop_duplicates("hour").sort_values("hour").reset_index(drop=True)


BIAS_DAYS = 28
BIAS_LAG_DAYS = 2  # the newest day whose demand is fully known at 11:00 ET on D-1


def debias(df: pd.DataFrame, days: int = BIAS_DAYS, lag: int = BIAS_LAG_DAYS) -> pd.DataFrame:
    """Shift the forecast by its trailing mean error, using only days <= D - lag. Adds pjm_forecast_raw."""
    out = df.copy()
    day = out["hour"].dt.tz_localize(None).dt.normalize()
    daily = (out["load_mw"] - out["pjm_forecast"]).groupby(day).mean().asfreq("D")
    bias = daily.rolling(days, min_periods=7).mean().shift(lag)
    out["pjm_forecast_raw"] = out["pjm_forecast"]
    out["pjm_forecast"] = out["pjm_forecast"] + day.map(bias).fillna(0.0).to_numpy()
    return out


def load_eia(start: str, end: str) -> pd.DataFrame:
    cols = ["Balancing Authority", "UTC Time at End of Hour", "Demand Forecast (MW)", "Demand (MW)"]
    raw = pd.concat([pd.read_csv(_file(y, h), usecols=cols, low_memory=False) for y, h in _halves(start, end)])
    df = parse_eia(raw)
    s, e = L._ts(start), L._ts(end) + pd.Timedelta(days=1)
    return df[(df["hour"] >= s) & (df["hour"] < e)].reset_index(drop=True)


def prices_from_csv(da_csv: str | Path, rt_csv: str | Path, hub: str = L.HUB) -> pd.DataFrame:
    """PJM Data Miner CSV exports (da_hrl_lmps, rt_hrl_lmps) -> hour, da_lmp, rt_lmp at one hub."""

    def one(path: str | Path, price_col: str, out_col: str) -> pd.DataFrame:
        df = pd.read_csv(path)
        df = df[df["pnode_name"].astype(str).str.upper() == hub]
        hour = pd.to_datetime(df["datetime_beginning_utc"]).dt.tz_localize("UTC").dt.tz_convert(L.TZ)
        return pd.DataFrame({"hour": hour, out_col: pd.to_numeric(df[price_col], errors="coerce")}).drop_duplicates("hour")

    return one(da_csv, "total_lmp_da", "da_lmp").merge(one(rt_csv, "total_lmp_rt", "rt_lmp"), on="hour", how="outer").sort_values("hour")


def pjm_forecast_from_csv(path: str | Path, area: str = "RTO") -> pd.DataFrame:
    """PJM Data Miner export of load_frcstd_hist -> hour, pjm_real, pjm_real_published_at: for each
    delivery hour, the latest forecast PJM issued before 11:00 ET on the day before (in practice the
    09:45 run). This is PJM's own forecast with its real issue time."""
    df = pd.read_csv(path)
    df = df[df["forecast_area"] == area]
    fmt = "%m/%d/%Y %I:%M:%S %p"
    raw = pd.DataFrame({
        "Interval Start": pd.to_datetime(df["forecast_hour_beginning_utc"], format=fmt).dt.tz_localize("UTC"),
        "Publish Time": pd.to_datetime(df["evaluated_at_utc"], format=fmt).dt.tz_localize("UTC"),
        "Load Forecast": pd.to_numeric(df["forecast_load_mw"], errors="coerce"),
    })
    out = L.pick_da_vintage(raw)
    return out.rename(columns={"pjm_forecast": "pjm_real", "pjm_published_at": "pjm_real_published_at"})


def _weather(start: str, end: str) -> pd.DataFrame:
    """Reuse any cached weather_prev2 tables that overlap the range; fetch only if none do."""
    parts = [pd.read_parquet(p) for p in sorted(L.CACHE.glob("weather_prev2_*.parquet"))]
    if not parts:
        return L.load_weather(start, end)
    return pd.concat(parts).drop_duplicates("hour").sort_values("hour")


def build_hourly(start: str, end: str, da_csv: str | None = None, rt_csv: str | None = None,
                 pjm_fcst_csv: str | None = None) -> pd.DataFrame:
    df = debias(load_eia(start, end))
    if pjm_fcst_csv:
        df = df.merge(pjm_forecast_from_csv(pjm_fcst_csv), on="hour", how="left")
    if da_csv and rt_csv:
        df = df.merge(prices_from_csv(da_csv, rt_csv), on="hour", how="left")
    else:
        df["da_lmp"] = float("nan")
        df["rt_lmp"] = float("nan")
    df = df.merge(_weather(start, end), on="hour", how="left")
    path = L.cache_path("hourly_eia", start, end)
    df.to_parquet(path, index=False)
    print(f"{len(df):,} hours, {df['hour'].min()} .. {df['hour'].max()} -> {path}")
    print(df.isna().mean().round(3).to_string())
    return df


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the hourly table from EIA-930 bulk files (no key needed).")
    ap.add_argument("--start", default="2024-11-01")
    ap.add_argument("--end", default="2026-01-31")
    ap.add_argument("--da-csv")
    ap.add_argument("--rt-csv")
    ap.add_argument("--pjm-fcst-csv", help="Data Miner export of load_frcstd_hist (area RTO)")
    a = ap.parse_args()
    build_hourly(a.start, a.end, a.da_csv, a.rt_csv, a.pjm_fcst_csv)


if __name__ == "__main__":
    main()

"""Owner: Person A.

PJM hourly load, PJM day-ahead load forecast (with publish time), Western Hub DA/RT prices via
gridstatus; weather forecasts via Open-Meteo. Everything is cached as parquet in data/cache/
(not committed) so the demo and the backtest run offline.

Pull everything once (needs PJM_API_KEY in .env and internet):
    python -m data.loaders --start 2024-10-01 --end 2026-01-31

Every table carries the time each value became known:
    load        actuals; known after the hour (use only lagged in features)
    pjm_fcst    `pjm_published_at` = publish time of the vintage we picked (before 11:00 ET D-1)
    prices      DA known ~13:30 ET D-1; RT known after the hour (settlement only)
    weather     Open-Meteo *historical forecast* (what a forecaster saw), not reanalysis
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable
from pathlib import Path

import pandas as pd

TZ = "America/New_York"
CACHE = Path(__file__).parent / "cache"
HUB = "WESTERN HUB"
DA_DEADLINE_HOUR = 11  # PJM day-ahead market closes 11:00 ET on D-1

# A few large load centres across PJM, for forecast temperatures.
CITIES: dict[str, tuple[float, float]] = {
    "philadelphia": (39.95, -75.17),
    "washington": (38.90, -77.04),
    "baltimore": (39.29, -76.61),
    "richmond": (37.54, -77.44),
    "pittsburgh": (40.44, -79.99),
    "columbus": (39.96, -83.00),
    "chicago": (41.88, -87.63),
}
OPEN_METEO_HIST_FCST = "https://historical-forecast-api.open-meteo.com/v1/forecast"


# ---------------------------------------------------------------------------
# cache
# ---------------------------------------------------------------------------


def _ts(d: str | pd.Timestamp) -> pd.Timestamp:
    t = pd.Timestamp(d)
    return t.tz_localize(TZ) if t.tzinfo is None else t.tz_convert(TZ)


def cache_path(name: str, start: str, end: str) -> Path:
    return CACHE / f"{name}_{pd.Timestamp(start):%Y%m%d}_{pd.Timestamp(end):%Y%m%d}.parquet"


def cached(name: str, start: str, end: str, fetch: Callable[[], pd.DataFrame], refresh: bool = False) -> pd.DataFrame:
    """Return the cached table if present, else fetch, save and return it."""
    path = cache_path(name, start, end)
    if path.exists() and not refresh:
        return pd.read_parquet(path)
    df = fetch()
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
    return df


def _months(start: str, end: str) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Split [start, end] (inclusive days) into month-sized chunks; PJM's API pages badly on long ranges."""
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    out, cur = [], s
    while cur <= e:
        nxt = min((cur + pd.offsets.MonthBegin(1)).normalize() - pd.Timedelta(days=1), e)
        out.append((cur, nxt))
        cur = nxt + pd.Timedelta(days=1)
    return out


def _pjm():
    import gridstatus
    from dotenv import load_dotenv

    load_dotenv()
    return gridstatus.PJM(api_key=os.getenv("PJM_API_KEY"))


# ---------------------------------------------------------------------------
# pure transforms (tested without network)
# ---------------------------------------------------------------------------


def rto_hourly_load(metered: pd.DataFrame) -> pd.DataFrame:
    """gridstatus hrl_load_metered rows -> hour, load_mw (PJM RTO).

    Uses the RTO row when PJM provides one, otherwise sums the zones.
    """
    df = metered.copy()
    rto = df[df["Load Area"].astype(str).str.upper().isin(["RTO", "PJM RTO"])]
    if not rto.empty:
        df = rto
    out = df.groupby("Interval Start", as_index=False)["MW"].sum()
    out.columns = ["hour", "load_mw"]
    out["hour"] = pd.to_datetime(out["hour"]).dt.tz_convert(TZ)
    return out.sort_values("hour").reset_index(drop=True)


def pick_da_vintage(fcst: pd.DataFrame, deadline_hour: int = DA_DEADLINE_HOUR) -> pd.DataFrame:
    """All forecast vintages -> one PJM forecast per hour: the latest one published before the
    day-ahead deadline (deadline_hour ET on the day before the delivery day). No leakage.

    Input: gridstatus get_load_forecast_historical (Interval Start, Publish Time, Load Forecast).
    Output: hour, pjm_forecast, pjm_published_at.
    """
    df = fcst[["Interval Start", "Publish Time", "Load Forecast"]].dropna().copy()
    df["Interval Start"] = pd.to_datetime(df["Interval Start"]).dt.tz_convert(TZ)
    df["Publish Time"] = pd.to_datetime(df["Publish Time"]).dt.tz_convert(TZ)
    day = df["Interval Start"].dt.normalize()
    deadline = day - pd.Timedelta(days=1) + pd.Timedelta(hours=deadline_hour)
    df = df[df["Publish Time"] < deadline]
    df = df.sort_values("Publish Time").groupby("Interval Start", as_index=False).last()
    return (
        df.rename(columns={"Interval Start": "hour", "Load Forecast": "pjm_forecast", "Publish Time": "pjm_published_at"})
        [["hour", "pjm_forecast", "pjm_published_at"]]
        .sort_values("hour")
        .reset_index(drop=True)
    )


def hub_prices(da: pd.DataFrame, rt: pd.DataFrame, hub: str = HUB) -> pd.DataFrame:
    """gridstatus hourly LMP frames -> hour, da_lmp, rt_lmp at one hub."""

    def one(df: pd.DataFrame, col: str) -> pd.DataFrame:
        x = df[df["Location"].astype(str).str.upper() == hub][["Interval Start", "LMP"]].copy()
        x.columns = ["hour", col]
        x["hour"] = pd.to_datetime(x["hour"]).dt.tz_convert(TZ)
        return x

    return one(da, "da_lmp").merge(one(rt, "rt_lmp"), on="hour", how="outer").sort_values("hour").reset_index(drop=True)


def parse_open_meteo(payload: dict, city: str) -> pd.DataFrame:
    """Open-Meteo hourly JSON (timezone=America/New_York) -> hour, temp_<city>."""
    h = payload["hourly"]
    df = pd.DataFrame({"hour": pd.to_datetime(h["time"]), f"temp_{city}": h["temperature_2m"]})
    df["hour"] = df["hour"].dt.tz_localize(TZ, ambiguous="NaT", nonexistent="NaT")
    return df.dropna(subset=["hour"])


# ---------------------------------------------------------------------------
# fetchers (network)
# ---------------------------------------------------------------------------


def load_pjm_load(start: str, end: str, refresh: bool = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        pjm = _pjm()
        parts = [pjm.get_load_metered_hourly(s, end=e + pd.Timedelta(days=1)) for s, e in _months(start, end)]
        return rto_hourly_load(pd.concat(parts, ignore_index=True))

    return cached("load", start, end, fetch, refresh)


def load_pjm_forecast(start: str, end: str, refresh: bool = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        pjm = _pjm()
        parts = [pjm.get_load_forecast_historical(s, end=e) for s, e in _months(start, end)]
        return pick_da_vintage(pd.concat(parts, ignore_index=True))

    return cached("pjm_fcst", start, end, fetch, refresh)


def load_westhub_prices(start: str, end: str, refresh: bool = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        pjm = _pjm()
        da, rt = [], []
        for s, e in _months(start, end):
            e1 = e + pd.Timedelta(days=1)
            da.append(pjm.get_lmp_day_ahead_hourly(s, end=e1))
            rt.append(pjm.get_lmp_real_time_hourly(s, end=e1))
        return hub_prices(pd.concat(da, ignore_index=True), pd.concat(rt, ignore_index=True))

    return cached("prices", start, end, fetch, refresh)


def load_weather(start: str, end: str, refresh: bool = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        import requests

        out = None
        for city, (lat, lon) in CITIES.items():
            r = requests.get(
                OPEN_METEO_HIST_FCST,
                params={
                    "latitude": lat, "longitude": lon, "hourly": "temperature_2m",
                    "start_date": pd.Timestamp(start).date().isoformat(),
                    "end_date": pd.Timestamp(end).date().isoformat(),
                    "timezone": TZ, "temperature_unit": "fahrenheit",
                },
                timeout=60,
            )
            r.raise_for_status()
            df = parse_open_meteo(r.json(), city)
            out = df if out is None else out.merge(df, on="hour", how="outer")
        assert out is not None
        out["temp_mean"] = out[[f"temp_{c}" for c in CITIES]].mean(axis=1)
        return out.sort_values("hour").reset_index(drop=True)

    return cached("weather", start, end, fetch, refresh)


def load_all(start: str, end: str, refresh: bool = False) -> pd.DataFrame:
    """One hourly table: hour, load_mw, pjm_forecast, pjm_published_at, da_lmp, rt_lmp, temp_*.

    Cached as data/cache/hourly_<start>_<end>.parquet. Columns carry different known-at times
    (see module docstring); forecast/features.py is responsible for lagging actuals.
    """

    def fetch() -> pd.DataFrame:
        df = load_pjm_forecast(start, end, refresh)
        for t in (load_pjm_load(start, end, refresh), load_westhub_prices(start, end, refresh), load_weather(start, end, refresh)):
            df = df.merge(t, on="hour", how="left")
        return df.sort_values("hour").reset_index(drop=True)

    return cached("hourly", start, end, fetch, refresh)


def main() -> None:
    ap = argparse.ArgumentParser(description="Pull and cache PJM + weather data.")
    ap.add_argument("--start", default="2024-10-01")
    ap.add_argument("--end", default="2026-01-31")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    df = load_all(a.start, a.end, a.refresh)
    print(f"{len(df):,} hours, {df['hour'].min()} .. {df['hour'].max()}")
    print(df.isna().mean().round(3).to_string())
    print(f"cached in {CACHE}")


if __name__ == "__main__":
    main()

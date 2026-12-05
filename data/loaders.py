"""Owner: Person A.

PJM hourly load, PJM day-ahead load forecast (with publish time), Western Hub DA/RT prices via
gridstatus; weather forecasts via Open-Meteo. Everything is cached as parquet in data/cache/
(not committed) so the demo and the backtest run offline.

Pull everything once (needs PJM_API_KEY in .env and internet):
    python -m data.loaders --start 2024-10-01 --end 2026-01-31
Re-pull only some tables (the combined hourly table is always rebuilt from the cached parts):
    python -m data.loaders --start 2024-10-01 --end 2026-01-31 --refresh weather_prev2

Every table carries the time each value became known:
    load        actuals; known after the hour (use only lagged in features)
    pjm_fcst    `pjm_published_at` = publish time of the vintage we picked (before 11:00 ET D-1)
    prices      DA known ~13:30 ET D-1; RT known after the hour (settlement only)
    weather     Open-Meteo Previous Runs API: the forecast issued 2 days earlier (temperature_2m_previous_day2)
"""

from __future__ import annotations

import argparse
import os
import time
import warnings
from collections.abc import Callable, Iterable
from pathlib import Path

import pandas as pd

TZ = "America/New_York"
CACHE = Path(__file__).parent / "cache"
HUB = "WESTERN HUB"
HUB_ID = 51288  # PJM pnode id of Western Hub; pulling only this node avoids ~10k pnodes per hour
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
OPEN_METEO_PREV_RUNS = "https://previous-runs-api.open-meteo.com/v1/forecast"
WEATHER_VAR = "temperature_2m_previous_day2"
WEATHER_CHUNK_DAYS = 90
WEATHER_RETRIES = 3
WEATHER_SLEEP_S = 0.5

# Part of the cache file name for these tables. Bump a tag when the source or the logic of a table
# changes, so stale files are never returned silently. The weather table is versioned in its name
# (weather_prev2: the old, leaky historical-forecast files were called `weather`).
SOURCE_TAGS = {"load": "v1", "pjm_fcst": "v1", "prices": "hub-v2", "hourly": "v2"}
TABLES = ("load", "pjm_fcst", "prices", "weather_prev2")

# Aggregate rows of hrl_load_metered that would double-count if summed together with the zones.
AGGREGATE_AREAS = {"RTO", "PJM RTO", "PJM_RTO", "MIDATL", "WEST", "SOUTH"}
RTO_PEAK_MW = (80_000, 160_000)  # plausible range for the RTO's maximum hourly load


# ---------------------------------------------------------------------------
# cache
# ---------------------------------------------------------------------------


def _ts(d: str | pd.Timestamp) -> pd.Timestamp:
    t = pd.Timestamp(d)
    return t.tz_localize(TZ) if t.tzinfo is None else t.tz_convert(TZ)


def cache_path(name: str, start: str, end: str) -> Path:
    tag = f"-{SOURCE_TAGS[name]}" if name in SOURCE_TAGS else ""
    return CACHE / f"{name}{tag}_{pd.Timestamp(start):%Y%m%d}_{pd.Timestamp(end):%Y%m%d}.parquet"


def wants_refresh(refresh: bool | Iterable[str], name: str) -> bool:
    """`refresh` is True (everything), False, or the names of the tables to re-pull."""
    if isinstance(refresh, bool):
        return refresh
    return name in set(refresh)


def cached(name: str, start: str, end: str, fetch: Callable[[], pd.DataFrame],
           refresh: bool | Iterable[str] = False) -> pd.DataFrame:
    """Return the cached table if present, else fetch, save and return it.

    An empty table is never written (and an empty cache file is ignored): a pull that returned
    nothing must fail loudly, not be remembered as valid.
    """
    path = cache_path(name, start, end)
    if path.exists() and not wants_refresh(refresh, name):
        df = pd.read_parquet(path)
        if not df.empty:
            return df
    df = fetch()
    if df.empty:
        raise ValueError(f"{name}: pull for {start}..{end} returned no rows; nothing cached")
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

    Uses the RTO row when PJM provides one, otherwise sums the zones. Regional aggregates
    (AGGREGATE_AREAS) are left out of that sum so nothing is counted twice.
    """
    df = metered.copy()
    area = df["Load Area"].astype(str).str.upper()
    rto = df[area.isin(["RTO", "PJM RTO", "PJM_RTO"])]
    df = rto if not rto.empty else df[~area.isin(AGGREGATE_AREAS)]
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


def hub_prices(da: pd.DataFrame, rt: pd.DataFrame, hub: str = HUB, hub_id: int = HUB_ID) -> pd.DataFrame:
    """gridstatus hourly LMP frames -> hour, da_lmp, rt_lmp at one hub.

    gridstatus 0.37 names the node columns `Location Id`, `Location Name`, `Location Short Name`
    (there is no `Location`). A row matches on the pnode id or the (upper-cased) name.
    """

    def one(df: pd.DataFrame, col: str) -> pd.DataFrame:
        is_hub = (df["Location Id"].astype(str) == str(hub_id)) | (df["Location Name"].astype(str).str.upper() == hub)
        x = df[is_hub][["Interval Start", "LMP"]].copy()
        x.columns = ["hour", col]
        x["hour"] = pd.to_datetime(x["hour"]).dt.tz_convert(TZ)
        return x

    return one(da, "da_lmp").merge(one(rt, "rt_lmp"), on="hour", how="outer").sort_values("hour").reset_index(drop=True)


def parse_open_meteo(payload: dict, city: str, variable: str = WEATHER_VAR) -> pd.DataFrame:
    """Open-Meteo hourly JSON (timezone=America/New_York) -> hour, temp_<city>. Nulls become NaN."""
    h = payload["hourly"]
    vals = pd.to_numeric(pd.Series(h[variable], dtype="object"), errors="coerce")
    df = pd.DataFrame({"hour": pd.to_datetime(h["time"]), f"temp_{city}": vals.to_numpy(dtype=float)})
    df["hour"] = df["hour"].dt.tz_localize(TZ, ambiguous="NaT", nonexistent="NaT")
    return df.dropna(subset=["hour"])


# ---------------------------------------------------------------------------
# fetchers (network)
# ---------------------------------------------------------------------------


def check_rto_peak(load: pd.DataFrame) -> None:
    """Fail if the RTO's peak hourly load is outside a plausible range (e.g. aggregates double-counted)."""
    peak = float(load["load_mw"].max())
    lo, hi = RTO_PEAK_MW
    if not lo <= peak <= hi:
        raise ValueError(f"RTO peak load {peak:,.0f} MW is outside {lo:,}..{hi:,}; check the Load Area values")


def load_pjm_load(start: str, end: str, refresh: bool | Iterable[str] = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        pjm = _pjm()
        parts = [pjm.get_load_metered_hourly(s, end=e + pd.Timedelta(days=1)) for s, e in _months(start, end)]
        metered = pd.concat(parts, ignore_index=True)
        print("hrl_load_metered Load Area values:", sorted(metered["Load Area"].astype(str).unique()))
        out = rto_hourly_load(metered)
        check_rto_peak(out)
        return out

    return cached("load", start, end, fetch, refresh)


def load_pjm_forecast(start: str, end: str, refresh: bool | Iterable[str] = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        pjm = _pjm()
        parts = [pjm.get_load_forecast_historical(s, end=e + pd.Timedelta(days=1)) for s, e in _months(start, end)]
        return pick_da_vintage(pd.concat(parts, ignore_index=True))

    return cached("pjm_fcst", start, end, fetch, refresh)


def load_westhub_prices(start: str, end: str, refresh: bool | Iterable[str] = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        pjm = _pjm()
        da, rt = [], []
        with warnings.catch_warnings():
            # get_lmp is deprecated, but the replacements hard-code locations="ALL" (every pnode).
            warnings.simplefilter("ignore", DeprecationWarning)
            for s, e in _months(start, end):
                e1 = e + pd.Timedelta(days=1)
                da.append(pjm.get_lmp(s, end=e1, market="DAY_AHEAD_HOURLY", locations=[HUB_ID]))
                rt.append(pjm.get_lmp(s, end=e1, market="REAL_TIME_HOURLY", locations=[HUB_ID]))
        return hub_prices(pd.concat(da, ignore_index=True), pd.concat(rt, ignore_index=True))

    return cached("prices", start, end, fetch, refresh)


def _get_json(url: str, params: dict) -> dict:
    import requests

    for attempt in range(WEATHER_RETRIES):
        try:
            r = requests.get(url, params=params, timeout=60)
            r.raise_for_status()
            return r.json()
        except requests.HTTPError:
            if attempt == WEATHER_RETRIES - 1:
                raise
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError("unreachable")


def _chunks(start: str, end: str, days: int = WEATHER_CHUNK_DAYS) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    s, e = pd.Timestamp(start), pd.Timestamp(end)
    out, cur = [], s
    while cur <= e:
        nxt = min(cur + pd.Timedelta(days=days - 1), e)
        out.append((cur, nxt))
        cur = nxt + pd.Timedelta(days=1)
    return out


def load_weather(start: str, end: str, refresh: bool | Iterable[str] = False) -> pd.DataFrame:
    def fetch() -> pd.DataFrame:
        out = None
        for city, (lat, lon) in CITIES.items():
            parts = []
            for s, e in _chunks(start, end):
                payload = _get_json(
                    OPEN_METEO_PREV_RUNS,
                    {
                        "latitude": lat, "longitude": lon, "hourly": WEATHER_VAR,
                        "start_date": s.date().isoformat(), "end_date": e.date().isoformat(),
                        "timezone": TZ, "temperature_unit": "fahrenheit",
                    },
                )
                parts.append(parse_open_meteo(payload, city))
                time.sleep(WEATHER_SLEEP_S)
            df = pd.concat(parts, ignore_index=True).drop_duplicates("hour")
            out = df if out is None else out.merge(df, on="hour", how="outer")
        assert out is not None
        out["temp_mean"] = out[[f"temp_{c}" for c in CITIES]].mean(axis=1)
        return out.sort_values("hour").reset_index(drop=True)

    return cached("weather_prev2", start, end, fetch, refresh)


def hourly_index(start: str, end: str) -> pd.DatetimeIndex:
    """Every hour-beginning from `start` 00:00 to `end` 23:00 ET (DST days have 23 or 25 hours)."""
    first = _ts(start).normalize()
    last = _ts(end).normalize() + pd.DateOffset(days=1)  # calendar day: 23 or 25 hours on DST days
    return pd.date_range(first, last, freq="h", inclusive="left", name="hour")


def join_hourly(start: str, end: str, tables: Iterable[pd.DataFrame]) -> pd.DataFrame:
    """Merge tables onto the full hourly index, so an hour missing from one table (e.g. no PJM vintage
    before the deadline) stays as a row with NaN instead of vanishing. Rows outside [start, end] drop."""
    df = pd.DataFrame({"hour": hourly_index(start, end)})
    for t in tables:
        t = t.copy()
        t["hour"] = pd.to_datetime(t["hour"]).dt.tz_convert(TZ).astype(df["hour"].dtype)
        df = df.merge(t.drop_duplicates("hour"), on="hour", how="left")
    return df.sort_values("hour").reset_index(drop=True)


def nan_report(df: pd.DataFrame) -> str:
    """Share of missing values per column, as text."""
    return df.isna().mean().round(3).to_string()


def load_all(start: str, end: str, refresh: bool | Iterable[str] = False) -> pd.DataFrame:
    """One hourly table: hour, load_mw, pjm_forecast, pjm_published_at, da_lmp, rt_lmp, temp_*.

    One row for every hour from start to end (NaN where a source has nothing). Cached as
    data/cache/hourly-<tag>_<start>_<end>.parquet. Columns carry different known-at times (see module
    docstring); forecast/features.py is responsible for lagging actuals.

    `refresh` re-pulls only the named tables (True: all). The hourly table is then rebuilt from the
    cached parts, so a slow source such as prices is not downloaded again.
    """

    def fetch() -> pd.DataFrame:
        tables = [
            load_pjm_forecast(start, end, refresh),
            load_pjm_load(start, end, refresh),
            load_westhub_prices(start, end, refresh),
            load_weather(start, end, refresh),
        ]
        return join_hourly(start, end, tables)

    any_refresh = refresh if isinstance(refresh, bool) else bool(set(refresh))
    return cached("hourly", start, end, fetch, any_refresh)


def main() -> None:
    ap = argparse.ArgumentParser(description="Pull and cache PJM + weather data.")
    ap.add_argument("--start", default="2024-10-01")
    ap.add_argument("--end", default="2026-01-31")
    ap.add_argument("--refresh", nargs="*", metavar="TABLE",
                    help=f"re-pull these tables ({', '.join(TABLES)}); with no name, all of them")
    ap.add_argument("--only", choices=["weather"], help="pull just one table (weather needs no PJM key)")
    a = ap.parse_args()
    unknown = set(a.refresh or []) - set(TABLES)
    if unknown:
        ap.error(f"unknown table(s) {sorted(unknown)}; choose from {list(TABLES)}")
    refresh: bool | list[str] = False if a.refresh is None else (a.refresh or True)
    if a.only == "weather":
        w = load_weather(a.start, a.end, refresh)
        print(f"{len(w):,} rows, {w['hour'].min()} .. {w['hour'].max()}")
        print(w.drop(columns="hour").isna().mean().round(4).to_string())
        print(f"cached in {CACHE}")
        return
    df = load_all(a.start, a.end, refresh)
    print(f"{len(df):,} hours, {df['hour'].min()} .. {df['hour'].max()}")
    print(nan_report(df))
    print(f"cached in {CACHE}")


if __name__ == "__main__":
    main()

"""Owner: Person A.

Observed daily weather for the dashboard's context strip (not a model input, so hindsight is fine):
python -m data.weather_daily --start 2025-12-01 --end 2026-01-31

Open-Meteo archive API, no key. One row per day, averaged over the cities in data.loaders.CITIES:
low and high temperature (F), snowfall (inches, mean and largest city), strongest gust (mph).
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
import requests

from data.loaders import CITIES

URL = "https://archive-api.open-meteo.com/v1/archive"
DAILY = "temperature_2m_min,temperature_2m_max,snowfall_sum,wind_gusts_10m_max"
OUT = Path("out/replay/weather_daily.parquet")


def fetch_city(lat: float, lon: float, start: str, end: str) -> pd.DataFrame:
    r = requests.get(URL, timeout=60, params={
        "latitude": lat, "longitude": lon, "start_date": start, "end_date": end, "daily": DAILY,
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
        "timezone": "America/New_York"})
    r.raise_for_status()
    return pd.DataFrame(r.json()["daily"])


def summarise(by_city: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Average the cities into one row per day."""
    all_ = pd.concat([d.assign(city=c) for c, d in by_city.items()]).reset_index(drop=True)
    g = all_.groupby("time")
    out = pd.DataFrame({
        "temp_low_f": g["temperature_2m_min"].mean(), "temp_high_f": g["temperature_2m_max"].mean(),
        "snow_in": g["snowfall_sum"].mean(), "snow_max_in": g["snowfall_sum"].max(),
        "gust_max_mph": g["wind_gusts_10m_max"].max()}).round(2)
    top = all_.loc[g["snowfall_sum"].idxmax().dropna()].set_index("time")["city"]
    out["snow_max_city"] = top.reindex(out.index)
    out = out.reset_index()
    out["day"] = pd.to_datetime(out.pop("time")).dt.date
    return out[["day", "temp_low_f", "temp_high_f", "snow_in", "snow_max_in", "snow_max_city", "gust_max_mph"]]


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="2025-12-01")
    p.add_argument("--end", default="2026-01-31")
    p.add_argument("--out", default=str(OUT))
    a = p.parse_args(argv)
    table = summarise({c: fetch_city(lat, lon, a.start, a.end) for c, (lat, lon) in CITIES.items()})
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    table.to_parquet(a.out, index=False)
    print(f"{len(table)} days -> {a.out}")


if __name__ == "__main__":
    main()

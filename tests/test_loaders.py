"""Person A: data/loaders.py transforms, no network."""
import pandas as pd

from data import loaders as L

TZ = "America/New_York"


def ts(s):
    return pd.Timestamp(s, tz=TZ)


def test_pick_da_vintage_uses_latest_before_deadline():
    hour = ts("2026-01-27 18:00")
    fc = pd.DataFrame({
        "Interval Start": [hour] * 3,
        "Publish Time": [ts("2026-01-25 20:00"), ts("2026-01-26 10:45"), ts("2026-01-26 11:30")],
        "Load Forecast": [150_000, 147_000, 140_000],
    })
    out = L.pick_da_vintage(fc)
    assert len(out) == 1
    assert out.loc[0, "pjm_forecast"] == 147_000  # the 11:30 vintage is after the deadline
    assert out.loc[0, "pjm_published_at"] == ts("2026-01-26 10:45")


def test_pick_da_vintage_drops_hours_without_timely_forecast():
    fc = pd.DataFrame({"Interval Start": [ts("2026-01-27 00:00")], "Publish Time": [ts("2026-01-26 12:00")],
                       "Load Forecast": [1.0]})
    assert L.pick_da_vintage(fc).empty


def test_rto_hourly_load_prefers_rto_row_else_sums_zones():
    h = ts("2026-01-27 18:00")
    with_rto = pd.DataFrame({"Interval Start": [h, h, h], "Load Area": ["RTO", "DOM", "PEPCO"], "MW": [137_000, 20_000, 7_000]})
    assert L.rto_hourly_load(with_rto).loc[0, "load_mw"] == 137_000
    zones = pd.DataFrame({"Interval Start": [h, h], "Load Area": ["DOM", "PEPCO"], "MW": [20_000, 7_000]})
    assert L.rto_hourly_load(zones).loc[0, "load_mw"] == 27_000


def test_hub_prices_filters_hub_and_joins():
    h = ts("2026-01-27 18:00")
    da = pd.DataFrame({"Interval Start": [h, h], "Location": ["WESTERN HUB", "AEP GEN HUB"], "LMP": [210.0, 99.0]})
    rt = pd.DataFrame({"Interval Start": [h], "Location": ["WESTERN HUB"], "LMP": [140.0]})
    out = L.hub_prices(da, rt)
    assert out.to_dict("records") == [{"hour": h, "da_lmp": 210.0, "rt_lmp": 140.0}]


def test_parse_open_meteo():
    p = {"hourly": {"time": ["2026-01-27T00:00", "2026-01-27T01:00"], "temperature_2m": [12.5, 11.0]}}
    out = L.parse_open_meteo(p, "washington")
    assert list(out.columns) == ["hour", "temp_washington"] and out["hour"].iloc[0] == ts("2026-01-27 00:00")


def test_months_chunks_inclusive():
    m = L._months("2025-12-15", "2026-02-03")
    assert [(a.date().isoformat(), b.date().isoformat()) for a, b in m] == [
        ("2025-12-15", "2025-12-31"), ("2026-01-01", "2026-01-31"), ("2026-02-01", "2026-02-03")]


def test_cached_fetches_once(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "CACHE", tmp_path)
    calls = []
    f = lambda: calls.append(1) or pd.DataFrame({"a": [1]})
    L.cached("x", "2026-01-01", "2026-01-02", f)
    L.cached("x", "2026-01-01", "2026-01-02", f)
    assert len(calls) == 1

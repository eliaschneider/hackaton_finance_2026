"""Person A: data/loaders.py transforms, no network."""
import pandas as pd
import pytest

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


def lmp_frame(rows):
    """Shaped like gridstatus 0.37 hourly LMPs: Location Id / Name / Short Name, no `Location`."""
    return pd.DataFrame(
        [{"Interval Start": h, "Location Id": i, "Location Name": n, "Location Short Name": n[:6], "LMP": v}
         for h, i, n, v in rows])


def test_rto_hourly_load_leaves_regional_aggregates_out_of_the_zone_sum():
    h = ts("2026-01-27 18:00")
    df = pd.DataFrame({"Interval Start": [h] * 4, "Load Area": ["MIDATL", "WEST", "DOM", "PEPCO"],
                       "MW": [50_000, 60_000, 20_000, 7_000]})
    assert L.rto_hourly_load(df).loc[0, "load_mw"] == 27_000


def test_check_rto_peak():
    L.check_rto_peak(pd.DataFrame({"load_mw": [100_000, 140_000]}))
    with pytest.raises(ValueError):
        L.check_rto_peak(pd.DataFrame({"load_mw": [250_000]}))


def test_hub_prices_filters_hub_and_joins():
    h = ts("2026-01-27 18:00")
    da = lmp_frame([(h, 51288, "WESTERN HUB", 210.0), (h, 116013751, "AEP GEN HUB", 99.0)])
    rt = lmp_frame([(h, 51288, "WESTERN HUB", 140.0)])
    out = L.hub_prices(da, rt)
    assert out.to_dict("records") == [{"hour": h, "da_lmp": 210.0, "rt_lmp": 140.0}]


def test_hub_prices_matches_on_pnode_id_when_name_differs():
    h = ts("2026-01-27 18:00")
    da = lmp_frame([(h, 51288, "Western Hub", 210.0)])
    rt = lmp_frame([(h, 51288, "WESTERN HUB", 140.0)])
    assert len(L.hub_prices(da, rt)) == 1


def test_price_pull_asks_for_the_hub_only(monkeypatch, tmp_path):
    monkeypatch.setattr(L, "CACHE", tmp_path)
    h = ts("2026-01-27 18:00")
    calls = []

    class FakePJM:
        def get_lmp(self, date, end=None, market=None, locations=None):
            calls.append((market, locations))
            return lmp_frame([(h, 51288, "WESTERN HUB", 1.0)])

    monkeypatch.setattr(L, "_pjm", FakePJM)
    out = L.load_westhub_prices("2026-01-27", "2026-01-27")
    assert {m for m, _ in calls} == {"DAY_AHEAD_HOURLY", "REAL_TIME_HOURLY"}
    assert all(loc == [51288] for _, loc in calls)
    assert len(out) == 1


def test_parse_open_meteo():
    p = {"hourly": {"time": ["2026-01-27T00:00", "2026-01-27T01:00"], "temperature_2m_previous_day2": [12.5, None]}}
    out = L.parse_open_meteo(p, "washington")
    assert list(out.columns) == ["hour", "temp_washington"] and out["hour"].iloc[0] == ts("2026-01-27 00:00")
    assert out["temp_washington"].iloc[0] == 12.5 and pd.isna(out["temp_washington"].iloc[1])


def test_parse_open_meteo_custom_variable():
    p = {"hourly": {"time": ["2026-01-27T00:00"], "temperature_2m": [3.0]}}
    assert L.parse_open_meteo(p, "x", "temperature_2m")["temp_x"].iloc[0] == 3.0


def test_chunks_cover_range_in_90_day_pieces():
    c = L._chunks("2025-01-01", "2025-07-01")
    assert c[0][0] == pd.Timestamp("2025-01-01") and c[-1][1] == pd.Timestamp("2025-07-01")
    assert all((b - a).days <= 89 for a, b in c)
    assert all(c[i + 1][0] == c[i][1] + pd.Timedelta(days=1) for i in range(len(c) - 1))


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


def test_cache_key_carries_a_source_tag(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "CACHE", tmp_path)
    assert "hub-v2" in L.cache_path("prices", "2026-01-01", "2026-01-02").name
    assert L.cache_path("hourly_eia", "2026-01-01", "2026-01-02").name == "hourly_eia_20260101_20260102.parquet"
    monkeypatch.setitem(L.SOURCE_TAGS, "prices", "other")
    assert "other" in L.cache_path("prices", "2026-01-01", "2026-01-02").name


def test_old_untagged_cache_files_are_not_returned(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "CACHE", tmp_path)
    pd.DataFrame({"a": [0]}).to_parquet(tmp_path / "prices_20260101_20260102.parquet", index=False)
    out = L.cached("prices", "2026-01-01", "2026-01-02", lambda: pd.DataFrame({"a": [1]}))
    assert out["a"].tolist() == [1]


def test_empty_pull_raises_and_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "CACHE", tmp_path)
    with pytest.raises(ValueError):
        L.cached("x", "2026-01-01", "2026-01-02", lambda: pd.DataFrame())
    assert not list(tmp_path.iterdir())


def test_refresh_only_the_named_table(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "CACHE", tmp_path)
    calls = []

    def pull(name):
        return lambda: calls.append(name) or pd.DataFrame({"a": [1]})

    for name in ("prices", "weather_prev2"):
        L.cached(name, "2026-01-01", "2026-01-02", pull(name))
    calls.clear()
    for name in ("prices", "weather_prev2"):
        L.cached(name, "2026-01-01", "2026-01-02", pull(name), refresh=["weather_prev2"])
    assert calls == ["weather_prev2"]


def test_hourly_index_has_23_and_25_hour_dst_days():
    assert len(L.hourly_index("2026-03-08", "2026-03-08")) == 23
    assert len(L.hourly_index("2026-11-01", "2026-11-01")) == 25
    assert len(L.hourly_index("2026-01-26", "2026-01-27")) == 48


def test_join_hourly_keeps_hours_missing_from_the_forecast_table():
    idx = L.hourly_index("2026-01-27", "2026-01-27")
    fc = pd.DataFrame({"hour": idx[:20], "pjm_forecast": 1.0})  # 4 hours have no vintage
    load = pd.DataFrame({"hour": idx, "load_mw": 2.0})
    out = L.join_hourly("2026-01-27", "2026-01-27", [fc, load])
    assert len(out) == 24
    assert out["pjm_forecast"].isna().sum() == 4 and out["load_mw"].notna().all()
    assert out["hour"].is_monotonic_increasing


def test_join_hourly_drops_rows_outside_the_window():
    idx = L.hourly_index("2026-01-27", "2026-01-28")
    load = pd.DataFrame({"hour": idx, "load_mw": 2.0})
    assert len(L.join_hourly("2026-01-27", "2026-01-27", [load])) == 24

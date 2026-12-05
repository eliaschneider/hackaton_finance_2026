"""Person A: EIA loader transforms, no network."""
import numpy as np
import pandas as pd

from data import eia


def _table(days=40, offset=1500.0):
    hour = pd.date_range("2025-12-01", periods=days * 24, freq="h", tz="America/New_York")
    fc = 100_000 + 5_000 * np.sin(np.arange(len(hour)) / 24 * 2 * np.pi)
    return pd.DataFrame({"hour": hour, "pjm_forecast": fc, "load_mw": fc + offset})


def test_parse_eia_hour_beginning_and_assumed_publish_time():
    raw = pd.DataFrame({"Balancing Authority": ["PJM", "MISO"], "UTC Time at End of Hour": ["01/27/2026 6:00:00 AM"] * 2,
                        "Demand Forecast (MW)": ["99,730", "1"], "Demand (MW)": [99703, 2]})
    out = eia.parse_eia(raw)
    assert len(out) == 1 and out.loc[0, "hour"] == pd.Timestamp("2026-01-27 00:00", tz="America/New_York")
    assert (out.loc[0, "pjm_forecast"], out.loc[0, "load_mw"]) == (99730, 99703)
    assert out.loc[0, "pjm_published_at"] == pd.Timestamp("2026-01-26 10:00", tz="America/New_York")


def test_debias_removes_a_constant_offset_and_keeps_raw():
    out = eia.debias(_table())
    late = out[out["hour"] >= "2025-12-15"]
    assert np.allclose(late["load_mw"] - late["pjm_forecast"], 0.0)
    assert np.allclose(late["pjm_forecast_raw"] + 1500.0, late["pjm_forecast"])


def test_debias_ignores_outcomes_from_the_day_before_delivery_onward():
    df = _table()
    d = pd.Timestamp("2025-12-30", tz="America/New_York")
    changed = df.copy()
    changed.loc[changed["hour"] >= d - pd.Timedelta(days=1), "load_mw"] = 0.0
    same = lambda x: x.loc[(x["hour"] >= d) & (x["hour"] < d + pd.Timedelta(days=1)), "pjm_forecast"].to_numpy()
    assert np.array_equal(same(eia.debias(df)), same(eia.debias(changed)))

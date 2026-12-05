"""Person A: re-basing forecasts on PJM's own forecast."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from contracts.schemas import ForecastRow
from data import eia
from forecast.combine import pjm_real_by_hour, with_pjm_benchmark

ET = ZoneInfo("America/New_York")


def test_benchmark_swap_and_equal_weight_median_keep_the_widths():
    h1, h2 = datetime(2026, 1, 27, 17, tzinfo=ET), datetime(2026, 1, 27, 18, tzinfo=ET)
    made = datetime(2026, 1, 26, 10, 45, tzinfo=ET)
    rows = [ForecastRow(h1, made, 98_000, 100_000, 103_000, 101_000, None, "m"), ForecastRow(h2, made, 1, 2, 3, 2, None, "m")]
    hourly = pd.DataFrame({"hour": pd.to_datetime([h1, h2]), "pjm_real": [104_000.0, float("nan")]})
    out = with_pjm_benchmark(rows, pjm_real_by_hour(hourly))
    assert len(out) == 1                                   # the hour without PJM's forecast is dropped
    r = out[0]
    assert (r.pjm_forecast, r.q50) == (104_000.0, 102_000.0)
    assert (r.q50 - r.q10, r.q90 - r.q50) == (2_000.0, 3_000.0)


def test_pjm_forecast_csv_takes_latest_run_before_the_deadline(tmp_path):
    p = tmp_path / "f.csv"
    p.write_text("evaluated_at_utc,evaluated_at_ept,forecast_hour_beginning_utc,forecast_hour_beginning_ept,forecast_area,forecast_load_mw\n"
                 "1/26/2026 10:45:00 AM,x,1/27/2026 10:00:00 PM,x,RTO,150000\n"
                 "1/26/2026 2:45:00 PM,x,1/27/2026 10:00:00 PM,x,RTO,147000\n"
                 "1/26/2026 4:45:00 PM,x,1/27/2026 10:00:00 PM,x,RTO,140000\n"
                 "1/26/2026 2:45:00 PM,x,1/27/2026 10:00:00 PM,x,AEP,1\n")
    out = eia.pjm_forecast_from_csv(p)
    assert len(out) == 1 and out.loc[0, "pjm_real"] == 147000
    assert out.loc[0, "hour"] == pd.Timestamp("2026-01-27 17:00", tz="America/New_York")
    assert out.loc[0, "pjm_real_published_at"] == pd.Timestamp("2026-01-26 09:45", tz="America/New_York")

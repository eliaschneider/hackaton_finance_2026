"""Shared: the four contracts and their fixtures load and validate."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from contracts.schemas import (
    ApprovalResult, BacktestResult, Decision, Direction, ForecastRow, IndexRow, Order, Verdict,
    load_fixture,
)

ET = ZoneInfo("America/New_York")


@pytest.mark.parametrize("name", ["forecast_rows", "index_rows", "orders", "decisions", "backtest_result", "tiers", "pnl", "settlements", "observations"])
def test_fixtures_load_and_round_trip(name):
    rows = load_fixture(name)
    assert rows
    for r in rows:
        assert type(r).from_dict(r.to_dict()) == r


def test_forecast_row_rejects_bad_input():
    ok = dict(hour=datetime(2026, 1, 27, 18, tzinfo=ET), made_at=datetime(2026, 1, 26, 10, tzinfo=ET),
              q10=1, q50=2, q90=3, pjm_forecast=2, actual=None, model_id="m")
    ForecastRow(**ok)
    for bad in (dict(q10=3, q50=2), dict(made_at=datetime(2026, 1, 28, tzinfo=ET)),
                dict(hour=datetime(2026, 1, 27, 18))):
        with pytest.raises(ValueError):
            ForecastRow(**{**ok, **bad})


def test_order_and_decision():
    o = Order("x", date(2026, 1, 27), 18, "INC", 5, "WESTERN HUB", "r", "m")
    assert o.direction is Direction.INC and o.to_dict()["direction"] == "INC"
    with pytest.raises(ValueError):
        Order("x", date(2026, 1, 27), 24, "INC", 5, "WESTERN HUB", "r", "m")
    with pytest.raises(ValueError):
        Decision("x", "BLOCK", 5, ["INTERNAL_ERROR"], 1, 5, 0, "governor", datetime(2026, 1, 26, tzinfo=ET))
    d = Decision("x", "ESCALATE", 0, ["EVENT_REGIME"], 1, 5, 62, "governor", datetime(2026, 1, 26, tzinfo=ET))
    assert d.verdict is Verdict.ESCALATE
    assert ApprovalResult("REJECT") is ApprovalResult.REJECT


def test_index_row_bounds():
    with pytest.raises(ValueError):
        IndexRow(date(2026, 1, 27), "XYZ", 0, 0, 1, 0)
    with pytest.raises(ValueError):
        IndexRow(date(2026, 1, 27), "BGE", 101, 0, 1, 0)


def test_backtest_result_file(tmp_path):
    r = load_fixture("backtest_result")[0]
    r.write(tmp_path / "results.json")
    assert BacktestResult.read(tmp_path / "results.json") == r

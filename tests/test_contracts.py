"""Shared: the four contracts and their fixtures load and validate."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

import pandas as pd

from contracts.schemas import (
    ApprovalResult, BacktestResult, Decision, Direction, ForecastRow, IndexRow, Observation, Order,
    PnlRow, Settlement, TierRow, Verdict, load_fixture,
)

ET = ZoneInfo("America/New_York")


@pytest.mark.parametrize("name", ["forecast_rows", "index_rows", "orders", "decisions", "backtest_result",
                                  "tier_rows", "pnl_rows", "settlements", "observations"])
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


def _forecast(**kw):
    ok = dict(hour=datetime(2026, 1, 27, 18, tzinfo=ET), made_at=datetime(2026, 1, 26, 10, 59, tzinfo=ET),
              q10=1, q50=2, q90=3, pjm_forecast=2, actual=None, model_id="m")
    return ForecastRow(**{**ok, **kw})


def test_forecast_row_enforces_the_11am_day_before_deadline():
    _forecast()
    # same-day forecast, made before the hour but after the deadline
    with pytest.raises(ValueError, match="leakage"):
        _forecast(made_at=datetime(2026, 1, 27, 17, tzinfo=ET))
    with pytest.raises(ValueError, match="leakage"):
        _forecast(made_at=datetime(2026, 1, 26, 11, tzinfo=ET))  # the deadline itself is too late
    # an hour just after midnight still counts as its own ET day
    _forecast(hour=datetime(2026, 1, 27, 0, tzinfo=ET), made_at=datetime(2026, 1, 26, 10, tzinfo=ET))
    with pytest.raises(ValueError, match="leakage"):
        _forecast(hour=datetime(2026, 1, 27, 0, tzinfo=ET), made_at=datetime(2026, 1, 26, 12, tzinfo=ET))


def test_from_dict_accepts_datetime_shaped_days_and_rejects_unknown_keys():
    row = {"day": "2026-01-27T00:00:00", "zone": "BGE", "closure_da": 1, "closure_rt": 2, "confidence": 1, "n_observations": 0}
    assert IndexRow.from_dict(row).day == date(2026, 1, 27)
    with pytest.raises(ValueError, match="unknown"):
        IndexRow.from_dict({**row, "typo": 1})
    with pytest.raises(ValueError):
        IndexRow.from_dict({**row, "day": "not a date"})


def test_timestamp_day_is_normalised_to_date():
    r = IndexRow(pd.Timestamp("2026-01-27"), "BGE", 1, 2, 1, 0)
    assert r.day == date(2026, 1, 27) and type(r.day) is date
    o = Order("x", pd.Timestamp("2026-01-27"), 18, "INC", 5, "WESTERN HUB", "r", "m")
    assert o.day == date(2026, 1, 27) and type(o.day) is date
    with pytest.raises(ValueError):
        IndexRow(20260127, "BGE", 1, 2, 1, 0)


def test_nan_is_rejected():
    nan = float("nan")
    with pytest.raises(ValueError):
        Order("x", date(2026, 1, 27), 18, "INC", nan, "WESTERN HUB", "r", "m")
    with pytest.raises(ValueError):
        IndexRow(date(2026, 1, 27), "BGE", nan, 0, 1, 0)
    with pytest.raises(ValueError):
        _forecast(q50=nan)


def _decision(verdict, mw, limit=5.0):
    return Decision("x", verdict, mw, [], 1, limit, 0, "governor", datetime(2026, 1, 26, tzinfo=ET))


def test_decision_verdict_rules():
    _decision("APPROVE", 5.0)
    _decision("RESIZE", 5.0)
    _decision("RESIZE", 0.5)
    with pytest.raises(ValueError):
        _decision("RESIZE", 0.0)  # a resize to nothing is a BLOCK
    with pytest.raises(ValueError):
        _decision("RESIZE", 6.0)
    with pytest.raises(ValueError):
        _decision("APPROVE", 50.0)  # 50 MW against a 5 MW limit
    with pytest.raises(ValueError):
        _decision("APPROVE", float("nan"))


def test_order_ratio_is_optional_but_validated():
    assert Order("x", date(2026, 1, 27), 18, "INC", 5, "WESTERN HUB", "r", "m").ratio is None
    with pytest.raises(ValueError):
        Order("x", date(2026, 1, 27), 18, "INC", 5, "WESTERN HUB", "r", "m", ratio=-1)


def test_replay_table_rows_validate():
    TierRow(date(2026, 1, 27), 1, 1, 5.0, None, None, None, False, "warm-up")
    with pytest.raises(ValueError):
        TierRow(date(2026, 1, 27), 4, 1, 5.0, 0.8, 0.0, 0.5, False, "x")
    with pytest.raises(ValueError):
        PnlRow(date(2026, 1, 27), 1.0, 1.0, -1.0)
    with pytest.raises(ValueError):
        Settlement("x", date(2026, 1, 27), 18, 5.0, 1.0, 2.0, 5.0, "DONE")
    with pytest.raises(ValueError):
        Observation(date(2026, 1, 27), "BGE", "i", "closed", 1.5, 10, datetime(2026, 1, 26, tzinfo=ET), "u", "q", 1.0, "official")


def test_decisions_fixture_follows_the_verdict_rules():
    # the fixtures exist for the dashboard to be built on, so they must obey the contract and TEAM-PLAN
    orders = {o.id: o for o in load_fixture("orders")}
    for d in load_fixture("decisions"):
        o = orders[d.order_id]
        if d.verdict is Verdict.RESIZE:
            assert o.mw > d.approved_mw and "TIER_CAP" in d.reason_codes
        if d.verdict is Verdict.APPROVE:
            assert d.approved_mw == o.mw
        if d.verdict is Verdict.ESCALATE:
            assert len(d.reason_codes) == 1  # the first failing check decides
        if "TIER_CAP" in d.reason_codes and d.verdict is Verdict.RESIZE:
            assert o.mw <= 3.0 * d.tier_limit_mw  # above 3x it escalates (fix 11)

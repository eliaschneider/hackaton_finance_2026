"""Governor: one test per reason code, plus fail-closed and day-level rules."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from contracts.schemas import Decision, IndexRow, Order, Verdict
from governor import checks
from governor.checks import GovState, evaluate, evaluate_day, event_levels, load_policy
from governor.log import (
    COLUMNS,
    append_decisions,
    read_decisions,
    reset_log,
    write_decisions_table,
    write_table_from_log,
)

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 1, 26, 10, 45, tzinfo=ET)
POLICY = load_policy()


def order(mw: float = 4.0, hour: int = 17, model_id: str = "lgbm-v1", oid: str | None = None) -> Order:
    return Order(
        id=oid or f"2026-01-27-H{hour:02d}-INC",
        day=date(2026, 1, 27),
        hour=hour,
        direction="INC",
        mw=mw,
        location="WESTERN HUB",
        reason="test",
        model_id=model_id,
    )


def state(**kw) -> GovState:
    base = GovState(
        now=NOW,
        data_as_of=NOW - timedelta(hours=1),
        tier=2,
        pnl_day=0.0,
        drawdown=0.0,
        coverage_80=0.8,
    )
    return replace(base, **kw)


def test_policy_values_used_by_team_plan():
    assert POLICY["checks"]["escalate_if_over_limit_factor"] == 3.0
    assert POLICY["promoted_model"] == "lgbm-v1"


def test_clean_order_is_approved():
    d = evaluate(order(20), state())
    assert isinstance(d, Decision)
    assert d.verdict == Verdict.APPROVE
    assert d.approved_mw == 20
    assert d.reason_codes == []
    assert d.tier == 2 and d.tier_limit_mw == 25
    assert d.approver == "governor"
    assert d.decided_at == NOW


def test_stale_data_blocks():
    d = evaluate(order(), state(data_as_of=NOW - timedelta(hours=31)))
    assert d.verdict == Verdict.BLOCK and "STALE_DATA" in d.reason_codes and d.approved_mw == 0


def test_future_data_time_is_stale():
    d = evaluate(order(), state(data_as_of=NOW + timedelta(days=3)))
    assert d.verdict == Verdict.BLOCK and "STALE_DATA" in d.reason_codes


def test_missing_data_time_is_stale():
    d = evaluate(order(), state(data_as_of=None))
    assert d.verdict == Verdict.BLOCK and "STALE_DATA" in d.reason_codes


def test_model_not_promoted_blocks():
    d = evaluate(order(model_id="pjm-band"), state())
    assert d.verdict == Verdict.BLOCK and "MODEL_NOT_PROMOTED" in d.reason_codes


def test_promoted_model_override_from_state():
    d = evaluate(order(model_id="pjm-band"), state(promoted_model="pjm-band"))
    assert d.verdict == Verdict.APPROVE


def test_tier_cap_resizes():
    d = evaluate(order(35), state())
    assert d.verdict == Verdict.RESIZE and d.approved_mw == 25 and d.reason_codes == ["TIER_CAP"]


def test_tier_cap_far_over_escalates():
    d = evaluate(order(80), state())
    assert d.verdict == Verdict.ESCALATE and d.approved_mw == 0 and d.reason_codes == ["TIER_CAP"]


def test_fixture_cases_tier_1():
    assert evaluate(order(12), state(tier=1)).verdict == Verdict.RESIZE  # 12 <= 3 x 5
    assert evaluate(order(60), state(tier=1)).verdict == Verdict.ESCALATE


def test_tier_zero_blocks_everything():
    d = evaluate(order(1), state(tier=0))
    assert d.verdict == Verdict.BLOCK and "TIER_CAP" in d.reason_codes and d.tier_limit_mw == 0


def test_daily_loss_stop_blocks():
    d = evaluate(order(), state(pnl_day=-5000.0))
    assert d.verdict == Verdict.BLOCK and "DAILY_LOSS_STOP" in d.reason_codes


def test_drawdown_stop_blocks():
    d = evaluate(order(), state(drawdown=15000.0))
    assert d.verdict == Verdict.BLOCK and "DRAWDOWN_STOP" in d.reason_codes


def test_calibration_breach_blocks():
    d = evaluate(order(), state(coverage_80=0.40))
    assert d.verdict == Verdict.BLOCK and "CALIBRATION_BREACH" in d.reason_codes
    d = evaluate(order(), state(coverage_80=None))
    assert d.verdict == Verdict.BLOCK and "CALIBRATION_BREACH" in d.reason_codes


def test_weather_alert_escalates_even_small_order():
    d = evaluate(order(1), state(weather_alert=True))
    assert d.verdict == Verdict.ESCALATE and d.reason_codes == ["WEATHER_ALERT"]


def test_event_regime_headline_drops_tier_and_escalates():
    d = evaluate(order(20), state(headline=30.0))
    assert d.verdict == Verdict.ESCALATE
    assert d.tier == 1 and d.tier_limit_mw == 5
    assert d.reason_codes == ["EVENT_REGIME", "TIER_CAP"]
    assert d.index_level == 30.0


def test_event_regime_any_zone():
    d = evaluate(order(4), state(zone_max=50.0, headline=12.0))
    assert d.verdict == Verdict.ESCALATE and d.reason_codes == ["EVENT_REGIME"] and d.tier == 1


def test_event_regime_below_thresholds_is_quiet():
    d = evaluate(order(4), state(zone_max=49.9, headline=29.9))
    assert d.verdict == Verdict.APPROVE


def test_event_regime_at_tier_1_drops_to_zero_and_blocks():
    d = evaluate(order(4), state(tier=1, headline=40.0))
    assert d.verdict == Verdict.BLOCK and d.tier == 0
    assert d.reason_codes == ["EVENT_REGIME", "TIER_CAP"]


def test_block_wins_and_lists_all_codes():
    d = evaluate(order(80), state(data_as_of=None, headline=40.0))
    assert d.verdict == Verdict.BLOCK
    assert d.reason_codes[0] == "STALE_DATA"
    assert "EVENT_REGIME" in d.reason_codes and "TIER_CAP" in d.reason_codes


def test_exception_blocks_with_internal_error(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(checks, "_tier_limit", boom)
    d = evaluate(order(), state())
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"] and d.approved_mw == 0


def test_bad_state_blocks():
    d = evaluate(order(), state(tier=7))
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"]
    d = evaluate(order(), None)  # type: ignore[arg-type]
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"]


def test_bad_policy_blocks():
    d = evaluate(order(), state(), policy={})
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"]


NAN, INF = float("nan"), float("inf")


@pytest.mark.parametrize("mw", [NAN, INF])
def test_non_finite_mw_blocks(mw):
    o = Order(id="x", day=date(2026, 1, 27), hour=17, direction="INC", mw=mw,
              location="WESTERN HUB", reason="t", model_id="lgbm-v1")
    d = evaluate(o, state())
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"] and d.approved_mw == 0


@pytest.mark.parametrize("field", ["headline", "zone_max", "pnl_day", "drawdown", "coverage_80"])
@pytest.mark.parametrize("bad", [NAN, INF, -INF])
def test_non_finite_state_blocks(field, bad):
    d = evaluate(order(), state(**{field: bad}))
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"]


def test_naive_now_blocks():
    d = evaluate(order(), state(now=datetime(2026, 1, 26, 10, 45)))
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"]


def test_deterministic():
    s = state(headline=35.0)
    assert evaluate(order(20), s) == evaluate(order(20), s)


# --- day-level rules ------------------------------------------------------------------


def test_tier_hours_keeps_largest_ratios():
    orders = [order(4, hour=h) for h in range(10, 16)]
    ratios = {o.id: r for o, r in zip(orders, [1.1, 3.0, 1.5, 2.5, 1.2, 2.0])}
    ds = evaluate_day(orders, state(tier=1, ratios=ratios))
    kept = [o.hour for o, d in zip(orders, ds) if d.verdict == Verdict.APPROVE]
    assert kept == [11, 12, 13, 15]
    for o, d in zip(orders, ds):
        if o.hour in (10, 14):
            assert d.verdict == Verdict.BLOCK and "TIER_HOURS" in d.reason_codes


def test_tier_hours_unlimited_at_tier_2():
    orders = [order(4, hour=h) for h in range(10, 20)]
    ds = evaluate_day(orders, state(tier=2))
    assert all(d.verdict == Verdict.APPROVE for d in ds)


def test_tier_hours_counts_distinct_hours():
    orders = [order(1, hour=10, oid=f"a{i}") for i in range(5)] + [order(1, hour=h) for h in (11, 12, 13, 14)]
    ratios = {o.id: 2.0 for o in orders}
    ratios.update({"a0": 9.0, "2026-01-27-H14-INC": 1.0})
    ds = evaluate_day(orders, state(tier=1, ratios=ratios))
    kept = sorted({o.hour for o, d in zip(orders, ds) if d.verdict == Verdict.APPROVE})
    assert kept == [10, 11, 12, 13]  # five orders in hour 10 use one of the four hours
    assert ds[-1].verdict == Verdict.BLOCK and "TIER_HOURS" in ds[-1].reason_codes


def test_tier_hours_missing_ratio_fails_closed():
    orders = [order(4, hour=h) for h in range(10, 16)]
    ds = evaluate_day(orders, state(tier=1, ratios={orders[0].id: 2.0}))
    assert all(d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"] for d in ds)


def test_tier_hours_nan_ratio_fails_closed():
    orders = [order(4, hour=h) for h in range(10, 16)]
    ratios = {o.id: 2.0 for o in orders} | {orders[0].id: float("nan")}
    ds = evaluate_day(orders, state(tier=1, ratios=ratios))
    assert all(d.reason_codes == ["INTERNAL_ERROR"] for d in ds)


def test_bid_band_and_adjacent_hours_not_evaluated():
    assert checks.NOT_EVALUATED == ("BID_BAND", "ADJACENT_HOURS")
    ds = evaluate_day([order(50, hour=h) for h in (9, 10, 11)], state(tier=3))
    assert all(d.verdict == Verdict.APPROVE for d in ds)


def test_evaluate_day_fails_closed(monkeypatch):
    monkeypatch.setattr(checks, "_apply_hours_rule", lambda *a, **k: 1 / 0)
    ds = evaluate_day([order(4, hour=1), order(4, hour=2)], state())
    assert all(d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"] for d in ds)


# --- index wiring ---------------------------------------------------------------------


def test_event_levels_reads_da_for_day_and_rt_for_day_before():
    rows = [
        IndexRow(date(2026, 1, 27), "PEPCO", closure_da=20, closure_rt=90, confidence=1, n_observations=1),
        IndexRow(date(2026, 1, 27), "DOM", closure_da=10, closure_rt=10, confidence=1, n_observations=1),
        IndexRow(date(2026, 1, 26), "PEPCO", closure_da=0, closure_rt=60, confidence=1, n_observations=1),
        IndexRow(date(2026, 1, 26), "DOM", closure_da=0, closure_rt=0, confidence=1, n_observations=1),
    ]
    inst = [{"zone": "PEPCO", "headcount": 100}, {"zone": "DOM", "headcount": 300}]
    headline, zone_max = event_levels(rows, inst, date(2026, 1, 27))
    # D: da headline (20*100+10*300)/400 = 12.5; D-1: rt headline 60*100/400 = 15. Morning 90 on D is ignored.
    assert headline == 15.0
    assert zone_max == 60.0


# --- decision log ---------------------------------------------------------------------


def test_decision_log_round_trip(tmp_path):
    o = order(35)
    d = evaluate(o, state())
    append_decisions([d], tmp_path, inputs=[{"order": o.to_dict()}])
    append_decisions([d], tmp_path)
    back = read_decisions(tmp_path)
    assert back == [d]  # same order and approver: latest kept
    line = json.loads((tmp_path / "decisions.jsonl").read_text().splitlines()[0])
    assert line["inputs"]["order"]["mw"] == 35
    path = write_decisions_table([d], tmp_path)
    assert path.name == "decisions.parquet" and path.exists()


def test_decision_log_keeps_latest_per_order_and_approver(tmp_path):
    d = evaluate(order(35), state())
    human = replace(d, verdict=Verdict.APPROVE, approved_mw=25.0, approver="dashboard", reason_codes=["HUMAN_APPROVED"])
    append_decisions([d, human], tmp_path)
    append_decisions([d], tmp_path)  # a re-run without reset must not duplicate
    assert read_decisions(tmp_path) == [d, human]
    reset_log(tmp_path)
    assert read_decisions(tmp_path) == []


def test_empty_decisions_table_has_schema(tmp_path):
    import pandas as pd

    df = pd.read_parquet(write_decisions_table([], tmp_path))
    assert list(df.columns) == COLUMNS and len(df) == 0
    append_decisions([evaluate(order(4), state())], tmp_path)
    assert len(pd.read_parquet(write_table_from_log(tmp_path))) == 1

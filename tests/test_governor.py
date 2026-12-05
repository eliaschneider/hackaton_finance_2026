"""Governor checks: one test per check, fail-closed paths, human decision, reason codes."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from contracts.schemas import REASON_CODES, Order, Verdict
from governor import checks, log
from governor.types import GovernorState

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 1, 26, 10, 30, tzinfo=ET)
POLICY = checks.load_policy()


def state(**kw) -> GovernorState:
    base = dict(
        now=NOW, data_asof=NOW - timedelta(hours=2), promoted_model="lgbm-v1", earned_tier=1,
        event_headline=0.0, event_max_zone=0.0, event_max_zone_name="DOM", pnl_last_day=0.0, drawdown=0.0,
    )
    base.update(kw)
    return GovernorState(**base)


def order(hour: int = 17, mw: float = 3.0, ratio: float = 1.5, model_id: str = "lgbm-v1") -> Order:
    return Order(id=f"o{hour}", day=date(2026, 1, 27), hour=hour, direction="INC", mw=mw,
                 location="WESTERN HUB", reason="test", model_id=model_id, ratio=ratio)


def one(o: Order, s: GovernorState):
    return checks.evaluate_day([o], s, POLICY)[0]


def test_approve_within_limit():
    d = one(order(mw=3.0), state())
    assert d.verdict == Verdict.APPROVE and d.approved_mw == 3.0 and d.reason_codes == []
    assert d.tier == 1 and d.tier_limit_mw == 5 and d.approver == "governor" and d.decided_at == NOW


def test_resize_at_2_4x():
    d = one(order(mw=12.0), state())
    assert d.verdict == Verdict.RESIZE and d.approved_mw == 5 and d.reason_codes == ["TIER_CAP"]


def test_escalate_over_3x():
    d = one(order(mw=16.0), state())
    assert d.verdict == Verdict.ESCALATE and d.approved_mw == 0 and d.reason_codes == ["TIER_CAP"]


def test_event_regime_escalates_with_step_down():
    s = state(earned_tier=2, event_headline=35.0, event_max_zone=60.0)
    assert checks.tier_in_force(s, POLICY) == (1, True)
    d = one(order(mw=12.0), s)
    assert d.verdict == Verdict.ESCALATE and d.approved_mw == 0
    assert d.reason_codes == ["EVENT_REGIME", "TIER_CAP"]
    assert d.tier == 1 and d.tier_limit_mw == 5 and d.index_level == 60.0
    d = one(order(mw=3.0), s)
    assert d.verdict == Verdict.ESCALATE and d.reason_codes == ["EVENT_REGIME"]


def test_event_regime_any_zone_only():
    assert checks.tier_in_force(state(earned_tier=3, event_headline=10, event_max_zone=50), POLICY) == (2, True)
    assert checks.tier_in_force(state(earned_tier=3, event_headline=29, event_max_zone=49), POLICY) == (3, False)


def test_tier_0_blocks():
    d = one(order(), state(earned_tier=0))
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["TIER_CAP"] and d.tier == 0
    d = one(order(), state(earned_tier=1, event_headline=40))
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["EVENT_REGIME", "TIER_CAP"]


def test_hours_rule_keeps_top_4_by_ratio():
    ratios = [1.1, 2.0, 1.5, 3.0, 1.2, 2.0, 1.0]
    orders = [order(hour=h, mw=3.0, ratio=r) for h, r in zip(range(10, 17), ratios)]
    ds = checks.evaluate_day(orders, state(), POLICY)
    assert [d.order_id for d in ds] == [o.id for o in orders]
    kept = {d.order_id for d in ds if d.verdict == Verdict.APPROVE}
    assert kept == {"o11", "o12", "o13", "o15"}  # 3.0, 2.0 (h11), 2.0 (h15), 1.5
    for d in ds:
        if d.order_id not in kept:
            assert d.verdict == Verdict.BLOCK and d.reason_codes == ["TIER_HOURS"]


def test_hours_rule_ignores_already_blocked_orders():
    orders = [order(hour=h, ratio=5.0, model_id="other") for h in range(3)] + [order(hour=h) for h in range(3, 7)]
    ds = checks.evaluate_day(orders, state(), POLICY)
    assert [d.verdict for d in ds[3:]] == [Verdict.APPROVE] * 4


def test_no_hours_limit_at_tier_2():
    ds = checks.evaluate_day([order(hour=h) for h in range(10)], state(earned_tier=2), POLICY)
    assert all(d.verdict == Verdict.APPROVE for d in ds)


def test_stale_data_blocks():
    d = one(order(), state(data_asof=NOW - timedelta(hours=31)))
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["STALE_DATA"]


def test_wrong_model_blocks():
    d = one(order(model_id="pjm-band"), state())
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["MODEL_NOT_PROMOTED"]


def test_daily_loss_stop_blocks_before_event():
    d = one(order(), state(pnl_last_day=-5000.0, event_headline=50))
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["DAILY_LOSS_STOP"]
    assert one(order(), state(pnl_last_day=-4999.0)).verdict == Verdict.APPROVE


def test_drawdown_stop_blocks():
    d = one(order(), state(drawdown=15000.0))
    assert d.verdict == Verdict.BLOCK and d.reason_codes == ["DRAWDOWN_STOP"]


def test_exception_in_one_order_blocks_that_order(monkeypatch):
    real = checks._limit_check

    def boom(o, *a, **kw):
        if o.hour == 12:
            raise RuntimeError("boom")
        return real(o, *a, **kw)

    monkeypatch.setattr(checks, "_limit_check", boom)
    ds = checks.evaluate_day([order(hour=11), order(hour=12)], state(), POLICY)
    assert ds[0].verdict == Verdict.APPROVE
    assert ds[1].verdict == Verdict.BLOCK and ds[1].reason_codes == ["INTERNAL_ERROR"] and ds[1].approved_mw == 0


def test_broken_state_blocks_everything():
    ds = checks.evaluate_day([order(hour=1), order(hour=2)], None, POLICY)
    assert all(d.verdict == Verdict.BLOCK and d.reason_codes == ["INTERNAL_ERROR"] for d in ds)
    assert all(d.tier == 0 and d.tier_limit_mw == 0 and d.decided_at.tzinfo is not None for d in ds)


def test_broken_policy_blocks_everything():
    ds = checks.evaluate_day([order()], state(), {})
    assert ds[0].verdict == Verdict.BLOCK and ds[0].reason_codes == ["INTERNAL_ERROR"]
    assert ds[0].decided_at == NOW


def test_evaluate_single_order_wrapper():
    assert checks.evaluate(order(mw=12.0), state(), POLICY).verdict == Verdict.RESIZE


def test_human_decision_both_ways():
    o = order(mw=12.0)
    esc = one(o, state(earned_tier=2, event_headline=40))
    later = NOW + timedelta(minutes=5)
    yes = checks.human_decision(o, esc, True, "dashboard", later)
    assert yes.verdict == Verdict.APPROVE and yes.approved_mw == 5 and yes.reason_codes == ["HUMAN_APPROVED"]
    assert yes.approver == "dashboard" and yes.decided_at == later and yes.tier == esc.tier
    no = checks.human_decision(o, esc, False, "dashboard", later)
    assert no.verdict == Verdict.BLOCK and no.approved_mw == 0 and no.reason_codes == ["HUMAN_REJECTED"]


def test_all_emitted_reason_codes_are_known():
    states = [
        state(), state(earned_tier=0), state(earned_tier=2, event_headline=40), state(drawdown=1e6),
        state(pnl_last_day=-1e6), state(data_asof=NOW - timedelta(days=3)), state(promoted_model="x"), None,
    ]
    orders = [order(hour=h, mw=mw, ratio=h) for h, mw in enumerate([1, 3, 6, 12, 16, 40, 100])]
    seen = set()
    for s in states:
        for d in checks.evaluate_day(orders, s, POLICY):
            seen.update(d.reason_codes)
    esc = one(order(mw=16), state())
    for ok in (True, False):
        seen.update(checks.human_decision(order(mw=16), esc, ok, "dashboard", NOW).reason_codes)
    assert seen <= set(REASON_CODES)
    assert {"TIER_CAP", "TIER_HOURS", "EVENT_REGIME", "INTERNAL_ERROR"} <= seen


def test_log_round_trip(tmp_path):
    path = tmp_path / "sub" / "decisions.jsonl"
    s = state()
    for o in (order(hour=1), order(hour=2, mw=12)):
        log.append(path, o, checks.evaluate(o, s, POLICY), s)
    rows = log.read(path)
    assert len(rows) == 2
    assert rows[1]["decision"]["verdict"] == "RESIZE" and rows[1]["order"]["mw"] == 12
    assert rows[1]["state"]["earned_tier"] == 1 and rows[1]["decision"]["reason_codes"] == ["TIER_CAP"]

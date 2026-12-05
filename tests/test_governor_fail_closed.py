"""Fail-closed cases from the PR 9 review: NaN/inf inputs and data stamped after the decision."""

from __future__ import annotations

from dataclasses import fields
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from contracts.schemas import Order, Verdict
from governor.checks import evaluate, evaluate_day, load_policy
from governor.types import GovernorState

ET = ZoneInfo("America/New_York")
NOW = datetime(2026, 1, 26, 10, 45, tzinfo=ET)
POLICY = load_policy()
NAN, INF = float("nan"), float("inf")


def state(**kw) -> GovernorState:
    base = dict(now=NOW, data_asof=NOW - timedelta(hours=1), promoted_model="lgbm-v1", earned_tier=2,
                event_headline=0.0, event_max_zone=0.0, event_max_zone_name="DOM", pnl_last_day=0.0, drawdown=0.0)
    base.update(kw)
    names = {f.name for f in fields(GovernorState)}
    return GovernorState(**{k: v for k, v in base.items() if k in names})


def order(mw: float = 4.0, ratio: float = 2.0, hour: int = 17) -> Order:
    return Order(id=f"o{hour}", day=date(2026, 1, 27), hour=hour, direction="INC", mw=mw,
                 location="WESTERN HUB", reason="t", model_id="lgbm-v1", ratio=ratio)


def blocked(d) -> bool:
    return d.verdict == Verdict.BLOCK and d.approved_mw == 0


def test_baseline_approves():
    assert evaluate(order(), state(), POLICY).verdict == Verdict.APPROVE


@pytest.mark.parametrize("mw", [NAN, INF])
def test_non_finite_mw_blocks(mw):
    d = evaluate(order(mw=mw), state(), POLICY)
    assert blocked(d) and d.reason_codes == ["INTERNAL_ERROR"]


def test_nan_ratio_blocks():
    assert blocked(evaluate(order(ratio=NAN), state(), POLICY))


@pytest.mark.parametrize("field", ["event_headline", "event_max_zone", "pnl_last_day", "drawdown"])
@pytest.mark.parametrize("bad", [NAN, INF, -INF])
def test_non_finite_state_blocks(field, bad):
    d = evaluate(order(), state(**{field: bad}), POLICY)
    assert blocked(d) and d.reason_codes == ["INTERNAL_ERROR"]


def test_non_finite_state_blocks_whole_day():
    ds = evaluate_day([order(hour=h) for h in (10, 11)], state(pnl_last_day=NAN), POLICY)
    assert all(blocked(d) for d in ds)


def test_future_data_is_stale():
    d = evaluate(order(), state(data_asof=NOW + timedelta(days=3)), POLICY)
    assert blocked(d) and d.reason_codes == ["STALE_DATA"]


def test_naive_data_time_blocks():
    assert blocked(evaluate(order(), state(data_asof=datetime(2026, 1, 26, 9)), POLICY))

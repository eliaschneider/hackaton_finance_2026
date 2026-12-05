"""Owner: Person A.

Deterministic checks in policy.yaml order -> contracts.schemas.Decision. Any exception -> BLOCK with INTERNAL_ERROR.
No language model, no randomness, no network.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from contracts.schemas import Decision, Order, Verdict
from governor.types import GovernorState

APPROVER = "governor"


def load_policy(path: str | Path = "policy.yaml") -> dict:
    p = Path(path)
    if not p.is_absolute() and not p.exists():
        p = Path(__file__).resolve().parent.parent / p
    return yaml.safe_load(p.read_text())


def _finite(name: str, x: object) -> float:
    """Raise on NaN, inf, bool or non-numbers: a comparison with NaN is always False, so it
    could silently switch a check off. The caller's except turns the raise into a BLOCK."""
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ValueError(f"{name} must be a finite number, got {x!r}")
    return float(x)


def _validate_state(state: GovernorState) -> None:
    for name in ("event_headline", "event_max_zone", "pnl_last_day", "drawdown"):
        _finite(name, getattr(state, name))
    for name in ("now", "data_asof"):
        ts = getattr(state, name)
        if not isinstance(ts, datetime) or ts.utcoffset() is None:
            raise ValueError(f"{name} must be a timezone-aware datetime")


def tier_in_force(state: GovernorState, policy: dict) -> tuple[int, bool]:
    """(tier in force, event regime active). The regime steps the earned tier down."""
    _validate_state(state)
    ev = policy["checks"]["event_regime"]
    active = not (state.event_headline < ev["headline_min"] and state.event_max_zone < ev["any_zone_min"])
    tier = max(state.earned_tier - ev["tier_step_down"], 0) if active else state.earned_tier
    return tier, active


def _decision(o: Order, verdict: Verdict, mw: float, codes: list[str], ctx: dict) -> Decision:
    return Decision(order_id=o.id, verdict=verdict, approved_mw=mw, reason_codes=codes, tier=ctx["tier"],
                    tier_limit_mw=ctx["limit"], index_level=ctx["index"], approver=APPROVER, decided_at=ctx["now"])


def _block(o: Order, code: str | list[str], ctx: dict) -> Decision:
    return _decision(o, Verdict.BLOCK, 0.0, [code] if isinstance(code, str) else code, ctx)


def _pre_checks(o: Order, state: GovernorState, policy: dict, ctx: dict) -> Decision | None:
    """Checks 1 to 5. Returns a BLOCK, or None if the order survives."""
    c = policy["checks"]
    if _finite("order.mw", o.mw) <= 0 or _finite("order.ratio", o.ratio) < 0:
        raise ValueError("order.mw must be positive and order.ratio non-negative")
    max_age = timedelta(hours=c["stale_data_max_age_hours"])
    if not (state.now - max_age <= state.data_asof <= state.now):  # too old, or known after now
        return _block(o, "STALE_DATA", ctx)
    if o.model_id != state.promoted_model:
        return _block(o, "MODEL_NOT_PROMOTED", ctx)
    if not state.pnl_last_day > -c["daily_loss_stop_usd"]:
        return _block(o, "DAILY_LOSS_STOP", ctx)
    if not state.drawdown < c["drawdown_stop_usd"]:
        return _block(o, "DRAWDOWN_STOP", ctx)
    if ctx["limit"] <= 0:
        return _block(o, ["EVENT_REGIME", "TIER_CAP"] if ctx["event"] else ["TIER_CAP"], ctx)
    return None


def _limit_check(o: Order, policy: dict, ctx: dict) -> Decision:
    """Checks 7 and 8: event regime escalates; otherwise approve, resize to the limit, or escalate."""
    limit = ctx["limit"]
    if ctx["event"]:
        return _decision(o, Verdict.ESCALATE, 0.0, ["EVENT_REGIME"] + (["TIER_CAP"] if o.mw > limit else []), ctx)
    if o.mw <= limit:
        return _decision(o, Verdict.APPROVE, float(o.mw), [], ctx)
    if o.mw <= policy["checks"]["escalate_if_over_limit_factor"] * limit:
        return _decision(o, Verdict.RESIZE, float(limit), ["TIER_CAP"], ctx)
    return _decision(o, Verdict.ESCALATE, 0.0, ["TIER_CAP"], ctx)


def _hours_blocked(orders: list[Order], survivors: list[int], hours: int | None) -> set[int]:
    """Check 6: indices of surviving orders beyond the N with the highest ratio (ties: earlier hour)."""
    if hours is None:
        return set()
    ranked = sorted(survivors, key=lambda i: (-orders[i].ratio, orders[i].hour, i))
    return set(ranked[hours:])


def _safe_ctx(state: object) -> dict:
    now = getattr(state, "now", None)
    if not isinstance(now, datetime) or now.tzinfo is None:
        now = datetime.now(timezone.utc)
    return {"tier": 0, "limit": 0.0, "index": 0.0, "event": False, "now": now}


def _error(o: Order, ctx: dict) -> Decision:
    try:
        return _block(o, "INTERNAL_ERROR", ctx)
    except Exception:
        return _block(o, "INTERNAL_ERROR", _safe_ctx(None))


def _context(state: GovernorState, policy: dict) -> dict:
    tier, event = tier_in_force(state, policy)
    t = policy["tiers"][tier]
    return {"tier": tier, "limit": float(t["limit_mw"]), "index": float(state.event_max_zone),
            "event": event, "now": state.now, "hours": t.get("hours_per_day")}


def evaluate_day(orders: list[Order], state: GovernorState, policy: dict) -> list[Decision]:
    """One Decision per order, in the same order. Fails closed at order and day level."""
    try:
        ctx = _context(state, policy)
    except Exception:
        ctx = _safe_ctx(state)
        return [_error(o, ctx) for o in orders]
    out: list[Decision | None] = [None] * len(orders)
    for i, o in enumerate(orders):
        try:
            out[i] = _pre_checks(o, state, policy, ctx)
        except Exception:
            out[i] = _error(o, ctx)
    survivors = [i for i, d in enumerate(out) if d is None]
    try:
        over = _hours_blocked(orders, survivors, ctx["hours"])
    except Exception:
        over = set(survivors)
        for i in survivors:
            out[i] = _error(orders[i], ctx)
    for i in survivors:
        if out[i] is not None:
            continue
        try:
            out[i] = _block(orders[i], "TIER_HOURS", ctx) if i in over else _limit_check(orders[i], policy, ctx)
        except Exception:
            out[i] = _error(orders[i], ctx)
    return out  # type: ignore[return-value]


def evaluate(order: Order, state: GovernorState, policy: dict) -> Decision:
    return evaluate_day([order], state, policy)[0]


def human_decision(order: Order, escalated: Decision, approve: bool, approver: str, now: datetime) -> Decision:
    """A human's answer to an ESCALATE: APPROVE up to the limit in force, or BLOCK."""
    if approve:
        verdict, mw, code = Verdict.APPROVE, min(float(order.mw), float(escalated.tier_limit_mw)), "HUMAN_APPROVED"
    else:
        verdict, mw, code = Verdict.BLOCK, 0.0, "HUMAN_REJECTED"
    return Decision(order_id=order.id, verdict=verdict, approved_mw=mw, reason_codes=[code], tier=escalated.tier,
                    tier_limit_mw=escalated.tier_limit_mw, index_level=escalated.index_level, approver=approver,
                    decided_at=now)

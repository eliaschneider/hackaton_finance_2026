"""Owner: Person A.

Deterministic risk governor. Every proposed Order gets a contracts.schemas.Decision.

Rules, in policy.yaml order. Every check that fires adds its reason code; the most severe
outcome decides the verdict (BLOCK > ESCALATE > RESIZE > APPROVE):

  STALE_DATA           inputs older than checks.stale_data_max_age_hours, or no time at all  BLOCK
  MODEL_NOT_PROMOTED   order.model_id is not the promoted champion                         BLOCK
  BID_BAND             bid price outside checks.bid_band_usd (only if a price is given)     BLOCK
  DAILY_LOSS_STOP      last settled day lost at least checks.daily_loss_stop_usd             BLOCK
  DRAWDOWN_STOP        drawdown at least checks.drawdown_stop_usd                           BLOCK
  CALIBRATION_BREACH   rolling 80% coverage outside checks.calibration_band (or unknown)    BLOCK
  EVENT_REGIME         closure headline >= 30 or any zone >= 50: tier drops one step        ESCALATE
  WEATHER_ALERT        extreme-weather alert in force                                       ESCALATE
  TIER_CAP             tier limit 0: BLOCK; > factor x limit: ESCALATE; > limit: RESIZE
Day-level (evaluate_day):
  TIER_HOURS           more orders than the tier's hours_per_day: keep the largest |d|/s    BLOCK
  ADJACENT_HOURS       approved MW over any 3 consecutive hours above checks.max_adjacent_mw RESIZE/BLOCK

Fails closed: any exception, bad state or bad policy gives BLOCK with INTERNAL_ERROR.
No language model is involved; the agent's free text (Order.reason) is never read.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

from contracts.schemas import Decision, IndexRow, Order, Verdict

POLICY_PATH = Path(__file__).resolve().parent.parent / "policy.yaml"
APPROVER = "governor"


def load_policy(path: str | Path = POLICY_PATH) -> dict:
    return yaml.safe_load(Path(path).read_text())


@dataclass(frozen=True)
class GovState:
    """Everything the governor may look at for one delivery day. Built by replay.

    tier: tier in force for the delivery day (scores through D-2, see governor.tiers).
    pnl_day / drawdown: simulated P&L of the last settled day (<= D-2) and drawdown (>= 0).
    coverage_80: rolling-window coverage from governor.tiers.window_stats.
    headline / zone_max: from event_levels(); index_level in the Decision is the headline.
    ratios: order id -> |d|/s, used by the hours rule (falls back to MW).
    bid_prices: order id -> bid in $/MWh; BID_BAND is not evaluated without one.
    promoted_model: overrides policy.yaml promoted_model (e.g. from out/archil/comparison.json).
    """

    now: datetime
    data_as_of: datetime | None
    tier: int
    pnl_day: float
    drawdown: float
    coverage_80: float | None
    headline: float = 0.0
    zone_max: float = 0.0
    weather_alert: bool = False
    promoted_model: str | None = None
    ratios: dict[str, float] = field(default_factory=dict)
    bid_prices: dict[str, float] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Index wiring (TEAM-PLAN fixes 9 and 10)
# ---------------------------------------------------------------------------


def event_levels(rows: list[IndexRow], institutions: list[dict], day: date) -> tuple[float, float]:
    """(headline, zone_max) for delivery day D from closure_da of D and closure_rt of D-1.

    Both are known by 11:00 ET on D-1. Each level is the larger of the two versions.
    """
    from events.index import headline as _headline

    prev = day - timedelta(days=1)
    head = max(_headline(rows, institutions, day, "closure_da"), _headline(rows, institutions, prev, "closure_rt"))
    zones = [r.closure_da for r in rows if r.day == day] + [r.closure_rt for r in rows if r.day == prev]
    return float(head), float(max(zones, default=0.0))


# ---------------------------------------------------------------------------
# Single order
# ---------------------------------------------------------------------------


def _tier_limit(policy: dict, tier: int) -> float:
    if not isinstance(tier, int) or isinstance(tier, bool) or not 0 <= tier <= 3:
        raise ValueError(f"bad tier {tier!r}")
    return float(policy["tiers"][tier]["limit_mw"])


def _block_codes(order: Order, s: GovState, policy: dict) -> list[str]:
    c = policy["checks"]
    codes = []
    if s.data_as_of is None or s.now - s.data_as_of > timedelta(hours=c["stale_data_max_age_hours"]):
        codes.append("STALE_DATA")
    if order.model_id != (s.promoted_model or policy["promoted_model"]):
        codes.append("MODEL_NOT_PROMOTED")
    price = s.bid_prices.get(order.id)
    lo, hi = c["bid_band_usd"]
    if price is not None and not lo <= price <= hi:
        codes.append("BID_BAND")
    if s.pnl_day <= -c["daily_loss_stop_usd"]:
        codes.append("DAILY_LOSS_STOP")
    if s.drawdown >= c["drawdown_stop_usd"]:
        codes.append("DRAWDOWN_STOP")
    clo, chi = c["calibration_band"]
    if s.coverage_80 is None or not clo <= s.coverage_80 <= chi:
        codes.append("CALIBRATION_BREACH")
    return codes


def _in_event_regime(s: GovState, policy: dict) -> bool:
    e = policy["checks"]["event_regime"]
    return s.headline >= e["headline_min"] or s.zone_max >= e["any_zone_min"]


def _decide(order: Order, s: GovState, policy: dict) -> Decision:
    _tier_limit(policy, s.tier)  # validates the tier in force
    codes = _block_codes(order, s, policy)
    blocked = bool(codes)
    escalate = False
    tier = s.tier
    if _in_event_regime(s, policy):
        tier = max(0, tier - policy["checks"]["event_regime"]["tier_step_down"])
        codes.append("EVENT_REGIME")
        escalate = True
    if s.weather_alert and policy["checks"].get("weather_alert_escalates", True):
        codes.append("WEATHER_ALERT")
        escalate = True
    limit = _tier_limit(policy, tier)
    resize = False
    if limit <= 0:
        codes.append("TIER_CAP")
        blocked = True
    elif order.mw > policy["checks"]["escalate_if_over_limit_factor"] * limit:
        codes.append("TIER_CAP")
        escalate = True
    elif order.mw > limit:
        codes.append("TIER_CAP")
        resize = True

    if blocked:
        verdict, mw = Verdict.BLOCK, 0.0
    elif escalate:
        verdict, mw = Verdict.ESCALATE, 0.0
    elif resize:
        verdict, mw = Verdict.RESIZE, limit
    else:
        verdict, mw = Verdict.APPROVE, float(order.mw)
    return Decision(
        order_id=order.id,
        verdict=verdict,
        approved_mw=mw,
        reason_codes=codes,
        tier=tier,
        tier_limit_mw=limit,
        index_level=float(s.headline),
        approver=APPROVER,
        decided_at=s.now,
    )


def _internal_error(order: object, s: object) -> Decision:
    """The fallback must not raise: every field is read defensively."""
    now = getattr(s, "now", None)
    if not isinstance(now, datetime) or now.tzinfo is None:
        now = datetime.now().astimezone()
    tier = getattr(s, "tier", 0)
    tier = tier if isinstance(tier, int) and 0 <= tier <= 3 else 0
    return Decision(
        order_id=str(getattr(order, "id", "unknown")),
        verdict=Verdict.BLOCK,
        approved_mw=0.0,
        reason_codes=["INTERNAL_ERROR"],
        tier=tier,
        tier_limit_mw=0.0,
        index_level=0.0,
        approver=APPROVER,
        decided_at=now,
    )


def evaluate(order: Order, state: GovState, policy: dict | None = None) -> Decision:
    """Decide one order. Never raises; any problem is a BLOCK with INTERNAL_ERROR."""
    try:
        return _decide(order, state, load_policy() if policy is None else policy)
    except Exception:
        return _internal_error(order, state)


# ---------------------------------------------------------------------------
# One delivery day: per-order checks, then the hours rule, then adjacent hours
# ---------------------------------------------------------------------------

_LIVE = (Verdict.APPROVE, Verdict.RESIZE, Verdict.ESCALATE)


def _block(d: Decision, code: str) -> Decision:
    return replace(d, verdict=Verdict.BLOCK, approved_mw=0.0, reason_codes=[*d.reason_codes, code])


def _apply_hours_rule(orders: list[Order], ds: list[Decision], s: GovState, policy: dict) -> list[Decision]:
    out = list(ds)
    live = [i for i, d in enumerate(ds) if d.verdict in _LIVE]
    if not live:
        return out
    max_hours = policy["tiers"][ds[live[0]].tier]["hours_per_day"]
    if max_hours is None:
        return out
    ranked = sorted(live, key=lambda i: (-s.ratios.get(orders[i].id, orders[i].mw), orders[i].hour))
    for i in ranked[max_hours:]:
        out[i] = _block(ds[i], "TIER_HOURS")
    return out


def _apply_adjacent_rule(orders: list[Order], ds: list[Decision], policy: dict) -> list[Decision]:
    cap = float(policy["checks"]["max_adjacent_mw"])
    out = list(ds)
    by_hour: dict[int, float] = {}
    for i in sorted(range(len(orders)), key=lambda i: orders[i].hour):
        h, d = orders[i].hour, out[i]
        if d.approved_mw <= 0:
            continue
        room = cap - by_hour.get(h - 2, 0.0) - by_hour.get(h - 1, 0.0) - by_hour.get(h, 0.0)
        if d.approved_mw > room:
            if room <= 0:
                d = _block(d, "ADJACENT_HOURS")
            else:
                d = replace(d, verdict=Verdict.RESIZE, approved_mw=room, reason_codes=[*d.reason_codes, "ADJACENT_HOURS"])
            out[i] = d
        by_hour[h] = by_hour.get(h, 0.0) + d.approved_mw
    return out


def evaluate_day(orders: list[Order], state: GovState, policy: dict | None = None) -> list[Decision]:
    """Decide all orders for one delivery day, in input order. Never raises."""
    try:
        policy = load_policy() if policy is None else policy
        ds = [evaluate(o, state, policy) for o in orders]
        ds = _apply_hours_rule(orders, ds, state, policy)
        return _apply_adjacent_rule(orders, ds, policy)
    except Exception:
        return [_internal_error(o, state) for o in orders]

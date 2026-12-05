"""Owner: Person A.

Simulated settlement against historical Western Hub prices. INC earns (DA - RT) x MW, DEC earns
(RT - DA) x MW. No fees, no market impact. Produces contracts.schemas.Settlement and PnlRow.
"""

from __future__ import annotations

from datetime import date

from contracts.schemas import Decision, Direction, Order, PnlRow, Settlement, SettlementStatus, Verdict


def pnl(direction: Direction, mw: float, da_lmp: float, rt_lmp: float, cost: float = 0.0) -> float:
    """cost: USD per MWh charged on every MW traded (uplift and deviation charges, a flat estimate)."""
    spread = da_lmp - rt_lmp
    return round(((spread if direction is Direction.INC else -spread) - cost) * mw, 2)


def settle(order: Order, decision: Decision, da_lmp: float, rt_lmp: float, cost: float = 0.0) -> Settlement | None:
    """FILLED for APPROVE / RESIZE at the approved MW. PENDING_HUMAN for ESCALATE at
    min(order.mw, limit in force): what it earns if a human approves. None for BLOCK or missing prices."""
    if da_lmp != da_lmp or rt_lmp != rt_lmp:  # NaN
        return None
    if decision.verdict in (Verdict.APPROVE, Verdict.RESIZE):
        mw, status = decision.approved_mw, SettlementStatus.FILLED
    elif decision.verdict is Verdict.ESCALATE:
        mw, status = min(order.mw, decision.tier_limit_mw), SettlementStatus.PENDING_HUMAN
    else:
        return None
    if mw <= 0:
        return None
    return Settlement(order.id, order.day, order.hour, mw, da_lmp, rt_lmp, pnl(order.direction, mw, da_lmp, rt_lmp, cost), status)


def pnl_rows(settlements: list[Settlement], days: list[date]) -> list[PnlRow]:
    """Daily, cumulative and drawdown over `days` in order, FILLED settlements only."""
    by_day: dict[date, float] = {}
    for s in settlements:
        if s.status is SettlementStatus.FILLED:
            by_day[s.day] = by_day.get(s.day, 0.0) + s.pnl
    out, cum, peak = [], 0.0, 0.0
    for d in days:
        cum += by_day.get(d, 0.0)
        peak = max(peak, cum)
        out.append(PnlRow(d, round(by_day.get(d, 0.0), 2), round(cum, 2), round(peak - cum, 2)))
    return out

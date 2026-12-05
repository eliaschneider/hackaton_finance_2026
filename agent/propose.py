"""Owner: Person A.

Sizing rule: d = q50 - pjm_forecast; s = (q90 - q10) / 2.56; trade only if |d| / s >= min_ratio.
d > 0 -> DEC, d < 0 -> INC. MW = mw_per_sigma x |d| / s, capped at max_mw. The agent does not read
the tier or the limit: cutting the order down is the governor's job. Produces contracts.schemas.Order.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo

from contracts.schemas import MARKET_TZ, Direction, ForecastRow, Order

LOCATION = "WESTERN HUB"
_ET = ZoneInfo(MARKET_TZ)


def signal(row: ForecastRow) -> tuple[float, float]:
    """(d, ratio): disagreement with PJM in MW, and |d| / s. ratio is 0 when the range has no width."""
    d = row.q50 - row.pjm_forecast
    s = (row.q90 - row.q10) / 2.56
    return d, (abs(d) / s if s > 0 else 0.0)


def _reason(d: float, ratio: float, direction: Direction) -> str:
    side = "below" if d < 0 else "above"
    act = "sell day-ahead, buy back in real time" if direction is Direction.INC else "buy day-ahead, sell in real time"
    return f"Our median is {abs(d) / 1000:.1f} GW {side} PJM's forecast ({ratio:.1f} sigma): {act}."


def propose(rows: list[ForecastRow], policy: dict) -> list[Order]:
    """One Order per delivery hour where the disagreement is large against our own uncertainty."""
    z = policy["sizing"]
    out: list[Order] = []
    for r in rows:
        d, ratio = signal(r)
        if d == 0 or ratio < z["min_ratio"]:
            continue
        direction = Direction.DEC if d > 0 else Direction.INC
        local = r.hour.astimezone(_ET)
        mw = round(min(z["mw_per_sigma"] * ratio, z["max_mw"]), 1)
        if mw <= 0:
            continue
        out.append(Order(
            id=f"{local.date().isoformat()}-H{local.hour:02d}-{direction.value}",
            day=local.date(), hour=local.hour, direction=direction, mw=mw, location=LOCATION,
            reason=_reason(d, ratio, direction), model_id=r.model_id, ratio=round(ratio, 3),
        ))
    return out

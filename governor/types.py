"""Owner: Person A. Shared shapes inside A's half: forecast/score.py produces DayScore,
governor/ consumes it; replay/ builds GovernorState. Not a cross-team contract."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class DayScore:
    """Forecast outcome for one delivery day, as sums so windows can be pooled.

    n_inside: hours with q10 <= actual <= q90.
    abs_err_ours / abs_err_pjm: sum over hours of |actual - q50| and |actual - pjm_forecast| (MW).
    sign_n: hours where |q50 - pjm| / s >= sizing.min_ratio (s = (q90 - q10) / 2.56);
    sign_hits: of those, hours where sign(q50 - pjm) == sign(actual - pjm).
    loss_stop_hit: filled in by replay when that day's simulated loss exceeded the daily stop.
    """

    day: date
    n_hours: int
    n_inside: int
    abs_err_ours: float
    abs_err_pjm: float
    sign_hits: int
    sign_n: int
    loss_stop_hit: bool = False
    # Paper record, filled in by replay: every order the agent PROPOSED that day (whatever the governor
    # said), settled at 1 MW against the real prices, net of the trading cost in policy.yaml.
    paper_n: int = 0
    paper_wins: int = 0
    paper_pnl: float = 0.0  # USD per MW, summed over the day's proposals

    @property
    def coverage(self) -> float:
        return self.n_inside / self.n_hours if self.n_hours else 0.0


@dataclass
class TierState:
    """Carried from day to day by governor.tiers."""

    earned_tier: int = 0
    days_at_tier: int = 0
    breach_days: list[date] = field(default_factory=list)


@dataclass(frozen=True)
class GovernorState:
    """Everything the governor may read for the orders of one delivery day. Built by replay at
    decision time (before 11:00 ET on the day before delivery); nothing later may be in it."""

    now: datetime                # decision time, tz-aware
    data_asof: datetime          # publish time of the newest input used, tz-aware
    promoted_model: str
    earned_tier: int             # from governor.tiers, before any event step-down
    event_headline: float        # 0..100, mean of zone levels (headcount-weighted when the roster exists)
    event_max_zone: float        # 0..100; zone level = max(closure_da for D, closure_rt for D-1)
    event_max_zone_name: str
    pnl_last_day: float          # simulated P&L (USD) of the latest day whose outcome is known (D-2)
    drawdown: float              # USD, >= 0, as of that same day

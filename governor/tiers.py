"""Owner: Person A.

Authority tiers from a rolling window of out-of-sample forecast scores.

- One update per scored day. A breach drops one tier at once; so does losing the
  conditions of the current tier. Promotion is one tier at a time, at most once per day.
- A breach day: fewer than breach.coverage_day_min of hours inside the 80% range, or the
  daily loss stop was hit (TEAM-PLAN fix 5).
- The tier in force for delivery day D uses scores through D-2 (TEAM-PLAN fix 3): orders
  for D are placed at 11:00 on D-1, before D-1 is settled.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, timedelta


class _Row:
    def to_dict(self) -> dict:
        return {k: v.isoformat() if isinstance(v, date) else v for k, v in asdict(self).items()}


@dataclass(frozen=True)
class DayScore(_Row):
    """One out-of-sample day, from forecast/score.py.

    coverage_80: share of hours with actual inside [q10, q90].
    mae / pjm_mae: mean absolute error of our q50 and of PJM's forecast (MW).
    sign_hit: share of hours where sign(q50 - pjm) matched sign(actual - pjm).
    """

    day: date
    coverage_80: float
    mae: float
    pjm_mae: float
    sign_hit: float
    loss_stop_hit: bool = False


@dataclass(frozen=True)
class TierRow(_Row):
    """One row of out/replay/tiers (TEAM-PLAN section 3; move to contracts/ when agreed).

    day: the scored day. Metrics are the window ending that day. earned_tier: after scoring
    that day. tier_in_force: the tier used for orders delivered that day (earned through D-2).
    """

    day: date
    earned_tier: int
    tier_in_force: int
    limit_mw: float
    coverage_80: float
    skill_vs_pjm: float
    sign_rate: float
    breach: bool
    reason: str


def is_breach(s: DayScore, policy: dict) -> bool:
    return s.loss_stop_hit or s.coverage_80 < policy["breach"]["coverage_day_min"]


def window_stats(scores: list[DayScore], day: date, policy: dict) -> dict:
    """Coverage, skill vs PJM (1 - sum mae / sum pjm_mae), sign rate over the window ending `day`."""
    start = day - timedelta(days=policy["window_days"] - 1)
    w = [s for s in scores if start <= s.day <= day]
    if not w:
        return {"n": 0, "coverage_80": 0.0, "skill_vs_pjm": 0.0, "sign_rate": 0.0, "breach_days": []}
    pjm = sum(s.pjm_mae for s in w)
    return {
        "n": len(w),
        "coverage_80": sum(s.coverage_80 for s in w) / len(w),
        "skill_vs_pjm": 1 - sum(s.mae for s in w) / pjm if pjm > 0 else 0.0,
        "sign_rate": sum(s.sign_hit for s in w) / len(w),
        "breach_days": [s.day for s in w if is_breach(s, policy)],
    }


def meets(tier: int, st: dict, day: date, days_at_2: int, policy: dict, model_promoted: bool) -> bool:
    """Whether the window `st` satisfies the conditions of `tier` (0 always does)."""
    p = policy["promotion"]
    if tier == 0:
        return True
    if tier == 1:
        lo, hi = p[1]["coverage_80"]
        return lo <= st["coverage_80"] <= hi and st["skill_vs_pjm"] >= p[1]["skill_min"]
    if tier == 2:
        lo, hi = p[2]["coverage_80"]
        quiet_since = day - timedelta(days=p[2]["no_breach_days"] - 1)
        return (
            meets(1, st, day, days_at_2, policy, model_promoted)
            and lo <= st["coverage_80"] <= hi
            and st["skill_vs_pjm"] >= p[2]["skill_min"]
            and st["sign_rate"] >= p[2]["sign_hit_min"]
            and not any(d >= quiet_since for d in st["breach_days"])
        )
    if tier == 3:
        return (
            meets(2, st, day, days_at_2, policy, model_promoted)
            and days_at_2 >= p[3]["days_at_tier_2"]
            and st["skill_vs_pjm"] >= p[3]["skill_min"]
            and (model_promoted or not p[3]["requires_promoted_model"])
        )
    raise ValueError(f"bad tier {tier!r}")


def _step(tier: int, today: DayScore, st: dict, days_at_2: int, policy: dict, promoted: bool) -> tuple[int, str]:
    if is_breach(today, policy):
        why = "loss stop" if today.loss_stop_hit else f"coverage {today.coverage_80:.0%}"
        return max(0, tier - 1), f"breach ({why}): down one tier"
    if not meets(tier, st, today.day, days_at_2, policy, promoted):
        return tier - 1, f"tier {tier} conditions lost: down one tier"
    if tier < 3 and st["n"] >= policy["min_scored_days"] and meets(tier + 1, st, today.day, days_at_2, policy, promoted):
        return tier + 1, f"tier {tier + 1} conditions met: up one tier"
    return tier, "hold"


def tier_history(
    scores: list[DayScore], policy: dict, *, model_promoted: bool, start_tier: int = 0
) -> list[TierRow]:
    """One TierRow per scored day, oldest first. Duplicate days keep the last score.

    model_promoted is required: Tier 3 must never be reachable by a forgotten argument.
    """
    by_day = {s.day: s for s in scores}
    ordered = [by_day[d] for d in sorted(by_day)]
    earned: dict[date, int] = {}
    rows: list[TierRow] = []
    tier, days_at_2 = start_tier, 0
    for s in ordered:
        st = window_stats(ordered, s.day, policy)
        tier, reason = _step(tier, s, st, days_at_2, policy, model_promoted)
        days_at_2 = days_at_2 + 1 if tier >= 2 else 0
        earned[s.day] = tier
        in_force = _in_force(earned, s.day, start_tier)
        rows.append(
            TierRow(
                day=s.day,
                earned_tier=tier,
                tier_in_force=in_force,
                limit_mw=float(policy["tiers"][in_force]["limit_mw"]),
                coverage_80=round(st["coverage_80"], 4),
                skill_vs_pjm=round(st["skill_vs_pjm"], 4),
                sign_rate=round(st["sign_rate"], 4),
                breach=is_breach(s, policy),
                reason=reason,
            )
        )
    return rows


def _in_force(earned: dict[date, int], delivery: date, start_tier: int) -> int:
    cutoff = delivery - timedelta(days=2)
    known = [d for d in earned if d <= cutoff]
    return earned[max(known)] if known else start_tier


def tier_in_force(history: list[TierRow], delivery: date, start_tier: int = 0) -> int:
    """Tier for orders delivered on `delivery`: earned tier after the last scored day <= D-2."""
    return _in_force({r.day: r.earned_tier for r in history}, delivery, start_tier)

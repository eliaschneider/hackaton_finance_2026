"""Owner: Person A.

Daily tier update from rolling scores: one step up at most per day; a breach drops one tier at once.
The tier for delivery day D reads only scores through D - score_lag_days (known at 11:00 ET on D-1).
"""

from __future__ import annotations

from datetime import date, timedelta

from contracts.schemas import TierRow
from governor.types import DayScore, TierState


def window_stats(scores: list[DayScore]) -> dict:
    """Pooled stats over a window. None where there is nothing to pool."""
    hours = sum(s.n_hours for s in scores)
    pjm = sum(s.abs_err_pjm for s in scores)
    sign_n = sum(s.sign_n for s in scores)
    return {
        "coverage_80": sum(s.n_inside for s in scores) / hours if hours else None,
        "skill_vs_pjm": 1 - sum(s.abs_err_ours for s in scores) / pjm if pjm else None,
        "sign_rate": sum(s.sign_hits for s in scores) / sign_n if sign_n else None,
        "n_days": len(scores),
        "paper_trades": (pn := sum(s.paper_n for s in scores)),
        "paper_win_rate": sum(s.paper_wins for s in scores) / pn if pn else None,
        "paper_pnl_per_mw": sum(s.paper_pnl for s in scores) if pn else None,
    }


def is_breach(score: DayScore, policy: dict) -> bool:
    return score.coverage < policy["breach"]["coverage_day_min"] or score.loss_stop_hit


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


def _failures(tier: int, stats: dict, recent_breach: bool, days_at_tier: int, model_promoted: bool,
              policy: dict, holding: bool) -> list[str]:
    """Plain-English reasons tier `tier` is not met; empty list means it is met.
    holding=True checks whether a tier already held still holds: the no-breach rule (a breach is acted on
    once, by the drop) and tier 3's days-at-tier rule are not re-checked."""
    if tier == 0:
        return []
    p = policy["promotion"]
    fails: list[str] = []
    cov, skill, sign = stats["coverage_80"], stats["skill_vs_pjm"], stats["sign_rate"]
    if tier in (1, 2):
        lo, hi = p[tier]["coverage_80"]
        if cov is None or not lo <= cov <= hi:
            fails.append(f"coverage {_pct(cov)} outside {lo:.0%}-{hi:.0%}")
    if skill is None or skill < p[tier]["skill_min"]:
        fails.append(f"skill {_pct(skill)} against PJM below {p[tier]['skill_min']:.0%}")
    if tier in (1, 2) and "paper_trades_min" in p[tier]:
        fails += _paper_failures(p[tier], stats)
    if tier == 2:
        if sign is None or sign < p[2]["sign_hit_min"]:
            fails.append(f"direction right {_pct(sign)} of the time, below {p[2]['sign_hit_min']:.0%}")
        if recent_breach and not holding:
            fails.append(f"a breach in the last {p[2]['no_breach_days']} days")
    if tier == 3:
        fails += _failures(2, stats, recent_breach, days_at_tier, model_promoted, policy, holding)
        if not holding and days_at_tier < p[3]["days_at_tier_2"]:
            fails.append(f"{days_at_tier} of {p[3]['days_at_tier_2']} days at Tier 2")
        if p[3].get("requires_promoted_model", True) and not model_promoted:
            fails.append("model is not the promoted champion")
    return fails


def _paper_failures(rule: dict, stats: dict) -> list[str]:
    """The price record: paper trades must be enough in number, win often enough and make money after costs."""
    n, win, pnl = stats["paper_trades"], stats["paper_win_rate"], stats["paper_pnl_per_mw"]
    if n < rule["paper_trades_min"]:
        return [f"only {n} of {rule['paper_trades_min']} paper trades needed"]
    fails = []
    if win < rule["paper_win_min"]:
        fails.append(f"paper trades right {_pct(win)} of the time, below {rule['paper_win_min']:.0%}")
    if pnl <= rule["paper_pnl_min"]:
        fails.append(f"paper trades lost ${-pnl:,.0f} per MW after costs")
    return fails


def _paper_text(stats: dict) -> str:
    if not stats["paper_trades"]:
        return "no paper trades yet"
    pnl = stats["paper_pnl_per_mw"]
    return (f"{stats['paper_trades']} paper trades, {_pct(stats['paper_win_rate'])} right, "
            f"{'+' if pnl >= 0 else '-'}${abs(pnl):,.0f} per MW after costs")


def _summary(tier: int, stats: dict, policy: dict, promoted: bool = False) -> str:
    parts = [f"coverage {_pct(stats['coverage_80'])}", f"skill {_pct(stats['skill_vs_pjm'])} against PJM", _paper_text(stats)]
    if tier >= 2:
        parts.append(f"direction right {_pct(stats['sign_rate'])}")
        if promoted:
            parts.append(f"no breach in {policy['promotion'][2]['no_breach_days']} days")
    return ", ".join(parts)


def step(state: TierState, scores_by_day: dict[date, DayScore], day: date, policy: dict,
         model_promoted: bool = True) -> tuple[TierState, TierRow]:
    """Earned tier for delivery day `day`. Does not mutate `state`."""
    newest = day - timedelta(days=policy["score_lag_days"])
    first = newest - timedelta(days=policy["window_days"] - 1)
    window = [s for d, s in sorted(scores_by_day.items()) if first <= d <= newest]
    stats = window_stats(window)
    newest_score = scores_by_day.get(newest)
    breach_now = newest_score is not None and is_breach(newest_score, policy)
    breach_days = list(state.breach_days) + ([newest] if breach_now else [])
    nb_from = newest - timedelta(days=policy["promotion"][2]["no_breach_days"] - 1)
    recent_breach = any(is_breach(s, policy) for s in window if s.day >= nb_from)
    cur = state.earned_tier

    if stats["n_days"] < policy["min_score_days"]:
        new = 0
        reason = (f"Tier 0: new model, {stats['n_days']} of {policy['min_score_days']} scored days needed "
                  f"in the last {policy['window_days']} days")
    elif breach_now:
        new = max(cur - 1, 0)
        why = "loss stop hit" if newest_score.loss_stop_hit else f"only {newest_score.coverage:.0%} of hours inside the 80% range"
        reason = f"Breach on {newest.isoformat()} ({why}): down to Tier {new}"
    elif cur < 3 and not _failures(cur + 1, stats, recent_breach, state.days_at_tier, model_promoted, policy, False):
        new = cur + 1
        reason = f"Promoted to Tier {new}: {_summary(new, stats, policy, promoted=True)}"
        if new == 3:
            reason += f", {state.days_at_tier} days at Tier 2"
    elif fails := _failures(cur, stats, recent_breach, state.days_at_tier, model_promoted, policy, True):
        new = cur - 1
        reason = f"Down to Tier {new}: conditions no longer met: {'; '.join(fails)}"
    else:
        new = cur
        reason = f"Stays at Tier {cur}: {_summary(cur, stats, policy)}"
        if cur < 3:
            nxt = _failures(cur + 1, stats, recent_breach, state.days_at_tier, model_promoted, policy, False)
            reason += f". Not yet Tier {cur + 1}: {'; '.join(nxt)}"

    new_state = TierState(earned_tier=new, days_at_tier=state.days_at_tier + 1 if new == cur else 0,
                          breach_days=breach_days)
    row = TierRow(day=day, earned_tier=new, tier_in_force=new, limit_mw=float(policy["tiers"][new]["limit_mw"]),
                  coverage_80=stats["coverage_80"], skill_vs_pjm=stats["skill_vs_pjm"], sign_rate=stats["sign_rate"],
                  breach=breach_now, reason=reason, paper_trades=stats["paper_trades"],
                  paper_win_rate=stats["paper_win_rate"], paper_pnl_per_mw=stats["paper_pnl_per_mw"])
    return new_state, row

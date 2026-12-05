"""Tiers: promotion, demotion after a breach, once-per-day limit, D-2 rule."""

from __future__ import annotations

from datetime import date, timedelta

from governor.checks import load_policy
from governor.tiers import DayScore, is_breach, tier_history, tier_in_force, window_stats

POLICY = load_policy()
D0 = date(2026, 1, 2)


def good(day: date, coverage: float = 0.8, mae: float = 900, pjm: float = 1000, sign: float = 0.6) -> DayScore:
    return DayScore(day=day, coverage_80=coverage, mae=mae, pjm_mae=pjm, sign_hit=sign)


def days(n: int, start: date = D0) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


def test_breach_definition():
    assert is_breach(good(D0, coverage=0.45), POLICY)
    assert not is_breach(good(D0, coverage=0.5), POLICY)
    assert is_breach(DayScore(D0, 0.8, 900, 1000, 0.6, loss_stop_hit=True), POLICY)


def test_window_stats_uses_rolling_14_days():
    scores = [good(d, mae=2000) for d in days(10)] + [good(d) for d in days(14, D0 + timedelta(days=10))]
    s = window_stats(scores, scores[-1].day, POLICY)
    assert s["n"] == 14
    assert abs(s["skill_vs_pjm"] - 0.10) < 1e-9
    assert abs(s["coverage_80"] - 0.8) < 1e-9


def test_no_promotion_before_min_scored_days():
    hist = tier_history([good(d) for d in days(6)], POLICY, model_promoted=True)
    assert all(r.earned_tier == 0 for r in hist)


def test_promotion_one_tier_per_day():
    hist = tier_history([good(d) for d in days(10)], POLICY, model_promoted=True)
    earned = [r.earned_tier for r in hist]
    assert earned[:6] == [0] * 6
    assert earned[6] == 1 and earned[7] == 2  # never jumps two at once
    assert max(b - a for a, b in zip(earned, earned[1:])) == 1


def test_duplicate_day_updates_once():
    scores = [good(d) for d in days(7)] + [good(D0 + timedelta(days=6))] * 3
    hist = tier_history(scores, POLICY, model_promoted=True)
    assert len(hist) == 7 and hist[-1].earned_tier == 1


def test_breach_drops_one_tier_at_once():
    ds = days(12)
    scores = [good(d) for d in ds[:11]] + [good(ds[11], coverage=0.3)]
    hist = tier_history(scores, POLICY, model_promoted=True)
    assert hist[-2].earned_tier == 2
    assert hist[-1].earned_tier == 1 and hist[-1].breach and "breach" in hist[-1].reason


def test_conditions_lost_drops_one_tier():
    scores = [good(d) for d in days(9)] + [good(d, mae=1500) for d in days(10, D0 + timedelta(days=9))]
    hist = tier_history(scores, POLICY, model_promoted=True)
    assert hist[8].earned_tier == 2
    drops = [b - a for a, b in zip([r.earned_tier for r in hist], [r.earned_tier for r in hist][1:])]
    assert min(drops) == -1 and hist[-1].earned_tier == 0


def test_tier_3_needs_14_days_at_tier_2_and_skill():
    hist = tier_history([good(d, mae=850) for d in days(40)], POLICY, model_promoted=True)
    first2 = next(i for i, r in enumerate(hist) if r.earned_tier == 2)
    first3 = next(i for i, r in enumerate(hist) if r.earned_tier == 3)
    assert first3 - first2 == 14
    no3 = tier_history([good(d, mae=850) for d in days(40)], POLICY, model_promoted=False)
    assert max(r.earned_tier for r in no3) == 2
    low_skill = tier_history([good(d, mae=920) for d in days(40)], POLICY, model_promoted=True)
    assert max(r.earned_tier for r in low_skill) == 2


def test_tier_in_force_uses_scores_through_d_minus_2():
    hist = tier_history([good(d) for d in days(10)], POLICY, model_promoted=True)
    # earned 1 after scoring day index 6 (Jan 8) -> first in force for delivery Jan 10
    assert tier_in_force(hist, date(2026, 1, 9)) == 0
    assert tier_in_force(hist, date(2026, 1, 10)) == 1
    assert tier_in_force(hist, D0) == 0  # nothing scored yet
    assert hist[8].tier_in_force == 1 and hist[8].day == date(2026, 1, 10)


def test_rows_carry_limit_and_metrics():
    hist = tier_history([good(d) for d in days(10)], POLICY, model_promoted=True)
    r = hist[-1]
    assert r.limit_mw == POLICY["tiers"][r.tier_in_force]["limit_mw"]
    assert set(r.to_dict()) == {
        "day", "earned_tier", "tier_in_force", "limit_mw", "coverage_80",
        "skill_vs_pjm", "sign_rate", "breach", "reason",
    }


def test_model_promoted_is_required():
    import pytest

    with pytest.raises(TypeError):
        tier_history([good(d) for d in days(3)], POLICY)  # type: ignore[call-arg]

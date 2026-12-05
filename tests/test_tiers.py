"""Tier ladder: new model, one step per day, breach timing (D-2), no-breach rule, demotion, no look-ahead."""

from __future__ import annotations

from datetime import date, timedelta

from governor import tiers
from governor.checks import load_policy
from governor.types import DayScore, TierState

POLICY = load_policy()
D0 = date(2026, 1, 1)


def good(day: date) -> DayScore:
    # coverage 19/24 = 79%, skill 1 - 85/100 = 15%, sign 6/10
    return DayScore(day=day, n_hours=24, n_inside=19, abs_err_ours=85.0, abs_err_pjm=100.0, sign_hits=6, sign_n=10, paper_n=5, paper_wins=4, paper_pnl=50.0)


def breach(day: date) -> DayScore:
    return DayScore(day=day, n_hours=24, n_inside=10, abs_err_ours=85.0, abs_err_pjm=100.0, sign_hits=6, sign_n=10, paper_n=5, paper_wins=4, paper_pnl=50.0)


def history(n: int, start: date = D0) -> dict[date, DayScore]:
    return {start + timedelta(days=i): good(start + timedelta(days=i)) for i in range(n)}


def test_window_stats_pools_sums():
    s = tiers.window_stats([good(D0), breach(D0 + timedelta(days=1))])
    assert s["n_days"] == 2 and abs(s["coverage_80"] - 29 / 48) < 1e-9
    assert abs(s["skill_vs_pjm"] - 0.15) < 1e-9 and s["sign_rate"] == 0.6
    empty_sign = DayScore(day=D0, n_hours=24, n_inside=19, abs_err_ours=1, abs_err_pjm=2, sign_hits=0, sign_n=0)
    assert tiers.window_stats([empty_sign])["sign_rate"] is None


def test_is_breach():
    assert tiers.is_breach(breach(D0), POLICY)
    assert not tiers.is_breach(good(D0), POLICY)
    assert tiers.is_breach(DayScore(D0, 24, 20, 1, 2, 0, 0, loss_stop_hit=True), POLICY)


def test_new_model_stays_tier_0():
    scores = history(6)  # days 1..6 -> 6 scored days
    st, row = tiers.step(TierState(), scores, D0 + timedelta(days=7), POLICY)
    assert st.earned_tier == 0 and row.earned_tier == 0 and row.limit_mw == 0
    assert "new model" in row.reason.lower()


def test_promotion_one_tier_per_day():
    scores = history(14)
    day = D0 + timedelta(days=15)  # newest allowed = D0 + 13
    s0 = TierState()
    s1, row1 = tiers.step(s0, scores, day, POLICY)
    assert s1.earned_tier == 1 and row1.tier_in_force == 1 and row1.limit_mw == 5
    assert s0.earned_tier == 0  # input not mutated
    assert "Promoted to Tier 1" in row1.reason
    scores[D0 + timedelta(days=14)] = good(D0 + timedelta(days=14))
    s2, row2 = tiers.step(s1, scores, day + timedelta(days=1), POLICY)
    assert s2.earned_tier == 2 and s2.days_at_tier == 0 and "Promoted to Tier 2" in row2.reason
    s3, _ = tiers.step(s2, scores, day + timedelta(days=2), POLICY)
    assert s3.earned_tier == 2 and s3.days_at_tier == 1


def test_breach_drops_one_tier_when_visible_and_not_before():
    scores = history(20)
    x = D0 + timedelta(days=20)
    scores[x] = breach(x)
    start = TierState(earned_tier=2, days_at_tier=5)
    s, row = tiers.step(start, scores, x + timedelta(days=1), POLICY)
    assert s.earned_tier == 2 and not row.breach
    s, row = tiers.step(start, scores, x + timedelta(days=2), POLICY)
    assert s.earned_tier == 1 and row.breach and s.breach_days == [x] and s.days_at_tier == 0
    assert x.isoformat() in row.reason and "42%" in row.reason
    # acted on once: the next day the breach is no longer the newest day, tier 1 holds
    scores[x + timedelta(days=1)] = good(x + timedelta(days=1))
    s2, row2 = tiers.step(s, scores, x + timedelta(days=3), POLICY)
    assert s2.earned_tier == 1 and not row2.breach


def test_breach_within_7_days_blocks_tier_2():
    scores = history(20)
    b = D0 + timedelta(days=15)
    scores[b] = breach(b)
    day = D0 + timedelta(days=21)  # newest allowed D0+19, breach 4 days earlier
    s, row = tiers.step(TierState(earned_tier=1, days_at_tier=3), scores, day, POLICY)
    assert s.earned_tier == 1 and s.days_at_tier == 4
    # once the breach is more than 7 days old, promotion is allowed
    scores.update(history(10, D0 + timedelta(days=20)))
    s, row = tiers.step(TierState(earned_tier=1), scores, D0 + timedelta(days=25), POLICY)
    assert s.earned_tier == 2


def test_conditions_lapsing_demotes():
    scores = {}
    for i in range(20):
        d = D0 + timedelta(days=i)
        # coverage 16/24 = 67% (no breach day, but outside tier 1's 70..90% range)
        scores[d] = DayScore(day=d, n_hours=24, n_inside=16, abs_err_ours=90, abs_err_pjm=100, sign_hits=6, sign_n=10, paper_n=5, paper_wins=4, paper_pnl=50.0)
    s, row = tiers.step(TierState(earned_tier=2, days_at_tier=9), scores, D0 + timedelta(days=21), POLICY)
    assert s.earned_tier == 1 and s.days_at_tier == 0
    assert row.reason.startswith("Down to Tier 1: conditions no longer met")


def test_tier_3_needs_days_at_tier_2_and_promoted_model():
    scores = history(30)
    day = D0 + timedelta(days=31)
    s, _ = tiers.step(TierState(earned_tier=2, days_at_tier=13), scores, day, POLICY)
    assert s.earned_tier == 2
    s, _ = tiers.step(TierState(earned_tier=2, days_at_tier=14), scores, day, POLICY)
    assert s.earned_tier == 3 and s.days_at_tier == 0
    s, _ = tiers.step(TierState(earned_tier=2, days_at_tier=14), scores, day, POLICY, model_promoted=False)
    assert s.earned_tier == 2


def test_step_never_reads_after_day_minus_lag():
    scores = history(20)
    day = D0 + timedelta(days=18)  # may read through D0+16
    start = TierState(earned_tier=1, days_at_tier=2)
    clean = tiers.step(start, scores, day, POLICY)
    poisoned = dict(scores)
    for i in (17, 18, 19, 40):
        d = D0 + timedelta(days=i)
        poisoned[d] = DayScore(day=d, n_hours=24, n_inside=0, abs_err_ours=1e9, abs_err_pjm=1.0,
                               sign_hits=0, sign_n=24, loss_stop_hit=True)
    assert tiers.step(start, poisoned, day, POLICY) == clean


def test_paper_record_gates_promotion():
    """A calibrated, accurate forecast is not enough: the paper trades must win and make money after costs."""
    def day(i, **kw):
        base = dict(n_hours=24, n_inside=19, abs_err_ours=85.0, abs_err_pjm=100.0, sign_hits=6, sign_n=10)
        return DayScore(day=D0 + timedelta(days=i), **{**base, **kw})
    target = D0 + timedelta(days=11)
    for kw, expect, word in [
        (dict(paper_n=0), 0, "paper trades needed"),
        (dict(paper_n=5, paper_wins=1, paper_pnl=50.0), 0, "right 20%"),
        (dict(paper_n=5, paper_wins=4, paper_pnl=-10.0), 0, "lost $100"),
        (dict(paper_n=5, paper_wins=4, paper_pnl=50.0), 1, "Promoted to Tier 1"),
    ]:
        scores = {D0 + timedelta(days=i): day(i, **kw) for i in range(10)}
        state, row = tiers.step(TierState(), scores, target, POLICY)
        assert state.earned_tier == expect and word in row.reason, (kw, row.reason)
    assert row.paper_trades == 50 and row.paper_win_rate == 0.8 and row.paper_pnl_per_mw == 500.0

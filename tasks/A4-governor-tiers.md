# A4: Governor tiers

- **Owner:** Person A
- **Slot:** 1:00 to 2:00 ET
- **Consumes:** `Order`, `IndexRow`, rolling scores from A3, `policy.yaml`
- **Produces:** `Decision`
- **Files:** `governor/checks.py`, `governor/tiers.py`, `governor/log.py`, `tests/test_governor.py`, `tests/test_tiers.py`

## Done when
One test per check; an exception inside any check returns BLOCK with INTERNAL_ERROR; tier promotion one step per day max, breach drops one tier.

## Tests
`tests/test_governor.py`, `tests/test_tiers.py` (write first).

## Notes
The language model never decides; the agent may write `Order.reason`, nothing else.

## Claude Code prompt
```
Read CLAUDE.md, PLAN.md, contracts/schemas.py and policy.yaml. Write the tests first, then governor/checks.py: evaluate(order, state) -> Decision running checks in policy.yaml order (stale data, model promoted, event regime: headline ≥ 30 or any zone ≥ 50 lowers tier one step and escalates, tier cap: keep the four largest abs(d)/s at Tier 1, others BLOCK with TIER_HOURS; resize if over the limit, escalate if > 3x; daily loss stop, drawdown stop). Bid band and adjacent hours are not built (TEAM-PLAN fix 13). Event regime reads closure_da for day D and closure_rt for D-1. First failure decides; reason_codes lists what fired. Wrap everything so any exception returns BLOCK with INTERNAL_ERROR. Then governor/tiers.py (rolling 14-day scores → tier) and governor/log.py (append Decisions to out/replay/decisions). Deterministic, no LLM. Show me the plan first.
```

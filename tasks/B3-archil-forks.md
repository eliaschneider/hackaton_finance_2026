# B3: Archil forks

- **Owner:** Person B
- **Slot:** 12:30 to 2:00 (hard stop) ET
- **Consumes:** backtest command (A3), cached data (A1)
- **Produces:** comparison record `out/archil/comparison.json` (list of BacktestResult + promotion verdict)
- **Files:** `archil_runner/run_forks.py`, `archil_runner/compare.py`

## Done when
Comparison record exists for lgbm and chronos2 run on separate forks of the same frozen data. If not working at 2:00, run the backtest command locally and record that.

## Tests
compare.py on two fixture results produces the right promotion verdict.

## Notes
Free plan: 1 hour sandbox compute per month, 5-minute command timeout. Chronos-2 weights ~478 MB.

## Claude Code prompt
```
Read CLAUDE.md, PLAN.md and contracts/schemas.py. Read the Archil Python SDK docs first. Write archil_runner/run_forks.py: create a sandbox, stage the cached data and repo, checkpoint it as the frozen snapshot, fork once per model, run `python -m forecast.backtest --model NAME --data PATH --out results.json` in each fork, collect results. Then archil_runner/compare.py: promotion gate (challenger replaces champion only if skill_vs_pjm and coverage_80 are better) → out/archil/comparison.json. Use the fixture backtest result until A3 lands. Show me the plan first.
```

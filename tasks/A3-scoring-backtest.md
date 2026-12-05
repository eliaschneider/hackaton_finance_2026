# A3: Scoring backtest

- **Owner:** Person A
- **Slot:** 12:30 to 1:00 ET
- **Consumes:** `ForecastRow` with `actual` filled
- **Produces:** `BacktestResult` → results.json; daily scores for tiers
- **Files:** `forecast/score.py`, `forecast/backtest.py`, `tests/test_score.py`

## Done when
`python -m forecast.backtest --model lgbm --data data/cache/hourly_….parquet --out results.json` writes a file that `BacktestResult.read` accepts. Same for `--model chronos2` if A2b exists.

## Tests
Hand-computed pinball loss and coverage on 3 rows; skill_vs_pjm = 1 − MAE_ours / MAE_pjm.

## Notes
This command must run inside an Archil sandbox (B3): no network, only the data file passed in.

## Claude Code prompt
```
Read CLAUDE.md, PLAN.md and contracts/schemas.py. Write forecast/score.py (pinball loss averaged over q10/q50/q90, coverage_80, mape, pjm_mape, skill_vs_pjm = 1 − mae_ours/mae_pjm, sign hit rate; daily and rolling 14-day) and forecast/backtest.py with the CLI `--model NAME --data PATH --out results.json` producing contracts.schemas.BacktestResult. Backtest on Dec 2025 to Jan 2026 with the model trained before Dec 2025. Tests with hand-computed values. Show me the plan first.
```

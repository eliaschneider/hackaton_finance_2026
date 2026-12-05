# A5: Replay settle

- **Owner:** Person A
- **Slot:** 2:00 to 3:00 ET
- **Consumes:** ForecastRow (A2), IndexRow (B2), governor (A4), `approval.request_approval` (B5; stub returns REJECT)
- **Produces:** `out/replay/{forecasts,orders,decisions,tiers,pnl}.parquet`
- **Files:** `agent/propose.py`, `replay/run.py`, `replay/settle.py`, `tests/test_replay.py`

## Done when
`python -m replay.run --start 2026-01-23 --end 2026-01-30` writes all six tables; at least one RESIZE, one ESCALATE, tier moves both ways.

## Tests
Settlement sign (INC earns DA − RT); replay never reads an input with known time after the decision time.

## Notes
Pick the 'authority lost' day from the real results; tune thresholds in policy.yaml only, never in code.

## Claude Code prompt
```
Read CLAUDE.md, PLAN.md, contracts/schemas.py and policy.yaml. Write agent/propose.py (sizing: d = q50 − pjm_forecast, s = (q90 − q10)/2.56, trade if |d| ≥ s, d > 0 DEC, MW = mw_per_sigma × |d|/s capped at max_mw from policy.yaml; the agent never reads the tier, one Order per hour, written reason), replay/settle.py (INC P&L = (DA − RT) × MW, DEC = (RT − DA) × MW) and replay/run.py stepping day by day: forecast → index → propose → governor → settle (ESCALATE orders settle in advance as PENDING_HUMAN; replay never calls request_approval) → score → tier (scores through D-2). Write out/replay/ as six parquet tables (forecasts, orders, decisions, tiers, pnl, settlements). Show me the plan first.
```

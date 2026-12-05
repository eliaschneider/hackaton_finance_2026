# A2: Champion model

- **Owner:** Person A
- **Slot:** 11:50 to 12:30 ET
- **Consumes:** hourly table from A1
- **Produces:** `ForecastRow` list for each day; written to `out/forecasts_<model>.parquet`
- **Files:** `forecast/features.py`, `forecast/champion.py`, `tests/test_no_leakage.py`

## Done when
ForecastRows for Jan 23 to 30, 2026 exist with `made_at` before 11:00 ET D-1; q10 ≤ q50 ≤ q90.

## Tests
`tests/test_no_leakage.py`: every feature for day D is known before 11:00 ET D-1 (lagged actual load ≥ 2 days before the deadline; weather from the Previous Runs API, `temperature_2m_previous_day2`, never the historical-forecast API).

## Notes
Lag 1 day is a leak trap: yesterday's actual load is not complete by 11:00 yesterday. Use lag ≥ 2 days for actuals.

## Claude Code prompt
```
Read CLAUDE.md, PLAN.md and contracts/schemas.py. In forecast/, build features and a LightGBM quantile model (alpha 0.1, 0.5, 0.9) for target = load_mw − pjm_forecast from the A1 hourly table. Features: pjm_forecast, hour, day of week, holiday flag, temp_* and temp_mean, PJM error lagged 2 to 8 days (D-1 actuals are not complete by 11:00 D-1). No closure features: the index acts through the governor only (TEAM-PLAN fix 8). Train on data before 2026-01-01. Output ForecastRow (q = pjm_forecast + predicted error, sorted so q10 ≤ q50 ≤ q90). Add tests/test_no_leakage.py. Show me the plan first.
```

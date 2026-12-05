# A1: Data loaders

- **Owner:** Person A
- **Slot:** 11:20 to 11:50 ET
- **Consumes:** none (raw data)
- **Produces:** `data/cache/hourly_<start>_<end>.parquet`: hour, load_mw, pjm_forecast, pjm_published_at, da_lmp, rt_lmp, temp_*
- **Files:** `data/loaders.py` (written), `tests/test_loaders.py` (written)

## Done when
Code is written and unit-tested. Remaining: run the pull in Coder; Jan 2026 and Oct 2024 onward cached; missing-value share under 2% for load, pjm_forecast, prices.

## Tests
`tests/test_loaders.py` (vintage cutoff before 11:00 D-1, RTO load, hub prices, Open-Meteo parsing, cache).

## Notes
PJM's historical forecast endpoint returns every vintage and many areas; it is slow. If the RTO column is missing, check `RTO_COMBINED`.

## Claude Code prompt
```
Read CLAUDE.md and PLAN.md. Run `python -m data.loaders --start 2024-10-01 --end 2026-01-31` (PJM_API_KEY is in .env). If a gridstatus call fails or returns unexpected columns, fix only data/loaders.py and its tests, keeping the output columns the same. Report row counts, date range and missing-value shares.
```

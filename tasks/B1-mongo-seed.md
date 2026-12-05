# B1: Mongo seed

- **Owner:** Person B
- **Slot:** 11:20 to 11:50 ET
- **Consumes:** none
- **Produces:** MongoDB time-series collection `observations`
- **Files:** `events/observations.py`, `events/seed_fern.json`, `tests/test_observations.py`

## Done when
~22 Fern observations loaded and queryable by day and zone; each has a source URL that opens.

## Tests
Seed file validates (zones in `ZONES`, status in the status-score table, tz-aware `announced_at`).

## Notes
Recheck each closure date against its source; headcounts are unverified.

## Claude Code prompt
```
Read CLAUDE.md, PLAN.md and contracts/schemas.py. Fill events/seed_fern.json with the dated Winter Storm Fern closures (Jan 23 to 30, 2026) for DOM, PEPCO, BGE and other PJM zones: day, zone, institution, status (closed, remote, delayed, early_dismissal, optional_telework, open), headcount, announced_at (tz-aware ET), url, quote, confidence, source_type (official, local_news, aggregator). Write events/observations.py to create a MongoDB time-series collection `observations` (MONGODB_URI in .env) and load the seed, with a local JSON fallback if Mongo is down. Show me the plan first.
```

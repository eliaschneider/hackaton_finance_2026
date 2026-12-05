# B4: Youcom backfill

- **Owner:** Person B
- **Slot:** 2:00 to 2:30 ET
- **Consumes:** none
- **Produces:** new observations (same schema as B1)
- **Files:** `events/search.py`

## Done when
New cited observations stored with url, quote and announced_at.

## Tests
Parser test on a saved You.com response.

## Notes
No scraping of TV closings pages; official bulletins and search citations only.

## Claude Code prompt
```
Read CLAUDE.md and PLAN.md. Write events/search.py: query the You.com Search API (YOUCOM_API_KEY) with date limits for school, federal and state closure announcements per zone for Jan 23 to 30, 2026; turn hits into observations with url, quote, announced_at and source_type, and insert via events/observations.py. Keep citations. Show me the plan first.
```

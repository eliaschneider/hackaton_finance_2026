# B2: Closure index

- **Owner:** Person B
- **Slot:** 11:50 to 12:30 ET
- **Consumes:** observations (B1)
- **Produces:** `IndexRow` per zone and day
- **Files:** `events/index.py`, `tests/test_index.py`

## Done when
IndexRows for Jan 23 to 30; high on Jan 26 and 27 in PEPCO, DOM, BGE.

## Tests
Hand-computed zone score; closure_da excludes announcements after 11:00 ET D-1; closure_rt excludes after 07:00 ET D.

## Notes
Institutions with no observation count as open, so the denominator is all tracked institutions in the zone.

## Claude Code prompt
```
Read CLAUDE.md, PLAN.md and contracts/schemas.py. Write tests first, then events/index.py: score = 100 × Σ(headcount × status_score) / Σ(headcount) over tracked institutions in the zone (status scores closed/remote 1.0, delayed 0.4, early_dismissal 0.3, optional_telework 0.25, open 0). Two versions by announced_at: closure_da (≤ 11:00 ET D-1) and closure_rt (≤ 07:00 ET D). Confidence = headcount-weighted source confidence (official 1.0, local news 0.7, aggregator 0.4). Output IndexRow; headline(rows, institutions, day) = zone-load-weighted mean of zone closure_da, leaving out zones with fewer than two monitored institutions (TEAM-PLAN fix 9, amended after review). Institutions with no observation count as unobserved: left out of the zone denominator and reported as coverage. Show me the plan first.
```

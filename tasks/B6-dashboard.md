# B6: Dashboard

- **Owner:** Person B (both from 3:00)
- **Slot:** 3:00 to 3:30 ET
- **Consumes:** `out/replay/*` (A5), IndexRows (B2), approvals (B5)
- **Produces:** Streamlit app
- **Files:** `app/dashboard.py`

## Done when
Four panels show for Jan 23 to 30 with a date slider; P&L labelled simulated.

## Tests
Manual: runs on fixtures and on real replay output.

## Notes
Build against fixtures first so it works before A5 lands.

## Claude Code prompt
```
Read CLAUDE.md, PLAN.md and contracts/schemas.py. Write app/dashboard.py in Streamlit with a date slider and four panels: (1) q10 to q90 band, q50, PJM forecast and actual load; (2) tier and limit over time; (3) closure index by zone with source links per observation; (4) decision log and cumulative simulated P&L. Approve/reject buttons for pending approvals. Read only out/replay/ and the index table; fall back to contracts/fixtures if out/ is empty. Show me the plan first.
```

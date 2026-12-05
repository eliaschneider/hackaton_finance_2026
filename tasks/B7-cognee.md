# B7: Cognee

- **Owner:** Person B (stretch)
- **Slot:** after 3:00, only if on schedule ET
- **Consumes:** observations, decisions
- **Produces:** answer with sources to 'why did PJM over-forecast on Jan 27?'
- **Files:** `events/explain.py`

## Done when
One question answered with cited sources in the dashboard or README.

## Tests
none

## Notes
Cut first if behind.

## Claude Code prompt
```
Read CLAUDE.md and PLAN.md. Write events/explain.py: load closure observations, PJM's notes on the Fern forecast miss and the decision log into a Cognee knowledge graph, and answer 'why did PJM over-forecast on January 27?' with sources. Show me the plan first.
```

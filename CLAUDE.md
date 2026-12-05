# Earned Authority Desk

Hackathon build. Deadline 4:30 PM ET. Prefer the simplest thing that works.

See `requirements.md` for what to build and `implementation-plan.md` for how.
`PLAN.md` is the task checklist; `tasks/` holds one brief per task with a ready prompt.
**Read `TEAM-PLAN.md` first.** It holds the current schedule and design fixes, and it wins
where it disagrees with `PLAN.md`, `implementation-plan.md` or a brief in `tasks/`.

## Rules
- Python 3.11+. Dependencies in pyproject.toml. Run pytest before every commit.
- Ownership: Person A owns data/, forecast/, agent/, governor/, replay/.
  Person B owns events/, archil_runner/, approval/, app/.
  Do not edit directories outside the current owner's list.
- contracts/schemas.py is the source of truth for data passed between modules.
  Do not change it without being told to.
- No leakage: a forecast for day D may use only data known before 11:00 AM
  Eastern on day D-1. Every input record carries the time it became known.
- The governor is deterministic and fails closed: any exception means BLOCK.
  The language model never decides whether a trade is allowed.
- All trades are simulated. Nothing is sent to PJM.
- Never commit .env, data/cache/, out/ or model weights.
- Keep functions small and typed. No new frameworks without asking.
- UI: Streamlit and Plotly only. The dashboard reads out/replay/ and the index
  table, never the models. Profit and loss is always labelled "Simulated".

## Commands
- Tests: pytest -q
- Backtest: python -m forecast.backtest --model NAME --data PATH --out results.json
- Replay: python -m replay.run --start 2026-01-23 --end 2026-01-30
- Dashboard: streamlit run app/dashboard.py

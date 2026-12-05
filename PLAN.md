# PLAN: Earned Authority Desk with Grid Events Index

Task-oriented plan for Claude Code sessions. Read with [CLAUDE.md](CLAUDE.md) (rules), [tasks/](tasks/README.md) (one brief per task) and [contracts/schemas.py](contracts/schemas.py) (interfaces). Hacking 11:00 AM to 4:30 PM ET, feature freeze 3:30 PM.

## Goal

A power-trading agent that earns its trading limits through a measured forecast record, plus a Grid Events Index (closures first) that explains forecast misses. Demo: replay of Winter Storm Fern, Jan 23 to 30, 2026, on one Streamlit dashboard. All trades are simulated.

Acceptance for the demo:
- Dashboard shows our q10 to q90 range, PJM's forecast and actual load, Jan 23 to 30.
- At least one order resized by the governor, and one escalated and decided by a human.
- Tier changes at least once in each direction.
- Closure index high on Jan 26 and 27 in PEPCO, DOM, BGE; each observation links its source.
- P&L labelled simulated.

## Now: status at 12:45 PM and the last tasks before the 3:30 freeze

`TEAM-PLAN.md` holds the detailed schedule and design fixes and wins where it differs. Status from main (331 tests pass; index, replay and dashboard run from the committed snapshot):

| Area | Status |
|---|---|
| A1 to A5: data, model, scoring and backtest, governor and tiers, replay | Done |
| B1 MongoDB seed, B2 closure index, B4 You.com, B6 dashboard | Done |
| B3 Archil | Runner and gate built; first live fork run worked. **New step: upload the data snapshot to an Archil disk** (`python -m archil_runner.upload`) before the fork run |
| B5 Approval | Dashboard button works; **Oasis untested** |
| B7 Cognee | Cut |

Remaining, in order:

| Task | Owner | Decide by (ET) | Brief |
|---|---|---|---|
| **C2 Real Oasis approval**: probe, one live approval in the app, capture on video | Elia | **2:30 PM**, else dashboard button | [tasks/C2-real-oasis.md](tasks/C2-real-oasis.md) |
| **C1 Real Archil fork run**, in this order: **1. upload** data and code to the Archil disk `ead-snapshot` and verify (`python -m archil_runner.upload --exec-check`), **2. probe** (`--probe`), **3. fork run** (`--backend archil --keep`, forks start from the uploaded disk), replace `out/archil/comparison.json`, capture console | Elia | **2:45 PM**, else keep local record | [tasks/C1-real-archil.md](tasks/C1-real-archil.md) |
| Update README sponsor rows to match what actually ran | whoever finishes C1/C2 | 3:15 PM | README "Sponsor tools" |
| Dashboard chart opens on the storm week, not the December warm-up | B | 3:15 PM | `app/dashboard.py` |
| Record video (walkthrough in [docs/walkthrough.md](docs/walkthrough.md)), submit | both | 3:40 to 4:25 PM | |

## Ownership

| Person | Owns | Branch prefix |
|---|---|---|
| A, forecast and trading | `data/`, `forecast/`, `agent/`, `governor/`, `replay/` | `a/<task>` |
| B, events index and integrations | `events/`, `archil_runner/`, `approval/`, `app/` | `b/<task>` |
| Shared, agree first | `contracts/`, `policy.yaml`, `CLAUDE.md`, `PLAN.md`, `README.md`, `pyproject.toml`, `tests/` | |

## Tasks

Each task: ask Claude Code for a short plan first, check it against the contract, then build. Status: ✓ done, ○ open.

### Person A

| Time (ET) | Task | Done when | Status |
|---|---|---|---|
| 11:00 to 11:20 | Contracts and first commit, with B | fixtures load | ✓ |
| 11:20 to 11:50 | `data/loaders.py`: PJM load, PJM DA forecast vintage before 11:00 D-1, Western Hub DA/RT, Open-Meteo historical forecasts; parquet cache | code ✓; `python -m data.loaders` run in Coder, Jan 2026 + training cached | ○ pull |
| 11:50 to 12:30 | `forecast/features.py`, `forecast/champion.py`: LightGBM quantile model on (actual − PJM forecast) | ForecastRows for Jan 23 to 30; no-leakage test | ○ |
| 12:30 to 1:00 | `forecast/score.py`, `forecast/backtest.py` | results.json matches `BacktestResult` | ○ |
| 1:00 to 2:00 | `governor/checks.py`, `tiers.py`, `log.py` from `policy.yaml`; tests first | tests pass, incl. BLOCK on exception | ○ |
| 2:00 to 3:00 | `agent/propose.py`, `replay/run.py`, `replay/settle.py` | `out/replay/` complete for the week | ○ |
| 3:00 to 3:30 | Integrate with B, pick demo days | demo path runs | ○ |

### Person B

| Time (ET) | Task | Done when | Status |
|---|---|---|---|
| 11:00 to 11:20 | Contracts and first commit, with A | fixtures load | ✓ |
| 11:20 to 11:50 | MongoDB Atlas collections; `events/seed_fern.json` (~22 observations, recheck sources) | observations queryable | ○ |
| 11:50 to 12:30 | `events/index.py`: closure_da / closure_rt with tests | IndexRows for Jan 23 to 30 | ○ |
| 12:30 to 2:00 | `archil_runner/`: frozen data, one fork per model, run backtest command, compare. Stop at 2:00 and run locally if stuck | comparison record exists | ○ |
| 2:00 to 2:30 | `events/search.py`: You.com backfill with citations | new cited observations | ○ |
| 2:30 to 3:00 | `approval/`: `request_approval` via Oasis, else dashboard button | returns APPROVE/REJECT | ○ |
| 3:00 to 3:30 | `app/dashboard.py` from `out/replay/` and index | four panels show | ○ |

If B is ahead at 2:00, the dashboard skeleton comes before You.com.

### Both, after freeze

3:40 to 4:05 record video (A) and README + screenshots (B). 4:05 to 4:25 submit form, check links open for outsiders.

## Checkpoints (merge to main)

| Time | On main | Check |
|---|---|---|
| 11:20 | contracts, fixtures, CLAUDE.md, layout | both import `contracts.schemas` |
| 12:30 | A real ForecastRows; B real IndexRows from seed | each side swaps the other's fixture for real output |
| 2:00 | A governor, tiers, backtest; B Archil forks or local fallback | one order goes proposal to decision with the index applied |
| 3:00 | A `out/replay/` for Jan 23 to 30; B dashboard + approval | full demo path runs from cache |
| 3:30 | feature freeze | fixes only |

## Contracts (summary; source of truth is `contracts/schemas.py`)

- **ForecastRow**: `hour, made_at, q10, q50, q90, pjm_forecast, actual, model_id`
- **IndexRow**: `day, zone, closure_da, closure_rt, confidence, n_observations`
- **Order**: `id, day, hour, direction (INC/DEC), mw, location, reason, model_id`
- **Decision**: `order_id, verdict (APPROVE/RESIZE/BLOCK/ESCALATE), approved_mw, reason_codes, tier, tier_limit_mw, index_level, approver, decided_at`
- **Backtest**: `python -m forecast.backtest --model NAME --data PATH --out results.json` → `model_id, pinball_loss, coverage_80, mape, pjm_mape, skill_vs_pjm, n_days`
- `approval.request_approval(order, decision)` → APPROVE or REJECT (REJECT on timeout)
- Replay writes `out/replay/{forecasts,orders,decisions,tiers,pnl}`; the dashboard reads only these and the index.

Key rules: sizing `d = q50 − pjm_forecast`, `s = (q90 − q10)/2.56`, trade only if `|d| ≥ s`, `d > 0` → DEC. Tiers and checks in `policy.yaml` (placeholders marked).

## Sponsor tools

| Tool | Job | Owner |
|---|---|---|
| Archil | each model backtested on its own fork of the same frozen data (90-min timebox) | B |
| Oasis | human approval of escalated orders; dashboard button fallback by 2:30 | B |
| MongoDB Atlas | time-series collections for observations, index, decision log | B |
| You.com | date-limited closure search with citations | B |
| Coder | dev workspace where both Claude Code sessions run and the data pull happens | both |
| Cognee | explanation graph for the Jan 27 miss (cut first) | stretch |

## Cut list (in order)

1. Cognee explanation
2. Grid emergency ladder, stricter-policy replay
3. You.com backfill (seed data stays)
4. Oasis → dashboard button with Oasis as record
5. Archil disk branches → sandbox forks → local comparison

Never cut: governor, tier logic, one model comparison, one human approval.

## Open risks

- Model may show no skill vs PJM → agent stays at low tier; demo shows governor withholding authority.
- Oasis may not let an outside agent message a human → fallback button.
- Archil setup time. We have 24 hours of unlimited Archil access for the event, so the free-plan 1-hour compute limit no longer applies; the 5-minute limit per command still does.
- Exact gridstatus calls for PJM forecast history; PJM API key needed.
- Closure dates in seed data come from search excerpts; recheck each.
- `policy.yaml` placeholders (stale data, bid band, loss stops, adjacent MW, approval timeout) need real values.

## Working in Coder

1. Create a workspace, then `git clone https://github.com/eliaschneider/hackaton_finance_2026 && cd hackaton_finance_2026`.
2. `python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"`
3. `cp .env.example .env` and fill in `PJM_API_KEY`, `MONGODB_URI`, `YOUCOM_API_KEY`, `OASIS_API_KEY`, `ARCHIL_API_KEY`. Never commit `.env`.
4. Pull data (Person A, first): `python -m data.loaders --start 2024-10-01 --end 2026-01-31`. Coder should reach PJM and Open-Meteo; the earlier cloud session could not. Check the printed missing-value shares.
5. `pytest -q` must pass.
6. One Claude Code session per person, each in its own clone and `a/…` or `b/…` branch. Start a session with: "Read CLAUDE.md and PLAN.md, then do the next open task for Person A (or B). Show me the plan first."
7. Merge to main at each checkpoint: rebase on main, `pytest -q`, merge.

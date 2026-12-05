# Earned Authority Desk

**A trading agent that has to earn its trading limit.** Agentic Finance Hack, New York, December 5, 2026. Track: Markets and trading.

The agent forecasts next-day electricity demand on the PJM grid, compares its forecast with PJM's own, and proposes a trade when the two disagree. It does not decide how much it may trade. A separate rule-based **governor** sets its limit from its measured record, and steps it down when a **Grid Events Index** shows real-world events (school, government and office closures) that the forecasts cannot see. Large or unusual orders go to a **human**. The demo replays Winter Storm Fern, January 23 to 30, 2026.

**Live demo (no login):** https://8501-agreo2j4f5ycjnn4v7joirjwlq.prod-aws-us-east-1-green.archil.app (hosted on an Archil sandbox; open January 27. Approve/Reject need the presenter's password.)

**Read-only copy on GitHub Pages:** https://eliaschneider.github.io/hackaton_finance_2026/ (the same dashboard running in your browser with stlite; no approvals; first load about 30 s. Built by `python -m app.pages`, published by `.github/workflows/pages.yml` on every push to main.)

**Slides:** [`docs/slides/earned-authority-desk.pdf`](docs/slides/earned-authority-desk.pdf) (6 slides), also as [HTML](docs/slides/index.html), with [speaker notes](docs/slides/speaker-notes.md).

> **All trades and all profit and loss are simulated** on historical prices, less a flat $3/MWh trading cost, with no market impact. Nothing is sent to PJM.

## Why

The event brief asks how much authority a finance agent should have. Fixed guardrails give the same limits to an agent that has been right for a month and one that has been wrong for a month. Trading desks set human traders' limits from their record and review them. We apply that to an agent: authority is earned, capped, logged and revocable, and no language model decides whether a trade is allowed.

## How it works

```mermaid
flowchart LR
  subgraph DATA["Data layer (cached, frozen snapshot)"]
    EIA["EIA-930 hourly demand"]
    PJMF["PJM day-ahead forecast<br/>(9:45 AM run, D-1)"]
    PX["Western Hub DA/RT prices"]
    WX["Open-Meteo Previous Runs<br/>temps issued D-2"]
    CACHE[("data/cache<br/>hourly parquet")]
    EIA --> CACHE
    PJMF --> CACHE
    PX --> CACHE
    WX --> CACHE
  end

  subgraph EVENTS["Grid Events Index"]
    SEED["Closure seed<br/>official bulletins"]
    YOU["You.com search<br/>citations"]
    MONGO[("MongoDB Atlas<br/>observations")]
    IDX["Closure index per zone<br/>closure_da / closure_rt"]
    SEED --> MONGO
    YOU --> MONGO
    MONGO --> IDX
  end

  subgraph AGENT["Agent (forecast model)"]
    FC["Forecast<br/>LightGBM q10 / q50 / q90<br/>+ daily recalibration"]
    PROP["Proposal<br/>INC / DEC at Western Hub<br/>sized by conviction, written reason"]
    FC --> PROP
  end

  subgraph GOV["Governor (deterministic rules, fail-closed)"]
    SCORE["Scoring<br/>coverage, skill vs PJM,<br/>paper record (D-2)"]
    TIER["Authority tier 0-3<br/>limit in MW"]
    CHECK["Checks<br/>stale data, model promoted,<br/>event regime, tier cap, loss stops"]
    SCORE --> TIER --> CHECK
  end

  CACHE --> FC
  CACHE --> SCORE
  PROP -- "Order" --> CHECK
  IDX -- "IndexRow" --> CHECK

  CHECK -- "APPROVE / RESIZE" --> SETTLE
  CHECK -- "BLOCK" --> LOG
  CHECK -- "ESCALATE" --> HUMAN

  subgraph APPROVAL["Human approval"]
    HUMAN{"request_approval<br/>REJECT on timeout"}
    OASIS["Oasis room<br/>risk officer"]
    BTN["Dashboard button<br/>(fallback)"]
    HUMAN --> OASIS
    HUMAN --> BTN
  end

  OASIS --> SETTLE
  BTN --> SETTLE

  subgraph REPLAY["Replay and settlement (simulated)"]
    SETTLE["Settle on historical<br/>DA vs RT prices, less costs"]
    LOG[("out/replay<br/>forecasts, orders, decisions,<br/>tiers, pnl")]
    SETTLE --> LOG
  end

  LOG --> UI["Streamlit dashboard<br/>date slider, decision log,<br/>approval card"]
  IDX --> UI

  subgraph ARCHIL["Archil: model comparison"]
    SNAP["Frozen data checkpoint"]
    F1["Fork 1: champion backtest"]
    F2["Fork 2: challenger backtest"]
    GATE["Promotion gate"]
    SNAP --> F1 --> GATE
    SNAP --> F2 --> GATE
  end
  CACHE --> SNAP
  GATE -- "promoted model" --> CHECK

  NOTE["No language model decides whether<br/>a trade is allowed: the governor is fixed rules"]:::note
  NOTE -.-> GOV

  CODER["Coder workspace<br/>Claude Code, one session per person"]:::dev

  classDef note fill:#fff4e5,stroke:#e8a33d,color:#000
  classDef dev fill:#eef2ff,stroke:#6b7bd6,color:#000
  style GOV fill:#e8f5e9,stroke:#2e7d32
```

PNG and SVG for slides: [`docs/system-design.png`](docs/system-design.png), [`docs/system-design.svg`](docs/system-design.svg).

1. **Forecast.** By 10:45 AM the day before, the agent forecasts each hour of the next day as a median with an 80% range (LightGBM quantile model on PJM's forecast error, blended with PJM's forecast, recalibrated daily).
2. **Proposal.** Where its median differs from PJM's by more than its own uncertainty, it proposes a virtual trade at Western Hub, sized from conviction only. It does not know its limit.
3. **Governor.** Fixed rules return **approve, resize, escalate or block**, each with reason codes. Any error inside the governor means block.
4. **Authority tiers.** Recomputed daily from the last 14 days, using only outcomes known two days before delivery.

   | Tier | Limit | Needs |
   |---|---|---|
   | 0 Observe | Paper trading only | Starting point |
   | 1 Probation | 5 MW/h, 4 h/day | Range right 70 to 90%; 10+ paper trades, half right, profitable after costs |
   | 2 Delegated | 25 MW/h | Range right 75 to 85%; no worse than PJM; direction right 55%; 20+ profitable paper trades; no breach in 7 days |
   | 3 Extended | 50 MW/h | 14 days at Tier 2, 10% better than PJM, model promoted through the gate |

5. **Paper record.** Every proposal is also settled on paper at 1 MW, whatever the governor said. Authority follows this price record.
6. **Breach.** A day with fewer than half its hours inside the range, or a loss-stop day, drops one tier at once.
7. **Events.** The closure index scores each PJM zone 0 to 100 from cited, timestamped announcements. When it is high, the governor lowers the tier one step and escalates.
8. **Human approval.** Escalations go to a risk officer, who approves or rejects. No answer means no trade.

Tier thresholds were written before the replay was run and live in [`policy.yaml`](policy.yaml). One setting was changed afterwards: order size, from 10 to 3.5 MW per unit of disagreement, so that the smallest orders fit under the 5 MW Tier 1 limit; the tier path did not change. No hindsight: every decision uses only data known by 11:00 AM the day before, and tests enforce it.

## Results

### Replay of Winter Storm Fern (warm-up from December 10, 2025)

| When | What happened |
|---|---|
| Dec 12 to Jan 19 | Tier 0: paper trades right 25 to 44% of the time, so no authority |
| Jan 20 | Tier 1 earned (13 paper trades, 62% right) |
| Jan 21 to 25 | Asked for 4 to 6 MW/h; governor allowed 7 orders in full, cut 3 to 5 MW, blocked 3 |
| Jan 27 | PJM forecast a 147.2 GW peak, the agent 141.4 GW, actual 136.8 GW. The agent was right, but closures were high, so the governor cut it to Tier 0 and blocked all six orders |
| Jan 28 to 30 | Tier 2 earned, then two range breaches took it back to Tier 0 |
| Jan 29 | Back at Tier 1 after the first breach: one order allowed in full, one cut to 5 MW |
| Total | **+$4,262 simulated** on twelve filled orders, after costs |

### Model comparison (promotion gate)

Champion and challenger backtested on the same frozen data snapshot. Test window Dec 1, 2025 to Jan 22, 2026 (before the demo week), trained through Nov 30, 2025. The storm window (Jan 26 to 29) is reported but not used for the verdict.

| Model | Skill vs PJM (test) | 80% range coverage (test) | Pinball loss (test) | Skill vs PJM (storm) | Coverage (storm) |
|---|---|---|---|---|---|
| LightGBM champion `lgbm-v1` | +5.5% | 70% | 796 | +14.8% | 35% |
| PJM-band challenger `pjm-band-v1` | +3.9% | 74% | 810 | +24.7% | 50% |

Verdict: **champion kept** (the challenger is not better on skill). Record: [`out/archil/comparison.json`](out/archil/comparison.json). The committed record is from a **real Archil run**: one snapshot sandbox, one fork per model; its numbers are identical to the local run.

## Sponsor tools

| Tool | Job in the system | Status |
|---|---|---|
| **Archil** | (1) Freeze the data as a checkpoint, then backtest each model on its own fork of it, so the comparison is on identical data. (2) **Host the live dashboard**: the public demo link runs in an Archil sandbox | (1) Real fork run ([`archil_runner/`](archil_runner/)): snapshot sandbox paused as the checkpoint, `lgbm` and `pjm-band` each on its own fork, about 40 s end to end; results match the local run. (2) [`archil_runner/host_dashboard.py`](archil_runner/host_dashboard.py): Streamlit started in a `python:3.11` sandbox, port exposed as a public `*.archil.app` URL (no login), redeployed in place on every push to `main` by a GitHub Action ([`deploy-archil.yml`](.github/workflows/deploy-archil.yml)), so the URL never changes |
| **Oasis** | The approval channel and its record: each escalation is posted to an Oasis room (`risk-desk`), the person's Approve/Reject click on the desk is posted to the same room, and the verdict the desk shows is the one **read back from Oasis** by fixed rules (no reply = reject) | Working against the live API ([`approval/oasis.py`](approval/oasis.py)): request posted, answer read back in about 1.5 s, approver recorded as `oasis:<name>`. Nobody needs the Oasis app; the agent never posts an answer. Without `OASIS_API_KEY`/`OASIS_ROOM_ID` (e.g. the hosted copy) the click is recorded on the desk |
| **MongoDB Atlas** | (1) Store for closure observations and the daily index. (2) **The permanent approval record**: every escalation, Oasis message, human answer and manager review | (1) Built, with a local file fallback. (2) [`approval/audit.py`](approval/audit.py): append-only collection `approval_audit`, written by both the local and the hosted dashboard; each event carries the previous event's hash, so an edited, deleted or inserted event is detected. The **Approvals** tab reads it and shows who approved what, how fast, and whether the record is intact |
| **You.com** | Verifies seeded closures with cited search results, and explains forecast misses after the fact | Built. January 27 results are cached so the demo runs offline |
| **Coder** | Workspace where both people ran Claude Code and the data pulls | Used for the build |
| Cognee | Explanation graph | Cut for time |

## Run it

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q                    # 331 tests
./run_app.sh                 # dashboard on the committed replay snapshot
./run_app.sh --rebuild       # seed -> MongoDB -> closure index -> replay, then dashboard
```

Step by step:

```bash
python -m events.index --local                                              # closure index -> out/index/
python -m replay.run --data data/cache/hourly_eia_20241101_20260131.parquet # replay -> out/replay/
python -m archil_runner.run_forks --backend local                           # model comparison -> out/archil/
streamlit run app/dashboard.py
```

Keys go in `.env` (copy [`.env.example`](.env.example)); none are needed for the replay and the dashboard. Set `OASIS_API_KEY` and `OASIS_ROOM_ID` to send approvals through an Oasis room (the dashboard posts the request and the click, and reads the answer back).

## Data

| Data | Source |
|---|---|
| PJM's day-ahead demand forecast (the 9:45 AM run the day before) | PJM Data Miner export |
| Hourly PJM demand | U.S. EIA form EIA-930 bulk files (no key) |
| Western Hub day-ahead and real-time prices | PJM Data Miner exports |
| Temperature forecasts as issued two days ahead | Open-Meteo Previous Runs API |
| School, government and office closures | Seeded from official bulletins and news, each with its source link, checked with You.com search |

A small frozen snapshot (hourly table, January prices, replay output, backtest results) is committed so the demo runs offline.

## Limitations

- **The forecast barely beats PJM.** On the test window the champion is 5.5% better than PJM's forecast. Inside the replay its rolling 14-day skill sits between −8% and +2% during January 23 to 28. That is why authority follows the paper trading record, not forecast skill alone. We do not claim a trading edge.
- **The range is too narrow.** About 70% of hours fall inside the 80% range after recalibration, and only 35% on the storm days.
- **Profit and loss is simulated**, with a flat trading cost; real costs were far higher on storm days. Eight filled orders prove nothing.
- **Closure timing.** Most closure announcements come after the day-ahead market closes at 11:00 AM the day before, so only some can act on a trade. The governor reads the day-ahead version for day D and the morning version for day D−1, both known at the deadline.
- **Closure data is rough.** Headcounts are public estimates, not verified. Zones with one tracked institution read 0 or 100. Montgomery County Public Schools had already scheduled January 26 as a non-instructional day, so the student part of that closure is not storm-driven.
- **Demand is EIA's series**, not PJM's metered load, and the model was trained on it because PJM's forecast history was only downloaded from December 2025.
- **Not built:** bid price band, adjacent-hour concentration check, congestion, credit. A real deployment would sit inside a PJM market participant with posted credit.

## Built during the event

Hacking ran 11:00 AM to 4:30 PM ET. The first commit was **prepared before 11:00 and pushed at 11:01 AM**: repository layout, the four contracts with sample fixtures, `CLAUDE.md`, `PLAN.md`, task briefs, and a first version of the data loaders with tests. Everything else, including the model, governor, tiers, replay, closure index, integrations and dashboard, was built during the event, with Claude Code.

More: [About](docs/about.md) · [Demo walkthrough](docs/walkthrough.md) · [Workflow](docs/workflow.md) · [Plan](PLAN.md)

## Team

Elia and Yuri.

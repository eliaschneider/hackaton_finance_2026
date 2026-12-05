# Earned Authority Desk with Grid Events Index: Implementation Plan

Two people, one repository, Claude Code. December 5, 2026, 11:00 AM to 4:30 PM ET, feature freeze 3:30 PM.

Sources: Google Docs "Earned Authority Desk with Grid Events Index" and "Two-person parallel implementation plan". See `requirements.md` for requirement IDs.

## 1. How the two halves stay apart

Each person owns separate directories and works on their own branch. The halves meet only at four contracts written in the first 20 minutes. Merges to main happen at fixed checkpoints.

| Person | Owns | Directories |
|---|---|---|
| A | Forecast and trading | `data/`, `forecast/`, `agent/`, `governor/`, `replay/` |
| B | Events index, integrations, UI | `events/`, `archil_runner/`, `approval/`, `app/` |
| Shared | Contracts and project files | `contracts/`, `policy.yaml`, `CLAUDE.md`, `README.md`, `pyproject.toml`, `tests/` |

Nobody edits a directory they do not own. A change to a shared file is agreed first and made by one person.

## 2. Repository layout

```
contracts/       schemas.py, fixtures/
data/            loaders.py, cache/ (not committed)
forecast/        features.py, champion.py, challenger.py, score.py, backtest.py
agent/           propose.py
governor/        checks.py, tiers.py, log.py
replay/          run.py, settle.py
events/          observations.py, index.py, search.py, seed_fern.json
archil_runner/   run_forks.py, compare.py
approval/        oasis.py, fallback.py
app/             dashboard.py, components/, theme.py
tests/           test_governor.py, test_tiers.py, test_index.py, test_no_leakage.py
out/             replay results read by the dashboard (not committed)
policy.yaml  CLAUDE.md  README.md  pyproject.toml  .env.example  .gitignore
```

## 3. The four contracts

Typed records in `contracts/schemas.py`, with one sample file each in `contracts/fixtures/`. Written together 11:00 to 11:20 AM.

| Contract | Producer | Consumer | Fields |
|---|---|---|---|
| Forecast row | A | A's agent, B's dashboard | `hour, made_at, q10, q50, q90, pjm_forecast, actual, model_id` |
| Index row | B | A's governor and model, B's dashboard | `day, zone, closure_da, closure_rt, confidence, n_observations` |
| Order | A | B's approval and dashboard | `id, day, hour, direction (INC or DEC), mw, location, reason, model_id` |
| Decision | A | B's approval and dashboard | `order_id, verdict (APPROVE, RESIZE, BLOCK, ESCALATE), approved_mw, reason_codes, tier, tier_limit_mw, index_level, approver, decided_at` |
| Backtest command | A | B's Archil runner | `python -m forecast.backtest --model NAME --data PATH --out results.json`; output holds `model_id, pinball_loss, coverage_80, mape, pjm_mape, skill_vs_pjm, n_days` |

Two more rules:

- **Approval function.** B exposes `request_approval(order, decision)` returning APPROVE or REJECT, and REJECT on timeout. A calls only this, so Oasis and the dashboard button are interchangeable.
- **Replay output.** A writes `out/replay/` as one file per table: `forecasts`, `orders`, `decisions`, `tiers`, `pnl`. The dashboard reads only those files and the index table. For the dashboard, `tiers` holds `day, earned_tier, tier_in_force, limit_mw, coverage_80, skill_vs_pjm, sign_rate, reason`; `pnl` holds `day, pnl_day, pnl_cum, drawdown`.

## 4. Core logic

### Forecast

- **Target:** actual load minus PJM's day-ahead forecast, by hour, PJM-wide.
- **Champion:** LightGBM quantile regression at the 10th, 50th and 90th percentiles. Features: PJM's forecast, hour, day of week, holiday flag, forecast temperatures for a few large cities, PJM's error over the previous one to seven days, the day-ahead closure score.
- **Challenger:** Chronos-2, run without training.
- **Scores:** pinball loss, share of outcomes inside the 80% range, median error against PJM's error, share of days the sign of the disagreement was right.

### Sizing rule

Let `d` = our median minus PJM's forecast, and `s` = width of our 80% range divided by 2.56. Trade only when `|d| >= s`. MW = tier limit times a factor that grows with `|d| / s`, capped at the tier limit. `d > 0` gives a DEC (buy day-ahead, sell real-time). `d < 0` gives an INC (sell day-ahead, buy back real-time). Location: Western Hub.

### Authority tiers

Rolling 14-day window. Thresholds are our policy choices and live in `policy.yaml`.

| Tier | Conditions | Limit |
|---|---|---|
| 0 Observe | New model, poor coverage, or no skill against PJM | No orders |
| 1 Probation | Coverage 70 to 90% and skill above zero | 5 MW per hour, 4 hours per day |
| 2 Delegated | Coverage 75 to 85%, skill at least 5%, sign right at least 55%, no breach in 7 days | 25 MW per hour |
| 3 Extended | Tier 2 for 14 days, skill at least 10%, model promoted through the gate | 50 MW per hour |

A breach drops one tier at once. Promotion is one tier at a time, at most once per day.

### Governor checks

Run in order; the first failure decides the verdict.

1. Data is fresh. `DATA_STALE`
2. Model is the promoted champion. `MODEL_NOT_PROMOTED`
3. Event regime: headline index at 30 or above, or any zone at 50 or above, lowers the tier one step and escalates. `EVENT_REGIME`
4. Order within the tier limit; otherwise resize, or escalate if far over. `TIER_CAP_EXCEEDED`
5. Bid price within its band. `PRICE_BAND`
6. Daily loss stop and drawdown stop not hit. `DAILY_LOSS_STOP`, `DRAWDOWN_STOP`
7. Not too many MW in adjacent hours. `CONCENTRATION`

### Closure component

Score for a zone and day = 100 x sum(headcount x status score) / sum(headcount), over tracked institutions in the zone.

- **Status scores:** closed or fully remote 1.0; delayed opening 0.4; early dismissal 0.3; optional telework 0.25; open 0.
- **Confidence:** official source 1.0; local news 0.7; aggregator 0.4.
- **Two versions:** `closure_da` uses announcements made by 11:00 AM the day before; `closure_rt` uses those made by 7:00 AM on the day.
- **Zones:** Dominion (Fairfax, Loudoun, Prince William schools; Virginia state; federal share), Pepco (DC, Montgomery County, Prince George's; federal), BGE (Baltimore City and County; Maryland state), PECO (Philadelphia), Duquesne (Pittsburgh), AEP (Columbus), DEOK (Cincinnati), ComEd (Chicago).
- **Observation record:** `day, zone, institution, status, score, headcount, announced_at, url, quote, confidence, source_type`.
- **Seed data:** the dated Fern table in the ClosureWatch brief, about 22 observations, rechecked against sources while loading. Headcounts are looked up during the build.

## 5. UI plan

### Purpose

One screen that lets a judge who has never seen a power market follow the story in three minutes: the agent's record is measured, its authority follows the record, and outside controls decide what it may do.

### Layout

Mockup: [Earned Authority Desk dashboard](https://claude.ai/artifact/2QHTKpawq4uXX6TJwui5PV), a Claude Design canvas with the screen before and after "Reveal outcome". The left column is what the agent sees; the right column is what it is allowed to do. The whole screen fits 1920 by 1080 in full-screen mode.

```
Tabs: [Replay] Models  About
+------------------------------------------------------------------------------------+
| Earned Authority Desk   [Prev] Tue Jan 27, 2026 [Next] [Play]                      |
|                         Story: [1 Track record] [2 Disagreement] [3 Governed       |
|                                 action] [4 Authority lost]                         |
+------------------------------------------------------------------------------------+
| TIER        | LIMIT     | COVERAGE | SKILL   | EVENTS   | SIMULATED               |
| 1 Probation | 5 MW/hour | 81%      | +6%     | 64 High  | PROFIT AND LOSS         |
| earned 2    | was 25    | 14 days  | vs PJM  | Pepco 92 | day, week               |
+-------------------------------------------------+----------------------------------+
| LOAD FORECAST FOR THE DAY   [Reveal outcome]    | AUTHORITY                        |
|  band  = our 80% range                          |  ladder: 0 - [1 acting] - 2      |
|  line  = PJM forecast                           |          earned - 3              |
|  line  = actual load (hidden until reveal)      |  conditions met and missed       |
|  marks = hours traded                           |  last change and why             |
|  one-line callout under the chart               |                                  |
+-------------------------------------------------+----------------------------------+
| EVENTS: closure score by zone                   | DECISIONS BY THE GOVERNOR        |
|  [day-ahead | morning] toggle                   |  hour | asked | verdict | reason |
|  heat grid, zones x days  | observations for    |       | human                    |
|  (numbers in cells)       | the selected cell,  |  approval card:                  |
|                           | with source links   |  [Approve 5 MW] [Reject]         |
|                           | and deadline tags   |  "Also sent to Oasis"            |
+-------------------------------------------------+----------------------------------+
```

### Panels

| Panel | Shows | Data | Notes |
|---|---|---|---|
| Header | Date, previous, next, play; four story bookmarks | `st.session_state.day` | Bookmarks jump to preset dates so the presenter never searches |
| Status strip | Tier, MW limit, coverage, skill vs PJM, events level, simulated profit and loss | `tiers`, index, `pnl` | Six tiles; the change since yesterday shown under each |
| Load forecast | Our range as a shaded band, PJM forecast line, actual line, markers on traded hours | `forecasts`, `orders` | Actual line is hidden until "Reveal outcome" is pressed, so the audience sees the disagreement first |
| Authority | Tier ladder marking the earned tier and the tier in force today, the conditions met and missed, last change | `tiers` | This is the panel that shows authority gained and lost |
| Events | Zones by days grid of closure scores with the number in each cell; observations for the selected cell with source link, announcement time, source type and a tag for known before or after the 11:00 AM deadline | index, observations | Toggle between the day-ahead and morning versions; weekends are not scored |
| Decisions | One row per proposal: hour, plain-language action with MW asked, verdict chip, reason, human answer | `orders`, `decisions` | An approval card under the table handles escalated orders one at a time, with "Approve all" as a shortcut and a "Sent to Oasis, waiting" line |
| Profit and loss | Day and week in the sixth status tile; shows "Pending" until the outcome is revealed | `pnl` | The word "Simulated" is part of the tile label |
| Models tab | One row per model: fork name, pinball loss, coverage, skill, gate result, status | Archil comparison record | Falls back to local results with a note |
| About tab | What is real, what is simulated, data sources | static | Answers the first judge question before it is asked |

### Visual rules

- **Projector first.** Base font 18 px or larger, tiles 28 px or larger, wide layout, no sidebar during the demo. Font: Source Sans, the Streamlit default.
- **Verdicts in words and color.** APPROVE green, RESIZE amber, ESCALATE purple, BLOCK red, each as a labelled chip. Blue is kept for the agent.
- **Tier colors.** Grey for 0, then deepening shades of blue for 1 to 3, so "more authority" reads as "more color".
- **Three chart colors only.** Blue for our range, orange for PJM, black for actual. Legend above the chart. The closure grid uses its own single-hue scale.
- **Plain language.** "Sell today, buy back tomorrow" beside INC; "Buy today, sell tomorrow" beside DEC. Reason codes get a one-line explanation on hover.
- **No clutter.** No raw JSON, no tables wider than five columns on the main tab.

### Demo behaviour

- **Replay mode.** Everything reads from `out/replay/` and the index table. No model runs during the demo.
- **Reveal step.** Each day opens with the forecast and the proposals; "Reveal outcome" then shows actual load, settlement and the tier change. This gives the demo its pacing.
- **One live action.** Approve or Reject on an escalated order. With Oasis working, the card shows the request going out and the reply arriving.
- **Story bookmarks.** 1 Track record (pre-storm days, tier 0 to 1). 2 Disagreement (January 27). 3 Governed action (resize and escalate). 4 Authority lost (the day the forecast misses).
- **Offline check.** The demo path is run once with the network off before recording.

### Build

- **Stack:** Streamlit with Plotly charts. One file per panel in `app/components/`, colors and sizes in `app/theme.py`.
- **Order of work:** status strip and forecast chart; decisions with approval; authority card; events grid; bookmarks; Models tab; About tab.
- **Start early with fixtures.** The skeleton is built against `contracts/fixtures/` and switches to `out/replay/` when A's replay output lands.
- **Time:** about 75 minutes in total.
- **Cut order:** About tab, Models tab, play button, observation list (keep the grid), bookmarks. The forecast chart, status strip, decisions and authority card are never cut.

## 6. Sponsor tools

| Tool | Job | Time | Status |
|---|---|---|---|
| MongoDB Atlas | Time-series collections for observations and the daily index | 15 min | From search excerpts of the docs |
| Archil | Each model backtested on its own fork of frozen data | 90 min cap | Python SDK page read in full; free plan allows 1 hour of sandbox compute per month |
| You.com | Date-limited search for closure announcements, with citations | 20 min | From search excerpts of the docs |
| Oasis | Human approval of escalated trades | 30 min, else button | Unconfirmed whether an outside agent can message a human |
| Cognee | Knowledge graph explaining the January 27 miss | 25 min | Cut first |

## 7. Build order

1. Data, champion forecast, scoring, governor, tiers, replay, dashboard.
2. Closure component from seeded data in MongoDB, wired into the governor.
3. Archil fork comparison with the Chronos-2 challenger, timeboxed to 90 minutes.
4. You.com backfill with citations.
5. Oasis approval, or the dashboard button if Oasis is not working by 2:30 PM.
6. Cognee explanation.
7. Grid emergency ladder and stricter-policy replay.

## 8. Git workflow

- **Branches:** A on `a/<task>`, B on `b/<task>`, each in their own clone.
- **First commit:** made together at 11:00 AM on main with the layout, contracts, `CLAUDE.md`, `policy.yaml` and `.gitignore`.
- **Merging:** rebase on main, run the tests, merge. Small merges at each checkpoint.
- **Commits:** small and frequent.
- **Never committed:** `.env`, `data/cache/`, `out/`, model weights.

## 9. Checkpoints

| Time (ET) | On main | Check |
|---|---|---|
| 11:20 AM | Contracts, fixtures, `CLAUDE.md`, layout | Both can import `contracts.schemas` |
| 12:30 PM | A: loaders and champion forecast rows. B: closure index rows from seed data | Each side swaps the other's fixture for real output |
| 2:00 PM | A: governor, tiers, backtest command. B: Archil forks running it, or the local fallback; dashboard skeleton on fixtures | One order goes from proposal to decision with the index applied |
| 3:00 PM | A: replay output for January 23 to 30. B: dashboard reading it; approval function | Full demo path runs from cached output |
| 3:30 PM | Feature freeze | Fixes only |

## 10. Tasks by person

### Person A

| Time (ET) | Task | Done when |
|---|---|---|
| 11:00 to 11:20 | Contracts and first commit, with B | Fixtures load |
| 11:20 to 11:50 | Data loaders with disk cache | January 2026 and the training period are cached |
| 11:50 to 12:30 | Features and champion quantile model | Forecast rows for January 23 to 30 exist |
| 12:30 to 1:00 | Scoring and the backtest command | `results.json` matches the contract |
| 1:00 to 2:00 | Governor checks, tiers, decision log, tests | Tests pass, including block on error |
| 2:00 to 3:00 | Order proposal, replay loop, settlement, tier updates | `out/replay/` is complete for the week |
| 3:00 to 3:30 | Integration with B; pick the demo days | Demo path runs |
| 3:40 to 4:25 | Record video; submit | Form submitted |

### Person B

| Time (ET) | Task | Done when |
|---|---|---|
| 11:00 to 11:20 | Contracts and first commit, with A | Fixtures load |
| 11:20 to 11:50 | Atlas collections; load and recheck the Fern seed observations | Observations are queryable |
| 11:50 to 12:30 | Closure index, both versions, with tests | Index rows for January 23 to 30 exist |
| 12:30 to 2:00 | Archil forks running the backtest command; stop at 2:00 PM and run locally if not working. Dashboard skeleton on fixtures runs in a second Claude Code session | Comparison record exists; skeleton shows the forecast chart |
| 2:00 to 2:30 | You.com backfill with citations | New cited observations stored |
| 2:30 to 3:00 | Approval function: Oasis if working, dashboard button otherwise | `request_approval` returns a decision |
| 3:00 to 3:30 | Dashboard switched to real replay output; panels finished | All panels show real data |
| 3:40 to 4:25 | README, screenshots, link checks | Links open for outsiders |

## 11. Working with Claude Code

- One session per person, in that person's clone and branch. Two sessions never work in the same directory.
- `CLAUDE.md` carries the rules so prompts stay short.
- Ask for a short plan first, check it against the contract, then let it build.
- Tests first for the governor and the index.
- Every task prompt names the contract it must produce or consume.
- Side tasks (dashboard skeleton, README) run in a second session on a separate clone.
- Review generated features for leakage: any use of actual load, actual temperature or late announcements in a forecast feature is a bug.

### CLAUDE.md

```markdown
# Earned Authority Desk

Hackathon build. Deadline 4:30 PM ET. Prefer the simplest thing that works.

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
```

### Starter prompts

- **A, data:** "Write data/loaders.py using gridstatus to load PJM hourly load, PJM's day-ahead load forecast, and Western Hub day-ahead and real-time prices for a date range, cached as parquet in data/cache/. Show me the plan first."
- **A, model:** "In forecast/, build features and a LightGBM quantile model for actual load minus PJM's forecast at the 10th, 50th and 90th percentiles. Output rows matching the forecast contract. Use only inputs known before 11:00 AM the day before, and add a test that proves it."
- **A, governor:** "Write tests first, then governor/checks.py and governor/tiers.py from policy.yaml. Each check returns a reason code. Any exception returns BLOCK. Output matches the decision contract."
- **A, replay:** "Write replay/run.py that steps day by day, calls the forecast, proposes orders with the sizing rule, runs the governor, calls request_approval on ESCALATE, settles against historical prices, updates the tier, and writes out/replay/."
- **B, index:** "Write tests first, then events/index.py that computes the closure score per zone and day from observations in MongoDB, in two versions by announcement time. Output matches the index contract."
- **B, Archil:** "Write archil_runner/run_forks.py that stages the cached data, creates one sandbox fork per model, runs the backtest command in each, and collects results.json into a comparison record. Read the Archil Python SDK docs first and show me the plan."
- **B, dashboard skeleton:** "Write app/dashboard.py in Streamlit with Plotly, wide layout, reading contracts/fixtures/. Build the header with date controls, the six-tile status strip, and the forecast chart with our range as a band, PJM's forecast and actual load as lines, and a Reveal outcome button that hides the actual line until pressed. Put colors and font sizes in app/theme.py."
- **B, dashboard panels:** "Add the authority card with a tier ladder, the decisions table with labelled verdict chips and Approve and Reject buttons on escalated rows calling request_approval, the zones by days closure grid with a source-link list for the selected cell, and the Simulated profit and loss tile. Follow the mockup linked in section 5. Switch the data source to out/replay/."

## 12. Tests

- Governor: one test per check, plus a test that an internal error blocks the order.
- Tiers: promotion, demotion after a breach, the once-per-day limit.
- Index: a hand-computed zone score; the day-ahead version excludes late announcements.
- Replay: no input is used before its known time.

## 13. Risks

| Risk | Response |
|---|---|
| The model shows no skill against PJM | The agent stays at a low tier and the demo shows the governor withholding authority |
| Archil setup takes too long | Stop at 2:00 PM, run the comparison locally, move on |
| Oasis cannot message a human | Dashboard approval button; Oasis records the decision |
| The index repeats storm severity | Show its effect only after controlling for temperature error; state the small sample |
| Closure dates are from search excerpts | Recheck each against its source while seeding |
| The dashboard is left too late | Skeleton on fixtures is built in a second session from 12:30 PM |

## 14. Submission checklist

- [ ] GitHub repository reviewers can access, commits starting after 11:00 AM
- [ ] Demo video with a shareable link
- [ ] Description of what was built and the tools used
- [ ] Team names and contact emails
- [ ] README section on data and limitations, stating that profit is simulated
- [ ] Optional screenshot and website

## 15. Questions and answers

### Are we predicting congestion?

No. We predict total electricity demand across PJM and trade at Western Hub.

- **What congestion is:** when power lines hit their limits, prices at different locations pull apart. Predicting it needs a model of the transmission network, and it is traded with different products.
- **Why we mostly avoid it:** a hub price is an average over many locations, so local congestion is diluted. Our trade is a bet on the system-wide gap between day-ahead and real-time prices.
- **Where it still touches us:** the hub price gap includes some congestion and losses that we do not model. It is noise in our results and we say so.
- **Later extension:** the closure index is by zone, so zone-level trades are a natural next step, and those would bring congestion in.

### How the governor decides, with examples

The governor is a fixed list of rules that every proposed trade must pass. It compares numbers to thresholds and returns one of four answers. Assume the agent is at Tier 2, with a limit of 25 MW per hour.

| Situation | Proposal | Answer | Why |
|---|---|---|---|
| Normal day | Sell 20 MW | Approve | Within the limit |
| Normal day | Sell 35 MW | Resize to 25 MW | Over the limit |
| Normal day | Sell 80 MW | Escalate to a human | Far over the limit |
| Closure index reads 64 | Sell 20 MW | Tier drops to 1; escalate | Unusual conditions, so less trust and a human look |
| Lost more than the daily budget | Anything | Block | Loss stop |
| Price data is hours old | Anything | Block | Stale data |
| The governor's own code errors | Anything | Block | It fails closed |

The limit is reset once a day from the agent's 14-day forecast record. A run of well-calibrated forecasts moves it from 5 MW to 25 MW. One breach moves it back down the same day. The line between "over the limit" (resize) and "far over" (escalate) is a setting in `policy.yaml`; three times the limit is the suggested default.

### Weather sources

Use forecasts as they were issued at the time. Training on actual temperatures would be leakage. Access to each source below has not been checked today.

| Source | What it gives | Key needed |
|---|---|---|
| Open-Meteo | Archived past forecasts, current forecasts, ensembles | No |
| NOAA National Weather Service API | Current forecasts and storm warnings | No |
| NOAA model archives (GFS, HRRR) | Raw model runs as issued | No, but heavy to process |
| Iowa Environmental Mesonet | Archived airport observations | No |
| Meteostat | Historical observations | No |
| ECMWF open data | European model forecasts | No |
| NOAA Winter Storm Severity Index | Storm impact rating, a lead indicator for closures | No |

For the build: Open-Meteo archived forecasts for training and the replay, and observations only for scoring. Cities: Philadelphia, Pittsburgh, Washington, Chicago, Columbus, Newark.

### Has the market already caught up, and how do we beat others?

The day-ahead price is the market's combined view, and other traders have forecasts too. We have an edge only when the market leans on PJM's forecast more than on information we hold. Being right about load is not enough.

**How to tell whether the market has caught up**

- **Compare PJM's forecast with what the market bought.** PJM publishes how much demand cleared in the day-ahead market. If cleared demand is already well below PJM's forecast, traders have discounted it and our disagreement is old news. The feed is unverified. It arrives after the market clears, so it serves backtests and a "yesterday's gap" input, not the same day.
- **Test the signal against prices.** In the backtest, check whether our disagreement predicts the price gap, not only the load error. If it predicts load but not prices, the market already knew.
- **Look at the storm.** On several days from January 26 to 29, 2026, day-ahead cleared above real-time. That suggests the market had not fully caught up, though part of the gap was a premium for storm risk.

**Where an edge could come from**

- **Information PJM says it lacks.** PJM stated that closure data does not reach it in a usable form before its forecast. Some closures were announced before the 11:00 AM market deadline. That is a narrow window where the index knows something the official forecast does not.
- **Discipline over cleverness.** Trade only when the gap is large relative to our own uncertainty, and keep size small.

**Why we do not need to be the best today**

If the market has caught up, the agent's trades earn nothing, its record stays flat, and it stays at a low tier with a 5 MW limit. The claim to judges: we have not shown that we beat the market, and we have built an agent that gets authority only if it does.

**Proposed improvement, not yet in the tier table:** tiers depend on load forecast skill alone. Adding "share of trades where the price gap went our way" as a condition for Tier 2 and above would tie authority to beating the market, not only PJM. It is a small change in `governor/tiers.py` and `policy.yaml`.

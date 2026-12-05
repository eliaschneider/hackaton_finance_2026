# Team plan: Earned Authority Desk (two people)

Written 11:15 AM ET, December 5, after a review of `requirements.md`, `implementation-plan.md` (branch `docs/requirements-and-plan`) and `PLAN.md`, `tasks/`, `contracts/`, `policy.yaml`, `data/loaders.py` (branch `claude/project-thread-le5jst`).

**This file replaces the schedule and task tables in `PLAN.md` and `implementation-plan.md` sections 7 to 10.** Where it disagrees with those files or with a brief in `tasks/`, this file wins. Requirements, UI design and ownership of directories are unchanged.

Freeze 3:30 PM. Submit by 4:30 PM.

## 1. First 15 minutes (both, 11:25 to 11:40)

1. **A: start the data pull before anything else.** It is the slowest step on the critical path. Pull the replay window first, then the training window:
   `python -m data.loaders --start 2025-12-01 --end 2026-01-31`, then `--start 2024-11-01 --end 2025-11-30` in a second terminal.
2. **Both branches are already merged to main** (pull requests 2 and 3). Pull main and branch from it.
3. **A: amend the contracts** (section 3) and `policy.yaml` (section 2). One commit.
4. **B: write `contracts/make_fixture_replay.py`** that writes a fake but complete week (January 23 to 30) to `contracts/fixtures/replay/` in the exact format of `out/replay/`, plus index rows and observations for all eight days. The dashboard is built on this from the start, so switching to real output is a path change.

## 2. Design fixes (decided here; change `policy.yaml` and the briefs to match)

| # | Problem found | Fix |
|---|---|---|
| 1 | The sizing rule caps MW at the tier limit, so the governor's tier-cap check can never fire. No order would ever be resized, and acceptance criterion 2 cannot be met | The agent sizes from conviction only: `mw = sizing.mw_per_sigma × abs(d)/s`, capped at `sizing.max_mw` (start with 10 and 100). It does not read the tier. The governor cuts it down |
| 2 | Replay runs offline as a batch, but the human approval is live, and `request_approval` blocks for 120 s per escalation. On an event day every order escalates | Replay never waits for a human. Escalated orders stay `ESCALATE`, and replay settles them in advance as `PENDING_HUMAN` in a new `settlements` table. The dashboard's approval card calls `request_approval`, records the human's Decision in `out/approvals/`, and adds the pre-computed profit and loss |
| 3 | The replay loop order (settle, score, set tier, next day) uses day D's outcome to set the limit for day D+1. Orders for D+1 are placed at 11:00 AM on day D, before D's outcome exists | The tier in force for delivery day D uses scores through D-2. The loss and drawdown stops use profit and loss through D-2. Add this to `tests/test_no_leakage.py` |
| 4 | A 14-day window and "promotion at most once a day" cannot show a tier rising and falling inside eight days from a cold start | Replay starts December 10, 2025 as warm-up (`replay.warmup_start` in `policy.yaml`); the model is trained through November. The dashboard shows January 23 to 30; the authority card can show the earlier tier history |
| 5 | "Breach" is used by the tier rules but never defined | A breach is a day with fewer than 50% of hours inside the 80% range, or a day that hits the daily loss stop. Put `breach.coverage_day_min: 0.5` in `policy.yaml` |
| 6 | Tier 0 means no orders. If the model has no skill against PJM, the demo has no orders, no resize, no escalation | Gate at 1:05 PM (section 6). Do not fake skill |
| 7 | Weather comes from Open-Meteo's historical-forecast API, which stitches the freshest runs together. It is not what a forecaster saw the day before, so it leaks | Use the Previous Runs API: `https://previous-runs-api.open-meteo.com/v1/forecast` with `hourly=temperature_2m_previous_day2`. Checked today: it returns data for January 2026 and November 2024. `previous_day2` is safe for every hour of day D at 11:00 AM on D-1 |
| 8 | The closure score is a model feature, but observations exist only for January 23 to 30. In training it is always zero, so the model learns nothing from it | Drop it from the model. The index acts through the governor only. Say so on the About tab |
| 9 | Headline index is defined as the highest zone score, which makes the "headline at 30 or any zone at 50" rule redundant | Headline = headcount-weighted mean of zone scores |
| 10 | Which index version the governor reads is not stated. Using the morning version for day D is leakage | Event regime reads `closure_da` for day D and `closure_rt` for day D-1 (both known at 11:00 AM on D-1). The second catches storms already under way |
| 11 | Escalation line is 3x the limit in the plan, 2x in `policy.yaml` and brief A4. The fixture (12 MW against 5 resized) fits only 3x | 3.0 |
| 12 | Tier 1's "4 hours per day" has no check | Tier-cap check keeps the four orders with the largest `abs(d)/s`; the rest are `BLOCK` with `TIER_HOURS` |
| 13 | `PRICE_BAND` needs a bid price, and `Order` has none. `max_adjacent_mw: 100` cannot be reached below Tier 3 | Do not build these two checks. List them as "not evaluated" on the About tab. Saves A about 15 minutes |
| 14 | Reason codes differ between the plan and `schemas.py` | `schemas.py` names win: `STALE_DATA`, `MODEL_NOT_PROMOTED`, `EVENT_REGIME`, `TIER_CAP`, `DAILY_LOSS_STOP`, `DRAWDOWN_STOP`, `CALIBRATION_BREACH`, `INTERNAL_ERROR`. Add `TIER_HOURS`, `HUMAN_APPROVED`, `HUMAN_REJECTED` |
| 15 | The index needs every tracked institution with a headcount, including those with no observation. No file holds that list | `events/institutions.json`: zone, institution, headcount, headcount source. One status per institution and day: the latest announced before the cutoff |
| 16 | The demo must run with the network off, but the index and observations live in MongoDB Atlas | B exports them to `out/index/index.parquet` and `out/index/observations.parquet`. The dashboard reads the files. MongoDB is the store of record, written first, read at export |
| 17 | Chronos-2 (478 MB of weights) will not fit an Archil sandbox with no network, a 5-minute command limit and one hour of free compute | The challenger is `pjm-band`: PJM's forecast plus fixed quantiles of its past error. Ten minutes to write, and it is the honest baseline. Chronos-2 only if everything else is done |
| 18 | The dashboard has ten Must requirements and gets 30 minutes at 3:00 PM in `PLAN.md`. Integration with real replay output starts 30 minutes before freeze | Dashboard is B's main session from 12:15 PM. Archil moves to B's second session. First real replay output is due 2:15 PM |
| 19 | `MODEL_NOT_PROMOTED` has nothing to read | `policy.yaml: promoted_model: lgbm-v1`, overwritten by `out/archil/comparison.json` when that exists |
| 20 | PJM forecast lags are "one to seven days" in the plan and "two to eight" in brief A2 | Two to eight. Yesterday's load is not complete at 11:00 AM |

## 3. Contract amendments (A, in `contracts/schemas.py`, with one fixture each)

- **`TierRow`**: `day, earned_tier, tier_in_force, limit_mw, coverage_80, skill_vs_pjm, sign_rate, breach, reason`
- **`PnlRow`**: `day, pnl_day, pnl_cum, drawdown`. Governor-approved orders only.
- **`Settlement`**: `order_id, day, hour, mw, da_lmp, rt_lmp, pnl, status` with status `FILLED` or `PENDING_HUMAN`. For `PENDING_HUMAN`, `mw = min(order.mw, limit in force)`.
- **`Observation`**: `day, zone, institution, status, score, headcount, announced_at, url, quote, confidence, source_type`
- **`Order`** gains `ratio` (`abs(d)/s`), used for the hours rule and shown in the decision detail.
- **Human decisions**: a second `Decision` for the same `order_id`, with `approver` set to `dashboard` or `oasis:<name>`, verdict `APPROVE` (with `HUMAN_APPROVED`) or `BLOCK` (with `HUMAN_REJECTED`). Stored in `out/approvals/decisions.jsonl`.
- **`request_approval(order, decision)`** is called by the dashboard, not by replay.
- **`tests/test_replay_tables.py`** (shared): checks the columns of every table in a directory. Runs on `contracts/fixtures/replay/` and on `out/replay/`.

## 4. Person A: forecast, governor, replay

| Time (ET) | Task | Done when |
|---|---|---|
| 11:25 to 11:40 | Start the data pull. Amend contracts and `policy.yaml` | Commit on main; pull running |
| 11:40 to 12:25 | `governor/checks.py`, `governor/tiers.py`, `governor/log.py`, tests first. Needs no data, so it fills the wait for the pull. Checks: stale data, promoted model, event regime, tier cap with hours rule, loss stop, drawdown stop | Tests pass, including block on exception and the D-2 rule |
| 12:25 to 1:05 | Switch weather to the Previous Runs API. `forecast/features.py`, `forecast/champion.py`, `tests/test_no_leakage.py` | Forecast rows for January 2 to 30 |
| 1:05 to 1:25 | `forecast/score.py`, `forecast/backtest.py`, the `pjm-band` challenger. **Gate: model skill** | `results.json` for both models; tell B the command works |
| 1:25 to 2:15 | `agent/propose.py`, `replay/settle.py`, `replay/run.py` with warm-up | `out/replay/` passes `test_replay_tables.py`; B is told |
| 2:15 to 3:00 | Tune `policy.yaml` on real results until the week shows a resize, an escalation and a tier move each way. Pick the four bookmark days and give them to B | Acceptance criteria 1 to 3 hold on real output |
| 3:00 to 3:30 | Full run with the network off, with B. Fixes | Demo path runs twice in a row |
| 3:40 to 4:25 | Record the video; submit the form | Submitted |

## 5. Person B: events index, dashboard, integrations

Main session builds the index and the dashboard. A second Claude Code session, in a second clone, does the sponsor integrations.

| Time (ET) | Main session | Second session |
|---|---|---|
| 11:25 to 11:40 | Fixture replay generator | |
| 11:40 to 12:15 | `events/institutions.json`, `events/seed_fern.json` (recheck each date against its source), `events/index.py` with tests, export to `out/index/` | Ten-minute probes: Archil hello-world sandbox from Python; Oasis message to a human. Write down yes or no for each |
| 12:15 to 1:45 | Dashboard on the fixture replay, in this order: status strip, forecast chart with Reveal, decisions table with approval card (the dashboard-button approval is built here), authority card, events grid | Archil: `run_forks.py` and `compare.py`, on a stub command until A's backtest lands at 1:25. **Hard stop 2:00 PM**, then run locally |
| 1:45 to 2:15 | MongoDB Atlas: load observations and index, read back at export. Then bookmarks | |
| 2:15 to 2:45 | Point the dashboard at `out/replay/`. Fix what real data breaks | You.com: one date-limited search run, results saved to a file, cited observations added. Or Oasis, if the probe said yes |
| 2:45 to 3:00 | Models tab from `comparison.json`; About tab | |
| 3:00 to 3:30 | Full run with the network off, with A. Fit to 1920 by 1080 | |
| 3:40 to 4:25 | README, screenshots, team names, link checks from a logged-out browser | |

Streamlit points that cost time if found late:

- Click selection on a Plotly heatmap is unreliable in Streamlit. Build the grid as a table with numbers and pick the cell with two select boxes or a row selection.
- Fitting one screen with no scrolling needs CSS to cut Streamlit's default padding. Allow 15 minutes at 3:00 PM.
- The play button needs a timed rerun. It is first on the cut list.

## 6. Gates

| Time | Question | If no |
|---|---|---|
| 12:00 PM | Is PJM's forecast history for January 2026 on disk, with publish times? | A calls PJM's `load_frcstd_hist` feed directly for the RTO area only. If there is still nothing at 12:30, both stop and decide together; the project depends on this table |
| 12:15 PM | Did the Archil and Oasis probes work? | Archil: go straight to the local comparison and record it in the same format. Oasis: the dashboard button is the approval; drop Oasis |
| 1:05 PM | Does the champion have coverage between 70 and 90% and skill above zero in the weeks before the storm? | Keep the rules. Set Tier 1's `skill_min` to a stated small negative value so a calibrated model can trade 5 MW on probation, and state it on the About tab. If coverage also fails, the demo is the governor holding the agent at Tier 0, and acceptance criteria 2 and 3 are reported as not met |
| 2:00 PM | Archil comparison record exists? | Local run |
| 2:15 PM | Is real `out/replay/` on main? | B stays on fixtures until it is; A drops tuning time, not the replay |
| 3:30 PM | Freeze | Anything unfinished is removed from the screen |

## 7. Cut order

1. Cognee, grid emergency ladder, stricter-policy replay (already cut; do not start)
2. Chronos-2
3. Play button, About tab
4. You.com
5. Oasis
6. MongoDB as the read path (keep the load, read from files)
7. Archil forks (keep the local comparison)
8. Observation list under the grid

Never cut: governor, tiers, forecast chart, status strip, decisions with one human approval, authority card, one model comparison.

## 8. Open points for the two of you

- **Pre-written code.** The first commit after 11:00 AM holds finished loaders, tests and thirteen briefs. Check the event's rule on work prepared beforehand and disclose it in the README.
- **Closure timing.** If few closures were announced before 11:00 AM the day before, `closure_da` stays low on January 26 and 27 and acceptance criterion 4 is met only by the morning version. Fix 10 keeps the event regime working. State which version each number is.
- **Unverified, from memory:** the field names of PJM's `load_frcstd_hist` feed, and that `data/loaders.py` loses the last day of each month in the forecast pull (`end=e` where the load pull uses `e + 1 day`). Check the missing-value shares the loader prints.

## 9. Status at 2:00 PM (Person A)

- **Data.** No PJM API key was available. Demand comes from EIA's bulk files (`data/eia.py`); prices, PJM's own forecast history (`load_frcstd_hist`, area `RTO`) and the emergency-procedure postings are manual Data Miner exports committed under `data/cache/`. The benchmark is PJM's real forecast (latest run before 11:00 AM the day before), not EIA's forecast series.
- **Built and tested (340 tests):** governor, tiers with a paper-trading record, forecast with daily recalibration and an equal-weight blend with PJM's forecast, scoring, backtest, sizing, settlement with a $3 per MWh cost, replay, storm-pattern analysis.
- **Replay output is committed** in `out/replay/`. Tier 0 until January 19; Tier 1 earned January 20; closures cut the tier to 0 on January 24, 26 and 27; two range breaches take it back to Tier 0 by January 30. 60 orders: 48 blocked, 8 allowed in full, 4 cut to the limit, none escalated. Simulated total $4,262 on 12 filled orders.
- **One setting changed after the first replay:** `sizing.mw_per_sigma` from 10 to 3.5, so the smallest orders fit under the 5 MW Tier 1 limit. Tier rules and thresholds are unchanged and the tier path is the same. Stated in `docs/about.md`, `docs/walkthrough.md` and `README.md`.
- **Dashboard additions by Person A (in `app/`, agreed with Yuri):** authority timeline, paper record against the next tier's thresholds, story buttons and "Next demo stop", Walkthrough and About tabs, an example human-approval request (labelled, not logged or counted), and a sentence saying whether the agent made or lost money.
- **Documents:** `docs/about.md`, `docs/walkthrough.md`, `docs/workflow.md`, `docs/storm-pattern.md`.
- **Open:** the hosted copy on Archil needs redeploying from current main; offline run-through at 3:00 PM; freeze at 3:30 PM; video and submission.

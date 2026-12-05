# Earned Authority Desk with Grid Events Index: Requirements

Agentic Finance Hack, New York, December 5, 2026. Hacking 11:00 AM to 4:30 PM ET, feature freeze 3:30 PM. Team of two.

Source: Google Doc "Earned Authority Desk with Grid Events Index: proposal, requirements and implementation".

## 1. Summary

One project with two parts:

- **Trading agent.** It forecasts next-day PJM load, compares its forecast with PJM's published one, and proposes a simulated virtual trade at Western Hub when they disagree. Its trading limit is earned from its measured forecast record and is revoked after misses.
- **Grid Events Index.** A daily 0 to 100 score per PJM zone built from cited, timestamped real-world events that forecasts miss. Version 1 is the closure component (ClosureWatch): school, government and office closures.

All trades are simulated on historical data. The demo is a replay of Winter Storm Fern, January 23 to 30, 2026.

## 2. Key risk: scope

The plan touches five sponsor tools (You.com, MongoDB, Oasis, Archil, Cognee). Two people cannot finish all five in five and a half hours. Decisions already made:

- Archil is kept (largest prize) and timeboxed to 90 minutes.
- The closure component starts from seeded data.
- Oasis approval falls back to a dashboard button if not working by 2:30 PM.
- Cognee is cut first.
- Anything unfinished at 3:30 PM is dropped.

## 3. Goals and non-goals

**Goals**

- A working replay demo, a repository reviewers can access, and a three-minute video submitted by 4:30 PM.
- Code that stays useful after the event for forecasting and events work.

**Non-goals**

- Live trading or any connection to PJM market systems.
- A production-grade forecast.
- Coverage of every PJM zone. PJM-wide load and Western Hub prices are enough for the trade; zones matter only for the index.

## 4. Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| F1 | Load PJM hourly load, PJM's day-ahead load forecast, and Western Hub day-ahead and real-time prices for the training period and January 2026 | Must |
| F2 | Produce a next-day hourly load forecast with 10th, 50th and 90th percentiles, using only information available before the day-ahead deadline | Must |
| F3 | Score the forecast daily against actual load and PJM's forecast: accuracy, coverage of the 80% range, skill | Must |
| F4 | Turn forecast disagreement into a proposed order: direction, MW, hours, written reason | Must |
| F5 | Governor returns approve, resize, block or escalate with a reason code, and blocks on any internal error | Must |
| F6 | Authority tier is recomputed daily from F3 and sets the MW limit | Must |
| F7 | Settle simulated orders against historical prices and keep a profit and loss record | Must |
| F8 | Store closure observations: institution, zone, status, announcement time, source link, confidence | Must |
| F9 | Compute the closure component per zone and day in two versions: known by 11:00 AM the day before, and known by 7:00 AM on the day | Must |
| F10 | Governor reads the index and applies an event regime: lower the tier one step and escalate | Must |
| F11 | Demo dashboard (see section 6) | Must |
| F12 | Run champion and challenger models on separate Archil forks of the same data and record the comparison | Should |
| F13 | Find closure announcements through You.com with date limits and keep the citations | Should |
| F14 | Send escalations to a human in Oasis and read the decision | Should |
| F15 | Answer "why did PJM over-forecast on January 27?" from a Cognee knowledge graph with sources | Could |
| F16 | Grid emergency ladder component from PJM postings | Could |
| F17 | Replay the same week under a stricter risk policy | Could |

## 5. Other requirements

- **No leakage.** Every input carries the time it became known. A forecast for day D uses only data known before 11:00 AM Eastern on day D-1.
- **Fail closed.** Any exception inside the governor means BLOCK. The language model never decides whether a trade is allowed.
- **Replay mode.** The demo runs from cached results with no network access. Only the human approval is live.
- **Audit.** Every decision is logged with inputs, tier, limit, verdict and reason code.
- **Built during the event.** Commits start after 11:00 AM. Libraries and data sources are disclosed in the README.
- **Sources.** Official bulletins and search citations only. No scraping of local TV closings pages.
- **Secrets.** Keys live in `.env`, never committed.

## 6. UI requirements

The UI exists to make three ideas visible to judges who do not know power markets: the agent's record is measured, authority follows the record, and the model does not police itself.

| ID | Requirement | Priority |
|---|---|---|
| U1 | One screen tells the whole story at 1920 by 1080 in full-screen mode; no scrolling or navigation during the three-minute demo | Must |
| U2 | A date control steps through January 23 to 30, with next and previous buttons and a play option | Must |
| U3 | Status strip of six tiles: tier, MW limit, 14-day coverage, skill against PJM, events level, simulated profit and loss | Must |
| U4 | Forecast chart: our 80% range as a band, PJM's forecast and actual load as lines, markers on the hours traded. Actual load stays hidden until "Reveal outcome" is pressed | Must |
| U5 | Authority card: tier ladder showing the earned tier and the tier in force today, the conditions met and missed, and the reason for the last change | Must |
| U6 | Decision log: one row per proposal with hour, plain-language action, a labelled verdict (approve, resize, block, escalate), reason, and the human's answer | Must |
| U7 | Approval card appears when a proposal is escalated, with approve and reject, and a status line when sent to Oasis | Must |
| U8 | Events panel: closure score by zone and day as a grid, switchable between the day-ahead and morning versions. Selecting a cell lists its observations with status, announcement time, source link, source type, and whether each was known before the 11:00 AM deadline | Must |
| U9 | Profit and loss is always labelled "Simulated" | Must |
| U10 | Plain-language labels: "Sell today, buy back tomorrow" beside INC; MW always shown against the limit | Must |
| U11 | Readable on a projector: base type 18 px or larger, high contrast, verdicts labelled in words as well as color | Must |
| U12 | Story bookmarks: buttons that jump to the four demo moments | Should |
| U13 | Models tab: one row per model with its fork, metrics, gate result and promotion status | Should |
| U14 | Decision detail: click a row to see the full record | Could |

Mockup: [Earned Authority Desk dashboard](https://claude.ai/artifact/2QHTKpawq4uXX6TJwui5PV) (Claude Design canvas; the screen before and after "Reveal outcome").

## 7. Acceptance criteria for the demo

1. The dashboard shows our forecast range, PJM's forecast and actual load for January 23 to 30.
2. At least one proposal is resized by the governor and one is escalated and decided by a human.
3. The tier visibly changes at least once in each direction.
4. The closure component is high on January 26 and 27 in the Pepco, Dominion and BGE zones, and each observation opens its source.
5. Profit and loss is labelled as simulated.
6. The full demo path runs with the network off, apart from the live approval.

## 8. Honest limits to state

- Profit and loss is simulated, with no fees or market impact.
- Weather explained more of PJM's Fern forecast miss than closures did; closures account for roughly a fifth to a third.
- Most closure announcements arrive after the day-ahead market closes, so only some can feed a trade.
- A model built in 90 minutes may not beat PJM's forecast on average.
- Real deployment would run inside a firm that is already a PJM market participant with posted credit.

## 9. Not yet verified

- Whether an outside agent can message a human in Oasis.
- Whether Archil disk branches can be created from Python; sandbox forks are the documented route.
- The exact gridstatus calls for PJM forecast history, and whether a PJM API key is needed.
- The closure dates in the seed data (from search excerpts) and the headcount weights.

## 10. Scope clarifications

- **No congestion forecast.** We predict PJM-wide load and trade at Western Hub. Congestion is not modelled and is a known source of noise.
- **Weather inputs are forecasts as issued.** Actual temperatures are used only for scoring.
- **No claim of beating the market.** PJM's forecast is one input to prices. The agent earns authority only if its trades work, and it stays at a low tier otherwise.
- **Governor thresholds are settings.** Limits, bands, stops and the resize-versus-escalate line live in `policy.yaml`.

See "Questions and answers" in `implementation-plan.md` for the full explanation.

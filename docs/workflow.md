# How we built it: workflow and tools

Two people, five and a half hours, December 5, 2026. This page records how the work was organised and which tools did what, including what did not work.

## Workflow

```mermaid
flowchart LR
  R[Claude Research<br/>proposal, requirements,<br/>implementation plan] --> D[Claude Design<br/>dashboard mockup]
  D --> P[Claude Code review<br/>20 design fixes,<br/>two-person plan]
  P --> A[Person A<br/>data, forecast,<br/>governor, replay]
  P --> B[Person B<br/>closure index, approval,<br/>dashboard]
  A <-->|contracts in<br/>contracts/schemas.py| B
  A --> M[main, via small<br/>pull requests]
  B --> M
  DR[Deep Research<br/>does the signal<br/>beat the market?] --> A
  M --> U[Dashboard replay<br/>from out/replay/]
```

1. **Before the event:** requirements and an implementation plan drafted with Claude Research; dashboard mockup made with Claude Design.
2. **11:00 to 11:20:** Claude Code reviewed both documents and found 20 design faults (for example, the sizing rule made a resize impossible, and the tier update used tomorrow's outcome). The fixes and a two-person schedule went into `TEAM-PLAN.md`.
3. **Two halves, one contract file.** Person A and Person B own separate directories and meet only at the typed records in `contracts/schemas.py`. Each side built against fixtures until the other side's real output landed.
4. **Small pull requests to main,** 17 by 12:35 PM, each with tests. A committed snapshot of the replay output (`out/replay/`) let the dashboard switch from fixtures to real data with a path change.
5. **Mid-build research.** When the first real replay lost money on a day the forecast was right, we sent the question "how would anyone actually beat this market?" to Deep Research. Its answer changed the design within the hour (see below).

## Tools and what each did

| Tool | Used for | Outcome |
|---|---|---|
| Claude Research | Proposal, requirements, first implementation plan | Used as the starting documents |
| Claude Design | Dashboard mockup: one screen, before and after "Reveal outcome" | Used as the layout target |
| Claude Code (terminal and VS Code) | Review, planning, building, testing, pull requests, running the replay and the dashboard | The main working tool for both people |
| Claude Code sub-agents | Parallel building with a model chosen per task (table below) | Governor, forecast and weather fix were built at the same time in about four minutes |
| Claude Code cloud sessions | Person B's approval module, dashboard and a second governor draft, each as its own pull request | Merged; the second governor was folded into the first as extra fail-closed checks |
| Deep Research | Evidence on what predicts the day-ahead to real-time price gap in PJM | Led to three changes: PJM's own forecast as the benchmark, trading costs, authority from a paper-trading record |
| PJM Data Miner (web export) | Western Hub prices and PJM's forecast history with issue times | Used. The API key sign-up did not complete in time, so files were exported by hand |
| EIA-930 bulk files | Hourly PJM demand, with no key | Used. Its forecast series turned out to differ from PJM's own and was replaced as the benchmark |
| Open-Meteo Previous Runs | Temperature forecasts as issued two days ahead | Used, to avoid training on forecasts that did not exist at the time |
| MongoDB Atlas | Store for closure observations and the daily index, with an offline export | Built by Person B, with a local file fallback |
| Oasis | Human approval of escalated orders | Client written; whether an outside agent can message a human is unverified. The dashboard button is the working path |
| Archil | Champion and challenger backtested on separate forks of the same frozen data | Runner and comparison written by Person B and tested against a stand-in for the Archil library. Person B to confirm whether a real fork run has completed |
| You.com | Finding closure announcements with citations, and after-the-fact explanations of forecast misses | Built by Person B. Results for January 27 are cached so the demo runs offline; explanations appear on the escalation card |
| Cognee | Explanation graph for the January 27 forecast miss | Cut, as planned |
| GitHub | One repository, pull requests, reviews | 17 pull requests merged by 12:35 PM |

## Models by task (Person A's session)

The main session coordinated and gave each sub-task to the least expensive model that could do it.

| Task | Model | Tokens |
|---|---|---|
| Weather loader fix and data pull | Sonnet | 33,907 |
| Governor and tiers, tests first | Opus | 58,073 |
| Forecast model, scoring, backtest | Opus | 67,635 |
| Independent code review of the branch | Opus | 101,375 |
| Review, plan, contracts, replay, data sources, research analysis, integration | Fable 5.2 (main session) | not reported by the tool |

## What changed because of evidence

| When | What we found | What we changed |
|---|---|---|
| 11:45 AM | 108 of 115 orders pointed the same way | The EIA forecast series sat 1.4 GW below demand all year. Removed the offset using past days only |
| 11:55 AM | The range was right 47% of the time, not 80% | Added daily recalibration from outcomes known two days before |
| 12:00 PM | A reviewer agent found the champion model could be switched with hindsight | Replay reads the promoted model from `policy.yaml` only |
| 12:25 PM | Deep Research: public sources say PJM over-forecast January 27 by up to 10 GW; our data showed the opposite | Switched the benchmark to PJM's own forecast. The agent's 19% "skill" fell to about zero and its January 27 direction reversed |
| 12:30 PM | Deep Research: demand accuracy is not a price edge; costs are $1 to $3 per MWh | Charged costs on every trade, and made authority follow a paper-trading record of prices |

## What we would do next

- Test "sell day-ahead from day two of a cold weather alert" across four winters. Four events can disprove the pattern but not confirm it.
- Replace the flat trading cost with PJM's published daily rates.
- Track more institutions per zone so a single closure does not read as 100.

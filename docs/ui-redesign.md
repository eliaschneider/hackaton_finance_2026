# Desk tab redesign: build spec

Answers `docs/ui-description.md`. Goal: each demo stop fits one screen (target 1512 x 804 on the demo laptop, also fine at 1920 x 1080) with no scrolling. Streamlit and Plotly only. All numbers still come from `out/replay/` and `out/index/`.

## Screen, top to bottom

| # | Block | Streamlit | Notes |
|---|---|---|---|
| 1 | Title and caption on one line; tabs Desk, Walkthrough, About | `st.markdown`, `st.tabs` | Shrink the title to about 26 px. Caption: "Replay, Dec 10 to Jan 30. All trades are simulated; nothing is sent to the market." |
| 2 | Four stop buttons, then Previous day and Next day | `st.columns`, `st.button` | Drop the red "Next demo stop" button and the 52-day slider (or move the slider below the timeline). Active stop uses `type="primary"` |
| 3 | Headline panel | `st.container(border=True)` | Line 1: weekday, date, "Stop N of 4". Line 2: stop name, about 32 px. Line 3: one sentence, 20 px (wording below) |
| 4 | Four cards in story order | `st.columns(4)`, `st.metric` in bordered containers | 1 Authority today, 2 The agent wanted, 3 The governor allowed, 4 What happened |
| 5 | Two panels, equal width | `st.columns(2)` | Left: forecast chart for the selected day only. Right: evidence panel with a view switch |
| 6 | Authority timeline, full width, about 170 px tall | one Plotly figure | Storm shaded with `add_vrect`; no separate weather chart on this screen |
| 7 | Everything else below the fold | expanders | Closures by zone with sources, simulated profit by day, weather, "Why did PJM's forecast miss?" |

## Stop buttons set three things at once

Each stop button writes to `st.session_state`: the day, the reveal toggle, and the evidence view.

| Stop | Day | "Show what happened" | Evidence view |
|---|---|---|---|
| 1 Authority earned | 2026-01-20 | on | Record |
| 2 Governed action | 2026-01-25 | on | Decisions |
| 3 Right but blocked | 2026-01-27 | off (presenter turns it on) | Decisions |
| 4 Authority lost | 2026-01-30 | on | Record |

## Headline sentences

Build them from the replay tables where the numbers appear; the fixed wording is:

- **Stop 1:** "After five weeks with no limit, the agent's paper record turned: 13 paper trades, 62% made money. The governor gives it 5 MW an hour."
- **Stop 2:** "The agent asked for six trades without knowing its limit. The governor allowed two in full, cut two to 5 MW and blocked two."
- **Stop 3:** "The agent expected 141 GW where the grid operator expected 147. Closures made it an unusual day, so the governor cut its limit to zero and blocked all six trades. Actual demand: 137 GW." (Hide the last sentence until the reveal toggle is on.)
- **Stop 4:** "On Jan 27 and 28 demand fell outside the agent's own range for most of the day. Two days later, when those results are known, it loses a tier, then another. Being right once does not keep authority."
- **Any other day:** the governor's `reason` from `tiers`, first sentence only.

## The four cards

Tier is always written with its limit: "Tier 1 · 5 MW".

| Card | Value | Line under it |
|---|---|---|
| 1 Authority today | tier in force and limit | Change since yesterday; if earned tier is higher, "Earned Tier N · X MW, cut one step: closures at L in ZONE" |
| 2 The agent wanted | "6 sell orders" or "No trades" | MW range and hours, e.g. "3.8 to 6.9 MW an hour, 7 AM to 3 PM"; if none, "Its gap to the grid operator was inside its own uncertainty" |
| 3 The governor allowed | "4 of 6" or "Nothing to rule on" | Counts by verdict: "2 in full · 2 cut to 5 MW · 2 blocked" |
| 4 What happened | simulated profit for the day, e.g. "+$1,234 simulated" | "$2,106 to date"; on a blocked day, the paper result. Show "Hidden until reveal" when the toggle is off |

## Evidence panel (right)

Heading: "What the governor did, and why". View switch: `st.segmented_control(["Decisions", "Record", "Closures", "Human approval"], key="view")`.

- **Decisions:** columns Hour (7 AM), Asked ("Sell 6.2"), Allowed (MW), Verdict, Why, Simulated profit. Drop "Decided by" and the long repeated sentence. Why is a short phrase per reason code: `TIER_CAP` "Over the 5 MW limit", `TIER_HOURS` "Over 4 hours a day", `EVENT_REGIME` "Unusual day: closures", none "Within the limit". Unfilled rows show "Not traded". On stop 2 the example approval card sits under the table, labelled "Example request, not counted". On an unusual day, one sentence under the table explains the rule and links to the Closures view.
- **Record:** the governor's reason for the day, then a checklist of the next tier's conditions with met or not met in words, using the thresholds in `policy.yaml`. On stop 4 list the breach days and the "why two days later" line.
- **Closures:** the existing paired bars and the announcements table, with readable column names, Eastern times and link text instead of raw URLs.
- **Human approval:** the existing waiting cards and example.

## Charts

**Forecast (left panel).** Selected day only, 24 hours, y axis in GW with a tight range. Title "Power demand on this day". Band for the agent's 80% range, solid blue line for its median, dashed orange for the grid operator, black for actual. Put each peak in the legend text: "Grid operator's forecast, peak 147.2 GW". Triangles on the x axis at hours with orders: filled if traded, hollow if blocked. The reveal toggle removes the actual trace.

**Authority timeline.** Keep the step line and dotted earned line. Y tick labels "Tier 0 · 0 MW" to "Tier 3 · 50 MW". Days after the selected day in grey. Numbered markers 1 to 4 on the stop days. Storm as a shaded band with a label. Height about 170 px, legend as one caption line above the chart.

**Simulated profit (below the fold).** Start the x axis at the first trade (Jan 21), not Dec 10; horizontal date labels, at most one per two days.

## Order of work

1. Single-day forecast chart.
2. Headline panel and four cards.
3. Stop buttons that set day, toggle and view.
4. Evidence panel with the view switch.
5. Timeline changes; move the rest into expanders.

Steps 1 to 3 already fix the demo. Stop there if the freeze is close.

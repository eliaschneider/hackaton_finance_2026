# Dashboard: what it shows now, and what we want from a redesign

This describes the dashboard as it stands on December 5, 2026, for a designer who has not seen the project. A full-page screenshot is in [`ui-screenshot.png`](ui-screenshot.png) (1920 px wide, day set to January 27).

## What the product is

Earned Authority Desk is a hackathon demo. An AI agent proposes simulated trades in the PJM electricity market. It does not get a trading limit by default: a fixed set of rules, called the governor, measures its record every day and gives it one of four authority tiers. The dashboard replays seven weeks (December 10, 2025 to January 30, 2026), ending with Winter Storm Fern.

The one idea the screen must get across: **authority follows the record.** The agent starts with none, earns a small limit, is held back on an unusual day when it happened to be right, and loses the limit when its forecasts go wrong.

## Who looks at it, and how

- Hackathon judges, watching a three-minute live demo on a projector or a shared screen at 1920×1080. They have no background in power markets.
- One presenter, who clicks through four days and talks.
- After the demo, people open a hosted copy on their own laptops without a guide.

## Fixed constraints

- Built in Streamlit with Plotly charts. No custom front-end framework.
- Text at least 18 px. Meaning must not depend on colour alone; every state also has a word.
- Any profit figure is labelled "Simulated".
- All numbers come from committed replay files; the screen must work with no network.

## The four demo stops

| Stop | Day | What the presenter needs the screen to show |
|---|---|---|
| 1. Authority earned | Jan 20 | Five weeks at Tier 0, then promotion to Tier 1, and why: 13 paper trades, 62% made money |
| 2. Governed action | Jan 25 | Six proposed trades: two allowed in full, two cut to the 5 MW limit, two blocked. The human-approval step, shown as an example |
| 3. Right but blocked | Jan 27 | The agent disagrees with the grid operator's forecast and is right, but closures are high, so the tier is cut to 0 and all six trades are blocked |
| 4. Authority lost | Jan 30 | Two bad forecast days take the agent back to Tier 0. Final result: $4,262 simulated on 12 trades |

## Current layout, top to bottom

The page is about 2,300 px tall at 1920 px wide, so it needs two scrolls.

1. **Title and one-line caption.** "Earned Authority Desk", then a sentence saying this is a replay and nothing is sent to the market.
2. **Tabs:** Desk, Walkthrough, About. The last two show long text documents. Everything below is the Desk tab.
3. **Story buttons.** A red "Next demo stop" button, then four numbered buttons, one per stop above.
4. **Day slider.** One position per day, 52 days.
5. **Status strip, four tiles:**
   - Earned authority: tier number and name, with the limit in MW.
   - Closures the agent could see: a 0 to 100 level, with "unusual day" in red when the rule is on, and the zone with the highest level.
   - Trades proposed: a count, with how many were allowed, blocked or sent to a human.
   - Simulated P&L to date.
6. **Earned authority over time** (full width). A step line of the tier in force across all 52 days. Days after the selected day are grey. A dotted line shows the tier the record earned, where closures pushed the tier in force below it. Green and red triangles mark days the tier changed; hovering shows the governor's reason. A dashed vertical line marks the selected day.
7. **Weather over the same days** (full width, same date axis). A band from daily low to daily high temperature, grey bars for snowfall, wind gusts in the hover text. The storm's alert period is shaded red and labelled. This is context for the viewer and is labelled as not something the agent saw.
8. **Two columns:**
   - Left, **Power use: our forecast vs the grid operator's.** Hourly lines for all 52 days: actual demand, the grid operator's forecast, the agent's forecast and its 80% range. The selected day is a thin shaded band. A toggle hides actual demand so the presenter can reveal it. Below, on some days, a collapsed "Why did PJM's forecast miss?" section with sourced explanations.
   - Right, **The record behind the tier.** Three numbers (range hit rate, better than PJM, right direction), the governor's reason for the day as a sentence, then the paper-trading record: trades, share that made money and simulated profit per MW, each with "needs N: met" or "not met" against the next tier.
9. **Two columns:**
   - Left, **Decision log.** One row per proposed trade: hour, trade in plain words, MW asked, MW allowed, verdict (Allowed / Allowed, cut to limit / Blocked / Needs a human), why, who decided, simulated profit.
   - Right, **Waiting for a human.** Cards with Approve and Reject for trades sent to a person. In this replay none are, so it shows a sentence and a "Show an example request" button that opens a clearly labelled example card.
10. **Two columns:**
    - Left, **School and office closures by zone.** Paired bars per zone: what was known the day before, and what was known that morning, with a dotted line at the level that triggers the unusual-day rule. Below it, a table of the individual closure announcements with source links.
    - Right, **Simulated P&L.** Daily bars and a running-total line, then a sentence: how much the agent made or lost up to the selected day, on how many trades, how many made and lost money.

## Colours in use

- Agent: blue `#257de0`, with a light blue band for its range.
- Grid operator: orange `#f47230`, dotted.
- Actual: near-black `#191919`.
- Good / bad: green `#008a17`, red `#ec4647`.
- Streamlit's default red for the primary button and slider.

## What we think is wrong with it

1. **The story is spread over the whole page.** At stop 3 the presenter needs the tier, the closures, the blocked trades and the forecast gap together; they are in four places across two scrolls.
2. **The forecast chart shows all 52 days.** The selected day is a sliver, so the key picture at stop 3 (the grid operator at 147 GW, the agent at 141, actual at 137) cannot be read. It should show the selected day, perhaps with a day either side.
3. **The first screen does not explain itself.** A judge sees four tiles and a timeline with no sentence saying what happened on this day.
4. **Two timelines plus a slider all show time.** The slider, the authority timeline and the weather strip could be one control.
5. **The P&L chart has 52 rotated date labels** and is flat for five weeks.
6. **The closures table uses raw column names** (`announced_at`, UTC timestamps) and cuts off its links.
7. **The decision log cuts off its last column** (simulated profit), which is the one the audience cares about.
8. **Tier names carry no meaning on their own.** "Observe", "Probation", "Delegated", "Extended" need their limits (0, 5, 25, 50 MW) beside them.
9. **The human-approval example is easy to miss** and reads as an afterthought.

## What we are asking for

A layout for the Desk tab that fits one 1920×1080 screen per demo stop, or at most one scroll, and tells the day's story in the order: what authority the agent has and why, what it wanted to do, what the governor let it do, what happened. Keep it buildable in Streamlit and Plotly: columns, tabs, metrics, tables, expanders, standard chart types. Please give:

- a layout sketch for the first screen, with sizes,
- what each of the four stops should look like, noting what changes between them,
- which current elements to drop, merge or move below the fold,
- chart-level guidance for the authority timeline, the single-day forecast chart and the P&L chart,
- wording for headings and for the one-sentence "what happened today" line.

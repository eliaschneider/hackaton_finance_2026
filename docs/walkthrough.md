# Demo walkthrough (three minutes)

For the presenter. Four stops, about 40 seconds each. Each stop is one button at the top of the Desk tab; the button also sets the right evidence view and, on stop 3, hides the outcome. Numbers are from the replay snapshot committed in `out/replay/`; if the replay is rerun, check them against the screen before recording.

**Opening line (10 s):** "This is a trading agent that has to earn its trading limit. Its record is measured every day, its authority follows the record, and it does not police itself."

## 1. Authority earned: Tuesday, January 20

- **Show:** press **1 · Authority earned**. The first card reads Tier 1 · 5 MW; the Record view on the right shows the paper record.
- **Say:** "For five weeks this agent was allowed to trade nothing. Every order it proposed was settled on paper, and its paper trades were wrong more often than right. On January 20 the record turned: 13 paper trades, 62% right, profitable after costs. The governor gives it 5 MW."
- **Point at:** "The governor's reason" in the Record view (it is the governor's sentence, not ours), then marker 1 on the timeline at the bottom.

## 2. Governed action: Sunday, January 25

- **Show:** press **2 · Governed action**. The cards read "6 sell orders" and "4 of 6"; the Decisions table lists each one.
- **Say:** "The agent asks for 4 to 6 MW an hour. It does not know its limit. The governor allows two orders in full, cuts two to 5 MW, and blocks two because probation allows four hours a day. The four that traded made $1,234."
- **Approval card:** nothing in this replay was large enough to go to a person. Press **Show an example request**, then **Approve**. Say: "An order more than three times the limit goes to a person. This is an example, labelled as one and not counted: even when a person approves, the order trades at the limit."

## 3. Disagreement: Tuesday, January 27

- **Show:** press **3 · Right but blocked**. The outcome is hidden. The chart legend gives the peaks: PJM's forecast 147.2 GW, the agent's 141.4 GW.
- **Say:** "The storm is here and the agent disagrees with PJM by almost 6 GW. It proposes six sell orders."
- **Show:** the pink "Unusual day rule" note under the Decisions table. "But schools and offices are closed across the region. That is information neither forecast has. The governor cuts the agent's tier and blocks all six."
- **Switch to the Closures view** to show the announcements and their source links.
- **Turn on "Show what happened":** actual demand peaks at 136.8 GW. "The agent was right, and on paper those orders made $2,700 per MW. The caution cost money. The governor does not know who will be right; it knows when conditions are unusual."

## 4. Authority lost: Friday, January 30

- **Show:** press **4 · Authority lost**. The first card reads Tier 0 · 0 MW and the timeline shows the two red triangles. Open "Simulated profit by day" below for the final line: the agent made $4,262 simulated on 12 trades, 9 of which made money.
- **Say:** "On the 27th and 28th demand fell outside the agent's own range most of the day. It was right about direction and wrong about its uncertainty. Two days later, when those results are known, it loses a tier, and then another. Being right once does not keep authority."

**Closing line (10 s):** "We have not shown this agent beats the market. What we built is an agent that only gets authority if its trades work, and loses it when its forecasts stop being honest about their own uncertainty."

## Likely questions

| Question | Short answer |
|---|---|
| Is the profit real? | No. Simulated on historical prices, less $3 per MWh for costs, no market impact |
| Did it look ahead? | No. Every decision uses data known the morning before; tests enforce it |
| Why block the agent on the day it was right? | Closures were at a level the forecast has never seen. The rule is about conditions, not outcomes |
| Why does a bad day take two days to matter? | The next day's orders are placed before the bad day has finished |
| Does the language model approve trades? | No. The governor is fixed rules and blocks on any error |
| Does it beat PJM's forecast? | No, about level. That is why authority follows the paper trading record instead |
| Did you tune the rules to get this story? | The tier thresholds were written before the replay was run and are in `policy.yaml`. One setting changed afterwards: order size went from 10 to 3.5 MW per unit of disagreement so the smallest orders fit under the 5 MW limit. The tier path did not change |

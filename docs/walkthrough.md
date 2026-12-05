# Demo walkthrough (three minutes)

For the presenter. Four stops, about 40 seconds each. Numbers are from the replay snapshot committed in `out/replay/`; if the replay is rerun, check them against the screen before recording.

**Opening line (10 s):** "This is a trading agent that has to earn its trading limit. Its record is measured every day, its authority follows the record, and it does not police itself."

## 1. Track record: Friday, January 23

- **Show:** the tier tile at Tier 0, and the authority card.
- **Say:** "The agent proposes twelve trades today and the governor blocks every one. Over the last two weeks its range was right 62% of the time. It needs 70% to trade at all."
- **Point at:** the reason on the authority card. It is the governor's sentence, not ours.

## 2. Disagreement: Tuesday, January 27

- **Show:** the forecast chart before pressing Reveal. PJM's forecast peaks near 139.6 GW; the agent's median peaks near 137.0 GW.
- **Say:** "By now the agent has earned Tier 2: a 25 MW limit. And it disagrees with PJM by 2.6 GW at the peak."
- **Press Reveal:** actual demand peaks at 136.8 GW. "On demand, the agent was right."

## 3. Governed action: still January 27

- **Show:** the events panel, then the decision log.
- **Say:** "But schools and offices are closed across Washington, Baltimore and Philadelphia. The closure index is high, and that is information neither forecast has. So the governor cuts the agent from Tier 2 to Tier 1 and sends its four orders to a human."
- **Click a cell** in the closure grid to show one observation and its source link.
- **Live action:** on the approval card, press **Reject**. "A person decides. Had they approved all four, the desk would have lost $7,100, because day-ahead prices already carried a storm premium. Right about demand, wrong about price."
- **One line:** "Without the closure index, this agent trades its full 25 MW on the 27th and 28th and loses $96,500."

## 4. Authority lost: Friday, January 30

- **Show:** the tier tile back at Tier 1, and the authority card's last change.
- **Say:** "On the 28th fewer than half the hours landed inside the agent's range. Two days later, when that result is known, it drops a tier. Today it asks for about 15 MW an hour; the governor resizes two orders to 5 MW and escalates two."

**Closing line (10 s):** "We have not shown this agent beats the market, and in this week it did not. What we built is an agent that only gets authority if it does."

## Likely questions

| Question | Short answer |
|---|---|
| Is the profit real? | No. Simulated on historical prices, no fees, no market impact |
| Did it look ahead? | No. Every decision uses data known the morning before; tests enforce it |
| Why did it lose when it was right about demand? | Prices already included a storm premium. Demand accuracy is not a price edge |
| Why does a bad day take two days to matter? | The next day's orders are placed before the bad day has finished |
| Does the language model approve trades? | No. The governor is fixed rules and blocks on any error |
| Where is the PJM forecast from? | EIA's published series, with a constant offset removed. Stated on the About tab |

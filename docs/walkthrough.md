# Demo walkthrough (three minutes)

For the presenter. Seven parts; the times add up to 3:00. Numbers are from the replay snapshot committed in `out/replay/`; if the replay is rerun, check them against the screen before recording. Before recording: reload the page, and run `python scripts/demo_check.py`.

| Part | Tab | Time |
|---|---|---|
| Introduction | Overview (still) | 0:00 to 0:30 |
| Seven weeks, played | Overview | 0:30 to 0:55 |
| Governed action and a human decision | Desk, stop 2 | 0:55 to 1:35 |
| Right but blocked | Desk, stop 3 | 1:35 to 2:10 |
| Authority lost | Desk, stop 4 | 2:10 to 2:25 |
| Sponsor tools | Sponsor tools | 2:25 to 2:50 |
| Close | Sponsor tools | 2:50 to 3:00 |

## Introduction (30 s)

- **Show:** the Overview tab, not yet playing.
- **Say:** "This is a junior trader that learns under supervision, not a trading bot. It trades electricity in the PJM market, on paper. We took a well-known problem on purpose. We are not trying to beat the market in this demo; we are showing how to give an AI agent authority safely, using close to state-of-the-art forecasting and reasoning about events. We started with one kind of event, school and office closures, and built an Events Index that adds to the weather forecast what the weather forecast cannot see."

## Seven weeks, played (25 s)

- **Do:** press **Play the storm (Jan 18 to 30)**. It runs for about 15 seconds.
- **Say, over it:** "Before this, five weeks with no trading limit: every trade it proposed was blocked and settled on paper, and its paper trades lost money. On January 20 the paper record turns and the governor gives it 5 megawatts. Now watch the storm. Green and blue bars are trades allowed. Red bars in the closures row are days when schools and offices shut, and each time the governor cuts the limit. At the end the agent loses its limit altogether."
- **Point at:** the ticker: tier, trades so far, simulated profit so far.

## Governed action and a human decision: January 25 (40 s)

- **Do:** go to the **Desk** tab and press **2 · Governed action**.
- **Say:** "One day in detail. The agent asked for six trades without knowing its limit. The governor, which is fixed rules and not a language model, allowed two in full, cut two down to 5 megawatts, and blocked two because probation allows four hours a day."
- **Do:** press **Show an example request** under the table, then **Approve**.
- **Say:** "A much larger order goes to a person. This request is posted to an Oasis room, I approve it, and the answer shown here is read back from Oasis. Even approved, it trades at the limit. It is marked as an example and not counted in the results."

## Right but blocked: January 27 (35 s)

- **Do:** press **3 · Right but blocked**. The outcome is hidden.
- **Say:** "The peak of the storm. The grid operator forecasts 147 gigawatts; the agent says 141 and wants to sell. But closures are at the top of the scale, a condition its forecast has never seen, so the governor cuts its limit to zero and blocks all six trades."
- **Do:** turn on **Show what happened**.
- **Say:** "Actual demand was 137. The agent was right, and the caution cost money. The governor does not know who will be right; it knows when conditions are unusual."

## Authority lost: January 30 (15 s)

- **Do:** press **4 · Authority lost**.
- **Say:** "On the 27th and 28th demand fell outside the agent's own range most of the day. It was right about direction and wrong about its uncertainty, so it loses its limit. Being right once does not keep authority. Over the seven weeks: 12 trades, $4,262 simulated."

## Sponsor tools (25 s)

- **Do:** open the **Sponsor tools** tab.
- **Say:** "Each sponsor tool has one job. Archil freezes the data and runs each forecasting model on its own fork, so the model that trades is chosen on identical data. Oasis carries the human approval you just saw. You.com checks every closure announcement against a cited source and explains forecast misses after the fact. MongoDB Atlas stores the closure observations and the approval record. We built in Coder workspaces with Claude Code."

## Close (10 s)

- **Say:** "We have not shown that this agent beats the market. We have shown an agent that gets authority only when its trades work, and loses it when its forecasts stop being honest about their own uncertainty."

## If something goes wrong

- Oasis does not answer: the card says the decision was made on the dashboard. Say "the dashboard button is the fallback" and carry on.
- The replay does not play: use **Next day** on the Desk tab, or skip to stop 2.
- Stop 1 (**1 · Authority earned**, January 20) is not in the three-minute cut; use it for questions about how the limit was earned.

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

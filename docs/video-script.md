# Video script

The words spoken in the walkthrough video, in order, with what is clicked for each. This file is written out from `scripts/video/narration.py`, which is what the recorder reads; change the words there, then re-record with `scripts/video/make.sh` (see `scripts/video/README.md`).

Start times are from the last recording (2:46 in total). Numbers and abbreviations are spelled the way the voice should say them.

## Introduction (0:00)

**On screen:** Overview tab, nothing pressed.

**Spoken:** This is the Earned Authority Desk. Think of it as a junior trader that learns under supervision, not a trading bot. It trades electricity in the P J M market, on paper. We chose a well known problem on purpose. We are not trying to beat the market in this demo. We are showing how to give an A I agent authority safely, using close to state of the art forecasting, and reasoning about events. We started with one kind of event, school and office closures, and built an Events Index that adds what the weather forecast cannot see.

## Seven weeks, played (0:23)

**On screen:** Press **Play the storm (Jan 18 to 30)** as this clip starts.

**Spoken:** Here are seven weeks, ending with Winter Storm Fern. For five weeks the agent has no trading limit. Every trade it proposes is blocked and settled on paper, and its paper trades lose money. On January twentieth the paper record turns, and the governor gives it five megawatts. Now watch the storm. Green and blue bars are trades allowed. Red bars in the closures row are days when schools and offices shut, and each time the governor cuts the limit. At the end, the agent loses its limit altogether.

## Governed action, January 25 (0:56)

**On screen:** Open the **Desk** tab and press **2 · Governed action**.

**Spoken:** One day in detail, January twenty fifth. The agent asked for six trades without knowing its limit. The governor is fixed rules, not a language model. It allowed two in full, cut two down to five megawatts, and blocked two, because probation allows four hours a day.

## A human decision (1:09)

**On screen:** Press **Show an example request** under the decisions table, then **Approve** about five seconds in.

**Spoken:** A much larger order goes to a person. This request is posted to an Oasis room. I approve it, and the answer shown here is read back from Oasis. Even approved, it trades at the limit. It is marked as an example, and not counted in the results.

## Right but blocked, January 27 (1:25)

**On screen:** Scroll to the top and press **3 · Right but blocked**.

**Spoken:** January twenty seventh, the peak of the storm. The grid operator forecasts one hundred forty seven gigawatts. The agent says one hundred forty one, and wants to sell. But closures are at the top of the scale, a condition its forecast has never seen. So the governor cuts its limit to zero, and blocks all six trades.

## The outcome (1:43)

**On screen:** Turn on **Reveal outcome**, then speak.

**Spoken:** Actual demand was one hundred thirty seven. The agent was right, and the caution cost money. The governor does not know who will be right. It knows when conditions are unusual.

## Authority lost, January 30 (1:55)

**On screen:** Press **4 · Authority lost**. Scroll down to the timeline about six seconds in.

**Spoken:** On the twenty seventh and twenty eighth, demand fell outside the agent's own range for most of the day. It was right about direction, and wrong about its uncertainty, so it loses its limit. Being right once does not keep authority. Over seven weeks: twelve trades, and four thousand two hundred sixty two dollars, simulated.

## Sponsor tools (2:15)

**On screen:** Open the **Sponsor tools** tab. Scroll down about eleven seconds in.

**Spoken:** Each sponsor tool has one job. Archil freezes the data, and runs each forecasting model on its own fork, so the model that trades is chosen on identical data. Oasis carries the human approval you just saw. You dot com checks every closure announcement against a cited source, and explains forecast misses after the fact. Mongo D B Atlas stores the closure observations and the approval record. We built it in Coder workspaces, with Claude Code.

## Close (2:36)

**On screen:** Stay on the Sponsor tools tab.

**Spoken:** We have not shown that this agent beats the market. We have shown an agent that gets authority only when its trades work, and loses it when its forecasts stop being honest about their own uncertainty.

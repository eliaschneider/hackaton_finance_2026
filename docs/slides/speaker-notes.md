# Earned Authority Desk: speaker notes

Slides: [`index.html`](index.html) (open in a browser) or [`earned-authority-desk.pdf`](earned-authority-desk.pdf).

## 1. Cover

Hook, 15 seconds: "A trading agent that has to earn its trading limit, tested on the PJM electricity market. It forecasts tomorrow's demand and trades when it disagrees with PJM. A separate rule-based governor decides how much it may trade, from its track record." Live demo: 8501-agreo2j4f5ycjnn4v7joirjwlq.prod-aws-us-east-1-green.archil.app

## 2. The problem

PJM coordinates power for 67 million people in 13 states and DC. Western Hub is the benchmark price. Every hour is priced twice: day-ahead from the forecast, real-time from actual demand. On January 27, during Winter Storm Fern, PJM forecast a 147 gigawatt peak and got 137. Day-ahead on-peak was about 890 dollars, real-time about 422. PJM itself said closures contributed. That gap is what the agent reasons about — and why its authority has to be earned.

## 3. What the agent does: forecast

By 10:45 the morning before, the agent forecasts each hour of the next day as a median with an 80 percent range. Close to state of the art, and about level with PJM, not better. Where it disagrees with PJM by more than its own uncertainty, it proposes a trade at Western Hub. A separate governor decides how much it may trade.

## 4. What the agent does: Events Index

We started with one kind of event: school and office closures. Each announcement is collected with its source, checked by You.com, stored in MongoDB Atlas, and scored per zone from 0 to 100, weighted by headcount. Only closures known by 11 AM the day before count. When the index is high, the governor lowers the limit and routes orders to a human. Next: the whole data flow in one picture, then the live demo.

## 5. Data flow (then the live demo)

One day's flow. Top: the agent forecasts tomorrow's demand from data known by 11 AM, trades when it disagrees with PJM, and the deterministic governor sets how much — allowed, cut to the limit, or blocked. Bottom: the Grid Events Index turns closure announcements into a 0–100 score per zone; on an unusual day the governor cuts authority and escalates. A person decides, no answer means reject, and every step is recorded. The next day's outcome feeds the record that sets tomorrow's limit. Honest numbers: the forecast is about level with PJM (2.42% vs 2.44% average error over 44 days), and its 80% range holds 71% of hours — so it earns only small limits. Closures: 41 checks with You.com, stored in MongoDB, only those known by 11 AM count. NOW SWITCH TO THE LIVE APP: Jan 27, Reveal outcome, Closures; Jan 25 example request, Approve, read back from Oasis; Approvals tab.

## 6. System design and close

Top row, the main path: public market data feeds the agent's forecast; the deterministic governor decides; trades settle on historical prices; the dashboard shows it all, live on Archil. Bottom row, what supports each step: we built it in Coder with Claude Code; Archil runs the model gate, one fork per model on the same frozen data, choosing the model the agent may use; the Events Index — closures checked with You.com and stored in MongoDB — tells the governor when a day is unusual; escalations are decided by a person in an Oasis room; and every approval lands in a hash-chained record in MongoDB. CLOSE: Simulated result over the replay: +$4,262 on 12 filled trades, after a $3/MWh cost. Closing line: "Authority is earned, capped, logged and revocable."

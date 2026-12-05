# About this demo

**Earned Authority Desk** is a trading agent that has to earn its trading limit. It forecasts next-day electricity demand on the PJM grid, compares its forecast with PJM's, and proposes a trade when they disagree. A separate rule-based governor decides how much it may trade, from the agent's measured forecast record and from real-world events the forecast cannot see. The demo replays Winter Storm Fern, January 23 to 30, 2026.

## What is real and what is simulated

| Real | Simulated |
|---|---|
| Hourly PJM demand and PJM's day-ahead demand forecast (U.S. Energy Information Administration, form EIA-930) | Every trade. Nothing was sent to PJM |
| Western Hub day-ahead and real-time prices (PJM Data Miner) | Profit and loss: price difference times megawatts, with no fees and no market impact |
| Temperature forecasts as issued two days ahead (Open-Meteo Previous Runs) | The human approval, which is clicked live in the demo |
| School, government and office closure announcements, each with its source link | |

## How a trade is decided

1. **Forecast.** By 10:45 AM the day before, the agent forecasts each hour of the next day as a range: a median and an 80% range around it.
2. **Proposal.** Where its median differs from PJM's forecast by more than its own uncertainty, it proposes a trade at Western Hub. If it expects less demand than PJM, it sells in the day-ahead market and buys back in real time; if more, the reverse. It sizes the order from its conviction alone and does not know its limit.
3. **Governor.** A fixed list of rules, with no language model, returns one of four answers: approve, resize to the limit, escalate to a human, or block. If the governor's own code fails, the answer is block.
4. **Authority.** The limit comes from a tier that is recomputed every day from the last 14 days of forecasts.

| Tier | Limit | Needs |
|---|---|---|
| 0 Observe | No trades | New model, or range hit rate outside 70 to 90% |
| 1 Probation | 5 MW per hour, 4 hours a day | Range hit rate 70 to 90% and better than PJM |
| 2 Delegated | 25 MW per hour | Hit rate 75 to 85%, at least 5% better than PJM, direction right 55% of the time, no breach in 7 days |
| 3 Extended | 50 MW per hour | 14 days at Tier 2, 10% better than PJM, model promoted |

A **breach** (fewer than half the day's hours inside the range, or the daily loss stop hit) drops one tier at once.

5. **Events.** The Grid Events Index scores closures per zone from 0 to 100. When it is high, the governor lowers the tier one step and sends every order to a human.

## No hindsight

A decision for a delivery day is made the morning before. It uses only what was known then: forecasts issued earlier, closures announced by 11:00 AM, and outcomes up to two days before delivery. This is why a bad day takes two days to cost the agent its tier. Automated tests check this for the features, the range calibration, the tiers and the loss stops.

## What happened in the replay

- The agent spent most of January at Tier 0. Its range was right about 62% of the time against the 70% it needs.
- It earned Tier 1 for January 26 and Tier 2 for January 27, just as the storm arrived.
- On January 26 to 28 the closure index was high, so the governor cut the tier one step and escalated. The eight escalated orders would have lost about $12,600 if a human had approved them all.
- On January 27 the agent's demand forecast was better than PJM's (average error 0.2 GW against 2.6 GW) and its trades would still have lost money. Day-ahead prices already carried a large storm premium. Being right about demand is not the same as being right about prices.
- Without the closure index, the same agent trades at Tier 2 on January 27 and 28 and loses about $96,500.
- On January 29 it traded nine hours at Tier 2 and lost $1,462. A breach on January 28 then dropped it to Tier 1 for January 30.

## Limits

- **No claim of beating the market.** The agent is about 19% more accurate than the PJM forecast series over December 10 to January 30, and a trivial baseline (PJM's forecast with error bars) gets 17%. The simulated trades lost money.
- **The PJM forecast is EIA's series, not PJM's own feed.** EIA gives no publish time; we assume it was available before 11:00 AM the day before. It also runs about 1.4 GW below EIA's demand series all year, which we remove using only past days. The untouched series is kept in the data.
- **The agent's range is too narrow.** It is right about 68% of the time against a target of 80%, after daily recalibration.
- **December has no prices in this build,** so tiers before January 1 were earned on forecast accuracy alone.
- **Closures.** Headcounts are rough public figures and are not verified. Zones with one tracked institution read 0 or 100. Most announcements arrive after the day-ahead market closes, so only some can inform a trade.
- **Not built:** bid price band, adjacent-hour concentration check, congestion, fees.
- A real deployment would sit inside a firm that is already a PJM market participant with posted credit.

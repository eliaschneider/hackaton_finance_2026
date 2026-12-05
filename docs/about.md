# About this demo

**Earned Authority Desk** is a trading agent that has to earn its trading limit. It forecasts next-day electricity demand on the PJM grid, compares its forecast with PJM's, and proposes a trade when they disagree. A separate rule-based governor decides how much it may trade, from the agent's measured record and from real-world events the forecast cannot see. The demo replays Winter Storm Fern, January 23 to 30, 2026.

## What is real and what is simulated

| Real | Simulated |
|---|---|
| PJM's own demand forecast, the run issued at 9:45 AM the day before (PJM Data Miner) | Every trade. Nothing was sent to PJM |
| Hourly PJM demand (U.S. Energy Information Administration, form EIA-930) | Profit and loss: price difference times megawatts, less a flat $3 per MWh for trading costs, with no market impact |
| Western Hub day-ahead and real-time prices (PJM Data Miner) | The human approval, which is clicked live in the demo |
| Temperature forecasts as issued two days ahead (Open-Meteo Previous Runs) | |
| School, government and office closure announcements, each with its source link | |

## How a trade is decided

1. **Forecast.** By 10:45 AM the day before, the agent forecasts each hour of the next day as a median with an 80% range. The median is an equal-weight average of its own model and PJM's forecast.
2. **Proposal.** Where its median differs from PJM's by more than its own uncertainty, it proposes a trade at Western Hub. Expecting less demand than PJM, it sells in the day-ahead market and buys back in real time; expecting more, the reverse. It sizes the order from its conviction alone and does not know its limit.
3. **Governor.** A fixed list of rules, with no language model, returns one of four answers: approve, resize to the limit, escalate to a human, or block. If the governor's own code fails, the answer is block.
4. **Authority.** The limit comes from a tier that is recomputed daily from the last 14 days.

| Tier | Limit | Needs |
|---|---|---|
| 0 Observe | No trades; paper trading only | Starting point |
| 1 Probation | 5 MW per hour, 4 hours a day | Range right 70 to 90% of the time; at least 10 paper trades that are right half the time and make money after costs |
| 2 Delegated | 25 MW per hour | Range right 75 to 85%; no worse than PJM; direction right 55%; at least 20 paper trades, 55% right and profitable; no breach in 7 days |
| 3 Extended | 50 MW per hour | 14 days at Tier 2, 10% better than PJM, model promoted |

5. **Paper record.** At every tier, each order the agent proposes is also settled on paper at 1 MW, whatever the governor said. Authority follows this price record, because being right about demand is not the same as being right about prices.
6. **Breach.** A day with fewer than half its hours inside the range, or a day that hits the loss stop, drops one tier at once.
7. **Events.** The Grid Events Index scores closures per zone from 0 to 100. When it is high, the governor lowers the tier one step and sends orders to a human.

## No hindsight

A decision for a delivery day is made the morning before, using only what was known then: forecasts issued earlier, closures announced by 11:00 AM, and outcomes up to two days before delivery. This is why a bad day takes two days to cost the agent its tier. Automated tests check this for the model inputs, the range calibration, the tiers and the loss stops.

## What happened in the replay

- **Five weeks at Tier 0.** From December 12 to January 19 the agent only paper-traded. Its paper trades were right 25 to 44% of the time, so it was given nothing.
- **Authority earned on January 20.** The paper record turned positive (13 trades, 62% right), and the agent got 5 MW.
- **Governed trading, January 21 to 25.** It asked for 4 to 6 MW an hour. The governor allowed seven orders in full, cut three to 5 MW, and blocked three for exceeding four hours a day. No order was more than three times the limit, so none went to a human. The filled orders made $2,106.
- **January 27: right, and not allowed to trade.** PJM forecast a peak of 147.2 GW; the agent's median was 141.4 GW; actual demand peaked at 136.8 GW. It proposed six sell orders. Closures were high, so the governor cut its tier to 0 and blocked all six. On paper they would have made about $2,700 per MW. The caution cost money that day.
- **Tier 2 earned for January 28, then lost.** The range missed on January 27 and 28 (33% and 46% of hours inside), so two breaches took the agent back to Tier 0 by January 30.
- **January 29.** Back at Tier 1 after the first breach, it traded two more hours (one in full, one cut to 5 MW) for $2,156.
- **Total: $4,262 simulated over December and January** on twelve filled orders, after costs.
- **One setting was changed after the first replay.** The agent's order size was cut from 10 MW to 3.5 MW per unit of disagreement, because at 10 MW its smallest order was above the 5 MW Tier 1 limit and nothing could be allowed in full. The tier rules and thresholds were not changed, and the tier path is the same.

## Limits

- **No claim of beating the market.** Against PJM's own forecast the agent's demand forecast is about level over December 10 to January 22. Twelve filled orders is too few to show anything. Research on PJM virtual trading finds average day-ahead to real-time gaps of well under $1 per MWh, below typical costs; any edge is likely confined to storm periods.
- **A storm pattern exists in four events but is mostly one storm.** Selling day-ahead from the second day of a cold-weather alert made money in three of four events since 2022, about $57 per MWh on average, but about $10 without Fern, and it lost $468 per MWh on one day in 2022. See `docs/storm-pattern.md`. This rule is not in the agent.
- **Most of the paper profit is one storm.** Outside the storm week, the paper trades average about $6 per MWh before costs.
- **Demand is EIA's series, not PJM's metered load.** The model is trained on EIA's forecast series because PJM's own forecast history was only downloaded from December 2025.
- **The range is too narrow.** It is right about 71% of the time against a target of 80%, after daily recalibration.
- **Trading cost is a flat estimate.** Real charges vary by day and were far higher on storm days.
- **Closures.** PJM said closures contributed to its January 27 over-forecast. Our headcounts are rough public figures and are not verified. Zones with one tracked institution read 0 or 100, which is what cut the tier on January 24, 26 and 27.
- **Not built:** bid price band, adjacent-hour concentration check, congestion, credit requirements.
- A real deployment would sit inside a firm that is already a PJM market participant with posted credit.

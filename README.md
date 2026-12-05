# Earned Authority Desk with Grid Events Index

Agentic Finance Hack, New York, December 5, 2026. Track: Markets and trading. Event: https://tokensand.com/financehack

A power-trading agent that has to **earn its trading limits** through a measured forecasting record, plus a **Grid Events Index** that tracks real-world events load models miss (starting with school, government and office closures). The agent forecasts next-day PJM load, compares it with PJM's own forecast, and proposes virtual bids at Western Hub when they disagree. A deterministic governor approves, resizes, blocks or escalates every proposal. Escalations go to a human. The demo replays Winter Storm Fern (January 23 to 30, 2026).

> **All trades and profit and loss are simulated** on historical prices, with no fees or market impact. Nothing is submitted to PJM.

## How it fits together

```
data/ ──► forecast/ ──ForecastRow──► agent/ ──Order──► governor/ ──Decision──► approval/ ─► replay/ ─► out/replay/ ─► app/
              ▲                                           ▲
events/ ──IndexRow────────────────────────────────────────┘
forecast.backtest ──results.json──► archil_runner/ (one Archil fork per model)
```

The four contracts live in [`contracts/schemas.py`](contracts/schemas.py), with one sample file each in [`contracts/fixtures/`](contracts/fixtures/) so each side can build before the other is ready:

| Contract | Fields | Producer → consumer |
|---|---|---|
| Forecast row | `hour, made_at, q10, q50, q90, pjm_forecast, actual, model_id` | A → A's agent, B's dashboard |
| Index row | `day, zone, closure_da, closure_rt, confidence, n_observations` | B → A's governor and model, B's dashboard |
| Order / Decision | `id, day, hour, direction, mw, location, reason, model_id` / `order_id, verdict, approved_mw, reason_codes, tier, tier_limit_mw, index_level, approver, decided_at` | A → B's approval and dashboard |
| Backtest command | `python -m forecast.backtest --model NAME --data PATH --out results.json` → `model_id, pinball_loss, coverage_80, mape, pjm_mape, skill_vs_pjm, n_days` | A → B's Archil runner |

`approval.request_approval(order, decision)` returns `APPROVE` or `REJECT` (`REJECT` on timeout). Replay writes `out/replay/{forecasts,orders,decisions,tiers,pnl}`; the dashboard reads only those and the index table.

## Ownership

| Person | Owns |
|---|---|
| A, forecast and trading | `data/`, `forecast/`, `agent/`, `governor/`, `replay/` |
| B, events index and integrations | `events/`, `archil_runner/`, `approval/`, `app/` |
| Shared (agree first) | `contracts/`, `policy.yaml`, `CLAUDE.md`, `README.md`, `pyproject.toml`, `tests/` |

## Run

```bash
pip install -e ".[dev]"
cp .env.example .env   # fill in keys; never commit .env
pytest -q
python -m forecast.backtest --model NAME --data PATH --out results.json
python -m replay.run --start 2026-01-23 --end 2026-01-30
streamlit run app/dashboard.py
```

## Sponsor tools

- **Archil**: each model backtested on its own fork of the same frozen data snapshot.
- **Oasis**: human approval of escalated trades (dashboard button as fallback).
- **MongoDB Atlas**: time-series collections for closure observations, the daily index and the decision log.
- **You.com**: date-limited search for closure announcements, with citations.
- **Cognee** (stretch): explanation graph for the January 27 forecast miss.

## Data and limitations

- Data: PJM load, day-ahead load forecast and Western Hub DA/RT prices via [gridstatus](https://github.com/gridstatus/gridstatus); weather via [Open-Meteo](https://open-meteo.com/).
- Profit and loss is simulated; no fees, no market impact.
- Weather explained more of the Fern miss than closures did; closures account for roughly a fifth to a third.
- Most closure announcements arrive after the day-ahead market closes, so only some can feed a trade.
- The forecast model was built in a few hours and may not beat PJM's forecast on average.

## Team

TBD

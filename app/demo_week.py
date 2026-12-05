"""Owner: Person B.

A fake but complete replay week (Jan 23 to 30, 2026) in the exact shape of out/replay/, so the
dashboard works before Person A's replay exists. Deterministic. Nothing here is real data.

Tables (TEAM-PLAN section 3): forecasts, orders, decisions, tiers, pnl, settlements.
Forecasts, prices and the tier path are made up. Decisions are NOT: they come from the real
governor (governor.checks.evaluate_day) with the same event rule replay uses, so the demo
exercises the real rules and can't drift from them. Index rows and observations are the real
closure index on the local seed. Used by the dashboard only with DEMO=1.

    python -m app.demo_week --out out/demo     # writes out/demo/replay/ and out/demo/index/
"""

from __future__ import annotations

import dataclasses

import argparse
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from contracts.schemas import MARKET_TZ, ZONES

ET = ZoneInfo(MARKET_TZ)
START, END = date(2026, 1, 23), date(2026, 1, 30)
WARMUP = date(2026, 1, 16)
MODEL = "lgbm-v1"
LIMITS = {0: 0.0, 1: 5.0, 2: 25.0, 3: 50.0}

# Storm story: cold builds from the 24th, closures on the 26th and 27th push real load below PJM's forecast.
COLD = {date(2026, 1, 24): 6000, date(2026, 1, 25): 12000, date(2026, 1, 26): 15000,
        date(2026, 1, 27): 14000, date(2026, 1, 28): 9000, date(2026, 1, 29): 4000}
CLOSURE_DIP = {date(2026, 1, 26): 6500, date(2026, 1, 27): 7500, date(2026, 1, 28): 2500}
# tier_in_force per day; earned tier is one step ahead (scores through D-2, design fix 3)
TIER_PATH = {date(2026, 1, 16): 0, date(2026, 1, 17): 0, date(2026, 1, 18): 1, date(2026, 1, 19): 1,
             date(2026, 1, 20): 1, date(2026, 1, 21): 2, date(2026, 1, 22): 2, date(2026, 1, 23): 2,
             date(2026, 1, 24): 2, date(2026, 1, 25): 2, date(2026, 1, 26): 2, date(2026, 1, 27): 2,
             date(2026, 1, 28): 1, date(2026, 1, 29): 0, date(2026, 1, 30): 1}


def days(start: date = START, end: date = END) -> list[date]:
    return [start + timedelta(days=k) for k in range((end - start).days + 1)]


def _shape(h: int) -> float:
    """Winter daily shape, 0..1: morning and evening peaks."""
    return 0.55 + 0.25 * np.exp(-((h - 8) ** 2) / 6) + 0.35 * np.exp(-((h - 18.5) ** 2) / 8)


def forecasts(rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for d in days():
        made = datetime.combine(d - timedelta(days=1), time(10, 30), ET)
        for h in range(24):
            base = 70000 + 50000 * _shape(h) + COLD.get(d, 0) * (0.7 + 0.3 * _shape(h))
            school_hours = 1.0 if 7 <= h <= 20 else 0.35
            dip = CLOSURE_DIP.get(d, 0) * school_hours
            actual = base - dip + rng.normal(0, 900)
            pjm = base + rng.normal(0, 1200)
            q50 = base - 0.85 * dip + rng.normal(0, 700)
            half = 3500 + 0.08 * COLD.get(d, 0)
            rows.append({
                "hour": datetime.combine(d, time(h), ET), "made_at": made,
                "q10": q50 - half, "q50": q50, "q90": q50 + half,
                "pjm_forecast": pjm, "actual": actual, "model_id": MODEL,
            })
    return pd.DataFrame(rows)


def _state(d: date, levels: tuple[float, float, str]):
    """GovernorState for delivery day d, as replay builds it (decision at 10:50 ET on d-1)."""
    from governor.types import GovernorState

    now = datetime.combine(d - timedelta(days=1), time(10, 50), ET)
    headline, top, top_zone = levels
    return GovernorState(now=now, data_asof=now - timedelta(hours=1), promoted_model=MODEL,
                         earned_tier=TIER_PATH[d], event_headline=headline, event_max_zone=top,
                         event_max_zone_name=top_zone, pnl_last_day=0.0, drawdown=0.0)


def orders_and_decisions(fc: pd.DataFrame, levels: dict[date, tuple[float, float, str]]) -> tuple[pd.DataFrame, pd.DataFrame]:
    from contracts.schemas import Order
    from governor import checks

    policy = checks.load_policy()
    orders, decisions = [], []
    for d in days():
        day = fc[fc["hour"].map(lambda t: t.date()) == d]
        cands = []
        for _, r in day.iterrows():
            gap = r["q50"] - r["pjm_forecast"]
            s = (r["q90"] - r["q10"]) / 2.56
            ratio = abs(gap) / s
            if ratio < 1.0:
                continue
            direction = "INC" if gap < 0 else "DEC"
            h = r["hour"].hour
            cands.append({
                "id": f"{d.isoformat()}-H{h:02d}-{direction}", "day": d, "hour": h,
                "direction": direction, "mw": round(min(100.0, 8.0 * ratio), 1),
                "location": "WESTERN HUB", "model_id": MODEL, "ratio": round(ratio, 2),
                "reason": (f"Our middle estimate is {abs(gap) / 1000:.1f} GW "
                           f"{'below' if gap < 0 else 'above'} PJM's forecast ({ratio:.1f} sigma)."),
            })
        objs = [Order.from_dict(c) for c in cands]
        for o, dec in zip(cands, checks.evaluate_day(objs, _state(d, levels.get(d, (0.0, 0.0, "DOM"))), policy)):
            orders.append(o)
            decisions.append(dec.to_dict() | {"day": d})
    dec_df = pd.DataFrame(decisions).drop(columns="day") if decisions else pd.DataFrame()
    return pd.DataFrame(orders), dec_df


def _prices(rng: np.random.Generator, d: date, h: int, direction: str) -> tuple[float, float]:
    """Day-ahead and real-time prices ($/MWh). In the storm, real-time falls below day-ahead."""
    da = 60 + 4 * COLD.get(d, 0) / 1000 + 40 * _shape(h) + rng.normal(0, 5)
    shift = -0.25 * da if d in CLOSURE_DIP else rng.normal(0, 8)
    return round(da, 2), round(da + shift + rng.normal(0, 4), 2)


def settlements(rng: np.random.Generator, orders: pd.DataFrame, dec: pd.DataFrame) -> pd.DataFrame:
    rows = []
    m = orders.merge(dec, left_on="id", right_on="order_id")
    for _, r in m.iterrows():
        if r["verdict"] not in ("APPROVE", "RESIZE", "ESCALATE"):
            continue
        da, rt = _prices(rng, r["day"], r["hour"], r["direction"])
        pending = r["verdict"] == "ESCALATE"
        mw = min(r["mw"], r["tier_limit_mw"]) if pending else r["approved_mw"]
        sign = 1 if r["direction"] == "INC" else -1  # INC: sell day-ahead, buy back real-time
        rows.append({"order_id": r["id"], "day": r["day"], "hour": r["hour"], "mw": mw,
                     "da_lmp": da, "rt_lmp": rt, "pnl": round(sign * (da - rt) * mw, 2),
                     "status": "PENDING_HUMAN" if pending else "FILLED"})
    return pd.DataFrame(rows)


def pnl(st: pd.DataFrame) -> pd.DataFrame:
    filled = st[st["status"] == "FILLED"].groupby("day")["pnl"].sum()
    out, cum, peak = [], 0.0, 0.0
    for d in days():
        p = float(filled.get(d, 0.0))
        cum += p
        peak = max(peak, cum)
        out.append({"day": d, "pnl_day": round(p, 2), "pnl_cum": round(cum, 2), "drawdown": round(peak - cum, 2)})
    return pd.DataFrame(out)


def tiers(rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    reasons = {0: "Observing: not enough track record", 1: "Promoted: range covers actuals, beats PJM",
               2: "Promoted: 7 days without a breach"}
    prev = None
    for d in days(WARMUP, END):
        t = TIER_PATH[d]
        breach = d == date(2026, 1, 28)
        earned = TIER_PATH.get(d + timedelta(days=1), t)
        reason = ("Breach on Jan 28: fewer than half the hours inside the range" if d == date(2026, 1, 29)
                  else "Event regime: closures high, one step down" if d in (date(2026, 1, 26), date(2026, 1, 27))
                  else reasons.get(t, "") if t != prev else "Held")
        rows.append({"day": d, "earned_tier": earned, "tier_in_force": t, "limit_mw": LIMITS[t],
                     "coverage_80": round(0.78 + rng.normal(0, 0.03) - (0.3 if breach else 0), 2),
                     "skill_vs_pjm": round(0.06 + 0.02 * (t) + rng.normal(0, 0.01), 3),
                     "sign_rate": round(0.6 + rng.normal(0, 0.03), 2), "breach": breach, "reason": reason})
        prev = t
    return pd.DataFrame(rows)


def index_tables() -> tuple[pd.DataFrame, pd.DataFrame]:
    """The real closure index computed on the local seed (events/seed_fern.json).
    Raises if the seed can't be read: there is no synthetic fallback to hide that."""
    from events.index import compute_index
    from events.observations import ObservationStore, load_institutions

    obs = [o for o in ObservationStore(use_mongo=False).query() if START - timedelta(days=1) <= o.day <= END]
    rows = compute_index(load_institutions(), obs, days(START - timedelta(days=1), END))
    return pd.DataFrame([r.to_dict() for r in rows]), pd.DataFrame([o.to_dict() for o in obs])


def event_levels(idx: pd.DataFrame) -> dict[date, tuple[float, float, str]]:
    """(headline, max zone, zone) per delivery day with replay's own rule (TEAM-PLAN fixes 9, 10)."""
    from contracts.schemas import IndexRow
    from replay.run import event_level, zone_weights

    names = {f.name for f in dataclasses.fields(IndexRow)}  # the export carries extra columns
    rows = {}
    for r in idx.to_dict("records"):
        row = IndexRow.from_dict({**{k: v for k, v in r.items() if k in names},
                                  "day": date.fromisoformat(str(r["day"])[:10])})
        rows[(row.day, row.zone)] = row
    w = zone_weights()
    return {d: event_level(rows, d, w) for d in days()}


def build(seed: int = 7) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    idx, obs = index_tables()
    fc = forecasts(rng)
    orders, dec = orders_and_decisions(fc, event_levels(idx))
    st = settlements(rng, orders, dec)
    return {"forecasts": fc, "orders": orders, "decisions": dec, "tiers": tiers(rng),
            "pnl": pnl(st), "settlements": st, "index": idx, "observations": obs}


def write(out: Path) -> None:
    tables = build()
    for name, df in tables.items():
        sub = out / ("index" if name in ("index", "observations") else "replay")
        sub.mkdir(parents=True, exist_ok=True)
        df.to_parquet(sub / f"{name}.parquet", index=False)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="out/demo")
    write(Path(p.parse_args().out))

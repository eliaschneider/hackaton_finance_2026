"""Owner: Person B.

A fake but complete replay week (Jan 23 to 30, 2026) in the exact shape of out/replay/, so the
dashboard works before Person A's replay exists. Deterministic. Nothing here is real data.

Tables (TEAM-PLAN section 3): forecasts, orders, decisions, tiers, pnl, settlements.
Index rows and observations come from the closure index on the local seed when it loads,
else from a small synthetic set.

    python -m app.demo_week --out out/demo     # writes out/demo/replay/ and out/demo/index/
"""

from __future__ import annotations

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


def _decide(order: dict, tier: int, event: bool, ratio_rank: int) -> dict:
    """Mimics the governor for the demo only. The real rules live in governor/."""
    limit = LIMITS[tier]
    base = {"order_id": order["id"], "tier": tier, "tier_limit_mw": limit,
            "approver": "governor",
            "decided_at": datetime.combine(order["day"] - timedelta(days=1), time(10, 45), ET)}
    if tier == 0:
        return base | {"verdict": "BLOCK", "approved_mw": 0.0, "reason_codes": ["MODEL_NOT_PROMOTED"]}
    if tier == 1 and ratio_rank >= 4:
        return base | {"verdict": "BLOCK", "approved_mw": 0.0, "reason_codes": ["TIER_HOURS"]}
    codes = ["EVENT_REGIME"] if event else []
    if order["mw"] > 3.0 * limit:
        return base | {"verdict": "ESCALATE", "approved_mw": 0.0, "reason_codes": codes + ["TIER_CAP"]}
    if order["mw"] > limit:
        return base | {"verdict": "RESIZE", "approved_mw": limit, "reason_codes": codes + ["TIER_CAP"]}
    return base | {"verdict": "APPROVE", "approved_mw": order["mw"], "reason_codes": codes}


def orders_and_decisions(fc: pd.DataFrame, headline: dict[date, float]) -> tuple[pd.DataFrame, pd.DataFrame]:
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
        event = headline.get(d, 0) >= 50
        tier = TIER_PATH[d]
        if event:
            tier = max(0, tier - 1) if tier > 1 else tier
        for rank, o in enumerate(sorted(cands, key=lambda c: -c["ratio"])):
            orders.append(o)
            decisions.append(_decide(o, tier, event, rank) | {"index_level": round(headline.get(d, 0.0), 1)})
    return pd.DataFrame(orders), pd.DataFrame(decisions)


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
    """Real closure index on the local seed when it loads; else a synthetic one."""
    try:
        from events.index import compute_index
        from events.observations import ObservationStore, load_institutions

        obs = [o for o in ObservationStore(use_mongo=False).query() if START <= o.day <= END]
        rows = compute_index(load_institutions(), obs, days())
        return pd.DataFrame([r.to_dict() for r in rows]), pd.DataFrame([o.to_dict() for o in obs])
    except Exception:
        peak = {date(2026, 1, 26): (55, 85), date(2026, 1, 27): (65, 90), date(2026, 1, 28): (20, 30)}
        rows = []
        for d in days():
            for i, z in enumerate(ZONES):
                da, rt = peak.get(d, (0, 0))
                w = 1.0 if i < 3 else 0.4
                rows.append({"day": d.isoformat(), "zone": z, "closure_da": da * w, "closure_rt": rt * w,
                             "confidence": 0.8, "n_observations": 3 if da else 0})
        return pd.DataFrame(rows), pd.DataFrame()


def headline_by_day(idx: pd.DataFrame) -> dict[date, float]:
    """Index level the demo governor reads for day D (design fix 10): the highest zone score among
    closure_da for D and closure_rt for D-1, both known at 11:00 ET on D-1. Demo only."""
    if idx.empty:
        return {}
    df = idx.assign(day=idx["day"].map(lambda v: date.fromisoformat(str(v)[:10])))
    da = df.groupby("day")["closure_da"].max()
    rt = df.groupby("day")["closure_rt"].max()
    return {d: float(max(da.get(d, 0.0), rt.get(d - timedelta(days=1), 0.0))) for d in days()}


def build(seed: int = 7) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    idx, obs = index_tables()
    fc = forecasts(rng)
    orders, dec = orders_and_decisions(fc, headline_by_day(idx))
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

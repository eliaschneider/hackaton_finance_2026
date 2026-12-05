"""Owner: Person B.

Loads what the dashboard shows. Reads only replay output (out/replay/) and the closure index
(out/index/). If those files are missing, it uses the demo week from app/demo_week.py and says so.

REPLAY_DIR and INDEX_DIR env vars override the folders.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd

REPLAY_TABLES = ("forecasts", "orders", "decisions", "tiers", "pnl")
OPTIONAL_TABLES = ("settlements",)
INDEX_TABLES = ("index", "observations")

TIER_NAMES = {0: "Observe", 1: "Probation", 2: "Delegated", 3: "Extended"}

ACTIONS = {"INC": "Sell today, buy back tomorrow", "DEC": "Buy today, sell back tomorrow"}
ACTION_WHY = {"INC": "we expect less power use than the grid operator does",
              "DEC": "we expect more power use than the grid operator does"}

VERDICTS = {"APPROVE": "✅ Allowed", "RESIZE": "✂️ Cut to limit", "BLOCK": "⛔ Blocked",
            "ESCALATE": "🙋 Needs a human"}

REASONS = {
    "STALE_DATA": "Inputs are too old",
    "MODEL_NOT_PROMOTED": "Model has not earned trading rights",
    "EVENT_REGIME": "Unusual day: many closures, authority stepped down",
    "TIER_CAP": "Bigger than the earned limit",
    "TIER_HOURS": "Over the hours allowed per day at this level",
    "DAILY_LOSS_STOP": "Daily loss stop hit",
    "DRAWDOWN_STOP": "Drawdown stop hit",
    "CALIBRATION_BREACH": "Forecast ranges stopped matching reality",
    "INTERNAL_ERROR": "Check failed, so blocked (fails closed)",
    "HUMAN_APPROVED": "Approved by a human",
    "HUMAN_REJECTED": "Rejected by a human",
    "APPROVAL_TIMEOUT": "No answer in time, so rejected",
}


@dataclass
class Tables:
    replay: dict[str, pd.DataFrame]
    index: pd.DataFrame
    observations: pd.DataFrame
    source: str  # "replay" or "demo"
    index_source: str
    notes: list[str] = field(default_factory=list)


def replay_dir() -> Path:
    return Path(os.environ.get("REPLAY_DIR", "out/replay"))


def index_dir() -> Path:
    return Path(os.environ.get("INDEX_DIR", "out/index"))


def _as_day(v) -> date:
    return v if isinstance(v, date) and not isinstance(v, pd.Timestamp) else date.fromisoformat(str(v)[:10])


def _normalise(name: str, df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if "day" in df.columns:
        df["day"] = df["day"].map(_as_day)
    if name == "forecasts":
        df["hour"] = pd.to_datetime(df["hour"], utc=True).dt.tz_convert("America/New_York")
        df["day"] = df["hour"].map(lambda t: t.date())
    if name == "decisions" and "reason_codes" in df.columns:
        df["reason_codes"] = df["reason_codes"].map(lambda v: list(v) if v is not None else [])
    return df


def _read_dir(folder: Path, names: tuple[str, ...]) -> dict[str, pd.DataFrame] | None:
    if not all((folder / f"{n}.parquet").exists() for n in names):
        return None
    return {n: pd.read_parquet(folder / f"{n}.parquet") for n in names}


def load() -> Tables:
    notes: list[str] = []
    replay = _read_dir(replay_dir(), REPLAY_TABLES)
    idx = _read_dir(index_dir(), INDEX_TABLES)
    source = index_source = "replay"
    demo = None
    if replay is None or idx is None:
        from app import demo_week

        demo = demo_week.build()
    if replay is None:
        replay = {n: demo[n] for n in REPLAY_TABLES + OPTIONAL_TABLES}
        source = "demo"
        notes.append(f"No replay output in {replay_dir()}/, showing the demo week (made-up numbers).")
    else:
        for n in OPTIONAL_TABLES:
            p = replay_dir() / f"{n}.parquet"
            replay[n] = pd.read_parquet(p) if p.exists() else pd.DataFrame()
    if idx is None:
        idx = {"index": demo["index"], "observations": demo["observations"]}
        index_source = "demo"
        notes.append(f"No closure index in {index_dir()}/, computed from the local seed.")
    else:
        index_source = "index"
    replay = {n: _normalise(n, df) for n, df in replay.items()}
    return Tables(replay=replay, index=_normalise("index", idx["index"]),
                  observations=_normalise("observations", idx["observations"]),
                  source=source, index_source=index_source, notes=notes)


def days(t: Tables) -> list[date]:
    return sorted(set(t.replay["forecasts"]["day"]))


def day_decisions(t: Tables, day: date) -> pd.DataFrame:
    o = t.replay["orders"]
    ids = set(o.loc[o["day"] == day, "id"])
    d = t.replay["decisions"]
    return d[d["order_id"].isin(ids)]


def applied_limits(t: Tables) -> pd.Series:
    """Per day, the lowest limit the governor actually applied (after event step-downs)."""
    m = t.replay["decisions"].merge(t.replay["orders"][["id", "day"]], left_on="order_id", right_on="id")
    m = m[m["tier"] > 0]
    return m.groupby("day")["tier_limit_mw"].min()


def decision_log(t: Tables, day: date, human: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per order for the day, in plain words. Human answers override the governor's."""
    o = t.replay["orders"]
    o = o[o["day"] == day]
    if o.empty:
        return pd.DataFrame()
    d = t.replay["decisions"]
    m = o.merge(d, left_on="id", right_on="order_id", how="left")
    if human is not None and not human.empty:
        h = human.drop_duplicates("order_id", keep="last").set_index("order_id")
        for col in ("verdict", "approved_mw", "reason_codes", "approver"):
            m[col] = [h.at[i, col] if i in h.index else v for i, v in zip(m["id"], m[col])]
    st = t.replay.get("settlements", pd.DataFrame())
    pnl = st.set_index("order_id")["pnl"] if not st.empty else pd.Series(dtype=float)
    return pd.DataFrame({
        "Hour": m["hour"].map(lambda h: f"{h:02d}:00"),
        "Trade": m["direction"].map(ACTIONS),
        "Asked (MW)": m["mw"],
        "Allowed (MW)": m["approved_mw"],
        "Verdict": m["verdict"].map(lambda v: VERDICTS.get(v, v)),
        "Why": m["reason_codes"].map(lambda cs: "; ".join(REASONS.get(c, c) for c in cs) or "Within limits"),
        "Decided by": m["approver"],
        "Simulated P&L ($)": m["id"].map(lambda i: pnl.get(i)),
        "order_id": m["id"],
    }).sort_values("Hour").reset_index(drop=True)


def escalations(t: Tables, day: date) -> list[tuple[dict, dict]]:
    """(order, decision) dicts for the day's escalated orders, in contract shape."""
    o = t.replay["orders"]
    d = t.replay["decisions"]
    esc = d[d["verdict"] == "ESCALATE"].merge(o, left_on="order_id", right_on="id")
    esc = esc[esc["day"] == day]
    out = []
    for _, r in esc.sort_values("hour").iterrows():
        order = {k: r[k] for k in ("id", "day", "hour", "direction", "mw", "location", "reason", "model_id")}
        dec = {k: r[k] for k in ("order_id", "verdict", "approved_mw", "tier", "tier_limit_mw",
                                 "index_level", "approver", "decided_at")}
        dec["reason_codes"] = list(r["reason_codes"])
        out.append((order, dec))
    return out


def pending_pnl(t: Tables, order_id: str) -> float | None:
    st = t.replay.get("settlements", pd.DataFrame())
    if st.empty:
        return None
    hit = st[(st["order_id"] == order_id) & (st["status"] == "PENDING_HUMAN")]
    return float(hit["pnl"].iloc[0]) if len(hit) else None


def human_pnl(t: Tables, human: pd.DataFrame) -> pd.Series:
    """Extra simulated P&L per day from orders a human approved."""
    st = t.replay.get("settlements", pd.DataFrame())
    if st.empty or human is None or human.empty:
        return pd.Series(dtype=float)
    h = human.drop_duplicates("order_id", keep="last")
    ok = set(h.loc[h["verdict"] == "APPROVE", "order_id"])
    sub = st[(st["status"] == "PENDING_HUMAN") & st["order_id"].isin(ok)]
    return sub.groupby("day")["pnl"].sum()

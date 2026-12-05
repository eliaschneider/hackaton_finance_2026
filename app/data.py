"""Owner: Person B.

Loads what the dashboard shows. Reads only replay output (out/replay/) and the closure index
(out/index/).

- Replay: every table must be present. A missing table is an error that names the files, never a
  silent switch to made-up data. The demo week (app/demo_week.py) is used only with DEMO=1.
- Index: read from out/index/ when exported; otherwise computed from the local seed with
  events.index (real seed data, and the note says so). No synthetic index.

REPLAY_DIR and INDEX_DIR env vars override the folders.
"""

from __future__ import annotations

import dataclasses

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

VERDICTS = {"APPROVE": "✅ Allowed", "RESIZE": "✅ Allowed, cut to limit", "BLOCK": "⛔ Blocked",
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
    "WEATHER_ALERT": "Extreme-weather alert: a human must look",
    "ADJACENT_HOURS": "Too many MW in neighbouring hours",
    "BID_BAND": "Bid price outside its band",
}

# Columns of each replay table (contracts.schemas records), so an empty table still has them.
COLUMNS = {
    "forecasts": ["hour", "made_at", "q10", "q50", "q90", "pjm_forecast", "actual", "model_id"],
    "orders": ["id", "day", "hour", "direction", "mw", "location", "reason", "model_id", "ratio"],
    "decisions": ["order_id", "verdict", "approved_mw", "reason_codes", "tier", "tier_limit_mw",
                  "index_level", "approver", "decided_at"],
    "tiers": ["day", "earned_tier", "tier_in_force", "limit_mw", "coverage_80", "skill_vs_pjm",
              "sign_rate", "breach", "reason"],
    "pnl": ["day", "pnl_day", "pnl_cum", "drawdown"],
    "settlements": ["order_id", "day", "hour", "mw", "da_lmp", "rt_lmp", "pnl", "status"],
}


class MissingTables(RuntimeError):
    """Replay output is incomplete. The dashboard shows this instead of guessing."""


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


def demo_requested() -> bool:
    return os.environ.get("DEMO", "") not in ("", "0", "false", "False")


def files_signature() -> tuple:
    """Changes whenever an input file changes, so the dashboard cache picks up new output."""
    sig = []
    for folder in (replay_dir(), index_dir(), Path("events")):
        if folder.exists():
            sig += [(str(f), f.stat().st_mtime_ns) for f in sorted(folder.glob("*")) if f.is_file()]
    return (demo_requested(), tuple(sig))


def _normalise(name: str, df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for col in COLUMNS.get(name, []):
        if col not in df.columns:
            df[col] = pd.Series(dtype=object)
    if "day" in df.columns:
        df["day"] = df["day"].map(_as_day)
    if name == "forecasts":
        df["hour"] = pd.to_datetime(df["hour"], utc=True).dt.tz_convert("America/New_York")
        df["day"] = df["hour"].map(lambda t: t.date())
    if name == "decisions" and "reason_codes" in df.columns:
        df["reason_codes"] = df["reason_codes"].map(lambda v: list(v) if v is not None else [])
    return df


def _missing(folder: Path, names: tuple[str, ...]) -> list[str]:
    return [f"{n}.parquet" for n in names if not (folder / f"{n}.parquet").exists()]


def _read_replay() -> dict[str, pd.DataFrame]:
    folder = replay_dir()
    missing = _missing(folder, REPLAY_TABLES)
    if missing:
        raise MissingTables(f"Replay output in {folder}/ is incomplete: missing {', '.join(missing)}. "
                            "Run `python -m replay.run`, or start with DEMO=1 to show the made-up demo week.")
    out = {n: pd.read_parquet(folder / f"{n}.parquet") for n in REPLAY_TABLES}
    for n in OPTIONAL_TABLES:
        p = folder / f"{n}.parquet"
        out[n] = pd.read_parquet(p) if p.exists() else pd.DataFrame(columns=COLUMNS[n])
    return out


def _read_index(notes: list[str]) -> tuple[dict[str, pd.DataFrame], str]:
    folder = index_dir()
    if not _missing(folder, INDEX_TABLES):
        return {n: pd.read_parquet(folder / f"{n}.parquet") for n in INDEX_TABLES}, "index"
    from app import demo_week

    idx, obs = demo_week.index_tables()  # raises if the seed can't be read: no synthetic fallback
    notes.append(f"No exported closure index in {folder}/: computed from the local seed "
                 "(run `python -m events.index` to export it).")
    return {"index": idx, "observations": obs}, "seed"


def load() -> Tables:
    notes: list[str] = []
    if demo_requested():
        from app import demo_week

        demo = demo_week.build()
        replay = {n: demo[n] for n in REPLAY_TABLES + OPTIONAL_TABLES}
        source = "demo"
        notes.append("DEMO=1: the replay is the made-up demo week, not real results.")
    else:
        replay = _read_replay()
        source = "replay"
    idx, index_source = _read_index(notes)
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
    return m.groupby("day")["tier_limit_mw"].min()  # Tier 0 kept: a step-down to 0 is the case to show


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


def event_view(t: Tables, day: date) -> dict:
    """What the governor's event rule sees for delivery day D, with the same functions replay uses:
    zone level = max(closure_da for D, closure_rt for D-1), headline = headcount-weighted mean.
    `regime` comes from the day's decisions when there are any (EVENT_REGIME), else from the rule."""
    from contracts.schemas import IndexRow
    from governor.checks import load_policy
    from replay.run import event_level, zone_weights

    names = {f.name for f in dataclasses.fields(IndexRow)}  # the export carries extra columns
    rows = {}
    for r in t.index.to_dict("records"):
        row = IndexRow.from_dict({**{k: v for k, v in r.items() if k in names}, "day": _as_day(r["day"])})
        rows[(row.day, row.zone)] = row
    headline, top, top_zone = event_level(rows, day, zone_weights())
    ev = load_policy()["checks"]["event_regime"]
    dec = day_decisions(t, day)
    if len(dec):
        regime = any("EVENT_REGIME" in list(cs) for cs in dec["reason_codes"])
        source = "decisions"
    else:
        regime = not (headline < ev["headline_min"] and top < ev["any_zone_min"])
        source = "rule"
    return {"headline": headline, "headline_min": ev["headline_min"], "top": top, "top_zone": top_zone,
            "zone_min": ev["any_zone_min"], "regime": regime, "source": source}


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


def archil_dir() -> Path:
    return Path(os.environ.get("ARCHIL_DIR", "out/archil"))


def comparison() -> dict | None:
    """The model comparison record (archil_runner/compare.py), or None if it was never run."""
    import json

    p = archil_dir() / "comparison.json"
    return json.loads(p.read_text()) if p.exists() else None

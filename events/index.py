"""Owner: Person B.

Closure component of the Grid Events Index, per zone and operating day.

score(z, d) = 100 x sum(headcount x status_score) / sum(headcount) over every tracked
institution in zone z (events/institutions.json). An institution with no observation counts as
open. Each institution counts once: its latest observation for day d announced by the cutoff.

    closure_da: cutoff 11:00 ET on d-1 (the day-ahead deadline; usable for trading)
    closure_rt: cutoff 07:00 ET on d   (morning version; explanatory)

confidence = headcount-weighted source confidence over the institutions observed by the
morning cutoff (0 when none). n_observations = institutions observed by the morning cutoff.

    python -m events.index --start 2026-01-23 --end 2026-01-30
    -> MongoDB `closure_index` (if MONGODB_URI) and out/index/{index,observations}.parquet
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from contracts.schemas import MARKET_TZ, ZONES, IndexRow
from events.observations import Observation, ObservationStore, load_institutions

ET = ZoneInfo(MARKET_TZ)
OUT_DIR = Path("out/index")
INDEX_COLLECTION = "closure_index"


def cutoff_da(day: date) -> datetime:
    return datetime.combine(day - timedelta(days=1), time(11), ET)


def cutoff_rt(day: date) -> datetime:
    return datetime.combine(day, time(7), ET)


def latest_status(obs: list[Observation], zone: str, day: date, cutoff: datetime) -> dict[str, Observation]:
    """Latest observation per institution for (zone, day) announced at or before the cutoff."""
    out: dict[str, Observation] = {}
    for o in obs:
        if o.zone != zone or o.day != day or o.announced_at > cutoff:
            continue
        if o.institution not in out or o.announced_at >= out[o.institution].announced_at:
            out[o.institution] = o
    return out


def zone_score(
    institutions: list[dict], obs: list[Observation], zone: str, day: date, cutoff: datetime
) -> tuple[float, float, int]:
    """Returns (score 0..100, confidence 0..1, institutions observed)."""
    tracked = {i["institution"]: i["headcount"] for i in institutions if i["zone"] == zone}
    total = sum(tracked.values())
    if total == 0:
        return 0.0, 0.0, 0
    seen = {k: v for k, v in latest_status(obs, zone, day, cutoff).items() if k in tracked}
    closed = sum(tracked[k] * o.score for k, o in seen.items())
    seen_hc = sum(tracked[k] for k in seen)
    conf = sum(tracked[k] * o.confidence for k, o in seen.items()) / seen_hc if seen_hc else 0.0
    return round(100 * closed / total, 2), round(conf, 3), len(seen)


def compute_index(
    institutions: list[dict], obs: list[Observation], days: list[date], zones: tuple[str, ...] = ZONES
) -> list[IndexRow]:
    rows = []
    for day in days:
        for zone in zones:
            da, _, _ = zone_score(institutions, obs, zone, day, cutoff_da(day))
            rt, conf, n = zone_score(institutions, obs, zone, day, cutoff_rt(day))
            rows.append(IndexRow(day=day, zone=zone, closure_da=da, closure_rt=rt, confidence=conf, n_observations=n))
    return rows


def headline(rows: list[IndexRow], institutions: list[dict], day: date, version: str = "closure_da") -> float:
    """PJM-wide level: zone scores weighted by each zone's tracked headcount."""
    weight = {}
    for i in institutions:
        weight[i["zone"]] = weight.get(i["zone"], 0) + i["headcount"]
    day_rows = [r for r in rows if r.day == day and weight.get(r.zone)]
    total = sum(weight[r.zone] for r in day_rows)
    if total == 0:
        return 0.0
    return round(sum(weight[r.zone] * getattr(r, version) for r in day_rows) / total, 2)


def date_range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=k) for k in range((end - start).days + 1)]


def export(rows: list[IndexRow], obs: list[Observation], out_dir: Path = OUT_DIR) -> None:
    """Files the dashboard reads, so the demo runs with the network off."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([r.to_dict() for r in rows]).to_parquet(out_dir / "index.parquet", index=False)
    od = pd.DataFrame([o.to_dict() for o in obs])
    if not od.empty:
        od["known_before_da_deadline"] = [o.known_by(cutoff_da(o.day)) for o in obs]
    od.to_parquet(out_dir / "observations.parquet", index=False)


def save_to_mongo(store: ObservationStore, rows: list[IndexRow]) -> bool:
    if store.coll is None:
        return False
    db = store.coll.database
    if INDEX_COLLECTION not in db.list_collection_names():
        db.create_collection(INDEX_COLLECTION, timeseries={"timeField": "ts", "metaField": "zone", "granularity": "hours"})
    coll = db[INDEX_COLLECTION]
    days = sorted({r.day.isoformat() for r in rows})
    coll.delete_many({"day": {"$in": days}})
    coll.insert_many([{**r.to_dict(), "ts": datetime.combine(r.day, time(0), ET)} for r in rows])
    return True


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="2026-01-23")
    p.add_argument("--end", default="2026-01-30")
    p.add_argument("--local", action="store_true", help="read the seed file, skip MongoDB")
    a = p.parse_args()
    days = date_range(date.fromisoformat(a.start), date.fromisoformat(a.end))

    store = ObservationStore(use_mongo=not a.local)
    obs = [o for o in store.query() if o.day in set(days)]
    institutions = load_institutions()
    rows = compute_index(institutions, obs, days)
    export(rows, obs)
    saved = save_to_mongo(store, rows)
    print(f"observations from {store.backend}: {len(obs)}; index rows: {len(rows)}; mongo write: {saved}")
    print(f"wrote {OUT_DIR}/index.parquet and observations.parquet")

    df = pd.DataFrame([r.to_dict() for r in rows])
    for col in ("closure_da", "closure_rt"):
        grid = df.pivot(index="zone", columns="day", values=col).reindex(list(ZONES))
        grid.columns = [d[5:] for d in grid.columns]
        print(f"\n{col}\n{grid.round(0).astype(int).to_string()}")
        print("headline " + "  ".join(f"{d.isoformat()[5:]}={headline(rows, institutions, d, col):.0f}" for d in days))


if __name__ == "__main__":
    main()

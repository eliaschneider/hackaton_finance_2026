"""Owner: Person B.

Closure component of the Grid Events Index, per zone and operating day.

score(z, d) = 100 x sum(headcount x status_score) / sum(headcount) over the monitored
institutions in zone z. Monitored = tracked in events/institutions.json AND has at least one
observation in the store. A tracked institution with no observation at all is left out of the
denominator (it would otherwise count as open and cap the score) and shows up as `coverage`
(monitored headcount / tracked headcount). A monitored institution with no announcement by the
cutoff counts as open. Each institution counts once: its latest observation for day d announced
by the cutoff; ties on announced_at break on confidence, score, url, quote (input order never
matters).

    closure_da: cutoff 11:00 ET on d-1 (the day-ahead deadline; usable for trading)
    closure_rt: cutoff 07:00 ET on d   (morning version; explanatory)

Confidence and the observation count are kept per version (confidence_da / n_observations_da,
confidence_rt / n_observations_rt). The contract's IndexRow has one `confidence` and one
`n_observations`; they are the morning (closure_rt) values. Do not read them as describing
closure_da: use the *_da columns in out/index/index.parquet for that.

headline(): PJM-wide level = mean of zone scores weighted by approximate zone load, over zones
with at least MIN_ZONE_INSTITUTIONS monitored institutions. A zone with one monitored district
flips between 0 and 100 and is not a zone-wide reading.

    python -m events.index --start 2026-01-23 --end 2026-01-30
    -> MongoDB `closure_index` (if MONGODB_URI) and out/index/{index,observations}.parquet
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from contracts.schemas import MARKET_TZ, ZONES, IndexRow
from events.observations import Observation, ObservationStore, load_institutions

ET = ZoneInfo(MARKET_TZ)
OUT_DIR = Path("out/index")
INDEX_COLLECTION = "closure_index"

MIN_ZONE_INSTITUTIONS = 2
# Approximate relative winter load per zone (GW). Rough and unverified: only the ratios matter.
ZONE_LOAD_GW: dict[str, float] = {
    "DOM": 22.0, "COMED": 22.0, "AEP": 22.0, "PECO": 8.0, "BGE": 6.5, "PEPCO": 6.0, "DEOK": 5.0, "DUQ": 3.0,
}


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
        if o.institution not in out or _recency(o) > _recency(out[o.institution]):
            out[o.institution] = o
    return out


def _recency(o: Observation) -> tuple:
    """Total order: later announcement wins; ties go to the better source, then the higher score,
    then url and quote, so the result does not depend on input order."""
    return (o.announced_at, o.confidence, o.score, o.url, o.quote)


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


def monitored_institutions(institutions: list[dict], obs: list[Observation]) -> list[dict]:
    """Tracked institutions with at least one observation (any day, any announcement time)."""
    seen = {(o.zone, o.institution) for o in obs}
    return [i for i in institutions if (i["zone"], i["institution"]) in seen]


def zone_coverage(institutions: list[dict], obs: list[Observation], zone: str) -> float:
    """Monitored headcount / tracked headcount for the zone (0 when nothing is tracked)."""
    tracked = sum(i["headcount"] for i in institutions if i["zone"] == zone)
    watched = sum(i["headcount"] for i in monitored_institutions(institutions, obs) if i["zone"] == zone)
    return round(watched / tracked, 3) if tracked else 0.0


@dataclass(frozen=True)
class ZoneDay:
    """One zone and day with both versions' confidence and counts kept apart."""

    day: date
    zone: str
    closure_da: float
    closure_rt: float
    confidence_da: float
    confidence_rt: float
    n_observations_da: int
    n_observations_rt: int
    coverage: float

    def to_row(self) -> IndexRow:
        """Contract row. confidence and n_observations are the morning (closure_rt) values."""
        return IndexRow(
            day=self.day, zone=self.zone, closure_da=self.closure_da, closure_rt=self.closure_rt,
            confidence=self.confidence_rt, n_observations=self.n_observations_rt,
        )

    def to_dict(self) -> dict:
        d = self.to_row().to_dict()
        d.update(
            confidence_da=self.confidence_da, confidence_rt=self.confidence_rt,
            n_observations_da=self.n_observations_da, n_observations_rt=self.n_observations_rt,
            coverage=self.coverage,
        )
        return d


def compute_index_detail(
    institutions: list[dict], obs: list[Observation], days: list[date], zones: tuple[str, ...] = ZONES
) -> list[ZoneDay]:
    monitored = monitored_institutions(institutions, obs)
    rows = []
    for day in days:
        for zone in zones:
            da, conf_da, n_da = zone_score(monitored, obs, zone, day, cutoff_da(day))
            rt, conf_rt, n_rt = zone_score(monitored, obs, zone, day, cutoff_rt(day))
            rows.append(ZoneDay(
                day, zone, da, rt, conf_da, conf_rt, n_da, n_rt, zone_coverage(institutions, obs, zone),
            ))
    return rows


def compute_index(
    institutions: list[dict], obs: list[Observation], days: list[date], zones: tuple[str, ...] = ZONES
) -> list[IndexRow]:
    return [z.to_row() for z in compute_index_detail(institutions, obs, days, zones)]


def headline_zones(rows: list[IndexRow], institutions: list[dict], day: date) -> list[str]:
    """Zones that enter the headline: at least MIN_ZONE_INSTITUTIONS institutions in
    `institutions` (pass the monitored list) and a known load weight."""
    count: dict[str, int] = {}
    for i in institutions:
        count[i["zone"]] = count.get(i["zone"], 0) + 1
    return [
        r.zone for r in rows
        if r.day == day and count.get(r.zone, 0) >= MIN_ZONE_INSTITUTIONS and ZONE_LOAD_GW.get(r.zone)
    ]


def headline(rows: list[IndexRow], institutions: list[dict], day: date, version: str = "closure_da") -> float:
    """PJM-wide level: zone scores weighted by approximate zone load, over the zones in
    headline_zones() (single-institution zones are excluded). Pass the monitored institutions."""
    zones = set(headline_zones(rows, institutions, day))
    day_rows = [r for r in rows if r.day == day and r.zone in zones]
    total = sum(ZONE_LOAD_GW[r.zone] for r in day_rows)
    if total == 0:
        return 0.0
    return round(sum(ZONE_LOAD_GW[r.zone] * getattr(r, version) for r in day_rows) / total, 2)


def date_range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=k) for k in range((end - start).days + 1)]


def export(rows: list[ZoneDay], obs: list[Observation], out_dir: Path = OUT_DIR) -> None:
    """Files the dashboard reads, so the demo runs with the network off. index.parquet keeps the
    contract columns and adds the per-version confidence / count and the zone coverage."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([r.to_dict() for r in rows]).to_parquet(out_dir / "index.parquet", index=False)
    od = pd.DataFrame([o.to_dict() for o in obs])
    if not od.empty:
        od["known_before_da_deadline"] = [o.known_by(cutoff_da(o.day)) for o in obs]
    od.to_parquet(out_dir / "observations.parquet", index=False)


def index_doc(r: ZoneDay) -> dict:
    """Mongo document. day and zone live in the metaField so delete_many can filter on them."""
    return {**r.to_dict(), "ts": datetime.combine(r.day, time(0), ET), "meta": {"zone": r.zone, "day": r.day.isoformat()}}


def save_to_mongo(store: ObservationStore, rows: list[ZoneDay]) -> bool:
    if store.coll is None:
        return False
    db = store.coll.database
    existing = db.list_collections(filter={"name": INDEX_COLLECTION})
    options = next(iter(existing), {}).get("options", {}).get("timeseries", {})
    if options and options.get("metaField") != "meta":  # created by an earlier version; derived data
        db.drop_collection(INDEX_COLLECTION)
        options = {}
    if not options:
        db.create_collection(INDEX_COLLECTION, timeseries={"timeField": "ts", "metaField": "meta", "granularity": "hours"})
    coll = db[INDEX_COLLECTION]
    days = sorted({r.day.isoformat() for r in rows})
    coll.delete_many({"meta.day": {"$in": days}})
    coll.insert_many([index_doc(r) for r in rows])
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
    detail = compute_index_detail(institutions, obs, days)
    rows = [z.to_row() for z in detail]
    monitored = monitored_institutions(institutions, obs)
    export(detail, obs)
    saved = save_to_mongo(store, detail)
    print(f"observations from {store.backend}: {len(obs)}; index rows: {len(rows)}; mongo write: {saved}")
    print(f"wrote {OUT_DIR}/index.parquet and observations.parquet")

    unobserved = [i["institution"] for i in institutions if i not in monitored]
    print("coverage " + "  ".join(f"{z}={zone_coverage(institutions, obs, z):.0%}" for z in ZONES))
    print(f"tracked but unobserved (left out of the denominator): {unobserved}")
    df = pd.DataFrame([r.to_dict() for r in rows])
    for col in ("closure_da", "closure_rt"):
        grid = df.pivot(index="zone", columns="day", values=col).reindex(list(ZONES))
        grid.columns = [d[5:] for d in grid.columns]
        print(f"\n{col}\n{grid.round(0).astype(int).to_string()}")
        print("headline " + "  ".join(f"{d.isoformat()[5:]}={headline(rows, monitored, d, col):.0f}" for d in days))


if __name__ == "__main__":
    main()

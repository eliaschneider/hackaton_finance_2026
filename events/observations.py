"""Owner: Person B.

Closure observations: day, zone, institution, status, score, headcount, announced_at, url,
quote, confidence, source_type (plus announced_at_exact, needs_check, note).

Stored in a MongoDB time-series collection `observations` when MONGODB_URI is set; otherwise
read from events/seed_fern.json. Callers use ObservationStore.query() either way.

Mongo layout: every field the code filters or deletes on lives in the time-series metaField
`meta` (day, url, zone, institution, source_type, origin, key), because delete_many on a
time-series collection may only filter on the metaField before MongoDB 7.0. `meta.origin` tags
where a row came from ("seed" for events/seed_fern.json); reload_seed deletes by that tag only,
so rows added by a search backfill survive. `meta.key` is the natural key (day, institution,
announced_at, url); time-series collections cannot hold a unique index, so insert() enforces it.

    python -m events.observations          # validate the seed and load it into Atlas
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from contracts.schemas import MARKET_TZ, ZONES

HERE = Path(__file__).parent
SEED_PATH = HERE / "seed_fern.json"
INSTITUTIONS_PATH = HERE / "institutions.json"
COLLECTION = "observations"
ET = ZoneInfo(MARKET_TZ)
UTC = ZoneInfo("UTC")

STATUS_SCORES: dict[str, float] = {
    "closed": 1.0,
    "remote": 1.0,
    "delayed": 0.4,
    "early_dismissal": 0.3,
    "optional_telework": 0.25,
    "open": 0.0,
}
# Federal (OPM) mapping, stated here because the dashboard has no About text for it yet:
#   Office Closure + maximum telework -> remote (1.0); remote workers still draw home load.
#   Open, delayed arrival, option for unscheduled leave/telework -> delayed (0.4); the option is not
#   scored on top (optional_telework 0.25 is also defensible).
#   Open with only the option for unscheduled leave/telework -> optional_telework (0.25).
SEED_ORIGIN = "seed"
SOURCE_CONFIDENCE: dict[str, float] = {"official": 1.0, "local_news": 0.7, "aggregator": 0.4}


@dataclass(frozen=True)
class Observation:
    day: date
    zone: str
    institution: str
    status: str
    score: float
    headcount: int
    announced_at: datetime
    url: str
    quote: str
    confidence: float
    source_type: str
    announced_at_exact: bool = False
    needs_check: bool = False
    note: str = ""

    def __post_init__(self) -> None:
        if self.zone not in ZONES:
            raise ValueError(f"unknown zone {self.zone!r}")
        if self.status not in STATUS_SCORES:
            raise ValueError(f"unknown status {self.status!r}")
        if self.source_type not in SOURCE_CONFIDENCE:
            raise ValueError(f"unknown source_type {self.source_type!r}")
        if self.announced_at.tzinfo is None:
            raise ValueError("announced_at must be timezone-aware")
        if self.score != STATUS_SCORES[self.status]:
            raise ValueError(f"score {self.score} does not match status {self.status}")
        if self.confidence != SOURCE_CONFIDENCE[self.source_type]:
            raise ValueError(f"confidence {self.confidence} does not match {self.source_type}")
        if self.headcount <= 0:
            raise ValueError("headcount must be positive")
        if not self.url.startswith("http"):
            raise ValueError("url must be a link")

    @classmethod
    def from_dict(cls, d: dict) -> "Observation":
        d = dict(d)
        d.pop("_id", None)
        d.pop("ts", None)
        meta = d.pop("meta", None) or {}
        for k in ("day", "url"):  # stored in the metaField in Mongo
            if k not in d and k in meta:
                d[k] = meta[k]
        if isinstance(d["day"], str):
            d["day"] = date.fromisoformat(d["day"])
        elif isinstance(d["day"], datetime):
            d["day"] = d["day"].date()
        if isinstance(d["announced_at"], str):
            d["announced_at"] = datetime.fromisoformat(d["announced_at"])
        elif d["announced_at"].tzinfo is None:  # a client without tz_aware=True returns naive UTC
            d["announced_at"] = d["announced_at"].replace(tzinfo=UTC)
        return cls(**d)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["day"] = self.day.isoformat()
        d["announced_at"] = self.announced_at.isoformat()
        return d

    def key(self) -> str:
        """Natural key: one row per (day, institution, announcement time, url)."""
        when = self.announced_at.astimezone(UTC).isoformat()
        return f"{self.day.isoformat()}|{self.institution}|{when}|{self.url}"

    def to_mongo(self, origin: str = SEED_ORIGIN) -> dict:
        d = asdict(self)
        day, url = d.pop("day"), d.pop("url")
        d["ts"] = datetime.combine(self.day, time(0), ET)  # time field: operating day start
        d["meta"] = {
            "day": day.isoformat(),
            "url": url,
            "zone": self.zone,
            "institution": self.institution,
            "source_type": self.source_type,
            "origin": origin,
            "key": self.key(),
        }
        return d

    def known_by(self, cutoff: datetime) -> bool:
        return self.announced_at <= cutoff


def load_seed(path: Path = SEED_PATH) -> list[Observation]:
    return [Observation.from_dict(d) for d in json.loads(path.read_text())]


def load_institutions(path: Path = INSTITUTIONS_PATH) -> list[dict]:
    rows = json.loads(path.read_text())["institutions"]
    for r in rows:
        if r["zone"] not in ZONES:
            raise ValueError(f"unknown zone {r['zone']!r} for {r['institution']}")
    return rows


def filter_obs(obs: list[Observation], day: date | None = None, zone: str | None = None) -> list[Observation]:
    return [o for o in obs if (day is None or o.day == day) and (zone is None or o.zone == zone)]


class ObservationStore:
    """MongoDB when MONGODB_URI is set and reachable, else the local seed file."""

    def __init__(self, uri: str | None = None, db_name: str | None = None, use_mongo: bool = True) -> None:
        self.coll = None
        self.backend = "local"
        if use_mongo:
            from dotenv import load_dotenv

            load_dotenv()
            uri = uri or os.getenv("MONGODB_URI")
            db_name = db_name or os.getenv("MONGODB_DB", "ead")
            if uri:
                self.coll = _connect(uri, db_name)
                self.backend = "mongo" if self.coll is not None else "local"

    def query(self, day: date | None = None, zone: str | None = None) -> list[Observation]:
        if self.coll is None:
            return filter_obs(load_seed(), day, zone)
        q: dict = {}
        if day is not None:
            q["meta.day"] = day.isoformat()
        if zone is not None:
            q["meta.zone"] = zone
        return [Observation.from_dict(d) for d in self.coll.find(q).sort("announced_at", 1)]

    def insert(self, obs: list[Observation], origin: str = SEED_ORIGIN) -> int:
        """Insert rows tagged with `origin`. Rows whose key is already stored are skipped, so a
        repeated insert cannot duplicate (time-series collections have no unique index).
        Returns the number of rows written."""
        if self.coll is None:
            raise RuntimeError("no MongoDB connection; set MONGODB_URI")
        keys = [o.key() for o in obs]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate observation key in one batch")
        stored = {d["meta"]["key"] for d in self.coll.find({"meta.key": {"$in": keys}}, {"meta.key": 1})}
        fresh = [o for o in obs if o.key() not in stored]
        if fresh:
            self.coll.insert_many([o.to_mongo(origin) for o in fresh])
        return len(fresh)

    def reload_seed(self) -> int:
        """Replace the seeded rows with the current seed file. Idempotent. Deletes by the
        `meta.origin` tag, never by URL, so other origins (search backfill) are untouched and a
        seed row whose URL changed does not leave its old version behind."""
        if self.coll is None:
            raise RuntimeError("no MongoDB connection; set MONGODB_URI")
        seed = load_seed()
        self.coll.delete_many({"meta.origin": SEED_ORIGIN})
        return self.insert(seed, SEED_ORIGIN)


def _connect(uri: str, db_name: str):
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=5000, tz_aware=True)
        db = client[db_name]
        if COLLECTION not in db.list_collection_names():
            db.create_collection(
                COLLECTION,
                timeseries={"timeField": "ts", "metaField": "meta", "granularity": "hours"},
            )
        return db[COLLECTION]
    except PyMongoError as e:
        print(f"MongoDB unavailable ({type(e).__name__}); using local seed file")
        return None


def main() -> None:
    seed = load_seed()
    load_institutions()
    print(f"seed ok: {len(seed)} observations, {sum(o.needs_check for o in seed)} need a recheck")
    store = ObservationStore()
    if store.backend != "mongo":
        print("not loaded: no MongoDB connection")
        return
    n = store.reload_seed()
    print(f"loaded {n} observations into {COLLECTION}")
    for day in sorted({o.day for o in seed}):
        print(f"  {day}: {len(store.query(day=day))}")


if __name__ == "__main__":
    main()

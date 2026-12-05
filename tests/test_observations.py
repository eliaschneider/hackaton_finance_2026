from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from contracts.schemas import ZONES
from events.observations import (
    Observation,
    ObservationStore,
    filter_obs,
    load_institutions,
    load_seed,
)

ET = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")


def test_seed_validates():
    obs = load_seed()
    assert len(obs) >= 22
    assert all(o.zone in ZONES for o in obs)
    assert all(o.announced_at.tzinfo is not None for o in obs)
    assert all(o.url.startswith("http") for o in obs)


def test_seed_covers_the_storm_week():
    days = {o.day for o in load_seed()}
    assert date(2026, 1, 23) in days and date(2026, 1, 30) in days
    jan27 = {o.zone for o in load_seed() if o.day == date(2026, 1, 27) and o.score > 0}
    assert {"DOM", "PEPCO", "BGE"} <= jan27


def test_seed_institutions_are_tracked():
    tracked = {(i["zone"], i["institution"]) for i in load_institutions()}
    for o in load_seed():
        assert (o.zone, o.institution) in tracked, o.institution


def test_seed_headcounts_match_registry():
    hc = {i["institution"]: i["headcount"] for i in load_institutions()}
    assert all(o.headcount == hc[o.institution] for o in load_seed())


def test_seed_is_announced_before_the_day_ends():
    # An announcement cannot come after the day it is about. It may come on the day itself: a
    # same-day correction is legitimate data that the index ignores (cutoff 07:00), not an error.
    for o in load_seed():
        assert o.announced_at < datetime.combine(o.day + timedelta(days=1), time(0), ET), o


def test_same_day_correction_is_a_valid_observation():
    late = _obs(announced_at="2026-01-27T07:30:00-05:00", status="open", score=0.0)
    assert late.announced_at > datetime(2026, 1, 27, 7, tzinfo=ET)


def test_known_before_deadline_examples():
    # Federal offices and Philadelphia schools for Mon Jan 26 were known before 11:00 ET Sun Jan 25;
    # Fairfax schools for Tue Jan 27 were announced after 11:00 ET Mon Jan 26.
    obs = load_seed()
    sun_cutoff = datetime(2026, 1, 25, 11, tzinfo=ET)
    mon_cutoff = datetime(2026, 1, 26, 11, tzinfo=ET)
    jan26 = filter_obs(obs, day=date(2026, 1, 26))
    assert all(o.known_by(sun_cutoff) for o in jan26 if o.zone == "PECO")
    assert all(o.known_by(sun_cutoff) for o in jan26 if o.institution.startswith("Federal"))
    fcps27 = [o for o in filter_obs(obs, day=date(2026, 1, 27)) if o.institution.startswith("Fairfax")]
    assert fcps27 and not any(o.known_by(mon_cutoff) for o in fcps27)


def _obs(**kw):
    d = dict(
        day="2026-01-27", zone="PEPCO", institution="X", status="closed", score=1.0,
        headcount=10, announced_at="2026-01-26T20:00:00-05:00", url="https://x",
        quote="q", confidence=1.0, source_type="official",
    )
    d.update(kw)
    return Observation.from_dict(d)


@pytest.mark.parametrize(
    "bad",
    [
        {"zone": "PSEG"},
        {"status": "snowed_in"},
        {"announced_at": "2026-01-26T20:00:00"},
        {"score": 0.5},
        {"confidence": 0.7},
        {"url": "not a link"},
    ],
)
def test_bad_records_rejected(bad):
    with pytest.raises(ValueError):
        _obs(**bad)


def test_round_trip():
    o = _obs()
    assert Observation.from_dict(o.to_dict()) == o
    assert Observation.from_dict(o.to_mongo()) == o  # tz-aware datetimes, as with tz_aware=True


def test_round_trip_from_a_client_that_returns_naive_utc():
    # pymongo without tz_aware=True hands back naive UTC datetimes: this runs the naive branch.
    o = _obs()
    doc = o.to_mongo()
    doc["announced_at"] = doc["announced_at"].astimezone(UTC).replace(tzinfo=None)
    assert doc["announced_at"].tzinfo is None
    back = Observation.from_dict(doc)
    assert back == o and back.announced_at.utcoffset() is not None


def test_mongo_document_keeps_filter_fields_in_the_metafield():
    doc = _obs().to_mongo()
    assert "day" not in doc and "url" not in doc
    assert doc["meta"]["day"] == "2026-01-27" and doc["meta"]["url"] == "https://x"
    assert doc["meta"]["origin"] == "seed" and doc["meta"]["key"] == _obs().key()
    assert _obs().to_mongo("search")["meta"]["origin"] == "search"


class FakeColl:
    """In-memory stand-in for the time-series collection. Like MongoDB before 7.0 it rejects
    deletes that filter on anything but the metaField."""

    def __init__(self):
        self.docs, self.delete_filters = [], []

    @staticmethod
    def _get(doc, path):
        for part in path.split("."):
            doc = doc[part]
        return doc

    def _match(self, doc, q):
        for path, cond in q.items():
            try:
                v = self._get(doc, path)
            except KeyError:
                return False
            if isinstance(cond, dict):
                if v not in cond["$in"]:
                    return False
            elif v != cond:
                return False
        return True

    def insert_many(self, docs):
        self.docs.extend(docs)

    def find(self, q=None, projection=None):
        found = [d for d in self.docs if self._match(d, q or {})]
        return FakeCursor(found)

    def delete_many(self, q):
        assert all(k.startswith("meta.") for k in q), f"delete on a non-meta field: {q}"
        self.delete_filters.append(q)
        self.docs = [d for d in self.docs if not self._match(d, q)]


class FakeCursor(list):
    def sort(self, field, direction=1):
        return sorted(self, key=lambda d: d[field])


def _store():
    store = ObservationStore(use_mongo=False)
    store.coll = FakeColl()
    store.backend = "mongo"
    return store


def test_reload_seed_is_idempotent_and_deletes_by_origin_tag():
    store = _store()
    n = store.reload_seed()
    assert n == len(load_seed()) and len(store.coll.docs) == n
    assert store.reload_seed() == n and len(store.coll.docs) == n
    assert store.coll.delete_filters == [{"meta.origin": "seed"}] * 2
    assert sorted(o.key() for o in store.query()) == sorted(o.key() for o in load_seed())


def test_reload_seed_keeps_backfill_rows_even_with_the_same_url():
    store = _store()
    seed = load_seed()
    # same URL as a seed row, but a different announcement: must survive a reload
    backfill = Observation.from_dict(
        {**seed[0].to_dict(), "quote": "you.com row", "announced_at": "2026-01-22T12:00:00-05:00"}
    )
    store.insert([backfill], origin="search")
    store.reload_seed()
    store.reload_seed()
    origins = [d["meta"]["origin"] for d in store.coll.docs]
    assert origins.count("search") == 1 and origins.count("seed") == len(seed)


def test_reload_seed_drops_a_stale_seed_row_whose_url_changed():
    store = _store()
    old = Observation.from_dict({**load_seed()[0].to_dict(), "url": "https://old.example/x"})
    store.insert([old], origin="seed")  # an earlier seed that cited another URL
    store.reload_seed()
    assert "https://old.example/x" not in {d["meta"]["url"] for d in store.coll.docs}


def test_insert_enforces_the_unique_key():
    store = _store()
    o = _obs()
    assert store.insert([o]) == 1
    assert store.insert([o]) == 0  # already stored: skipped, not duplicated
    assert len(store.coll.docs) == 1
    with pytest.raises(ValueError):
        store.insert([_obs(institution="Y"), _obs(institution="Y")])


def test_query_filters_on_meta_fields():
    store = _store()
    store.reload_seed()
    rows = store.query(day=date(2026, 1, 27), zone="BGE")
    assert rows and all(r.zone == "BGE" and r.day == date(2026, 1, 27) for r in rows)


def test_observation_keys_in_the_seed_are_unique():
    keys = [o.key() for o in load_seed()]
    assert len(keys) == len(set(keys))


# --- seed provenance (rechecked against page metadata and official posts) ---------------------

def _seed(day, institution):
    return [o for o in load_seed() if o.day == date.fromisoformat(day) and o.institution == institution]


def test_exact_timestamps_are_official_only():
    for o in load_seed():
        if o.announced_at_exact:
            assert o.source_type == "official", o


def test_fox19_cincinnati_jan27_is_10_38_eastern_not_utc_labelled_eastern():
    (o,) = _seed("2026-01-27", "Cincinnati Public Schools")
    assert o.announced_at == datetime(2026, 1, 26, 15, 38, tzinfo=UTC)  # page metadata 15:38Z
    assert o.announced_at < datetime(2026, 1, 26, 11, tzinfo=ET)


@pytest.mark.parametrize("day", ["2026-01-26", "2026-01-27"])
def test_baltimore_county_cites_wmar_at_14_45_et(day):
    (o,) = _seed(day, "Baltimore County Public Schools")
    assert o.url == "https://www.wmar2news.com/local/school-closings-for-january-26-2026"
    assert o.announced_at == datetime(2026, 1, 25, 14, 45, tzinfo=ET)
    assert o.status == "closed" and not o.announced_at_exact


def test_baltimore_city_jan27_cbs_row_is_flagged_and_dated_14_14_et():
    (o,) = _seed("2026-01-27", "Baltimore City Public Schools")
    assert "cbsnews.com" in o.url and o.needs_check
    assert o.announced_at == datetime(2026, 1, 26, 14, 14, tzinfo=ET)


def test_maryland_state_rows_do_not_claim_a_time_the_memo_cannot_support():
    for o in load_seed():
        if "SPS-ALERT-265" in o.url:
            assert not o.announced_at_exact and o.day == date(2026, 1, 27)
            assert o.announced_at >= datetime(2026, 1, 27, tzinfo=ET)  # memo release date, not Jan 25/26
        if o.institution.startswith("Maryland state") and o.day == date(2026, 1, 26):
            assert "SPS-ALERT-265" not in o.url


def test_scheduled_non_instructional_days_are_noted():
    for inst in ("Montgomery County Public Schools", "DC Public Schools"):
        (o,) = _seed("2026-01-26", inst)
        assert "non-instructional" in o.note or "scheduled" in o.note, inst


def test_federal_rows_cite_opm_with_exact_official_times():
    feds = [o for o in load_seed() if o.institution.startswith("Federal")]
    assert feds and all("opm.gov" in o.url and o.announced_at_exact for o in feds)
    assert all("Mapping" in o.note for o in feds)


def test_philadelphia_headcount_is_district_run_not_charter_inclusive():
    (phl,) = [i for i in load_institutions() if i["zone"] == "PECO"]
    assert phl["headcount"] == 135000 and phl["headcount_verified"] is False


def test_every_tracked_institution_is_marked_unverified():
    assert not any(i["headcount_verified"] for i in load_institutions())


def test_local_store_query():
    store = ObservationStore(use_mongo=False)
    assert store.backend == "local"
    rows = store.query(day=date(2026, 1, 27), zone="BGE")
    assert rows and all(r.zone == "BGE" and r.day == date(2026, 1, 27) for r in rows)

from datetime import date, datetime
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


def test_announced_before_the_day():
    for o in load_seed():
        assert o.announced_at < datetime(o.day.year, o.day.month, o.day.day, 7, tzinfo=ET), o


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
    assert Observation.from_dict(o.to_mongo()) == o


def test_local_store_query():
    store = ObservationStore(use_mongo=False)
    assert store.backend == "local"
    rows = store.query(day=date(2026, 1, 27), zone="BGE")
    assert rows and all(r.zone == "BGE" and r.day == date(2026, 1, 27) for r in rows)

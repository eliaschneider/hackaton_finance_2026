import itertools
from datetime import date

import pytest

from contracts.schemas import IndexRow
from events.index import (
    INDEX_COLLECTION,
    compute_index,
    compute_index_detail,
    cutoff_da,
    cutoff_rt,
    headline,
    headline_zones,
    index_doc,
    latest_status,
    monitored_institutions,
    save_to_mongo,
    zone_coverage,
    zone_score,
)
from events.observations import Observation, load_institutions, load_seed

D = date(2026, 1, 27)
INST = [
    {"zone": "PEPCO", "institution": "A", "headcount": 100},
    {"zone": "PEPCO", "institution": "B", "headcount": 300},
    {"zone": "PEPCO", "institution": "C", "headcount": 600},
    {"zone": "BGE", "institution": "Z", "headcount": 1000},
]


def obs(inst, status, announced, zone="PEPCO", day="2026-01-27", source="official", url="https://x", quote="q"):
    score = {"closed": 1.0, "remote": 1.0, "delayed": 0.4, "early_dismissal": 0.3,
             "optional_telework": 0.25, "open": 0.0}[status]
    conf = {"official": 1.0, "local_news": 0.7, "aggregator": 0.4}[source]
    return Observation.from_dict(dict(
        day=day, zone=zone, institution=inst, status=status, score=score, headcount=1,
        announced_at=announced, url=url, quote=quote, confidence=conf, source_type=source,
    ))


def test_cutoffs():
    assert cutoff_da(D).isoformat() == "2026-01-26T11:00:00-05:00"
    assert cutoff_rt(D).isoformat() == "2026-01-27T07:00:00-05:00"


def test_hand_computed_score():
    o = [
        obs("A", "closed", "2026-01-26T09:00:00-05:00"),
        obs("B", "delayed", "2026-01-26T09:00:00-05:00", source="local_news"),
    ]  # C has no observation: counts as open
    score, conf, n = zone_score(INST, o, "PEPCO", D, cutoff_rt(D))
    # 100 * (100*1.0 + 300*0.4 + 600*0) / 1000 = 22.0
    assert score == pytest.approx(22.0)
    # confidence over observed headcount: (100*1.0 + 300*0.7) / 400
    assert conf == pytest.approx(0.775)
    assert n == 2


def test_da_excludes_late_announcements():
    o = [
        obs("A", "closed", "2026-01-26T10:59:00-05:00"),
        obs("C", "closed", "2026-01-26T11:01:00-05:00"),
    ]
    da, _, n_da = zone_score(INST, o, "PEPCO", D, cutoff_da(D))
    rt, _, n_rt = zone_score(INST, o, "PEPCO", D, cutoff_rt(D))
    assert da == pytest.approx(10.0) and n_da == 1
    assert rt == pytest.approx(70.0) and n_rt == 2


def test_rt_excludes_after_7am():
    o = [obs("C", "closed", "2026-01-27T07:30:00-05:00")]
    rt, _, n = zone_score(INST, o, "PEPCO", D, cutoff_rt(D))
    assert rt == 0.0 and n == 0


def test_latest_announcement_before_cutoff_wins():
    o = [
        obs("C", "delayed", "2026-01-26T18:00:00-05:00"),
        obs("C", "closed", "2026-01-27T05:00:00-05:00"),
        obs("C", "open", "2026-01-27T09:00:00-05:00"),  # after the cutoff, ignored
    ]
    rt, _, n = zone_score(INST, o, "PEPCO", D, cutoff_rt(D))
    assert rt == pytest.approx(60.0)
    assert n == 1  # one institution counted once


def test_other_days_and_zones_ignored():
    o = [
        obs("A", "closed", "2026-01-25T09:00:00-05:00", day="2026-01-26"),
        obs("Z", "closed", "2026-01-26T09:00:00-05:00", zone="BGE"),
    ]
    assert zone_score(INST, o, "PEPCO", D, cutoff_rt(D))[0] == 0.0


def test_unobserved_institutions_are_left_out_of_the_denominator():
    # C (600 of 1000) has no observation at all: it is not tracked as "open", it is not monitored.
    o = [
        obs("A", "closed", "2026-01-26T09:00:00-05:00"),
        obs("B", "closed", "2026-01-26T09:00:00-05:00"),
    ]
    assert [i["institution"] for i in monitored_institutions(INST, o)] == ["A", "B"]
    rows = compute_index_detail(INST, o, [D], zones=("PEPCO",))
    assert rows[0].closure_rt == pytest.approx(100.0)  # was 40.0 with C counted as open
    assert zone_coverage(INST, o, "PEPCO") == pytest.approx(0.4)
    assert rows[0].coverage == pytest.approx(0.4)


def test_monitored_institution_without_a_timely_announcement_counts_as_open():
    # C is monitored (it has a row for another day) but announced nothing for D by the cutoff.
    o = [
        obs("A", "closed", "2026-01-26T09:00:00-05:00"),
        obs("C", "closed", "2026-01-25T09:00:00-05:00", day="2026-01-26"),
    ]
    rows = compute_index_detail(INST, o, [D], zones=("PEPCO",))
    assert rows[0].closure_rt == pytest.approx(100 * 100 / 700, abs=0.01)  # A and C monitored; B is not


def test_zone_without_observations_scores_zero_with_zero_coverage():
    rows = compute_index_detail(INST, [], [D], zones=("PEPCO",))
    assert rows[0].closure_da == 0.0 and rows[0].coverage == 0.0


def test_latest_status_ties_do_not_depend_on_input_order():
    t = "2026-01-26T12:00:00-05:00"
    cands = [
        obs("C", "open", t, source="local_news", url="https://a"),
        obs("C", "closed", t, source="official", url="https://b"),
        obs("C", "delayed", t, source="local_news", url="https://c"),
        obs("C", "closed", t, source="local_news", url="https://d"),
    ]
    winners = {
        latest_status(list(p), "PEPCO", D, cutoff_rt(D))["C"].url for p in itertools.permutations(cands)
    }
    assert winners == {"https://b"}  # the official source wins the tie


def test_latest_status_exact_duplicates_are_harmless():
    t = "2026-01-26T12:00:00-05:00"
    a, b = obs("C", "closed", t), obs("C", "closed", t)
    assert latest_status([a, b], "PEPCO", D, cutoff_rt(D))["C"] == a


def test_confidence_and_count_are_kept_per_version():
    o = [
        obs("A", "closed", "2026-01-26T10:00:00-05:00", source="official"),  # before the DA deadline
        obs("B", "closed", "2026-01-26T18:00:00-05:00", source="aggregator"),  # between deadline and 7 AM
    ]
    r = compute_index_detail(INST, o, [D], zones=("PEPCO",))[0]
    assert (r.n_observations_da, r.n_observations_rt) == (1, 2)
    assert r.confidence_da == pytest.approx(1.0)
    assert r.confidence_rt == pytest.approx((100 * 1.0 + 300 * 0.4) / 400)
    # the contract row carries the morning values, and the day-ahead ones are not mixed in
    row = r.to_row()
    assert (row.confidence, row.n_observations) == (r.confidence_rt, r.n_observations_rt)
    assert r.to_dict()["confidence_da"] == pytest.approx(1.0)


def test_compute_index_rows_and_headline_weights_by_load():
    inst = [
        {"zone": "PEPCO", "institution": "A", "headcount": 100},
        {"zone": "PEPCO", "institution": "B", "headcount": 100},
        {"zone": "BGE", "institution": "Y", "headcount": 1000},
        {"zone": "BGE", "institution": "Z", "headcount": 1},
        {"zone": "PECO", "institution": "P", "headcount": 5000},  # single institution zone
    ]
    o = [
        obs("A", "closed", "2026-01-26T09:00:00-05:00"),
        obs("B", "closed", "2026-01-26T09:00:00-05:00"),
        obs("Y", "open", "2026-01-26T09:00:00-05:00", zone="BGE"),
        obs("Z", "open", "2026-01-26T09:00:00-05:00", zone="BGE"),
        obs("P", "closed", "2026-01-26T09:00:00-05:00", zone="PECO"),
    ]
    rows = compute_index(inst, o, [D], zones=("PEPCO", "BGE", "PECO"))
    assert all(isinstance(r, IndexRow) for r in rows)
    by = {r.zone: r for r in rows}
    assert by["PEPCO"].closure_da == 100.0 and by["BGE"].closure_da == 0.0 and by["PECO"].closure_da == 100.0
    mon = monitored_institutions(inst, o)
    assert headline_zones(rows, mon, D) == ["PEPCO", "BGE"]  # PECO has one institution: excluded
    # load-weighted mean (PEPCO 6.0 GW, BGE 6.5 GW), not headcount-weighted and not PECO's 5000
    assert headline(rows, mon, D, "closure_da") == pytest.approx(100 * 6.0 / 12.5, abs=0.01)


def test_headline_is_zero_when_no_zone_qualifies():
    rows = compute_index(INST, [obs("Z", "closed", "2026-01-26T09:00:00-05:00", zone="BGE")], [D], zones=("BGE",))
    assert headline(rows, monitored_institutions(INST, []), D) == 0.0


def test_no_observations_gives_zero_confidence():
    rows = compute_index(INST, [], [D], zones=("PEPCO",))
    assert rows[0].closure_rt == 0.0 and rows[0].confidence == 0.0 and rows[0].n_observations == 0


class FakeColl:
    """Records Mongo calls so we can check that deletes only filter on the metaField."""

    def __init__(self):
        self.deletes, self.inserted = [], []

    def delete_many(self, q):
        self.deletes.append(q)

    def insert_many(self, docs):
        self.inserted.extend(docs)


class FakeDb:
    def __init__(self, options=None):
        self.coll = FakeColl()
        self.options, self.created, self.dropped = options, [], []

    def list_collections(self, filter=None):
        return [{"name": INDEX_COLLECTION, "options": {"timeseries": self.options}}] if self.options else []

    def create_collection(self, name, **kw):
        self.created.append((name, kw))
        self.options = kw["timeseries"]

    def drop_collection(self, name):
        self.dropped.append(name)

    def __getitem__(self, name):
        return self.coll


class FakeStore:
    def __init__(self, db):
        self.coll = type("C", (), {"database": db})()


def _detail():
    o = [obs("Z", "closed", "2026-01-26T09:00:00-05:00", zone="BGE")]
    return compute_index_detail(INST, o, [D], zones=("BGE",))


def test_index_documents_keep_day_and_zone_in_the_metafield():
    doc = index_doc(_detail()[0])
    assert doc["meta"] == {"zone": "BGE", "day": "2026-01-27"}
    assert doc["ts"].tzinfo is not None


def test_save_to_mongo_deletes_only_on_metafield_and_migrates_old_collections():
    db = FakeDb(options={"timeField": "ts", "metaField": "zone"})  # created by the earlier version
    assert save_to_mongo(FakeStore(db), _detail())
    assert db.dropped == [INDEX_COLLECTION]
    assert db.created[0][1]["timeseries"]["metaField"] == "meta"
    assert db.coll.deletes == [{"meta.day": {"$in": ["2026-01-27"]}}]
    assert len(db.coll.inserted) == 1


def test_save_to_mongo_keeps_a_current_collection():
    db = FakeDb(options={"timeField": "ts", "metaField": "meta"})
    save_to_mongo(FakeStore(db), _detail())
    assert db.dropped == [] and db.created == []


# --- Winter Storm Fern, real seed -------------------------------------------------------------

JAN26 = date(2026, 1, 26)


@pytest.fixture(scope="module")
def fern():
    inst, seed = load_institutions(), load_seed()
    rows = {(r.day, r.zone): r for r in compute_index_detail(inst, seed, [JAN26, D])}
    return inst, seed, rows


@pytest.mark.parametrize("day", [JAN26, D])
@pytest.mark.parametrize("zone", ["BGE", "DOM", "PEPCO"])
def test_acceptance_criterion_4_closure_rt_at_least_50(fern, day, zone):
    assert fern[2][(day, zone)].closure_rt >= 50


def test_bge_jan26_morning_score_is_full(fern):
    # City schools, County schools and state offices were all closed and known by 07:00 on Jan 26.
    assert fern[2][(JAN26, "BGE")].closure_rt == pytest.approx(100.0)


def test_bge_jan27_day_ahead_counts_baltimore_county(fern):
    # WMAR (14:45 ET Jan 25) announced the County closure for Jan 26 and 27; City came later.
    assert fern[2][(D, "BGE")].closure_da == pytest.approx(100 * 130000 / 245000, abs=0.01)


def test_deok_jan27_day_ahead_is_full_with_the_true_eastern_time(fern):
    # Fox19 published 15:38Z = 10:38 ET on Jan 26, before the 11:00 deadline (it was stored as 15:38 ET).
    assert fern[2][(D, "DEOK")].closure_da == 100.0


def test_philadelphia_jan26_was_known_before_the_day_ahead_deadline(fern):
    assert fern[2][(JAN26, "PECO")].closure_da == 100.0


def _fairfax_jan27(seed):
    return [o for o in seed if o.day == D and o.institution == "Fairfax County Public Schools"]


def test_fairfax_jan27_is_between_the_two_deadlines(fern):
    (ffx,) = _fairfax_jan27(fern[1])
    assert cutoff_da(D) < ffx.announced_at <= cutoff_rt(D)


def test_dom_jan27_day_ahead_gap_is_fairfax_and_the_other_late_announcements(fern):
    inst, seed, rows = fern
    others = [o for o in seed if o not in _fairfax_jan27(seed)]
    without = {(r.day, r.zone): r for r in compute_index_detail(inst, others, [D])}
    dom_tracked = sum(i["headcount"] for i in monitored_institutions(inst, seed) if i["zone"] == "DOM")
    gap = rows[(D, "DOM")].closure_rt - without[(D, "DOM")].closure_rt
    assert gap == pytest.approx(100 * 206000 / dom_tracked, abs=0.01)  # exactly Fairfax's share
    assert rows[(D, "DOM")].closure_da == without[(D, "DOM")].closure_da  # Fairfax is invisible day-ahead


def test_dom_closure_da_depends_on_fairfax_timing(fern):
    """The DOM day-ahead score moves with Fairfax's announcement time. This is the check that
    can fail: if Fairfax were announced before the deadline, closure_da would jump."""
    inst, seed, rows = fern
    (ffx,) = _fairfax_jan27(seed)
    early = Observation.from_dict({**ffx.to_dict(), "announced_at": "2026-01-26T09:00:00-05:00"})
    moved = [early if o is ffx else o for o in seed]
    r = {(x.day, x.zone): x for x in compute_index_detail(inst, moved, [D])}[(D, "DOM")]
    assert r.closure_da > rows[(D, "DOM")].closure_da
    assert r.closure_da == pytest.approx(rows[(D, "DOM")].closure_da + 100 * 206000 / 552000, abs=0.01)
    assert rows[(D, "DOM")].closure_da < rows[(D, "DOM")].closure_rt


def test_unobserved_virginia_state_offices_do_not_cap_dom(fern):
    inst, seed, _ = fern
    names = {i["institution"] for i in monitored_institutions(inst, seed)}
    assert "Virginia state offices (Northern Virginia share)" not in names
    assert zone_coverage(inst, seed, "DOM") < 1.0
    assert zone_coverage(inst, seed, "PEPCO") == 1.0

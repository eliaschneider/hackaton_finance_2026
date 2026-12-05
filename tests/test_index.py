from datetime import date

import pytest

from contracts.schemas import IndexRow
from events.index import (
    compute_index,
    cutoff_da,
    cutoff_rt,
    headline,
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


def obs(inst, status, announced, zone="PEPCO", day="2026-01-27", source="official"):
    score = {"closed": 1.0, "remote": 1.0, "delayed": 0.4, "early_dismissal": 0.3,
             "optional_telework": 0.25, "open": 0.0}[status]
    conf = {"official": 1.0, "local_news": 0.7, "aggregator": 0.4}[source]
    return Observation.from_dict(dict(
        day=day, zone=zone, institution=inst, status=status, score=score, headcount=1,
        announced_at=announced, url="https://x", quote="q", confidence=conf, source_type=source,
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


def test_compute_index_rows_and_headline():
    o = [obs("Z", "closed", "2026-01-26T09:00:00-05:00", zone="BGE")]
    rows = compute_index(INST, o, [D], zones=("PEPCO", "BGE"))
    assert all(isinstance(r, IndexRow) for r in rows)
    by = {r.zone: r for r in rows}
    assert by["BGE"].closure_da == 100.0 and by["PEPCO"].closure_da == 0.0
    # headcount-weighted mean of zones: (1000*0 + 1000*100) / 2000
    assert headline(rows, INST, D, "closure_da") == pytest.approx(50.0)


def test_no_observations_gives_zero_confidence():
    rows = compute_index(INST, [], [D], zones=("PEPCO",))
    assert rows[0].closure_rt == 0.0 and rows[0].confidence == 0.0 and rows[0].n_observations == 0


def test_seed_fern_week():
    rows = compute_index(load_institutions(), load_seed(), [date(2026, 1, 26), D])
    by = {(r.day, r.zone): r for r in rows}
    for z in ("PEPCO", "DOM", "BGE"):
        assert by[(D, z)].closure_rt >= 50, z
    # Philadelphia schools for Mon Jan 26 were known before the day-ahead deadline
    assert by[(date(2026, 1, 26), "PECO")].closure_da == 100.0
    # Fairfax for Jan 27 came after the deadline, so DOM's day-ahead score is below its morning score
    assert by[(D, "DOM")].closure_da < by[(D, "DOM")].closure_rt

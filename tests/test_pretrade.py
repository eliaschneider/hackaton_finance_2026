"""Leakage rules of the You.com pre-trade signal (events/pretrade.py)."""

from datetime import date, datetime

from events.pretrade import keep, load
from events.search import Hit

D = date(2026, 1, 27)  # deadline 11:00 ET Jan 26


def hit(page_age, title="PJM Issues Cold Weather Alert", url="https://insidelines.pjm.com/x"):
    return Hit(url=url, title=title, text="cold weather alert for the RTO", page_age=page_age)


def test_deadline_is_11am_et_the_day_before():
    assert keep(hit("2026-01-26T10:59:00-05:00"), D)["event"] == "Cold weather alert"
    assert keep(hit("2026-01-26T11:00:00-05:00"), D) is None
    assert keep(hit("2026-01-26T16:30:00Z"), D) is None  # 11:30 ET


def test_undated_old_offdomain_and_misdated_hits_are_dropped():
    assert keep(hit(""), D) is None
    assert keep(hit("2022-05-16T09:00:00"), D) is None  # older than D-7: freshness filter is loose
    assert keep(hit("2026-01-25", url="https://example.com/pjm"), D) is None
    assert keep(hit("2026-01-22", title="Jan. 27 PJM Cold Weather Operations Update"), D) is None
    assert keep(hit("2026-01-22", title="Jan. 21 PJM Cold Weather Operations Update"), D) is not None


def test_committed_signals_respect_the_deadline():
    for r in load()["signals"]:
        assert datetime.fromisoformat(r["announced_at"]) < datetime.fromisoformat(r["deadline"])

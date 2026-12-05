"""Person B: dashboard smoke test on the demo week, plus an approval click."""

from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from app import data, demo_week

DASH = str(Path(__file__).resolve().parent.parent / "app" / "dashboard.py")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("APPROVAL_DIR", str(tmp_path / "approvals"))
    monkeypatch.setenv("REPLAY_DIR", str(tmp_path / "no-replay"))
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "no-index"))


def test_demo_week_has_every_table_and_story():
    t = demo_week.build()
    for name in data.REPLAY_TABLES + data.OPTIONAL_TABLES + data.INDEX_TABLES:
        assert name in t
    verdicts = set(t["decisions"]["verdict"])
    assert {"RESIZE", "BLOCK", "ESCALATE"} <= verdicts
    assert len(t["forecasts"]) == 8 * 24


def test_load_reads_written_files(tmp_path, monkeypatch):
    demo_week.write(tmp_path / "w")
    monkeypatch.setenv("REPLAY_DIR", str(tmp_path / "w" / "replay"))
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "w" / "index"))
    t = data.load()
    assert t.source == "replay" and t.index_source == "index" and not t.notes
    assert data.days(t)[0] == date(2026, 1, 23)


def test_dashboard_renders_and_approves():
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception, at.exception
    assert any("Simulated" in m.label for m in at.metric)
    ok = [b for b in at.button if b.key and b.key.startswith("ok-")]
    assert ok, "demo day Jan 27 should have an escalation waiting"
    n = len(ok)
    ok[0].click().run()
    assert not at.exception, at.exception
    import approval
    assert approval.read_decisions()[0].approver == "dashboard"
    assert len([b for b in at.button if b.key and b.key.startswith("ok-")]) == n - 1


def test_every_day_renders():
    at = AppTest.from_file(DASH, default_timeout=60).run()
    for d in demo_week.days():
        at.select_slider[0].set_value(d).run()
        assert not at.exception, (d, at.exception)

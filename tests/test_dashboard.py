"""Person B: dashboard on the demo week and on real replay output, plus the approval card."""

import os
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from app import data, demo_week
from contracts.schemas import Decision, Order, Verdict, load_fixture

ROOT = Path(__file__).resolve().parent.parent
DASH = str(ROOT / "app" / "dashboard.py")
REAL_REPLAY = ROOT / "out" / "replay"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("APPROVAL_DIR", str(tmp_path / "approvals"))
    monkeypatch.setenv("REPLAY_DIR", str(tmp_path / "no-replay"))
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "no-index"))
    for k in ("DEMO", "APPROVE_PASSWORD", "READ_ONLY"):
        monkeypatch.delenv(k, raising=False)
    # Never reach the real Oasis from tests. Empty (not unset) so load_dotenv cannot refill them.
    for k in ("OASIS_API_KEY", "OASIS_ROOM_ID", "APPROVAL_BACKEND"):
        monkeypatch.setenv(k, "")


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setenv("DEMO", "1")


def _ok_buttons(at):
    return [b for b in at.button if b.key and b.key.startswith("ok-")]


# --- demo week -------------------------------------------------------------------------------

def test_demo_week_decisions_come_from_the_real_governor():
    t = demo_week.build()
    for name in data.REPLAY_TABLES + data.OPTIONAL_TABLES + data.INDEX_TABLES:
        assert name in t
    d = t["decisions"]
    assert set(d["verdict"]) <= {v.value for v in Verdict}
    assert {"BLOCK", "ESCALATE"} <= set(d["verdict"])
    assert set(d["approver"]) == {"governor"}
    assert len(t["forecasts"]) == 8 * 24


def test_dashboard_renders_and_approves(demo):
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception, at.exception
    assert any("Simulated" in m.label or "simulated" in m.label for m in at.metric)
    assert any("DEMO DATA" in e.value for e in at.error)
    ok = _ok_buttons(at)
    assert ok, "demo day Jan 27 should have an escalation waiting"
    n = len(ok)
    ok[0].click().run()
    assert not at.exception, at.exception
    import approval
    assert approval.read_decisions()[0].approver == "dashboard"
    assert len(_ok_buttons(at)) == n - 1


def test_every_day_renders(demo):
    at = AppTest.from_file(DASH, default_timeout=60).run()
    for d in demo_week.days():
        at.select_slider[0].set_value(d).run()
        assert not at.exception, (d, at.exception)


# --- loading: fail loudly, no silent fake data ----------------------------------------------

def test_missing_replay_is_an_error_not_a_demo():
    with pytest.raises(data.MissingTables, match="forecasts.parquet"):
        data.load()
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception
    assert any("incomplete" in e.value for e in at.error)
    assert not at.metric


def test_one_missing_table_is_named(tmp_path, monkeypatch):
    demo_week.write(tmp_path / "w")
    (tmp_path / "w" / "replay" / "tiers.parquet").unlink()
    monkeypatch.setenv("REPLAY_DIR", str(tmp_path / "w" / "replay"))
    with pytest.raises(data.MissingTables) as e:
        data.load()
    assert "tiers.parquet" in str(e.value) and "forecasts" not in str(e.value)


def test_load_reads_written_files(tmp_path, monkeypatch):
    demo_week.write(tmp_path / "w")
    monkeypatch.setenv("REPLAY_DIR", str(tmp_path / "w" / "replay"))
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "w" / "index"))
    t = data.load()
    assert t.source == "replay" and t.index_source == "index" and not t.notes
    assert data.days(t)[0] == date(2026, 1, 23)


def test_index_from_seed_says_so(tmp_path, monkeypatch):
    demo_week.write(tmp_path / "w")
    monkeypatch.setenv("REPLAY_DIR", str(tmp_path / "w" / "replay"))
    t = data.load()
    assert t.index_source == "seed" and any("local seed" in n for n in t.notes)


def test_empty_decisions_table_keeps_columns(tmp_path, monkeypatch):
    demo_week.write(tmp_path / "w")
    rd = tmp_path / "w" / "replay"
    pd.DataFrame().to_parquet(rd / "decisions.parquet")
    pd.DataFrame().to_parquet(rd / "orders.parquet")
    monkeypatch.setenv("REPLAY_DIR", str(rd))
    t = data.load()
    assert "order_id" in t.replay["decisions"].columns
    assert data.day_decisions(t, date(2026, 1, 27)).empty
    assert data.decision_log(t, date(2026, 1, 27)).empty


def test_signature_changes_when_a_file_changes(tmp_path, monkeypatch):
    demo_week.write(tmp_path / "w")
    rd = tmp_path / "w" / "replay"
    monkeypatch.setenv("REPLAY_DIR", str(rd))
    before = data.files_signature()
    f = rd / "pnl.parquet"
    os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 10**9))
    assert data.files_signature() != before


# --- event tile agrees with the governor -----------------------------------------------------

@pytest.mark.skipif(not (REAL_REPLAY / "decisions.parquet").exists(), reason="no committed replay output")
def test_event_view_matches_real_decisions(tmp_path, monkeypatch):
    monkeypatch.setenv("REPLAY_DIR", str(REAL_REPLAY))
    t = data.load()
    for day in demo_week.days():
        dec = data.day_decisions(t, day)
        if dec.empty:
            continue
        ev = data.event_view(t, day)
        flagged = any("EVENT_REGIME" in list(cs) for cs in dec["reason_codes"])
        assert ev["regime"] == flagged, day
        rule = ev["headline"] >= ev["headline_min"] or ev["top"] >= ev["zone_min"]
        assert rule == flagged, (day, ev)  # same rule and same inputs as replay


def test_applied_limits_keep_tier_0():
    t = data.Tables(
        replay={"decisions": pd.DataFrame({"order_id": ["a", "b"], "tier": [0, 1], "tier_limit_mw": [0.0, 5.0]}),
                "orders": pd.DataFrame({"id": ["a", "b"], "day": [date(2026, 1, 27), date(2026, 1, 28)]})},
        index=pd.DataFrame(), observations=pd.DataFrame(), source="replay", index_source="index")
    lim = data.applied_limits(t)
    assert lim[date(2026, 1, 27)] == 0.0 and lim[date(2026, 1, 28)] == 5.0


# --- approval card ---------------------------------------------------------------------------

def _live_request(day: date):
    from approval import fallback

    o = Order(id=f"{day.isoformat()}-H19-INC", day=day, hour=19, direction="INC", mw=40.0,
              location="WESTERN HUB", reason="live", model_id="lgbm-v1")
    d = Decision(order_id=o.id, verdict="ESCALATE", approved_mw=0.0, reason_codes=["TIER_CAP"], tier=1,
                 tier_limit_mw=5.0, index_level=0.0, approver="governor",
                 decided_at=datetime.fromisoformat("2026-01-25T10:50:00-05:00"))
    fallback.submit(o, d)
    return o.id


def test_pending_requests_show_only_on_their_day(demo):
    oid = _live_request(date(2026, 1, 25))
    at = AppTest.from_file(DASH, default_timeout=60).run()  # opens on Jan 27
    assert f"ok-{oid}" not in {b.key for b in at.button}
    at.select_slider[0].set_value(date(2026, 1, 25)).run()
    assert f"ok-{oid}" in {b.key for b in at.button}


def test_password_gates_approval(demo, monkeypatch):
    monkeypatch.setenv("APPROVE_PASSWORD", "s3cret")
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert _ok_buttons(at) and all(b.disabled for b in _ok_buttons(at))
    at.text_input(key="approver-pw").input("wrong").run()
    assert all(b.disabled for b in _ok_buttons(at))
    at.text_input(key="approver-pw").input("s3cret").run()
    assert not any(b.disabled for b in _ok_buttons(at))


def test_read_only_disables_approval(demo, monkeypatch):
    monkeypatch.setenv("READ_ONLY", "1")
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert _ok_buttons(at) and all(b.disabled for b in _ok_buttons(at))


def test_index_export_with_extra_columns(tmp_path, monkeypatch):
    # events.index exports more than the IndexRow contract (coverage, per-version confidence);
    # the dashboard must read it the way replay does, by contract fields only.
    demo_week.write(tmp_path / "w")
    idx_dir = tmp_path / "w" / "index"
    df = pd.read_parquet(idx_dir / "index.parquet")
    df["coverage"], df["confidence_da"], df["n_observations_rt"] = 1.0, 0.5, 3
    df.to_parquet(idx_dir / "index.parquet", index=False)
    monkeypatch.setenv("REPLAY_DIR", str(tmp_path / "w" / "replay"))
    monkeypatch.setenv("INDEX_DIR", str(idx_dir))
    t = data.load()
    ev = data.event_view(t, date(2026, 1, 27))
    assert 0 <= ev["headline"] <= 100
    demo_week.event_levels(df)


def test_miss_explanation_shows_under_the_chart_on_storm_days(demo):
    # The cached You.com Research answers (events/miss_explanations.json) belong to the forecast
    # miss, not to escalations: they must show on Jan 27 whether or not an order is waiting.
    from events.explain import explanation_for

    if not explanation_for(date(2026, 1, 27)):
        pytest.skip("no cached explanation for Jan 27")
    at = AppTest.from_file(DASH, default_timeout=60).run()  # opens on Jan 27, outcome hidden (U4)
    assert not any("forecast miss" in e.label for e in at.expander)
    at.toggle(key="reveal").set_value(True).run()
    assert any("forecast miss" in e.label for e in at.expander)


# --- authority timeline, paper record, story buttons, About and Walkthrough tabs --------------------

@pytest.mark.skipif(not (REAL_REPLAY / "tiers.parquet").exists(), reason="no committed replay output")
def test_authority_story_on_real_replay(monkeypatch):
    monkeypatch.setenv("REPLAY_DIR", str(REAL_REPLAY))
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs] == ["Overview", "Desk", "Models", "Approvals", "Walkthrough", "About", "Sponsor tools"]
    assert any("Seven weeks on one timeline" in m.value for m in at.markdown)
    assert any("How the sponsor tools are used" in m.value for m in at.markdown)
    earned = [b for b in at.button if b.key == "story-2026-01-20"]
    assert earned and "Authority earned" in earned[0].label
    earned[0].click().run()
    assert not at.exception, at.exception
    assert at.select_slider[0].value == date(2026, 1, 20)
    labels = {m.label: m for m in at.metric}
    assert labels["Paper trades"].value == "13" and "met" in labels["Paper trades"].delta
    assert "Simulated profit per MW" in labels
    assert any("Promoted to Tier 1" in m.value for m in at.markdown)


def test_demo_week_without_paper_fields_still_renders(demo):
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception, at.exception
    assert [b.key for b in at.button if b.key and b.key.startswith("story-")] == [
        "story-2026-01-25", "story-2026-01-27", "story-2026-01-30"]
    [b for b in at.button if b.key == "day-next"][0].click().run()  # from Jan 27 to Jan 28
    assert at.select_slider[0].value == date(2026, 1, 28)
    [b for b in at.button if b.key == "story-2026-01-27"][0].click().run()  # stop 3 hides the outcome
    assert at.select_slider[0].value == date(2026, 1, 27) and at.toggle[0].value is False
    assert any(m.value == "Hidden until reveal" for m in at.metric)


def test_committed_index_is_used_not_the_seed_fallback(monkeypatch):
    # out/index/ is part of the committed demo snapshot, so a fresh clone (and the Archil-hosted
    # copy) reads the exported index and shows no "computed from the local seed" note.
    idx = ROOT / "out" / "index"
    assert (idx / "index.parquet").exists() and (idx / "observations.parquet").exists()
    monkeypatch.setenv("REPLAY_DIR", str(REAL_REPLAY))
    monkeypatch.setenv("INDEX_DIR", str(idx))
    t = data.load()
    assert t.index_source == "index" and not any("local seed" in n for n in t.notes)
    days = set(map(str, t.index["day"]))
    assert {"2026-01-22", "2026-01-27", "2026-01-30"} <= days


@pytest.mark.skipif(not (REAL_REPLAY / "tiers.parquet").exists(), reason="no committed replay output")
def test_example_request_and_money_summary_on_real_replay(monkeypatch):
    monkeypatch.setenv("REPLAY_DIR", str(REAL_REPLAY))
    at = AppTest.from_file(DASH, default_timeout=60).run()
    at.select_slider[0].set_value(date(2026, 1, 30)).run()
    assert any("End of the replay: the agent made $" in m.value for m in at.markdown)
    at.select_slider[0].set_value(date(2026, 1, 25)).run()
    [b for b in at.button if b.key == "ex-show-2026-01-25"][0].click().run()
    assert any("EXAMPLE, not part of the replay" in m.value for m in at.markdown)
    [b for b in at.button if b.key == "ex-ok-2026-01-25"][0].click().run()
    assert not at.exception, at.exception
    assert any("Approved by a person" in m.value for m in at.markdown)
    import approval
    assert approval.read_decisions() == []  # the example is never written to the approval log
    at.select_slider[0].set_value(date(2026, 1, 27)).run()  # Tier 0 that day: no example offered
    assert not [b for b in at.button if b.key and b.key.startswith("ex-")]


@pytest.mark.skipif(not (REAL_REPLAY / "weather_daily.parquet").exists(), reason="no committed weather table")
def test_weather_strip_on_real_replay(monkeypatch):
    monkeypatch.setenv("REPLAY_DIR", str(REAL_REPLAY))
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception, at.exception
    assert any("Weather over the same days" in m.value for m in at.markdown)


def test_approvals_tab_shows_the_audit_record(demo):
    import approval
    from approval import audit

    approval.answer_now(Order.from_dict(load_fixture("orders")[2].to_dict()),
                        Decision.from_dict(load_fixture("decisions")[2].to_dict()), approve=True)
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception, at.exception
    labels = {m.label: m.value for m in at.metric}
    assert labels.get("Record integrity") == "Intact"
    assert labels.get("Approved") == "1"
    assert audit.verify(audit.read())[0]


def test_models_tab_shows_the_archil_comparison(demo, monkeypatch):
    monkeypatch.setenv("ARCHIL_DIR", str(ROOT / "out" / "archil"))
    c = data.comparison()
    if c is None:
        pytest.skip("no committed comparison record")
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception, at.exception
    verdicts = [s.value for s in list(at.success) + list(at.warning)]
    expected = "stays in charge" if c["verdict"]["status"] == "champion kept" else "takes over"
    assert any(expected in v for v in verdicts)
    tables = [df.value for df in at.dataframe]
    assert any("Archil fork" in t.columns and len(t) == len(c["models"]) for t in tables)
    assert any("Challenger better" in t.columns for t in tables)


def test_models_tab_without_a_record(demo, tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHIL_DIR", str(tmp_path / "none"))
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception, at.exception
    assert any("No model comparison yet" in m.value for m in at.markdown)


def test_closures_grid_zones_by_days_with_version_switch(demo):
    at = AppTest.from_file(DASH, default_timeout=60).run()
    at.radio(key="view").set_value("Closures").run()
    assert not at.exception, at.exception
    switch = at.radio(key="grid-version")
    assert len(switch.options) == 2 and "Day-ahead" in switch.value
    switch.set_value(switch.options[1]).run()
    assert not at.exception, at.exception
    tables = [df.value for df in at.dataframe if "deadline" in df.value.columns]
    assert tables and all(v.startswith(("✅", "⏰")) for v in tables[0]["deadline"])


def test_each_day_opens_with_the_outcome_hidden(demo):
    # U4: actual load stays hidden until "Reveal outcome"; moving to another day hides it again.
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert at.toggle(key="reveal").value is False
    at.toggle(key="reveal").set_value(True).run()
    [b for b in at.button if b.key == "day-next"][0].click().run()
    assert at.toggle(key="reveal").value is False


@pytest.mark.skipif(not (REAL_REPLAY / "tiers.parquet").exists(), reason="no committed replay output")
def test_live_replay_plays_to_the_last_day(monkeypatch):
    monkeypatch.setenv("REPLAY_DIR", str(REAL_REPLAY))
    monkeypatch.setenv("PLAY_STEP_S", "0")
    at = AppTest.from_file(DASH, default_timeout=120).run()
    [b for b in at.button if b.key == "play-storm"][0].click().run()
    for _ in range(20):  # each run draws one day and asks for the next
        if at.select_slider[0].value == date(2026, 1, 30):
            break
        at.run()
    assert not at.exception, at.exception
    assert at.select_slider[0].value == date(2026, 1, 30)
    labels = {m.label: m.value for m in at.metric}
    assert labels["Simulated profit so far"].startswith("+$") and labels["Day"] == "Fri Jan 30"


def test_models_verdict_in_plain_words(demo, monkeypatch):
    monkeypatch.setenv("ARCHIL_DIR", str(ROOT / "out" / "archil"))
    if data.comparison() is None:
        pytest.skip("no committed comparison record")
    at = AppTest.from_file(DASH, default_timeout=60).run()
    text = " ".join(s.value for s in list(at.success) + list(at.warning))
    assert "stays in charge" in text or "takes over" in text
    assert "skill_vs_pjm" not in text and "coverage_80" not in text  # no raw field names on screen


def test_approvals_tab_pages_back_in_time(demo):
    from approval import audit

    for k in range(23):  # 23 orders: pages of 10 -> 10, 10, 3
        audit.record("decision", f"o{k:02d}", verdict="APPROVE", approver="dashboard", approved_mw=5.0)
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert not at.exception, at.exception
    table = [df.value for df in at.dataframe if "order_id" in df.value.columns and "verdict" in df.value.columns][0]
    assert len(table) == 10 and table.iloc[0]["order_id"] == "o22"  # newest first
    older = [b for b in at.button if b.key == "audit-older"][0]
    assert [b for b in at.button if b.key == "audit-newer"][0].disabled
    older.click().run()
    older = [b for b in at.button if b.key == "audit-older"][0]
    older.click().run()
    table = [df.value for df in at.dataframe if "order_id" in df.value.columns and "verdict" in df.value.columns][0]
    assert list(table["order_id"]) == ["o02", "o01", "o00"]
    assert [b for b in at.button if b.key == "audit-older"][0].disabled


def test_approvals_tab_empty_state_explains_how_to_record(demo):
    at = AppTest.from_file(DASH, default_timeout=60).run()
    assert any("Show an example request" in m.value for m in at.markdown)


def test_whole_app_renders_with_a_password_set(monkeypatch):
    # Regression: with APPROVE_PASSWORD set, every tab asked for the password and drew a second
    # widget with key "approver-pw" (StreamlitDuplicateElementKey) on the hosted copy.
    from approval import audit

    from approval import oasis_archive

    monkeypatch.setenv("REPLAY_DIR", str(REAL_REPLAY))
    monkeypatch.setenv("APPROVE_PASSWORD", "s3cret")
    # The hosted setup: Oasis configured and an Oasis archive in MongoDB, so the archive's sync button
    # and "Mark as reviewed" both ask for the password (no network: the archive is faked).
    monkeypatch.setenv("OASIS_API_KEY", "k")
    monkeypatch.setenv("OASIS_ROOM_ID", "r")
    monkeypatch.setattr(oasis_archive, "count", lambda coll=None: 3)
    monkeypatch.setattr(oasis_archive, "latest", lambda skip=0, limit=20, coll=None: [])
    audit.record("decision", "o1", verdict="APPROVE", approver="dashboard", approved_mw=5.0)
    at = AppTest.from_file(DASH, default_timeout=120).run()
    assert not at.exception, at.exception
    boxes = [t for t in at.text_input if t.key == "approver-pw"]
    assert len(boxes) == 1
    boxes[0].input("s3cret").run()
    assert not at.exception, at.exception
    review = [b for b in at.button if b.key == "audit-review"]
    assert review and not review[0].disabled

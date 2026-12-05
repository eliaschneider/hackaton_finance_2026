"""You.com closure verification: parser, text rules, cache, offline run, dashboard helper."""

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from events import verify
from events.observations import Observation, load_seed
from events.search import SEARCH_URL, Hit, NoCache, YouClient, parse_hits, search_body

ET = ZoneInfo("America/New_York")

REPLY = {"results": {"web": [
    {"url": "https://www.baltimorecity.gov/snow-center", "title": "Snow Center Latest Updates | Baltimore City",
     "description": "Storm page.",
     "snippets": ["Baltimore City Public Schools and Central Office will be closed on Monday, January 26, 2026. "
                  "Essential personnel must report on Monday."], "page_age": "2026-01-25T00:00:00"},
    {"url": "https://news.example.com/x", "title": "Closings",
     "contents": {"highlights": ["Baltimore City Public Schools will be closed Tuesday, Jan. 27."]}},
    {"url": "not-a-link", "title": "junk"},
]}}


def obs(day="2026-01-26", institution="Baltimore City Public Schools", status="closed", zone="BGE"):
    from events.observations import SOURCE_CONFIDENCE, STATUS_SCORES

    return Observation(day=date.fromisoformat(day), zone=zone, institution=institution, status=status,
                       score=STATUS_SCORES[status], headcount=1000,
                       announced_at=datetime(2026, 1, 25, 12, tzinfo=ET), url="https://seed.example.com/a",
                       quote="q", confidence=SOURCE_CONFIDENCE["local_news"], source_type="local_news")


def test_parse_hits_reads_snippets_and_highlights_and_skips_bad_urls():
    hits = parse_hits(REPLY)
    assert [h.url for h in hits] == ["https://www.baltimorecity.gov/snow-center", "https://news.example.com/x"]
    assert "January 26" in hits[0].text and "Jan. 27" in hits[1].text
    assert parse_hits({}) == []


def test_official_hit_on_the_right_day_is_verified_with_excerpt():
    [c] = verify.judge([obs()], parse_hits(REPLY), "q", "w")
    assert c.verdict == "verified" and c.verified
    assert c.source_url == "https://www.baltimorecity.gov/snow-center"
    assert c.excerpt.startswith("Baltimore City Public Schools and Central Office will be closed on Monday, January 26")


def test_news_hit_is_corroborated_and_wrong_day_is_unconfirmed():
    [c27] = verify.judge([obs(day="2026-01-27")], parse_hits(REPLY), "q", "w")
    assert c27.verdict == "corroborated" and c27.source_url == "https://news.example.com/x"
    [c28] = verify.judge([obs(day="2026-01-28")], parse_hits(REPLY), "q", "w")
    assert c28.verdict == "unconfirmed" and not c28.verified and c28.source_url == ""


def test_status_must_match():
    [c] = verify.judge([obs(status="open")], parse_hits(REPLY), "q", "w")
    assert c.verdict == "unconfirmed"


def test_other_institution_does_not_count():
    hit = Hit(url="https://www.fcps.edu/news", title="FCPS", text="All FCPS schools are closed Monday, January 26.")
    [c] = verify.judge([obs()], [hit], "q", "w")
    assert c.verdict == "unconfirmed"


def test_every_seed_institution_has_a_subject():
    for o in load_seed():
        assert verify.subject_of(o.institution) in verify.SUBJECTS


def test_shares_are_one_search():
    rows = [o for o in load_seed() if o.day == date(2026, 1, 26) and o.institution.startswith("Federal")]
    assert len(rows) == 2
    assert len(verify.groups(rows)) == 1


def test_client_serves_cache_and_refuses_paid_calls_offline(tmp_path):
    client = YouClient(cache_dir=tmp_path, offline=True)
    with pytest.raises(NoCache):
        client.search("q", "2026-01-22to2026-01-27")
    client.save(SEARCH_URL, search_body("q", "2026-01-22to2026-01-27", None, 5), REPLY, via="test")
    assert len(client.search("q", "2026-01-22to2026-01-27")) == 2
    assert client.spend_usd() == 0


def test_offline_run_falls_back_to_unfiltered_and_marks_misses(tmp_path):
    o = obs()
    q, w = verify.query_for("Baltimore City Public Schools", o.day, o.status), verify.window(o.day)
    client = YouClient(cache_dir=tmp_path, offline=True)
    client.save(SEARCH_URL, search_body(q, w, None, 5), REPLY, via="test")  # only the unfiltered pass
    checks = verify.run(client, [o, obs(day="2026-01-29")])
    assert [c.verdict for c in checks] == ["verified", "not_checked"]


def test_dashboard_helper_reads_the_store(tmp_path):
    path = tmp_path / "v.json"
    [c] = verify.judge([obs()], parse_hits(REPLY), "q", "w")
    verify.save([c], path)
    got = verify.verification_for(date(2026, 1, 26), "Baltimore City Public Schools", path)
    assert got["badge"].startswith("✅") and got["source_url"].startswith("https://")
    assert verify.verification_for("2026-01-27", "Baltimore City Public Schools", path) is None
    assert list(verify.verification_table(path)["badge"]) == [got["badge"]]


def test_committed_store_covers_the_seed():
    keys = {o.key() for o in load_seed()}
    stored = json.loads(verify.STORE_PATH.read_text())
    assert {c["key"] for c in stored} == keys
    for c in stored:
        assert c["verified"] == (c["verdict"] in ("verified", "corroborated"))
        if c["verified"]:
            assert c["source_url"].startswith("http") and c["excerpt"]


def test_with_badges_adds_columns_for_the_dashboard(tmp_path):
    import pandas as pd

    path = tmp_path / "v.json"
    [c] = verify.judge([obs()], parse_hits(REPLY), "q", "w")
    verify.save([c], path)
    df = pd.DataFrame({"day": [date(2026, 1, 26), date(2026, 1, 27)],
                       "institution": ["Baltimore City Public Schools"] * 2})
    out = verify.with_badges(df, path)
    assert out["check"].str.startswith("✅").tolist() == [True, False]
    assert out["check_url"].tolist()[1] is None

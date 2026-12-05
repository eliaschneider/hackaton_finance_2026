"""After-the-fact miss explanations: day picking, Research reply parsing, cache, lookup."""

import json

from events import explain
from events.search import RESEARCH_URL, YouClient

REPLY = {"output": {"content": json.dumps({
    "primary_cause": "Widespread school and federal closures cut daytime load.",
    "load_direction": "lower", "confidence": "medium",
    "evidence": [{"claim": "Federal offices closed", "url": "https://www.opm.gov/x"}, {"claim": "no url"}]}),
    "sources": [{"url": "https://www.opm.gov/x", "title": "OPM"}, {"title": "missing url"}]}}


def test_miss_days_are_the_largest_errors_in_the_window():
    days = explain.miss_days(n=4)
    assert len(days) == 4
    errs = [abs(d["err_mw"]) for d in days]
    assert errs == sorted(errs, reverse=True)
    assert all("2026-01-23" <= d["day"] <= "2026-01-30" for d in days)


def test_parse_research_reads_json_string_and_drops_bad_items():
    p = explain.parse_research(REPLY)
    assert p["load_direction"] == "lower" and len(p["evidence"]) == 1 and len(p["sources"]) == 1
    assert explain.parse_research({"output": {"content": "plain markdown"}})["primary_cause"] == "plain markdown"


def test_explain_uses_cache_and_labels_after_the_fact(tmp_path):
    miss = {"day": "2026-01-27", "err_mw": -4917, "model_err_mw": -2545, "peak_mw": 136835}
    client = YouClient(cache_dir=tmp_path, offline=True)
    assert explain.explain(client, miss)["status"] == "not_fetched"
    client.save(RESEARCH_URL, explain.research_body("2026-01-27", -4917), REPLY, via="test")
    row = explain.explain(client, miss)
    assert row["status"] == "ok" and row["label"].startswith("After the fact")
    path = tmp_path / "m.json"
    explain.save([row], path)
    assert explain.explanation_for("2026-01-27", path)["primary_cause"].startswith("Widespread")
    assert explain.explanation_for("2026-01-28", path) is None


def test_question_window_and_direction():
    b = explain.research_body("2026-01-27", -4917)
    assert "below" in b["input"] and b["source_control"]["freshness"] == "2026-01-20to2026-01-30"

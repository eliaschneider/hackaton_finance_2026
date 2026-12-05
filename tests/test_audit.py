"""Person B: compliance log of approvals. Append-only file with a hash chain; MongoDB copy."""

import json

import pytest

from approval import audit
from contracts.schemas import load_fixture

ORDER, DEC = load_fixture("orders")[2], load_fixture("decisions")[2]


def _three():
    audit.record("escalation_posted", "o1", channel="oasis", mw=60.0, oasis_message_id="m1", text="ESCALATION ...")
    audit.record("answer_posted", "o1", channel="oasis", text="APPROVE o1", oasis_message_id="m2")
    audit.record("read_back", "o1", channel="oasis", verdict="APPROVE", approver="oasis:Risk Officer")
    return audit.read()


def test_chain_verifies():
    evs = _three()
    assert [e["kind"] for e in evs] == ["escalation_posted", "answer_posted", "read_back"]
    assert evs[0]["prev"] == audit.GENESIS and evs[1]["prev"] == evs[0]["hash"]
    assert audit.verify(evs) == (True, "intact: 3 events")


@pytest.mark.parametrize("tamper", ["edit", "delete", "insert"])
def test_tampering_breaks_the_chain(tamper):
    evs = _three()
    if tamper == "edit":
        evs[1]["text"] = "REJECT o1"
    elif tamper == "delete":
        del evs[1]
    else:
        evs.insert(1, {**evs[1], "text": "forged"})
    ok, msg = audit.verify(evs)
    assert not ok and "chain broken at event 2" in msg


def test_recorded_decision_writes_an_event():
    import approval

    approval.answer_now(ORDER, DEC, approve=True)
    (ev,) = [e for e in audit.read() if e["kind"] == "decision"]
    assert ev["order_id"] == ORDER.id and ev["verdict"] == "APPROVE" and ev["approver"] == "dashboard"
    assert ev["approved_mw"] == min(ORDER.mw, DEC.tier_limit_mw)


def test_summary_one_row_per_order():
    _three()
    audit.record("reviewed", "o1", reviewer="manager")
    (row,) = audit.summary(audit.read())
    assert row["channel"] == "oasis" and row["verdict"] == "APPROVE" and row["approver"] == "oasis:Risk Officer"
    assert row["asked_mw"] == 60.0 and row["reviewed_by"].startswith("manager")
    assert row["seconds_to_decide"] is not None


def test_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        audit.record("approved_by_magic", "o1")


def test_mongodb_failure_never_blocks(monkeypatch):
    def boom():
        raise RuntimeError("atlas down")

    monkeypatch.setattr(audit, "_mongo", boom)
    ev = audit.record("decision", "o2", verdict="BLOCK")
    assert ev and audit.read()[-1]["order_id"] == "o2"
    evs, src = audit.read_store()
    assert src == "local file" and evs[-1]["order_id"] == "o2"


def test_mongo_copy_is_inserted(monkeypatch):
    docs = []

    class Coll:
        def insert_one(self, d):
            docs.append(d)

    monkeypatch.setattr(audit, "_mongo", lambda: Coll())
    audit.record("decision", "o3", verdict="APPROVE")
    assert docs and docs[0]["order_id"] == "o3" and docs[0]["hash"] == audit.read()[-1]["hash"]


def _chain(tag, n, tmp_path, monkeypatch):
    monkeypatch.setenv("APPROVAL_DIR", str(tmp_path / tag))
    for k in range(n):
        audit.record("decision", f"{tag}{k}", verdict="APPROVE")
    return audit.read()


def test_two_writers_in_one_store_verify(tmp_path, monkeypatch):
    # MongoDB holds the laptop's chain and the hosted copy's chain interleaved.
    a, b = _chain("laptop", 3, tmp_path, monkeypatch), _chain("hosted", 2, tmp_path, monkeypatch)
    mixed = [a[0], b[0], a[1], b[1], a[2]]
    assert audit.verify(mixed)[0] is False  # one straight chain: wrong check for a shared store
    assert audit.verify_chains(mixed) == (True, "intact: 5 events in 2 chains")


@pytest.mark.parametrize("tamper", ["edit", "delete", "insert"])
def test_shared_store_still_catches_tampering(tamper, tmp_path, monkeypatch):
    a, b = _chain("laptop", 3, tmp_path, monkeypatch), _chain("hosted", 2, tmp_path, monkeypatch)
    mixed = [a[0], b[0], a[1], b[1], a[2]]
    if tamper == "edit":
        mixed[2] = {**mixed[2], "verdict": "BLOCK"}
    elif tamper == "delete":
        del mixed[2]  # a[2] now points at a missing event
    else:
        forged = {**a[1], "order_id": "forged"}
        forged["hash"] = audit._digest(forged["prev"], forged)
        mixed.append(forged)  # a second child of a[0]
    assert audit.verify_chains(mixed)[0] is False


def test_one_mongo_client_per_uri(monkeypatch):
    # A new MongoClient per call paid a full connect + TLS handshake (~0.3 s) on every read.
    import sys, types

    made = []

    class FakeClient(dict):
        def __init__(self, uri, **kw):
            made.append(uri)

        def __missing__(self, k):
            return {"approval_audit": object()}

    monkeypatch.setitem(sys.modules, "pymongo", types.SimpleNamespace(MongoClient=FakeClient))
    audit._client.cache_clear()
    monkeypatch.setenv("MONGODB_URI", "mongodb://fake")
    for _ in range(5):
        audit._mongo()
    assert made == ["mongodb://fake"]
    audit._client.cache_clear()


def test_unreachable_mongodb_is_skipped_for_a_while(monkeypatch):
    # One failed read marks MongoDB down; later calls use the local file at once, no new timeout.
    calls = []

    class Coll:
        def find(self, *a, **k):
            calls.append("find")
            raise RuntimeError("server selection timeout")

    monkeypatch.setenv("MONGODB_URI", "mongodb://unreachable")
    monkeypatch.setattr(audit, "_client", lambda uri: {"ead": {"approval_audit": Coll()}})
    audit._down_until[0] = 0.0
    assert audit.read_store()[1] == "local file"
    assert audit._mongo() is None and audit.read_store()[1] == "local file"
    assert calls == ["find"]  # the second read never touched MongoDB
    audit._down_until[0] = 0.0

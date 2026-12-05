"""Person B: approval.request_approval with the dashboard store and a fake Oasis."""
import threading
import time

import pytest

import approval
from approval import fallback, oasis
from contracts.schemas import ApprovalResult, Verdict, load_fixture


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("APPROVAL_DIR", str(tmp_path / "approvals"))
    for k in ("APPROVAL_BACKEND", "OASIS_API_KEY", "OASIS_ROOM_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(fallback, "POLL_S", 0.01)


@pytest.fixture
def escalation():
    return load_fixture("orders")[2], load_fixture("decisions")[2]


def _answer_later(order_id, approve, delay=0.05):
    def run():
        deadline = time.monotonic() + 2
        while not fallback.is_pending(order_id) and time.monotonic() < deadline:
            time.sleep(0.005)
        time.sleep(delay)
        fallback.answer(order_id, approve)
    t = threading.Thread(target=run)
    t.start()
    return t


def test_timeout_rejects_and_records(escalation):
    order, decision = escalation
    assert approval.request_approval(order, decision, timeout_s=0.05) is ApprovalResult.REJECT
    [d] = approval.read_decisions()
    assert d.verdict is Verdict.BLOCK and d.approved_mw == 0
    assert d.reason_codes == ["HUMAN_REJECTED", "APPROVAL_TIMEOUT"]
    assert fallback.list_pending() == []


@pytest.mark.parametrize("approve", [True, False])
def test_dashboard_button_answers(escalation, approve):
    order, decision = escalation
    t = _answer_later(order.id, approve)
    result = approval.request_approval(order, decision, timeout_s=2)
    t.join()
    assert result is (ApprovalResult.APPROVE if approve else ApprovalResult.REJECT)
    [d] = approval.read_decisions()
    assert d.order_id == order.id and d.approver == "dashboard"
    if approve:  # capped at the tier limit (TEAM-PLAN: mw = min(order.mw, limit))
        assert d.verdict is Verdict.APPROVE and d.approved_mw == 5.0 and d.reason_codes == ["HUMAN_APPROVED"]
    else:
        assert d.verdict is Verdict.BLOCK and d.reason_codes == ["HUMAN_REJECTED"]


def test_pending_visible_while_waiting(escalation):
    order, decision = escalation
    seen = []

    def run():
        deadline = time.monotonic() + 2
        while not fallback.list_pending() and time.monotonic() < deadline:
            time.sleep(0.005)
        seen.extend(fallback.list_pending())
        approval.answer_now(order, decision, approve=True)  # dashboard click hands over the answer
    t = threading.Thread(target=run)
    t.start()
    assert approval.request_approval(order, decision, timeout_s=2) is ApprovalResult.APPROVE
    t.join()
    assert seen[0]["order"]["id"] == order.id and seen[0]["channel"] == "dashboard"
    assert len(approval.read_decisions()) == 1  # recorded once, by request_approval


def test_answer_now_without_waiter(escalation):
    order, decision = escalation
    assert approval.answer_now(order, decision, approve=False) is ApprovalResult.REJECT
    [d] = approval.read_decisions()
    assert d.verdict is Verdict.BLOCK


def test_non_escalation_rejects(escalation):
    order = load_fixture("orders")[1]
    decision = load_fixture("decisions")[1]  # APPROVE by governor
    assert approval.request_approval(order, decision, timeout_s=0.01) is ApprovalResult.REJECT
    o, d = escalation
    assert approval.request_approval(load_fixture("orders")[0], d, timeout_s=0.01) is ApprovalResult.REJECT


def test_backend_exception_rejects(escalation):
    class Broken:
        name = "broken"

        def ask(self, *a):
            raise RuntimeError("boom")
    assert approval.request_approval(*escalation, backend=Broken()) is ApprovalResult.REJECT


def test_oasis_without_key_uses_dashboard(monkeypatch):
    monkeypatch.setenv("APPROVAL_BACKEND", "oasis")
    assert approval.get_backend().name == "dashboard"
    monkeypatch.setenv("OASIS_API_KEY", "k")
    monkeypatch.setenv("OASIS_ROOM_ID", "r")
    assert approval.get_backend().name == "oasis"


def test_timeout_from_policy(tmp_path):
    p = tmp_path / "policy.yaml"
    p.write_text("sizing:\n  approval_timeout_s: 7\n")
    assert approval.timeout_from_policy(p) == 7
    assert approval.timeout_from_policy(tmp_path / "missing.yaml") == approval.DEFAULT_TIMEOUT_S


# ---------------------------------------------------------------------------
# Oasis, against a fake HTTP session shaped like the documented REST API
# ---------------------------------------------------------------------------


class FakeResp:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeOasis:
    def __init__(self, replies_after_polls=1, reply=None, fail_post=False):
        self.posted, self.polls = [], 0
        self.replies_after_polls, self.reply, self.fail_post = replies_after_polls, reply, fail_post

    def post(self, url, headers, json, timeout):
        assert url.endswith("/rooms/room-1/messages") and headers["X-API-Key"] == "key"
        if self.fail_post:
            return FakeResp({"detail": "nope"}, 401)
        self.posted.append(json)
        return FakeResp({"id": "m-1", "sender_type": "user", "sent_at": "2026-12-05T17:00:00Z",
                         "content": json["content"]}, 201)

    def get(self, url, headers, params, timeout):
        self.polls += 1
        msgs = [{"id": "old", "content": "APPROVE 2026-01-27-H19-INC", "sent_at": "2026-12-05T16:00:00Z"},
                {"id": "m-1", "content": self.posted[0]["content"], "sent_at": "2026-12-05T17:00:00Z"}]
        if self.reply and self.polls > self.replies_after_polls:
            msgs.append({"id": "m-2", "sent_at": "2026-12-05T17:01:00Z", "sender_name": "Dana", **self.reply})
        return FakeResp({"messages": msgs, "has_more": False})


def _oasis_backend(fake):
    return oasis.OasisBackend(oasis.OasisClient("key", "room-1", session=fake), poll_s=0.01)


@pytest.mark.parametrize("reply,expected", [
    ({"content": "approve", "thread_root_message_id": "m-1"}, ApprovalResult.APPROVE),
    ({"content": "Reject, too big", "thread_root_message_id": "m-1"}, ApprovalResult.REJECT),
    ({"content": "REJECT 2026-01-27-H19-INC"}, ApprovalResult.REJECT),
])
def test_oasis_reply(escalation, reply, expected):
    fake = FakeOasis(reply=reply)
    result = approval.request_approval(*escalation, timeout_s=2, backend=_oasis_backend(fake))
    assert result is expected
    assert "2026-01-27-H19-INC" in fake.posted[0]["content"] and "EVENT_REGIME" in fake.posted[0]["content"]
    [d] = approval.read_decisions()
    assert d.approver == "oasis:Dana"


def test_oasis_ignores_old_messages_and_times_out(escalation):
    fake = FakeOasis(reply=None)
    assert approval.request_approval(*escalation, timeout_s=0.1, backend=_oasis_backend(fake)) is ApprovalResult.REJECT
    assert fake.polls >= 1


def test_oasis_http_error_rejects(escalation):
    fake = FakeOasis(fail_post=True)
    assert approval.request_approval(*escalation, timeout_s=1, backend=_oasis_backend(fake)) is ApprovalResult.REJECT
    assert fallback.list_pending() == []


def test_dashboard_click_answers_oasis_request(escalation):
    order, decision = escalation
    fake = FakeOasis(reply=None)
    t = _answer_later(order.id, True)
    assert approval.request_approval(order, decision, timeout_s=2, backend=_oasis_backend(fake)) is ApprovalResult.APPROVE
    t.join()


def test_cli(escalation, capsys):
    from approval.__main__ import main
    order, decision = escalation
    fallback.submit(order, decision)
    assert main(["list"]) == 0 and order.id in capsys.readouterr().out
    assert main(["approve", order.id]) == 0
    assert fallback.read_answer(order.id)[0] is ApprovalResult.APPROVE

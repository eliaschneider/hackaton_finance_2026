"""Person B: approval.request_approval with the dashboard store and a fake Oasis."""
import dataclasses
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

import approval
from approval import fallback, oasis
from contracts.schemas import ApprovalResult, Verdict, load_fixture


@pytest.fixture(autouse=True)
def tmp_store(tmp_path, monkeypatch):
    monkeypatch.setenv("APPROVAL_DIR", str(tmp_path / "approvals"))
    monkeypatch.setattr(approval, "ENV_PATH", tmp_path / "no.env")  # never read the real .env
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
    assert d.reason_codes == ["INTERNAL_ERROR"] and d.approver == "dashboard"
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


def test_invalid_input_rejects_and_records_nothing(escalation):
    order, decision = escalation
    governor_approved = (load_fixture("orders")[1], load_fixture("decisions")[1])
    assert approval.request_approval(*governor_approved, timeout_s=0.01) is ApprovalResult.REJECT
    assert approval.request_approval(load_fixture("orders")[0], decision, timeout_s=0.01) is ApprovalResult.REJECT
    assert approval.answer_now(*governor_approved, approve=True) is ApprovalResult.REJECT
    assert approval.answer_now(load_fixture("orders")[0], decision, approve=True) is ApprovalResult.REJECT
    assert approval.read_decisions() == [] and fallback.list_pending() == []
    assert not approval.start_approval(*governor_approved)


def test_backend_exception_rejects_and_records_internal_error(escalation):
    class Broken:
        name = "broken"

        def ask(self, *a):
            raise RuntimeError("boom")
    assert approval.request_approval(*escalation, backend=Broken()) is ApprovalResult.REJECT
    [d] = approval.read_decisions()
    assert d.verdict is Verdict.BLOCK and d.approved_mw == 0
    assert d.reason_codes == ["INTERNAL_ERROR"] and d.approver == "broken"


def test_approval_at_tier_0_never_grants_the_order(escalation):
    order, decision = escalation
    tier0 = dataclasses.replace(decision, tier=0, tier_limit_mw=0.0)
    d = approval.human_decision(order, tier0, ApprovalResult.APPROVE, "dashboard")
    assert d.verdict is Verdict.BLOCK and d.approved_mw == 0 and d.reason_codes == ["TIER_CAP"]
    assert approval.answer_now(order, tier0, approve=True) is ApprovalResult.REJECT
    [rec] = approval.read_decisions()
    assert rec.verdict is Verdict.BLOCK and rec.approved_mw == 0


def test_approval_is_capped_at_the_limit_in_force(escalation):
    order, decision = escalation  # 60 MW order, 5 MW limit
    assert approval.answer_now(order, decision, approve=True) is ApprovalResult.APPROVE
    assert approval.read_decisions()[0].approved_mw == 5.0
    big = dataclasses.replace(decision, tier_limit_mw=500.0)
    assert approval.human_decision(order, big, ApprovalResult.APPROVE, "dashboard").approved_mw == order.mw


def test_click_after_timeout_cannot_overturn(escalation):
    order, decision = escalation
    assert approval.request_approval(order, decision, timeout_s=0.02) is ApprovalResult.REJECT
    assert approval.answer_now(order, decision, approve=True) is ApprovalResult.REJECT  # what is on record
    assert approval.request_approval(order, decision, timeout_s=0.02) is ApprovalResult.REJECT
    [d] = approval.read_decisions()
    assert d.verdict is Verdict.BLOCK and fallback.list_pending() == []


def test_second_click_cannot_flip_first(escalation):
    order, decision = escalation
    assert approval.answer_now(order, decision, approve=True) is ApprovalResult.APPROVE
    assert approval.answer_now(order, decision, approve=False) is ApprovalResult.APPROVE
    assert len(approval.read_decisions()) == 1


def test_click_landing_just_before_the_timeout_is_recorded_once(escalation):
    order, decision = escalation

    class ClickThenTimeout:
        name = "dashboard"

        def ask(self, o, d, timeout_s):
            approval.answer_now(o, d, approve=True)  # the click lands as the wait runs out
            return None
    assert approval.request_approval(order, decision, backend=ClickThenTimeout()) is ApprovalResult.APPROVE
    [d] = approval.read_decisions()
    assert d.verdict is Verdict.APPROVE and d.reason_codes == ["HUMAN_APPROVED"]


def test_concurrent_answers_record_exactly_one(escalation):
    order, decision = escalation
    results = []
    threads = [threading.Thread(target=lambda a=i % 2 == 0: results.append(
        approval.answer_now(order, decision, approve=a))) for i in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    [d] = approval.read_decisions()
    assert set(results) == {ApprovalResult.APPROVE if d.verdict is Verdict.APPROVE else ApprovalResult.REJECT}


def test_existing_decision_is_returned_without_asking(escalation):
    order, decision = escalation
    approval.answer_now(order, decision, approve=True)

    class MustNotAsk:
        name = "x"

        def ask(self, *a):
            raise AssertionError("asked again")
    assert approval.request_approval(order, decision, backend=MustNotAsk()) is ApprovalResult.APPROVE
    assert len(approval.read_decisions()) == 1


def test_start_approval_does_not_block_and_click_decides(escalation):
    order, decision = escalation
    t0 = time.monotonic()
    assert approval.start_approval(order, decision, timeout_s=5)
    assert time.monotonic() - t0 < 1 and approval.is_waiting(order.id)
    assert not approval.start_approval(order, decision, timeout_s=5)  # a rerun does not start a second
    deadline = time.monotonic() + 2
    while not fallback.is_pending(order.id) and time.monotonic() < deadline:
        time.sleep(0.005)
    assert approval.answer_now(order, decision, approve=True) is ApprovalResult.APPROVE
    deadline = time.monotonic() + 2
    while approval.is_waiting(order.id) and time.monotonic() < deadline:
        time.sleep(0.005)
    assert not approval.is_waiting(order.id)
    assert len(approval.read_decisions()) == 1
    assert not approval.start_approval(order, decision)  # already decided


def test_get_backend_loads_dotenv(tmp_path, monkeypatch):
    for k in ("APPROVAL_BACKEND", "OASIS_API_KEY", "OASIS_ROOM_ID"):
        monkeypatch.setenv(k, "tmp")  # so monkeypatch removes whatever load_dotenv sets
        monkeypatch.delenv(k)
    env = tmp_path / "test.env"
    env.write_text("APPROVAL_BACKEND=oasis\nOASIS_API_KEY=k\nOASIS_ROOM_ID=r\n")
    monkeypatch.setattr(approval, "ENV_PATH", env)
    assert approval.get_backend().name == "oasis"


def test_paths_do_not_depend_on_the_working_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("APPROVAL_DIR")
    monkeypatch.chdir(tmp_path)
    root = fallback.ROOT
    assert (root / "contracts").is_dir()
    assert fallback.approval_dir() == root / "out" / "approvals"
    assert approval.POLICY_PATH == root / "policy.yaml"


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

ORDER_ID = "2026-01-27-H19-INC"
POST_SENT = "2026-12-05T17:00:00Z"
REPLY_SENT = "2026-12-05T17:01:00Z"


def _iso(delta_s: float = 0.0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=delta_s)).isoformat()


class FakeResp:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeOasis:
    """reply: fields of one reply message. extra: more messages always in the room.
    get_failures: the first N GETs return 503 (or all, if None). paged: the reply is only on page 2."""

    def __init__(self, replies_after_polls=1, reply=None, fail_post=False, post_sent_at=POST_SENT,
                 reply_sent_at=REPLY_SENT, extra=(), get_failures=0, paged=False):
        self.posted, self.polls, self.gets = [], 0, []
        self.replies_after_polls, self.reply, self.fail_post = replies_after_polls, reply, fail_post
        self.post_sent_at, self.reply_sent_at = post_sent_at, reply_sent_at
        self.extra, self.get_failures, self.paged = list(extra), get_failures, paged

    def post(self, url, headers, json, timeout):
        assert url.endswith("/rooms/room-1/messages") and headers["X-API-Key"] == "key"
        if self.fail_post:
            return FakeResp({"detail": "nope"}, 401)
        self.posted.append(json)
        msg = {"id": "m-1", "sender_type": "user", "content": json["content"]}
        if self.post_sent_at:
            msg["sent_at"] = self.post_sent_at
        return FakeResp(msg, 201)

    def get(self, url, headers, params, timeout):
        self.polls += 1
        self.gets.append(dict(params))
        if self.get_failures is None or self.polls <= self.get_failures:
            return FakeResp({"detail": "unavailable"}, 503)
        msgs = [{"id": "old", "content": f"APPROVE {ORDER_ID}", "sent_at": "2026-12-05T16:00:00Z"},
                {"id": "m-1", "content": self.posted[0]["content"], "sent_at": self.post_sent_at}, *self.extra]
        reply = None
        if self.reply and self.polls > self.replies_after_polls:
            reply = {"id": "m-2", "sender_name": "Dana", **self.reply}
            if self.reply_sent_at:
                reply["sent_at"] = self.reply_sent_at
        if self.paged:
            if "before" in params:
                return FakeResp({"messages": [reply] if reply else [], "has_more": False})
            return FakeResp({"messages": msgs, "has_more": True})
        return FakeResp({"messages": msgs + ([reply] if reply else []), "has_more": False})


def _oasis_backend(fake):
    return oasis.OasisBackend(oasis.OasisClient("key", "room-1", session=fake), poll_s=0.01)


def _ask(escalation, fake, timeout_s=2):
    return approval.request_approval(*escalation, timeout_s=timeout_s, backend=_oasis_backend(fake))


@pytest.mark.parametrize("reply,expected", [
    ({"content": "approve", "thread_root_message_id": "m-1"}, ApprovalResult.APPROVE),
    ({"content": "Reject, too big", "thread_root_message_id": "m-1"}, ApprovalResult.REJECT),
    ({"content": f"REJECT {ORDER_ID}"}, ApprovalResult.REJECT),
    ({"content": f"  approve {ORDER_ID} \n"}, ApprovalResult.APPROVE),
    ({"content": f"APPROVE {ORDER_ID}", "thread_root_message_id": "m-1"}, ApprovalResult.APPROVE),
])
def test_oasis_reply(escalation, reply, expected):
    fake = FakeOasis(reply=reply)
    assert _ask(escalation, fake) is expected
    assert ORDER_ID in fake.posted[0]["content"] and "EVENT_REGIME" in fake.posted[0]["content"]
    [d] = approval.read_decisions()
    assert d.approver == "oasis:Dana"


def test_oasis_ignores_old_messages_and_times_out(escalation):
    fake = FakeOasis(reply=None)
    assert _ask(escalation, fake, 0.1) is ApprovalResult.REJECT
    assert fake.polls >= 1
    [d] = approval.read_decisions()
    assert d.reason_codes == ["INTERNAL_ERROR"] and d.approver == "oasis"


# -- room commands: exact only -----------------------------------------------

@pytest.mark.parametrize("text,expected", [
    (f"APPROVE {ORDER_ID}", ApprovalResult.APPROVE),
    (f"  reject {ORDER_ID}\n", ApprovalResult.REJECT),
    (f"do not approve {ORDER_ID}", None),
    (f"Should I approve {ORDER_ID}?", None),
    (f"approve? no. reject {ORDER_ID}", None),
    (f"APPROVE {ORDER_ID}-2", None),
    (f"APPROVE {ORDER_ID} please", None),
    (f"APPROVE X{ORDER_ID}", None),
    ("APPROVE", None),
])
def test_room_command_is_exact(text, expected):
    assert oasis._command_verdict(text, ORDER_ID) is expected


@pytest.mark.parametrize("text", [f"do not approve {ORDER_ID}", f"Should I approve {ORDER_ID}?",
                                  f"approve? no. reject {ORDER_ID}"])
def test_oasis_room_chatter_never_approves(escalation, text):
    fake = FakeOasis(reply={"content": text})
    assert _ask(escalation, fake, 0.15) is ApprovalResult.REJECT
    [d] = approval.read_decisions()
    assert d.reason_codes == ["INTERNAL_ERROR"]  # timed out, not a human answer


# -- thread replies -----------------------------------------------------------

@pytest.mark.parametrize("text", ["approve", "Approved", "APPROVE.", "yes", "Yes!", "✅", "👍"])
def test_thread_single_approve_token_approves(text):
    assert oasis._thread_verdict(text) is ApprovalResult.APPROVE


@pytest.mark.parametrize("text", [
    "Ok, but reject", "yes I would reject", "Approve? No.", "go ahead? no wait", "Approved... NOT",
    "👍 reasoning, but REJECT", "don't approve", "don’t", "not sure, no", "reject", "❌", "👎",
    "No", "n", "I disapprove", "approve, never",
])
def test_thread_reject_or_negation_rejects(text):
    assert oasis._thread_verdict(text) is ApprovalResult.REJECT


@pytest.mark.parametrize("text", ["Should I approve?", "approve?", "ok", "go ahead?", "let me check",
                                  "approve this one and the next", "yes please", ""])
def test_thread_ambiguous_keeps_waiting(text):
    assert oasis._thread_verdict(text) is None


@pytest.mark.parametrize("text,expected", [
    ("Approve? No.", ApprovalResult.REJECT), ("yes I would reject", ApprovalResult.REJECT),
    ("Should I approve?", None), ("approve", ApprovalResult.APPROVE),
])
def test_oasis_thread_reply_end_to_end(escalation, text, expected):
    fake = FakeOasis(reply={"content": text, "thread_root_message_id": "m-1"})
    result = _ask(escalation, fake, 0.3)
    assert result is (expected or ApprovalResult.REJECT)
    [d] = approval.read_decisions()
    assert (d.approver == "oasis:Dana") is (expected is not None)


# -- our own request messages ---------------------------------------------------

def test_our_own_request_message_is_not_an_answer(escalation):
    order, decision = escalation
    echo = oasis.format_request(order, decision)  # a second request for the same order, posted elsewhere
    assert f"APPROVE {order.id}" in echo  # every request text carries the command
    fake = FakeOasis(extra=[{"id": "m-9", "sent_at": "2026-12-05T17:00:30Z", "sender_name": "bot",
                             "content": echo},
                            {"id": "m-8", "sent_at": "2026-12-05T17:00:31Z", "sender_name": "bot",
                             "content": f"  escalation {order.id}\nAPPROVE {order.id}"}])  # even if the command were alone on a line
    assert _ask(escalation, fake, 0.15) is ApprovalResult.REJECT
    assert approval.read_decisions()[0].reason_codes == ["INTERNAL_ERROR"]


def test_message_ids_we_posted_are_remembered():
    client = oasis.OasisClient("key", "room-1", session=FakeOasis())
    client.post_message("hello", "k")
    assert "m-1" in client.posted_ids
    msg = {"id": "m-1", "content": f"APPROVE {ORDER_ID}", "sent_at": POST_SENT}
    assert oasis._reply_verdict(msg, "other", ORDER_ID, frozenset(client.posted_ids)) is None
    assert oasis._reply_verdict({**msg, "id": "z"}, "other", ORDER_ID, frozenset()) is ApprovalResult.APPROVE


@pytest.mark.parametrize("sender_type,answers", [("agent", False), ("bot", False), ("system", False),
                                                  ("user", True), ("human", True), (None, True)])
def test_non_human_senders_are_ignored(sender_type, answers):
    msg = {"id": "z", "content": f"APPROVE {ORDER_ID}"}
    if sender_type:
        msg["sender_type"] = sender_type
    assert (oasis._reply_verdict(msg, "m-1", ORDER_ID) is not None) is answers


# -- timestamps fail closed -------------------------------------------------------

def test_missing_reply_timestamp_is_ignored(escalation):
    fake = FakeOasis(reply={"content": f"APPROVE {ORDER_ID}"}, reply_sent_at=None)
    assert _ask(escalation, fake, 0.15) is ApprovalResult.REJECT
    assert approval.read_decisions()[0].reason_codes == ["INTERNAL_ERROR"]


def test_unparseable_reply_timestamp_is_ignored(escalation):
    fake = FakeOasis(reply={"content": f"APPROVE {ORDER_ID}"}, reply_sent_at="yesterday-ish")
    assert _ask(escalation, fake, 0.15) is ApprovalResult.REJECT


def test_post_without_sent_at_uses_local_clock_and_ignores_stale_messages(escalation):
    stale = FakeOasis(post_sent_at=None, reply={"content": f"APPROVE {ORDER_ID}"},
                      reply_sent_at=_iso(-3600))  # an hour old: from an earlier run
    assert _ask(escalation, stale, 0.15) is ApprovalResult.REJECT
    assert approval.read_decisions()[0].reason_codes == ["INTERNAL_ERROR"]


def test_post_without_sent_at_accepts_a_fresh_reply(escalation):
    fresh = FakeOasis(post_sent_at=None, reply={"content": f"APPROVE {ORDER_ID}"}, reply_sent_at=_iso(5))
    assert _ask(escalation, fresh) is ApprovalResult.APPROVE


def test_find_reply_without_since_accepts_nothing():
    client = oasis.OasisClient("key", "room-1", session=FakeOasis(reply={"content": f"APPROVE {ORDER_ID}"}))
    client.post_message("x", "k")
    assert client.find_reply("m-1", ORDER_ID, None) is None


# -- polling errors and the dashboard fallback ------------------------------------

def test_get_error_during_polling_does_not_end_the_wait(escalation):
    fake = FakeOasis(reply={"content": "approve", "thread_root_message_id": "m-1"},
                     replies_after_polls=0, get_failures=2)
    assert _ask(escalation, fake) is ApprovalResult.APPROVE
    assert fake.polls >= 3
    [d] = approval.read_decisions()
    assert d.verdict is Verdict.APPROVE and d.approver == "oasis:Dana"


def test_dashboard_click_decides_while_oasis_is_down(escalation):
    order, decision = escalation
    fake = FakeOasis(get_failures=None)
    t = threading.Timer(0.15, approval.answer_now, (order, decision, True))
    t.start()
    assert _ask(escalation, fake) is ApprovalResult.APPROVE
    t.join()
    [d] = approval.read_decisions()
    assert d.verdict is Verdict.APPROVE and d.approver == "dashboard"


def test_oasis_post_failure_leaves_the_dashboard_button(escalation):
    order, decision = escalation
    fake = FakeOasis(fail_post=True)
    t = threading.Timer(0.1, approval.answer_now, (order, decision, True))
    t.start()
    assert _ask(escalation, fake) is ApprovalResult.APPROVE
    t.join()
    assert fallback.list_pending() == []


def test_oasis_http_error_with_no_click_rejects(escalation):
    fake = FakeOasis(fail_post=True)
    assert _ask(escalation, fake, 0.15) is ApprovalResult.REJECT
    assert fallback.list_pending() == []
    assert approval.read_decisions()[0].reason_codes == ["INTERNAL_ERROR"]


def test_dashboard_click_answers_oasis_request(escalation):
    order, decision = escalation
    fake = FakeOasis(reply=None)
    t = _answer_later(order.id, True)
    assert _ask(escalation, fake) is ApprovalResult.APPROVE
    t.join()


# -- pagination ----------------------------------------------------------------------

def test_reply_on_a_later_page_is_found(escalation):
    fake = FakeOasis(reply={"content": "approve", "thread_root_message_id": "m-1"},
                     replies_after_polls=0, paged=True)
    assert _ask(escalation, fake) is ApprovalResult.APPROVE
    assert any("before" in g for g in fake.gets) and fake.gets[0] == {"limit": oasis.PAGE_SIZE}


# -- OASIS_API_BASE ----------------------------------------------------------------------

@pytest.mark.parametrize("base", ["http://evil.example/api", "ftp://x", "api.joinoasis.com", "https://", ""])
def test_api_base_must_be_https(base):
    with pytest.raises(ValueError):
        oasis.OasisClient("key", "room-1", base=base)


@pytest.mark.parametrize("base", [oasis.DEFAULT_BASE, "https://api.joinoasis.com/api/v1/", "http://localhost:8000"])
def test_api_base_allowed(base):
    assert oasis.OasisClient("key", "room-1", base=base).base == base.rstrip("/")


def test_bad_api_base_falls_back_to_the_dashboard_button(escalation, monkeypatch):
    order, decision = escalation
    monkeypatch.setenv("OASIS_API_KEY", "key")
    monkeypatch.setenv("OASIS_ROOM_ID", "room-1")
    monkeypatch.setenv("OASIS_API_BASE", "http://evil.example")
    t = threading.Timer(0.1, approval.answer_now, (order, decision, True))
    t.start()
    assert approval.request_approval(order, decision, timeout_s=2, backend=oasis.OasisBackend(poll_s=0.01)) \
        is ApprovalResult.APPROVE
    t.join()


# -- the store ------------------------------------------------------------------------------

def test_list_pending_skips_bad_and_vanishing_files(escalation):
    order, decision = escalation
    fallback.submit(order, decision)
    pending = fallback.approval_dir() / "pending"
    (pending / "bad.json").write_text("{not json")
    (pending / "empty.json").write_text("{}")
    (pending / "partial.json").write_text(json.dumps({"order": {"id": "x"}}))
    [item] = fallback.list_pending()
    assert item["order"]["id"] == order.id


def test_list_pending_survives_a_file_deleted_mid_listing(escalation, monkeypatch):
    order, decision = escalation
    path = fallback.submit(order, decision)
    real = type(path).read_text

    def vanishing(self, *a, **k):
        if self == path:
            self.unlink()
        return real(self, *a, **k)
    monkeypatch.setattr(type(path), "read_text", vanishing)
    assert fallback.list_pending() == []


def test_read_decisions_skips_bad_lines_and_appends_after_partial_line(escalation):
    order, decision = escalation
    other = dataclasses.replace(order, id="other-1")
    path = fallback.approval_dir() / approval.DECISIONS_FILE
    approval.answer_now(order, decision, approve=True)
    with path.open("a") as f:
        f.write("garbage\n\n" + '{"order_id": "half')  # crash mid-write: no trailing newline
    assert [d.order_id for d in approval.read_decisions()] == [order.id]
    approval.answer_now(other, dataclasses.replace(decision, order_id="other-1"), approve=False)
    assert [d.order_id for d in approval.read_decisions()] == [order.id, "other-1"]


def test_file_names_do_not_collide():
    names = {fallback._safe(i) for i in ("a/b", "a_b", "a b", "A/B", "a:b")}
    assert len(names) == 5
    assert fallback._safe("2026-01-27-H19-INC") == fallback._safe("2026-01-27-H19-INC")


def test_unreadable_answer_file_counts_as_no_answer(escalation):
    order, decision = escalation
    fallback.submit(order, decision)
    fallback._answer_path(order.id).parent.mkdir(parents=True, exist_ok=True)
    fallback._answer_path(order.id).write_text('{"result": ')
    assert fallback.read_answer(order.id) is None


def test_cli(escalation, capsys):
    from approval.__main__ import main
    order, decision = escalation
    assert main(["approve", order.id]) == 1  # nothing waiting: no stray answer file
    assert fallback.read_answer(order.id) is None
    fallback.submit(order, decision)
    assert main(["list"]) == 0 and order.id in capsys.readouterr().out
    assert main(["approve", order.id]) == 0
    assert fallback.read_answer(order.id)[0] is ApprovalResult.APPROVE

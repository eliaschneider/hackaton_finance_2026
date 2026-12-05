"""Person B: dashboard -> Oasis -> read back. The person decides on the dashboard; Oasis carries
the escalation and the answer, and the verdict is what pick_reply reads back. Fake client only."""

from datetime import datetime, timedelta, timezone

from approval import oasis
from contracts.schemas import ApprovalResult, load_fixture

ORDER, DEC = load_fixture("orders")[2], load_fixture("decisions")[2]


class FakeClient:
    """Stores posted messages like the live API: sender_type human, sender_id only, sent_at."""

    def __init__(self, echo=True):
        self.msgs, self.echo, self.t = [], echo, datetime(2026, 12, 5, 19, 0, tzinfo=timezone.utc)

    def whoami(self):
        oasis._NAMES["u1"] = "Risk Officer"
        return "Risk Officer"

    def post_message(self, content, key):
        self.t += timedelta(seconds=1)
        m = {"id": f"m{len(self.msgs)}", "content": content, "sender_type": "human", "sender_id": "u1",
             "sent_at": self.t.isoformat()}
        if self.echo or content.startswith("ESCALATION"):
            self.msgs.append(m)
        return m

    def list_messages(self, limit=20, max_pages=1):
        return list(reversed(self.msgs))


def test_approve_is_read_back_from_oasis():
    c = FakeClient()
    req = oasis.post_request(ORDER, DEC, client=c)
    got = oasis.answer_and_read_back(ORDER.id, True, req, client=c, wait_s=0)
    assert got == (ApprovalResult.APPROVE, "oasis:Risk Officer")


def test_reject_is_read_back_from_oasis():
    c = FakeClient()
    req = oasis.post_request(ORDER, DEC, client=c)
    assert oasis.answer_and_read_back(ORDER.id, False, req, client=c, wait_s=0)[0] == ApprovalResult.REJECT


def test_answer_not_seen_in_oasis_is_not_an_approval():
    c = FakeClient(echo=False)  # the answer never shows up in the room
    req = oasis.post_request(ORDER, DEC, client=c)
    assert oasis.answer_and_read_back(ORDER.id, True, req, client=c, wait_s=0, poll_s=0) is None


def test_the_escalation_text_itself_never_counts_as_an_answer():
    c = FakeClient()
    req = oasis.post_request(ORDER, DEC, client=c)  # its text contains "APPROVE <order id>"
    assert oasis.pick_reply(c.list_messages(), req["request_id"], ORDER.id, req["since"]) is None


def test_sender_id_resolves_to_a_name_or_a_short_id():
    oasis._NAMES.clear()
    assert oasis._sender({"sender_id": "a665ce12-1d22"}) == "user-a665ce12"
    oasis._NAMES["a665ce12-1d22"] = "Hackaton Dec 2026"
    assert oasis._sender({"sender_id": "a665ce12-1d22"}) == "Hackaton Dec 2026"


def test_answers_from_the_desk_account_show_the_risk_officer_name(monkeypatch):
    # whoami labels the key's account with the risk officer's name (default "Oishi").
    class Http:
        def get(self, url, headers=None, timeout=None):
            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {"user_id": "u-desk", "name": "Hackaton Dec 2026"}

            return R()

    monkeypatch.delenv("OASIS_APPROVER_NAME", raising=False)
    c = oasis.OasisClient("k", "room", session=Http())
    assert c.whoami() == "Oishi"
    assert oasis._sender({"sender_id": "u-desk"}) == "Oishi"
    monkeypatch.setenv("OASIS_APPROVER_NAME", "Risk Desk")
    assert c.whoami() == "Risk Desk"

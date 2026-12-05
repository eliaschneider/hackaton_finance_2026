"""Owner: Person B.

Oasis human approval of escalated orders, through the Oasis REST API.

Checked against https://joinoasis.com/docs/api on 2026-12-05:
  base URL   https://api.joinoasis.com/api/v1, header X-API-Key: <workspace API key>
  POST /rooms/{room_id}/messages   body {"content", "idempotency_key", ...}; 201 returns the
                                   message with id, sender_type, thread_root_message_id, sent_at
  GET  /rooms/{room_id}/messages   returns {"messages": [...], "has_more", ...}; params limit, before
Why REST and not MCP: the MCP server (https://mcp.joinoasis.com/mcp) signs in through a browser
(OAuth), so a headless Python process cannot use it. The REST key is created in Settings -> API.
The docs have no endpoint to create an approval card (pending-approvals is read-only and only for
teammate tool calls), so we post a message to a room and read the human's reply.

UNVERIFIED (not documented; check with --probe and adjust _reply_verdict / _sender):
  - whether thread replies appear in GET /rooms/{room_id}/messages (we accept both thread replies
    and main-room messages that are exactly "APPROVE <order_id>" or "REJECT <order_id>"),
  - the field holding the sender's name, and the sender_type value for humans (HUMAN_SENDER_TYPES;
    a message whose sender_type is present and not in that set is ignored),
  - the meaning of the `before` paging parameter (list_messages follows has_more for at most
    MAX_PAGES pages, using the oldest message id; a wrong guess only costs extra requests).

Fail closed: only an exact command, or a thread reply that is one approve token, approves. Any
reject or negation word in a thread reply rejects; anything else is "no answer yet". Our own
request messages (id we posted, or text starting "ESCALATION") are never answers. A message with
no parseable sent_at, or sent before our request, is ignored. If the POST response has no
sent_at, the local clock at post time is used instead.

OASIS_API_BASE: the API key is sent to whatever host it names, so it must be https (plain http
only for localhost); a host outside joinoasis.com is logged as a warning.

While waiting, the request is also mirrored to the dashboard store (channel "oasis"), and a
dashboard click answers it too. If Oasis is down, the dashboard button still decides.

Probe: python -m approval.oasis --probe   (posts the fixture escalation, waits 60 s)
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import requests

from approval import fallback
from contracts.schemas import ApprovalResult, Decision, Order

log = logging.getLogger(__name__)

DEFAULT_BASE = "https://api.joinoasis.com/api/v1"
POLL_S = 3.0
HTTP_TIMEOUT_S = 10.0
PAGE_SIZE = 50
MAX_PAGES = 3
HUMAN_SENDER_TYPES = frozenset({"user", "human", "member", "person"})
_NAMES: dict[str, str] = {}  # sender_id -> display name, filled by OasisClient.whoami()
# The risk officer's name as shown on the desk and in the approval record. Messages from the key's
# account (the one the desk posts answers with) are labelled with it instead of the account name.
APPROVER_NAME_DEFAULT = "Oishi"


def approver_name(account_name: str = "") -> str:
    return os.environ.get("OASIS_APPROVER_NAME") or APPROVER_NAME_DEFAULT or account_name
REQUEST_PREFIX = "ESCALATION"

_APPROVE_TOKEN = re.compile(r"(approve[d]?|yes|✅|👍)[.!]*", re.IGNORECASE)
_REJECT_WORD = re.compile(
    r"\b(reject\w*|no|nope|n|not|never|deny|denied|decline\w*|refuse\w*|block\w*|disapprove\w*"
    r"|cancel\w*|stop|abort|\w+n['’]t)\b|❌|👎",
    re.IGNORECASE,
)


def configured() -> bool:
    return bool(os.environ.get("OASIS_API_KEY") and os.environ.get("OASIS_ROOM_ID"))


def validate_base(base: str) -> str:
    """The API key goes to this host: https only (http for localhost, for tests)."""
    url = urlparse(base)
    host = url.hostname or ""
    if not (url.scheme == "https" and host) and not (
            url.scheme == "http" and host in ("localhost", "127.0.0.1", "::1")):
        raise ValueError(f"OASIS_API_BASE must be an https URL, got {base!r}")
    if host != "joinoasis.com" and not host.endswith(".joinoasis.com") and url.scheme == "https":
        log.warning("OASIS_API_BASE host %s is not joinoasis.com; the API key will be sent there", host)
    return base.rstrip("/")


def format_request(order: Order, decision: Decision) -> str:
    codes = ", ".join(decision.reason_codes) or "none"
    return (
        f"{REQUEST_PREFIX} (simulated trade, nothing goes to PJM)\n"
        f"Order {order.id}: {order.direction.value} {order.mw:g} MW at {order.location}, "
        f"{order.day.isoformat()} hour {order.hour:02d} ET, model {order.model_id}\n"
        f"Governor: {decision.verdict.value} ({codes}); tier {decision.tier}, "
        f"limit {decision.tier_limit_mw:g} MW; Grid Events Index {decision.index_level:g}\n"
        f"Agent's reason: {order.reason}\n"
        f"Reply in this thread with APPROVE or REJECT "
        f"(or post exactly 'APPROVE {order.id}' in the room). No answer means REJECT."
    )


def _command_verdict(text: str, order_id: str) -> ApprovalResult | None:
    """Exact room command: the whole message is `APPROVE <order_id>` or `REJECT <order_id>`."""
    m = re.fullmatch(rf"\s*((?i:approve|reject))\s+{re.escape(order_id)}\s*", text)
    return ApprovalResult(m.group(1).upper()) if m else None


def _thread_verdict(text: str) -> ApprovalResult | None:
    """Thread reply: any reject or negation word rejects; approve only if it is one approve token."""
    if _REJECT_WORD.search(text):
        return ApprovalResult.REJECT
    if _APPROVE_TOKEN.fullmatch(text.strip()):
        return ApprovalResult.APPROVE
    return None


def _ts(value: Any) -> datetime | None:
    """Parse an ISO time; naive times are taken as UTC so comparisons never raise."""
    if isinstance(value, datetime):
        ts = value
    else:
        try:
            ts = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
        except ValueError:
            return None
    return ts.replace(tzinfo=timezone.utc) if ts and ts.tzinfo is None else ts


def _sender(msg: dict) -> str:
    sender = msg.get("sender") if isinstance(msg.get("sender"), dict) else {}
    for name in (msg.get("sender_name"), msg.get("author_name"), sender.get("name"), msg.get("user_name")):
        if name:
            return str(name)
    # The live API (checked Dec 5) sends only sender_id; names come from GET /me (see whoami).
    sid = msg.get("sender_id")
    return _NAMES.get(str(sid), f"user-{str(sid)[:8]}") if sid else "unknown"


def _is_ours(msg: dict, request_id: str, own_ids: frozenset[str]) -> bool:
    text = str(msg.get("content") or "").lstrip()
    return (str(msg.get("id")) in own_ids or msg.get("id") == request_id
            or text.upper().startswith(REQUEST_PREFIX))


def _is_human(msg: dict) -> bool:
    sender_type = msg.get("sender_type")
    return sender_type is None or str(sender_type).lower() in HUMAN_SENDER_TYPES


def _reply_verdict(msg: dict, request_id: str, order_id: str,
                   own_ids: frozenset[str] = frozenset()) -> ApprovalResult | None:
    """Verdict carried by one room message, or None if it is not an answer to our request."""
    if _is_ours(msg, request_id, own_ids) or not _is_human(msg):
        return None
    text = str(msg.get("content") or "")
    command = _command_verdict(text, order_id)
    if command is not None:
        return command
    in_thread = request_id in (msg.get("thread_root_message_id"), msg.get("reply_to_message_id"))
    return _thread_verdict(text) if in_thread else None


def pick_reply(messages: list[dict], request_id: str, order_id: str, since: datetime | str | None,
               own_ids: frozenset[str] = frozenset()) -> tuple[ApprovalResult, str] | None:
    """First answer to our request in a list of room messages, oldest first, or None.

    Pure: the same fail-closed rules whether the messages came from the REST API or were fetched
    through the Oasis MCP server (approval/relay.py). With no usable `since`, nothing is accepted.
    """
    start = _ts(since)
    if start is None:
        return None
    dated = [(t, m) for m in messages if (t := _ts(m.get("sent_at")))]
    for sent, msg in sorted(dated, key=lambda x: x[0]):
        if sent < start:
            continue
        verdict = _reply_verdict(msg, request_id, order_id, own_ids)
        if verdict is not None:
            return verdict, f"oasis:{_sender(msg)}"
    return None


class OasisClient:
    """Thin REST client. `session` is injectable for tests."""

    def __init__(self, api_key: str, room_id: str, base: str = DEFAULT_BASE,
                 session: Any = None) -> None:
        self.room_id = room_id
        self.base = validate_base(base)
        self.http = session or requests.Session()
        self.headers = {"X-API-Key": api_key, "Content-Type": "application/json"}
        self.posted_ids: set[str] = set()

    @classmethod
    def from_env(cls, session: Any = None) -> "OasisClient":
        return cls(os.environ["OASIS_API_KEY"], os.environ["OASIS_ROOM_ID"],
                   os.environ.get("OASIS_API_BASE") or DEFAULT_BASE, session)

    def whoami(self) -> str:
        """Name of the key's user (GET /me), remembered so messages from that id show the name."""
        try:
            r = self.http.get(f"{self.base}/me", headers=self.headers, timeout=HTTP_TIMEOUT_S)
            r.raise_for_status()
            me = r.json()
            name = approver_name(str(me.get("name") or ""))
            if me.get("user_id") and name:
                _NAMES[str(me["user_id"])] = name
            return name
        except Exception:
            return ""

    def post_message(self, content: str, idempotency_key: str) -> dict:
        r = self.http.post(f"{self.base}/rooms/{self.room_id}/messages", headers=self.headers,
                           json={"content": content, "idempotency_key": idempotency_key},
                           timeout=HTTP_TIMEOUT_S)
        r.raise_for_status()
        msg = r.json()
        if isinstance(msg, dict) and msg.get("id") is not None:
            self.posted_ids.add(str(msg["id"]))
        return msg

    def _get_page(self, limit: int, before: str | None) -> dict:
        params: dict[str, Any] = {"limit": limit}
        if before:
            params["before"] = before
        r = self.http.get(f"{self.base}/rooms/{self.room_id}/messages", headers=self.headers,
                          params=params, timeout=HTTP_TIMEOUT_S)
        r.raise_for_status()
        return r.json()

    def list_messages(self, limit: int = PAGE_SIZE, max_pages: int = MAX_PAGES) -> list[dict]:
        """Recent messages, following has_more (by `before` = oldest id) up to max_pages pages.

        The page order and the `before` semantics are unverified, so no early stop.
        """
        out: list[dict] = []
        before: str | None = None
        for _ in range(max_pages):
            data = self._get_page(limit, before)
            page = list(data.get("messages", []))
            out.extend(page)
            dated = [(t, m) for m in page if (t := _ts(m.get("sent_at"))) and m.get("id") is not None]
            if not data.get("has_more") or not dated:
                break
            oldest = str(min(dated, key=lambda x: x[0])[1]["id"])
            if oldest == before:
                break
            before = oldest
        return out

    def find_reply(self, request_id: str, order_id: str,
                   since: datetime | str | None) -> tuple[ApprovalResult, str] | None:
        """First answer to our request, oldest first. With no usable `since`, nothing is accepted."""
        return pick_reply(self.list_messages(), request_id, order_id, since, frozenset(self.posted_ids))


class OasisBackend:
    """Backend for request_approval: post to the room, poll Oasis and the dashboard store."""

    name = "oasis"

    def __init__(self, client: OasisClient | None = None, poll_s: float = POLL_S) -> None:
        self.client = client
        self.poll_s = poll_s

    def _post(self, order: Order, decision: Decision) -> tuple[OasisClient | None, str | None, datetime]:
        """(client, request id, lower bound for replies). Any failure leaves the dashboard button only."""
        posted_at = datetime.now(timezone.utc)
        try:
            client = self.client or OasisClient.from_env()
            key = f"approval-{order.id}-{int(time.time())}"
            text = format_request(order, decision)
            msg = client.post_message(text, key)
            _audit_escalation(order, decision, msg, text, getattr(client, "room_id", None))
            return client, str(msg["id"]), _ts(msg.get("sent_at")) or posted_at
        except Exception:
            log.exception("Oasis request for %s failed; the dashboard button still decides", order.id)
            return None, None, posted_at

    def ask(self, order: Order, decision: Decision, timeout_s: float) -> tuple[ApprovalResult, str] | None:
        fallback.submit(order, decision, channel="oasis")
        try:
            client, request_id, since = self._post(order, decision)
            return self._poll(client, request_id, order.id, timeout_s, since)
        finally:
            fallback.clear(order.id)

    def _poll_once(self, client: OasisClient | None, request_id: str | None, order_id: str,
                   since: datetime | str | None) -> tuple[ApprovalResult, str] | None:
        try:
            got = fallback.read_answer(order_id)
            if got is None and client is not None and request_id is not None:
                got = client.find_reply(request_id, order_id, since)
            return got
        except Exception:  # one bad poll (5xx, timeout, bad JSON) must not end the wait
            log.exception("poll failed for %s; will retry", order_id)
            return None

    def _poll(self, client: OasisClient | None, request_id: str | None, order_id: str,
              timeout_s: float, since: datetime | str | None = None) -> tuple[ApprovalResult, str] | None:
        deadline = time.monotonic() + timeout_s
        while True:
            got = self._poll_once(client, request_id, order_id, since)
            if got is not None:
                return got
            if time.monotonic() >= deadline:
                return None
            time.sleep(min(self.poll_s, max(0.0, deadline - time.monotonic())))


def _probe() -> None:
    from dotenv import load_dotenv

    from approval import request_approval
    from contracts.schemas import load_fixture

    load_dotenv()
    os.environ["APPROVAL_BACKEND"] = "oasis"
    order = load_fixture("orders")[2]
    decision = load_fixture("decisions")[2]
    print(format_request(order, decision))
    print("result:", request_approval(order, decision, timeout_s=60).value)


if __name__ == "__main__":
    import sys

    if "--probe" in sys.argv:
        _probe()
    else:
        print(__doc__)


# ---------------------------------------------------------------------------
# Dashboard round trip: the person decides on the dashboard, Oasis carries both messages.
# The escalation and the person's answer are posted to the room through the API, and the answer
# is read back from Oasis and judged by pick_reply (the same fail-closed rules as above). Nobody
# needs the Oasis app, and the agent never posts an answer: only a dashboard click does.
# ---------------------------------------------------------------------------

READBACK_S = 12.0


def post_request(order: Order, decision: Decision, client: "OasisClient | None" = None) -> dict:
    """Post the escalation to the room. Returns {"request_id", "since"} to keep for the answer."""
    client = client or OasisClient.from_env()
    posted_at = datetime.now(timezone.utc)
    text = format_request(order, decision)
    msg = client.post_message(text, f"approval-{order.id}-{int(time.time())}")
    req = {"request_id": str(msg["id"]), "since": (_ts(msg.get("sent_at")) or posted_at).isoformat()}
    _audit_escalation(order, decision, msg, text, getattr(client, "room_id", None))
    return req


def _audit_escalation(order: Order, decision: Decision, msg: dict, text: str, room_id: str | None) -> None:
    from approval import audit

    audit.record("escalation_posted", order.id, channel="oasis", oasis_room_id=room_id,
                 oasis_message_id=str(msg.get("id")), oasis_sent_at=msg.get("sent_at"), text=text,
                 day=order.day.isoformat(), hour=order.hour, direction=order.direction.value, mw=order.mw,
                 tier=decision.tier, tier_limit_mw=decision.tier_limit_mw,
                 reason_codes=list(decision.reason_codes), example=order.id.startswith("EXAMPLE"))


def answer_and_read_back(order_id: str, approve: bool, request: dict, client: "OasisClient | None" = None,
                         wait_s: float = READBACK_S, poll_s: float = 1.5) -> tuple[ApprovalResult, str] | None:
    """Post the person's answer to the room, then read the room until pick_reply finds it.

    Returns (verdict, "oasis:<sender>") as read back from Oasis, or None if it did not come back in
    time. The caller treats None as "Oasis did not confirm", never as an approval.
    """
    client = client or OasisClient.from_env()
    client.whoami()
    from approval import audit

    word = "APPROVE" if approve else "REJECT"
    sent = client.post_message(f"{word} {order_id}", f"answer-{order_id}-{int(time.time())}")
    audit.record("answer_posted", order_id, channel="oasis", text=f"{word} {order_id}",
                 oasis_message_id=str(sent.get("id")), oasis_sent_at=sent.get("sent_at"),
                 request_message_id=request["request_id"], example=order_id.startswith("EXAMPLE"))
    deadline = time.monotonic() + wait_s
    while True:
        found = pick_reply(client.list_messages(limit=20, max_pages=1), request["request_id"], order_id,
                           request["since"])
        if found is not None or time.monotonic() >= deadline:
            break
        time.sleep(poll_s)
    if found is None:
        audit.record("not_confirmed", order_id, channel="oasis", request_message_id=request["request_id"],
                     example=order_id.startswith("EXAMPLE"))
    else:
        audit.record("read_back", order_id, channel="oasis", verdict=found[0].value, approver=found[1],
                     request_message_id=request["request_id"], example=order_id.startswith("EXAMPLE"))
    return found

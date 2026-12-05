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
    and main-room messages that name the order id),
  - the field holding the sender's name, and the sender_type value for humans.

While waiting, the request is also mirrored to the dashboard store (channel "oasis"), and a
dashboard click answers it too. If Oasis is down, the dashboard button still decides.

Probe: python -m approval.oasis --probe   (posts the fixture escalation, waits 60 s)
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone
from typing import Any

import requests

from approval import fallback
from contracts.schemas import ApprovalResult, Decision, Order

DEFAULT_BASE = "https://api.joinoasis.com/api/v1"
POLL_S = 3.0
HTTP_TIMEOUT_S = 10.0

_APPROVE = re.compile(r"^\s*(approve[d]?|yes|y|ok|go)\b|✅|👍", re.IGNORECASE)
_REJECT = re.compile(r"^\s*(reject(ed)?|no|n|deny|denied|block)\b|❌|👎", re.IGNORECASE)
_CMD = re.compile(r"\b(approve|reject)\b", re.IGNORECASE)


def configured() -> bool:
    return bool(os.environ.get("OASIS_API_KEY") and os.environ.get("OASIS_ROOM_ID"))


def format_request(order: Order, decision: Decision) -> str:
    codes = ", ".join(decision.reason_codes) or "none"
    return (
        f"ESCALATION (simulated trade, nothing goes to PJM)\n"
        f"Order {order.id}: {order.direction.value} {order.mw:g} MW at {order.location}, "
        f"{order.day.isoformat()} hour {order.hour:02d} ET, model {order.model_id}\n"
        f"Governor: {decision.verdict.value} ({codes}); tier {decision.tier}, "
        f"limit {decision.tier_limit_mw:g} MW; Grid Events Index {decision.index_level:g}\n"
        f"Agent's reason: {order.reason}\n"
        f"Reply in this thread with APPROVE or REJECT "
        f"(or post 'APPROVE {order.id}' in the room). No answer means REJECT."
    )


def _verdict_from_text(text: str) -> ApprovalResult | None:
    if _REJECT.search(text):  # reject wins if both appear
        return ApprovalResult.REJECT
    if _APPROVE.search(text):
        return ApprovalResult.APPROVE
    return None


def _ts(value: Any) -> datetime | None:
    """Parse an ISO time; naive times are taken as UTC so comparisons never raise."""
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
    return "risk-officer"


def _reply_verdict(msg: dict, request_id: str, order_id: str) -> ApprovalResult | None:
    """Verdict carried by one room message, or None if it is not an answer to our request."""
    if msg.get("id") == request_id or str(msg.get("sender_type", "")).lower() == "agent":
        return None
    text = str(msg.get("content") or "")
    in_thread = request_id in (msg.get("thread_root_message_id"), msg.get("reply_to_message_id"))
    if in_thread:
        return _verdict_from_text(text)
    if order_id in text:
        m = _CMD.search(text)
        return ApprovalResult(m.group(1).upper()) if m else None
    return None


class OasisClient:
    """Thin REST client. `session` is injectable for tests."""

    def __init__(self, api_key: str, room_id: str, base: str = DEFAULT_BASE,
                 session: Any = None) -> None:
        self.room_id = room_id
        self.base = base.rstrip("/")
        self.http = session or requests.Session()
        self.headers = {"X-API-Key": api_key, "Content-Type": "application/json"}

    @classmethod
    def from_env(cls, session: Any = None) -> "OasisClient":
        return cls(os.environ["OASIS_API_KEY"], os.environ["OASIS_ROOM_ID"],
                   os.environ.get("OASIS_API_BASE", DEFAULT_BASE), session)

    def post_message(self, content: str, idempotency_key: str) -> dict:
        r = self.http.post(f"{self.base}/rooms/{self.room_id}/messages", headers=self.headers,
                           json={"content": content, "idempotency_key": idempotency_key},
                           timeout=HTTP_TIMEOUT_S)
        r.raise_for_status()
        return r.json()

    def list_messages(self, limit: int = 50) -> list[dict]:
        r = self.http.get(f"{self.base}/rooms/{self.room_id}/messages", headers=self.headers,
                          params={"limit": limit}, timeout=HTTP_TIMEOUT_S)
        r.raise_for_status()
        return list(r.json().get("messages", []))

    def find_reply(self, request_id: str, order_id: str,
                   since: str | None = None) -> tuple[ApprovalResult, str] | None:
        """First answer to our request. Messages sent before `since` (ours) are ignored."""
        start = _ts(since)
        for msg in sorted(self.list_messages(), key=lambda m: str(m.get("sent_at", ""))):
            sent = _ts(msg.get("sent_at"))
            if start and sent and sent < start:
                continue
            verdict = _reply_verdict(msg, request_id, order_id)
            if verdict is not None:
                return verdict, f"oasis:{_sender(msg)}"
        return None


class OasisBackend:
    """Backend for request_approval: post to the room, poll Oasis and the dashboard store."""

    name = "oasis"

    def __init__(self, client: OasisClient | None = None, poll_s: float = POLL_S) -> None:
        self.client = client
        self.poll_s = poll_s

    def ask(self, order: Order, decision: Decision, timeout_s: float) -> tuple[ApprovalResult, str] | None:
        client = self.client or OasisClient.from_env()
        fallback.submit(order, decision, channel="oasis")
        try:
            key = f"approval-{order.id}-{int(time.time())}"
            msg = client.post_message(format_request(order, decision), key)
            return self._poll(client, str(msg["id"]), order.id, timeout_s, msg.get("sent_at"))
        finally:
            fallback.clear(order.id)

    def _poll(self, client: OasisClient, request_id: str, order_id: str, timeout_s: float,
              since: str | None = None) -> tuple[ApprovalResult, str] | None:
        deadline = time.monotonic() + timeout_s
        while True:
            got = fallback.read_answer(order_id) or client.find_reply(request_id, order_id, since)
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

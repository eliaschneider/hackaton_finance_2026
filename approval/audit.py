"""Owner: Person B.

Compliance record of every approval step: append-only, hash-chained, kept permanently.

Each step is one event: escalation_posted (with the Oasis message id and the exact text),
answer_posted, read_back (verdict and approver as read from Oasis), not_confirmed, decision
(the human Decision recorded), reviewed (a manager's sign-off). Oasis is the channel, not the
record: its API documents no retention, so the copy we rely on is ours.

Two copies, written in this order:
  1. out/approvals/audit.jsonl   always; works offline. Each line carries `prev` (the previous
                                 event's hash) and `hash` (sha256 of prev + the event), so an
                                 edited, inserted or deleted line breaks the chain (verify()).
  2. MongoDB `approval_audit`    when MONGODB_URI is set: the permanent store, insert-only.
A failed write is logged and never changes a decision: the audit records, it does not decide.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from approval import fallback

log = logging.getLogger(__name__)

AUDIT_FILE = "audit.jsonl"
COLLECTION = "approval_audit"
GENESIS = "0" * 64
KINDS = ("escalation_posted", "answer_posted", "read_back", "not_confirmed", "decision", "reviewed")
_lock = threading.Lock()


def audit_path() -> Path:
    return fallback.approval_dir() / AUDIT_FILE


def _canonical(ev: dict) -> str:
    return json.dumps({k: v for k, v in ev.items() if k != "hash"}, sort_keys=True, default=str)


def _digest(prev: str, ev: dict) -> str:
    return hashlib.sha256((prev + _canonical(ev)).encode()).hexdigest()


def _last_hash(path: Path) -> str:
    if not path.exists():
        return GENESIS
    last = ""
    with path.open() as f:
        for line in f:
            if line.strip():
                last = line
    return json.loads(last)["hash"] if last else GENESIS


def _mongo():
    """The audit collection, or None. Reads only MONGODB_* from .env (never other settings)."""
    try:
        from dotenv import dotenv_values

        for k, v in dotenv_values(Path(__file__).resolve().parents[1] / ".env").items():
            if k.startswith("MONGODB_") and v and k not in os.environ:
                os.environ[k] = v
    except ImportError:
        pass
    uri = os.environ.get("MONGODB_URI")
    if not uri or time.monotonic() < _down_until[0]:
        return None  # not configured, or failed recently: use the local file without waiting again
    return _client(uri)[os.environ.get("MONGODB_DB", "ead")][COLLECTION]


@functools.lru_cache(maxsize=4)
def _client(uri: str):
    """One MongoClient per URI for the whole process. MongoClient keeps a connection pool and is
    meant to be reused; a new one per call paid a full connect and TLS handshake (~0.3 s) each read."""
    from pymongo import MongoClient

    return MongoClient(uri, serverSelectionTimeoutMS=2000, connectTimeoutMS=2000, tz_aware=True)


DOWN_FOR_S = 60.0
_down_until = [0.0]


def mark_down() -> None:
    """After a failed MongoDB call, skip MongoDB for DOWN_FOR_S seconds. Streamlit reruns every tab
    on each click, and an unreachable cluster cost a full connection timeout per read per click."""
    _down_until[0] = time.monotonic() + DOWN_FOR_S


def record(kind: str, order_id: str, **fields: Any) -> dict:
    """Append one event (file first, then MongoDB). Returns the event, or {} if it was not written."""
    if kind not in KINDS:
        raise ValueError(f"unknown audit event {kind!r}")
    try:
        with _lock:
            path = audit_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            ev = {"at": datetime.now(timezone.utc).isoformat(), "kind": kind, "order_id": order_id, **fields}
            ev["prev"] = _last_hash(path)
            ev["hash"] = _digest(ev["prev"], ev)
            with path.open("a") as f:
                f.write(json.dumps(ev, default=str) + "\n")
    except Exception:
        log.exception("audit: could not write %s for %s", kind, order_id)
        return {}
    try:
        coll = _mongo()
        if coll is not None:
            coll.insert_one(dict(ev))
    except Exception:
        mark_down()
        log.exception("audit: MongoDB copy failed for %s (the local file has it)", order_id)
    return ev


def read(path: Path | None = None) -> list[dict]:
    """Events from the local file, oldest first."""
    path = path or audit_path()
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            out.append({"kind": "corrupt", "raw": line})
    return out


def read_store() -> tuple[list[dict], str]:
    """(events oldest first, source). MongoDB when reachable (the permanent copy), else the file."""
    try:
        coll = _mongo()
        if coll is not None:
            evs = [{k: v for k, v in d.items() if k != "_id"} for d in coll.find().sort("at", 1)]
            return [{**e, "at": e["at"].isoformat() if hasattr(e["at"], "isoformat") else e["at"]}
                    for e in evs], "MongoDB"
    except Exception:
        mark_down()
        log.exception("audit: MongoDB read failed; using the local file")
    return read(), "local file"


def verify(events: list[dict]) -> tuple[bool, str]:
    """Check the hash chain. (ok, message): the first broken link is named."""
    prev = GENESIS
    for i, ev in enumerate(events):
        if ev.get("prev") != prev or ev.get("hash") != _digest(prev, ev):
            return False, f"chain broken at event {i + 1} of {len(events)} ({ev.get('kind')} {ev.get('order_id')})"
        prev = ev["hash"]
    return True, f"intact: {len(events)} events"


def verify_chains(events: list[dict]) -> tuple[bool, str]:
    """Check a store that holds several writers' chains (MongoDB: the laptop and the hosted copy each
    append their own chain). Every event must hash correctly (no edits), point at GENESIS or an event
    that is present (no deletions), and no two events may claim the same predecessor (no insertions)."""
    by_hash = {e.get("hash"): e for e in events}
    children: dict[str, int] = {}
    for i, ev in enumerate(events):
        prev = ev.get("prev")
        if ev.get("hash") != _digest(prev or "", ev):
            return False, f"event {i + 1} of {len(events)} was changed ({ev.get('kind')} {ev.get('order_id')})"
        if prev != GENESIS and prev not in by_hash:
            return False, f"an event before {ev.get('kind')} {ev.get('order_id')} is missing"
        children[prev] = children.get(prev, 0) + 1
        if children[prev] > 1 and prev != GENESIS:
            return False, f"an event was inserted next to {ev.get('kind')} {ev.get('order_id')}"
    starts = children.get(GENESIS, 0)
    return True, f"intact: {len(events)} events in {starts} chain{'s' if starts != 1 else ''}"


def summary(events: list[dict]) -> list[dict]:
    """One row per order for the manager: what was asked, how it was answered, by whom, how fast."""
    rows: dict[str, dict] = {}
    for ev in events:
        oid = ev.get("order_id")
        if not oid:
            continue
        r = rows.setdefault(oid, {"order_id": oid, "example": False, "channel": "dashboard", "asked_mw": None,
                                  "escalated_at": None, "verdict": None, "approved_mw": None,
                                  "approver": None, "decided_at": None, "reviewed_by": None})
        k = ev["kind"]
        r["example"] = r["example"] or bool(ev.get("example"))
        if k == "escalation_posted":
            r.update(escalated_at=ev["at"], asked_mw=ev.get("mw"), channel="oasis")
        elif k == "read_back":
            r.update(verdict=ev.get("verdict"), approver=ev.get("approver"), decided_at=ev["at"])
        elif k == "not_confirmed" and r["verdict"] is None:
            r["verdict"] = "NOT CONFIRMED"
        elif k == "decision":
            r.update(verdict=ev.get("verdict"), approved_mw=ev.get("approved_mw"), approver=ev.get("approver"),
                     decided_at=ev.get("decided_at") or ev["at"])
            r["asked_mw"] = r["asked_mw"] if r["asked_mw"] is not None else ev.get("mw")
        elif k == "reviewed":
            r["reviewed_by"] = f"{ev.get('reviewer')} at {ev['at'][:16]}"
    for r in rows.values():
        try:
            secs = (datetime.fromisoformat(str(r["decided_at"])) - datetime.fromisoformat(str(r["escalated_at"])))
            r["seconds_to_decide"] = round(secs.total_seconds(), 1)
        except Exception:
            r["seconds_to_decide"] = None
    return sorted(rows.values(), key=lambda r: str(r["escalated_at"] or r["decided_at"] or ""), reverse=True)

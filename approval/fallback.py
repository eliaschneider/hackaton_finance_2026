"""Owner: Person B.

Dashboard approve/reject button: a file-based store of pending approvals.

Layout under APPROVAL_DIR (default out/approvals/):
  pending/<order_id>.json   written by submit(); the order, the governor's decision, submitted_at
  answers/<order_id>.json   written by answer() when the human clicks; verdict and approver
  decisions.jsonl           human Decisions, appended by approval.record_decision()

The dashboard reads list_pending() and calls answer(). request_approval() with the
"dashboard" backend calls submit() and then wait(), so it also works when the waiting
process is separate from the Streamlit app.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from contracts.schemas import ApprovalResult, Decision, Order

log = logging.getLogger(__name__)

POLL_S = 0.5
ROOT = Path(__file__).resolve().parents[1]


def approval_dir() -> Path:
    """APPROVAL_DIR (relative paths are taken from the repo root), else <repo>/out/approvals."""
    path = Path(os.environ.get("APPROVAL_DIR") or "out/approvals")
    return path if path.is_absolute() else ROOT / path


def _safe(order_id: str) -> str:
    """File stem: readable prefix plus a hash of the raw id, so two ids never share a file."""
    readable = re.sub(r"[^A-Za-z0-9_.-]", "_", order_id)[:80]
    return f"{readable}-{hashlib.sha1(order_id.encode()).hexdigest()[:10]}"


def _write_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=1))
    os.replace(tmp, path)


def _pending_path(order_id: str) -> Path:
    return approval_dir() / "pending" / f"{_safe(order_id)}.json"


def _answer_path(order_id: str) -> Path:
    return approval_dir() / "answers" / f"{_safe(order_id)}.json"


def submit(order: Order, decision: Decision, channel: str = "dashboard") -> Path:
    """Write a pending request. Clears any stale answer for the same order."""
    _answer_path(order.id).unlink(missing_ok=True)
    path = _pending_path(order.id)
    _write_atomic(path, {
        "order": order.to_dict(),
        "decision": decision.to_dict(),
        "channel": channel,
        "submitted_at": datetime.now(timezone.utc).isoformat(),
    })
    return path


def list_pending() -> list[dict]:
    """Pending requests with no answer yet, oldest first. Each has order, decision, channel."""
    folder = approval_dir() / "pending"
    if not folder.exists():
        return []
    out = []
    for p in sorted(folder.glob("*.json")):
        try:  # a waiter may clear() a file between glob and read; skip bad or vanished items
            item = json.loads(p.read_text())
            if not _answer_path(item["order"]["id"]).exists():
                item["submitted_at"] = str(item["submitted_at"])
                out.append(item)
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("skipping unreadable pending file %s", p)
    return sorted(out, key=lambda i: i["submitted_at"])


def answer(order_id: str, approve: bool, approver: str = "dashboard") -> None:
    """Called by the dashboard button (or the CLI)."""
    _write_atomic(_answer_path(order_id), {
        "order_id": order_id,
        "result": (ApprovalResult.APPROVE if approve else ApprovalResult.REJECT).value,
        "approver": approver,
        "answered_at": datetime.now(timezone.utc).isoformat(),
    })


def read_answer(order_id: str) -> tuple[ApprovalResult, str] | None:
    """The recorded click, or None. An unreadable or mismatched file counts as no answer."""
    try:
        data = json.loads(_answer_path(order_id).read_text())
        if data["order_id"] != order_id:
            return None
        return ApprovalResult(data["result"]), str(data.get("approver") or "dashboard")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("unreadable answer for %s; ignored", order_id)
        return None


def is_pending(order_id: str) -> bool:
    return _pending_path(order_id).exists() and not _answer_path(order_id).exists()


def clear(order_id: str) -> None:
    _pending_path(order_id).unlink(missing_ok=True)


def wait(order_id: str, timeout_s: float) -> tuple[ApprovalResult, str] | None:
    """Poll for an answer until timeout. None means no answer in time."""
    deadline = time.monotonic() + timeout_s
    while True:
        got = read_answer(order_id)
        if got is not None:
            return got
        if time.monotonic() >= deadline:
            return None
        time.sleep(min(POLL_S, max(0.0, deadline - time.monotonic())))


class DashboardBackend:
    """Backend for request_approval: submit, then wait for the dashboard button."""

    name = "dashboard"

    def ask(self, order: Order, decision: Decision, timeout_s: float) -> tuple[ApprovalResult, str] | None:
        submit(order, decision)
        try:
            return wait(order.id, timeout_s)
        finally:
            clear(order.id)

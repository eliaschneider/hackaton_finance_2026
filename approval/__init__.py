"""Owner: Person B.

Contract: request_approval(order, decision) -> contracts.schemas.ApprovalResult
(APPROVE or REJECT; REJECT on timeout). Oasis and the dashboard button are interchangeable behind it.

Backend: APPROVAL_BACKEND in .env, "dashboard" (default) or "oasis". "oasis" needs
OASIS_API_KEY and OASIS_ROOM_ID; without them it falls back to "dashboard".
Timeout: approval_timeout_s in policy.yaml (top level, or under sizing/checks), else 120 s.

Fails closed: a timeout, a missing answer or any exception returns REJECT.
Every answer is recorded as a human Decision in out/approvals/decisions.jsonl
(APPROVE + HUMAN_APPROVED, or BLOCK + HUMAN_REJECTED).

The dashboard card has two ways in:
  - request_approval(...)       blocks until an answer (the Oasis path, or a separate process)
  - answer_now(order, decision, approve)  records a click right away; no waiting
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import yaml

from approval import fallback
from contracts.schemas import ApprovalResult, Decision, Order, Verdict

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 120.0
POLICY_PATH = Path("policy.yaml")
DECISIONS_FILE = "decisions.jsonl"


class Backend(Protocol):
    name: str

    def ask(self, order: Order, decision: Decision,
            timeout_s: float) -> tuple[ApprovalResult, str] | None: ...


def timeout_from_policy(path: Path = POLICY_PATH) -> float:
    try:
        policy = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return DEFAULT_TIMEOUT_S
    for section in (policy, policy.get("approval") or {}, policy.get("sizing") or {},
                    policy.get("checks") or {}):
        if isinstance(section, dict) and section.get("approval_timeout_s") is not None:
            return float(section["approval_timeout_s"])
    return DEFAULT_TIMEOUT_S


def get_backend(name: str | None = None) -> Backend:
    from approval import oasis

    name = (name or os.environ.get("APPROVAL_BACKEND") or "dashboard").lower()
    if name == "oasis":
        if oasis.configured():
            return oasis.OasisBackend()
        log.warning("APPROVAL_BACKEND=oasis but OASIS_API_KEY/OASIS_ROOM_ID missing; using dashboard")
    return fallback.DashboardBackend()


def human_decision(order: Order, decision: Decision, result: ApprovalResult,
                   approver: str, timed_out: bool = False) -> Decision:
    """The second Decision for the same order, written by the human (TEAM-PLAN section 3)."""
    approve = result is ApprovalResult.APPROVE
    codes = ["HUMAN_APPROVED"] if approve else ["HUMAN_REJECTED"]
    if timed_out:
        codes.append("APPROVAL_TIMEOUT")
    limit = decision.tier_limit_mw if decision.tier_limit_mw > 0 else order.mw
    return Decision(
        order_id=order.id,
        verdict=Verdict.APPROVE if approve else Verdict.BLOCK,
        approved_mw=min(order.mw, limit) if approve else 0.0,
        reason_codes=codes,
        tier=decision.tier,
        tier_limit_mw=decision.tier_limit_mw,
        index_level=decision.index_level,
        approver=approver,
        decided_at=datetime.now(timezone.utc),
    )


def record_decision(d: Decision) -> None:
    path = fallback.approval_dir() / DECISIONS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(d.to_dict()) + "\n")


def read_decisions() -> list[Decision]:
    """Human decisions recorded so far; the latest per order wins when the caller dedupes."""
    path = fallback.approval_dir() / DECISIONS_FILE
    if not path.exists():
        return []
    return [Decision.from_dict(json.loads(line)) for line in path.read_text().splitlines() if line]


def _safe_record(order: Order, decision: Decision, result: ApprovalResult,
                 approver: str, timed_out: bool = False) -> None:
    try:
        record_decision(human_decision(order, decision, result, approver, timed_out))
    except Exception:  # recording must never turn a REJECT into anything else
        log.exception("could not record human decision for %s", getattr(order, "id", "?"))


def request_approval(order: Order, decision: Decision, *, timeout_s: float | None = None,
                     backend: Backend | str | None = None) -> ApprovalResult:
    """Ask a human to approve an escalated order. APPROVE or REJECT; REJECT on timeout or error."""
    approver, result, timed_out = "system", ApprovalResult.REJECT, False
    try:
        if decision.verdict is not Verdict.ESCALATE or decision.order_id != order.id:
            raise ValueError(f"not an escalation for this order: {decision.order_id} {decision.verdict}")
        be = backend if backend is not None and not isinstance(backend, str) else get_backend(backend)
        wait = timeout_from_policy() if timeout_s is None else float(timeout_s)
        got = be.ask(order, decision, wait)
        if got is None:
            timed_out, approver = True, be.name
        else:
            result, approver = ApprovalResult(got[0]), got[1]
    except Exception:
        log.exception("approval failed for %s; REJECT", getattr(order, "id", "?"))
        result = ApprovalResult.REJECT
    _safe_record(order, decision, result, approver, timed_out)
    return result


def answer_now(order: Order, decision: Decision, approve: bool,
               approver: str = "dashboard") -> ApprovalResult:
    """Dashboard click: record and return at once. Errors give REJECT.

    If a request_approval call is waiting on this order (Oasis or dashboard backend), the click
    is handed to it as the answer and that call records the decision.
    """
    try:
        result = ApprovalResult.APPROVE if approve else ApprovalResult.REJECT
        if decision.verdict is not Verdict.ESCALATE or decision.order_id != order.id:
            raise ValueError("not an escalation for this order")
    except Exception:
        log.exception("answer_now failed; REJECT")
        result = ApprovalResult.REJECT
    if fallback.is_pending(order.id):  # a request_approval call is waiting: let it record
        fallback.answer(order.id, result is ApprovalResult.APPROVE, approver)
    else:
        _safe_record(order, decision, result, approver)
    return result


__all__ = ["request_approval", "answer_now", "read_decisions", "human_decision",
           "get_backend", "timeout_from_policy"]

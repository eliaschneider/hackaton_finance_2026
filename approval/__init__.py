"""Owner: Person B.

Contract: request_approval(order, decision) -> contracts.schemas.ApprovalResult
(APPROVE or REJECT). Oasis and the dashboard button are interchangeable behind it.

Backend: APPROVAL_BACKEND in .env, "dashboard" (default) or "oasis". "oasis" needs
OASIS_API_KEY and OASIS_ROOM_ID; without them it falls back to "dashboard". .env is read from
the repo root by get_backend(); policy.yaml and out/approvals/ are also resolved from the repo
root, not the working directory.
Timeout: approval_timeout_s in policy.yaml (top level, or under sizing/checks), else 120 s.

Fails closed: a timeout, a missing answer or any exception returns REJECT. The first human
Decision recorded for an order is final; later answers (a click after the timeout, a second
reply) are refused and get the recorded result back.

Recorded in out/approvals/decisions.jsonl, one Decision per order:
  APPROVE + HUMAN_APPROVED       approved_mw = min(order.mw, tier_limit_mw)
  BLOCK   + HUMAN_REJECTED       a human said no
  BLOCK   + TIER_CAP             a human said yes but the limit in force is 0 MW
  BLOCK   + INTERNAL_ERROR       nobody answered in time, or the backend failed (approver is the
                                 backend name; TEAM-PLAN fix 14 has no timeout code)
Invalid input (not an ESCALATE decision for this order) records nothing and returns REJECT.

The dashboard never blocks. Its card calls only:
  - answer_now(order, decision, approve)   records the click at once and returns the result
  - start_approval(order, decision)        once per escalation: runs request_approval, which
                                           waits on Oasis, in a background thread
and reads fallback.list_pending() / read_decisions().
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Protocol

import yaml
from dotenv import load_dotenv

from approval import fallback
from contracts.schemas import ApprovalResult, Decision, Order, Verdict

try:  # POSIX; elsewhere the in-process lock below is all we have
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TIMEOUT_S = 120.0
POLICY_PATH = ROOT / "policy.yaml"
ENV_PATH = ROOT / ".env"
DECISIONS_FILE = "decisions.jsonl"

_store_lock = threading.Lock()
_active: dict[str, threading.Thread] = {}
_active_lock = threading.Lock()


class Backend(Protocol):
    name: str

    def ask(self, order: Order, decision: Decision,
            timeout_s: float) -> tuple[ApprovalResult, str] | None: ...


def timeout_from_policy(path: Path = POLICY_PATH) -> float:
    try:
        policy = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return DEFAULT_TIMEOUT_S
    if not isinstance(policy, dict):
        return DEFAULT_TIMEOUT_S
    for section in (policy, policy.get("approval") or {}, policy.get("sizing") or {},
                    policy.get("checks") or {}):
        if isinstance(section, dict) and section.get("approval_timeout_s") is not None:
            try:
                return float(section["approval_timeout_s"])
            except (TypeError, ValueError):
                return DEFAULT_TIMEOUT_S
    return DEFAULT_TIMEOUT_S


def get_backend(name: str | None = None) -> Backend:
    from approval import oasis

    load_dotenv(ENV_PATH)  # does not override variables already set
    name = (name or os.environ.get("APPROVAL_BACKEND") or "dashboard").lower()
    if name == "oasis":
        if oasis.configured():
            return oasis.OasisBackend()
        log.warning("APPROVAL_BACKEND=oasis but OASIS_API_KEY/OASIS_ROOM_ID missing; using dashboard")
    return fallback.DashboardBackend()


def human_decision(order: Order, decision: Decision, result: ApprovalResult,
                   approver: str, no_answer: bool = False) -> Decision:
    """The second Decision for the same order (TEAM-PLAN section 3). Never grants more than the limit.

    no_answer: nobody answered (timeout or backend error); recorded as BLOCK + INTERNAL_ERROR.
    """
    limit = decision.tier_limit_mw
    mw = min(order.mw, limit) if math.isfinite(limit) and math.isfinite(order.mw) else 0.0
    if no_answer:
        verdict, codes, mw = Verdict.BLOCK, ["INTERNAL_ERROR"], 0.0
    elif result is not ApprovalResult.APPROVE:
        verdict, codes, mw = Verdict.BLOCK, ["HUMAN_REJECTED"], 0.0
    elif not mw > 0:  # Tier 0 (or a zero order): nothing to approve
        verdict, codes, mw = Verdict.BLOCK, ["TIER_CAP"], 0.0
    else:
        verdict, codes = Verdict.APPROVE, ["HUMAN_APPROVED"]
    return Decision(
        order_id=order.id,
        verdict=verdict,
        approved_mw=mw,
        reason_codes=codes,
        tier=decision.tier,
        tier_limit_mw=decision.tier_limit_mw,
        index_level=decision.index_level,
        approver=approver,
        decided_at=datetime.now(timezone.utc),
    )


def _decisions_path() -> Path:
    return fallback.approval_dir() / DECISIONS_FILE


def read_decisions() -> list[Decision]:
    """Human decisions recorded so far, in file order. Bad or partial lines are skipped."""
    try:
        lines = _decisions_path().read_text().splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        if not line.strip():
            continue
        try:
            out.append(Decision.from_dict(json.loads(line)))
        except Exception:
            log.warning("skipping unreadable line in %s", DECISIONS_FILE)
    return out


def existing_decision(order_id: str) -> Decision | None:
    """The first recorded decision for this order, if any."""
    return next((d for d in read_decisions() if d.order_id == order_id), None)


class _locked:
    """Exclusive lock on the decisions store: across threads and, where fcntl exists, processes."""

    def __enter__(self) -> None:
        _store_lock.acquire()
        self.fh = None
        try:
            if fcntl is not None:
                _decisions_path().parent.mkdir(parents=True, exist_ok=True)
                self.fh = (fallback.approval_dir() / ".lock").open("a")
                fcntl.flock(self.fh, fcntl.LOCK_EX)
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *exc: Any) -> None:
        try:
            if self.fh is not None:
                self.fh.close()  # closing releases the flock
        finally:
            _store_lock.release()


def _append(d: Decision) -> None:
    path = _decisions_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lead = ""
    if path.exists() and path.stat().st_size and path.read_bytes()[-1:] != b"\n":
        lead = "\n"  # a crash left a partial last line; keep ours on its own line
    with path.open("a") as f:
        f.write(lead + json.dumps(d.to_dict()) + "\n")
        f.flush()
        os.fsync(f.fileno())


def record_decision(d: Decision) -> Decision:
    """Append d unless the order already has a decision. Returns the decision now on record."""
    with _locked():
        existing = existing_decision(d.order_id)
        if existing is not None:
            log.warning("order %s already decided (%s); ignoring a second answer", d.order_id,
                        existing.verdict.value)
            return existing
        _append(d)
        from approval import audit

        audit.record("decision", d.order_id, verdict=d.verdict.value, approved_mw=d.approved_mw,
                     reason_codes=list(d.reason_codes), approver=d.approver, tier=d.tier,
                     tier_limit_mw=d.tier_limit_mw, decided_at=d.decided_at.isoformat())
        return d


def _result_of(d: Decision) -> ApprovalResult:
    return ApprovalResult.APPROVE if d.verdict is Verdict.APPROVE else ApprovalResult.REJECT


def _is_escalation(order: Order, decision: Decision) -> bool:
    try:
        return decision.verdict is Verdict.ESCALATE and decision.order_id == order.id
    except Exception:
        return False


def _record_answer(order: Order, decision: Decision, result: ApprovalResult, approver: str,
                   no_answer: bool = False) -> ApprovalResult:
    """Record (first answer wins) and return what is on record; REJECT if recording fails."""
    try:
        return _result_of(record_decision(human_decision(order, decision, result, approver, no_answer)))
    except Exception:
        log.exception("could not record decision for %s; REJECT", getattr(order, "id", "?"))
        return ApprovalResult.REJECT


def request_approval(order: Order, decision: Decision, *, timeout_s: float | None = None,
                     backend: Backend | str | None = None) -> ApprovalResult:
    """Ask a human to approve an escalated order and block until answered or timed out.

    Blocks for up to the timeout: never call it from the dashboard script (use start_approval).
    Returns the recorded result: APPROVE only for a recorded human APPROVE.
    """
    if not _is_escalation(order, decision):
        log.error("request_approval: not an escalation for this order; nothing recorded")
        return ApprovalResult.REJECT
    try:
        existing = existing_decision(order.id)
    except Exception:
        log.exception("could not read decisions; REJECT")
        return ApprovalResult.REJECT
    if existing is not None:
        return _result_of(existing)
    approver, result, no_answer = "dashboard", ApprovalResult.REJECT, True
    try:
        be = backend if backend is not None and not isinstance(backend, str) else get_backend(backend)
        approver = be.name
        wait = timeout_from_policy() if timeout_s is None else float(timeout_s)
        got = be.ask(order, decision, wait)
        if got is None:
            log.warning("no answer for %s in time; REJECT", order.id)
        else:
            result, approver, no_answer = ApprovalResult(got[0]), str(got[1]), False
    except Exception:
        log.exception("approval failed for %s; REJECT", order.id)
    return _record_answer(order, decision, result, approver, no_answer)


def answer_now(order: Order, decision: Decision, approve: bool,
               approver: str = "dashboard") -> ApprovalResult:
    """Dashboard click: record at once and return what is on record. Never waits.

    An order that already has a decision (earlier click, timeout, Oasis reply) keeps it and that
    is returned. Invalid input records nothing and returns REJECT. A request_approval call that
    is waiting on this order is woken through the answer file and finds this decision recorded.
    """
    if not _is_escalation(order, decision):
        log.error("answer_now: not an escalation for this order; nothing recorded")
        return ApprovalResult.REJECT
    wanted = ApprovalResult.APPROVE if approve else ApprovalResult.REJECT
    try:
        already = existing_decision(order.id)
    except Exception:
        log.exception("could not read decisions; REJECT")
        return ApprovalResult.REJECT
    if already is not None:
        return _result_of(already)
    result = _record_answer(order, decision, wanted, approver)
    try:
        if fallback.is_pending(order.id):
            fallback.answer(order.id, wanted is ApprovalResult.APPROVE, approver)
    except Exception:
        log.exception("could not wake the waiter for %s", order.id)
    return result


def _run_request(order: Order, decision: Decision, kwargs: dict) -> None:
    try:
        request_approval(order, decision, **kwargs)
    except Exception:  # request_approval does not raise; belt and braces for the thread
        log.exception("background approval for %s crashed", order.id)
    finally:
        with _active_lock:
            _active.pop(order.id, None)


def start_approval(order: Order, decision: Decision, **kwargs: Any) -> bool:
    """Run request_approval in a background thread. True if started, False if not.

    Not started for invalid input, an order that already has a decision, or one already being
    waited on (so a Streamlit rerun or a second tab does not post a second request).
    """
    if not _is_escalation(order, decision):
        return False
    try:
        if existing_decision(order.id) is not None:
            return False
    except Exception:
        log.exception("could not read decisions; not starting")
        return False
    with _active_lock:
        if order.id in _active:
            return False
        t = threading.Thread(target=_run_request, args=(order, decision, kwargs),
                             name=f"approval-{order.id}", daemon=True)
        _active[order.id] = t
    t.start()
    return True


def is_waiting(order_id: str) -> bool:
    """True while a start_approval thread is waiting on this order."""
    with _active_lock:
        return order_id in _active


__all__ = ["request_approval", "start_approval", "answer_now", "is_waiting", "read_decisions",
           "existing_decision", "human_decision", "get_backend", "timeout_from_policy"]

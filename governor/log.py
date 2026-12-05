"""Owner: Person A.

Decision log: every Decision with its inputs, one JSON line each.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from contracts.schemas import Decision, Order
from governor.types import GovernorState


def append(path: str | Path, order: Order, decision: Decision, state: GovernorState) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    line = {"order": order.to_dict(), "decision": decision.to_dict(), "state": asdict(state)}
    with p.open("a") as f:
        f.write(json.dumps(line, default=lambda x: x.isoformat() if hasattr(x, "isoformat") else str(x)) + "\n")


def read(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]

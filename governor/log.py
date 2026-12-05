"""Owner: Person A.

Decision log under out/replay/: every Decision, optionally with the inputs it was made from.

decisions.jsonl   one {"decision": ..., "inputs": ...} per line; replay calls reset_log() first
decisions.parquet the table the dashboard reads (contract columns only, schema even when empty)

read_decisions keeps the latest line per (order_id, approver), so a re-run without a reset
cannot double-count, and a human decision sits next to the governor's for the same order.
"""

from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

import pandas as pd

from contracts.schemas import REPLAY_DIR, Decision

COLUMNS = [f.name for f in fields(Decision)]


def reset_log(out_dir: str | Path = REPLAY_DIR) -> None:
    """Start a fresh run: remove the previous decision log and table."""
    for name in ("decisions.jsonl", "decisions.parquet"):
        (Path(out_dir) / name).unlink(missing_ok=True)


def append_decisions(decisions: list[Decision], out_dir: str | Path = REPLAY_DIR, inputs: list[dict] | None = None) -> Path:
    path = Path(out_dir) / "decisions.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    extra = inputs if inputs is not None else [{}] * len(decisions)
    if len(extra) != len(decisions):
        raise ValueError("inputs must match decisions one to one")
    with path.open("a") as f:
        for d, inp in zip(decisions, extra):
            f.write(json.dumps({"decision": d.to_dict(), "inputs": inp}, default=str) + "\n")
    return path


def read_decisions(out_dir: str | Path = REPLAY_DIR) -> list[Decision]:
    """Latest Decision per (order_id, approver), in order of first appearance."""
    path = Path(out_dir) / "decisions.jsonl"
    if not path.exists():
        return []
    latest: dict[tuple[str, str], Decision] = {}
    for line in path.read_text().splitlines():
        if line:
            d = Decision.from_dict(json.loads(line)["decision"])
            latest[(d.order_id, d.approver)] = d
    return list(latest.values())


def write_decisions_table(decisions: list[Decision], out_dir: str | Path = REPLAY_DIR) -> Path:
    path = Path(out_dir) / "decisions.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([d.to_dict() for d in decisions], columns=COLUMNS).to_parquet(path, index=False)
    return path


def write_table_from_log(out_dir: str | Path = REPLAY_DIR) -> Path:
    """Write decisions.parquet from the jsonl log, so the two cannot disagree."""
    return write_decisions_table(read_decisions(out_dir), out_dir)

"""Owner: Person A.

Decision log under out/replay/: every Decision, optionally with the inputs it was made from.

decisions.jsonl   append-only, one {"decision": ..., "inputs": ...} per line
decisions.parquet the table the dashboard reads (contract columns only)
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from contracts.schemas import REPLAY_DIR, Decision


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
    path = Path(out_dir) / "decisions.jsonl"
    if not path.exists():
        return []
    return [Decision.from_dict(json.loads(line)["decision"]) for line in path.read_text().splitlines() if line]


def write_decisions_table(decisions: list[Decision], out_dir: str | Path = REPLAY_DIR) -> Path:
    path = Path(out_dir) / "decisions.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([d.to_dict() for d in decisions]).to_parquet(path, index=False)
    return path

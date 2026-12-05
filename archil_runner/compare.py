"""Owner: Person B.

Comparison record from the BacktestResult files; promotion gate.

    python -m archil_runner.compare --champion out/archil/results_lgbm_test.json \
        --challenger out/archil/results_pjm-band_test.json [--out out/archil/comparison.json]

Gate (brief B3): the challenger replaces the champion only if it is better on both skill vs PJM
and calibration (80% coverage closer to 0.80). Pinball loss is reported, not gated.
The storm window (Winter Storm Fern) is shown next to the verdict and never changes it: using it
to pick a model would be hindsight. replay never reads this file (policy.yaml promoted_model wins).
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from contracts.schemas import BacktestResult

COVERAGE_TARGET = 0.80
STORM_COVERAGE_MIN = 0.5  # policy.yaml breach.coverage_day_min: below this a day is a breach
CHAMPION = "lgbm"


def _calib_err(r: BacktestResult) -> float:
    return abs(r.coverage_80 - COVERAGE_TARGET)


def gate(champion: BacktestResult, challenger: BacktestResult) -> dict:
    """Pure promotion rule. Returns {promote, checks, reason}."""
    checks = {
        "skill_vs_pjm": {"champion": champion.skill_vs_pjm, "challenger": challenger.skill_vs_pjm,
                         "challenger_better": challenger.skill_vs_pjm > champion.skill_vs_pjm},
        "coverage_80": {"champion": champion.coverage_80, "challenger": challenger.coverage_80,
                        "target": COVERAGE_TARGET,
                        "challenger_better": _calib_err(challenger) < _calib_err(champion)},
        "pinball_loss": {"champion": champion.pinball_loss, "challenger": challenger.pinball_loss,
                         "challenger_better": challenger.pinball_loss < champion.pinball_loss, "gated": False},
    }
    promote = checks["skill_vs_pjm"]["challenger_better"] and checks["coverage_80"]["challenger_better"]
    won = [k for k in ("skill_vs_pjm", "coverage_80") if checks[k]["challenger_better"]]
    lost = [k for k in ("skill_vs_pjm", "coverage_80") if not checks[k]["challenger_better"]]
    if promote:
        reason = f"{challenger.model_id} beats {champion.model_id} on skill vs PJM and coverage"
    else:
        reason = (f"{champion.model_id} kept: {challenger.model_id} is not better on {' and '.join(lost)}"
                  + (f" (better on {', '.join(won)})" if won else ""))
    return {"promote": promote, "checks": checks, "reason": reason}


def storm_check(r: BacktestResult) -> dict:
    return {"model_id": r.model_id, "coverage_80": r.coverage_80, "pinball_loss": r.pinball_loss,
            "skill_vs_pjm": r.skill_vs_pjm, "n_days": r.n_days,
            "held_up": r.coverage_80 >= STORM_COVERAGE_MIN}


def build_record(test: dict[str, BacktestResult], storm: dict[str, BacktestResult] | None = None,
                 runs: dict[str, dict] | None = None, snap: dict | None = None, note: str = "",
                 unverified: list[str] | None = None, backend: str = "local") -> dict:
    """test/storm: model name (lgbm, pjm-band) -> BacktestResult. One champion, one challenger."""
    champ_name = CHAMPION if CHAMPION in test else sorted(test)[0]
    chall_name = next(m for m in test if m != champ_name)
    g = gate(test[champ_name], test[chall_name])
    winner = chall_name if g["promote"] else champ_name
    storm = storm or {}
    runs = runs or {}
    models = []
    for name, role in ((champ_name, "champion"), (chall_name, "challenger")):
        run = runs.get(name, {})
        models.append({
            "model": name, "model_id": test[name].model_id, "role": role,
            "fork_id": run.get("fork_id", ""), "checkpoint": run.get("checkpoint", ""),
            "seconds": run.get("seconds"), "test": test[name].to_dict(),
            "storm": storm_check(storm[name]) if name in storm else None,
            "status": "promoted" if name == winner else "not promoted",
        })
    win_storm = storm.get(winner)
    storm_note = ("not run" if win_storm is None else
                  f"{test[winner].model_id} covered {win_storm.coverage_80:.0%} of storm hours "
                  f"({'held up' if win_storm.coverage_80 >= STORM_COVERAGE_MIN else 'below the breach line'}); "
                  "reported only, not used for the verdict")
    return {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "backend": backend, "note": note, "snapshot": snap or {},
        "results": [test[champ_name].to_dict(), test[chall_name].to_dict()],
        "models": models,
        "verdict": {
            "promoted_model": test[winner].model_id,
            "status": "challenger promoted" if g["promote"] else "champion kept",
            "reason": g["reason"], "checks": g["checks"], "storm": storm_note,
        },
        "unverified": unverified or [],
    }


def write_comparison(snap: dict, runs: list[dict], note: str, unverified: list[str], out: Path) -> dict:
    """From run_forks: runs carry results = {window: path}."""
    by_model = {r["model"]: r for r in runs}
    test = {m: BacktestResult.read(r["results"]["test"]) for m, r in by_model.items()}
    storm = {m: BacktestResult.read(r["results"]["storm"]) for m, r in by_model.items() if "storm" in r["results"]}
    rec = build_record(test, storm, by_model, snap, note, unverified, backend=runs[0]["backend"])
    try:  # "verified" is kept by hand (what was checked live); a rerun must not wipe it
        rec["verified"] = json.loads(out.read_text()).get("verified", [])
    except (OSError, ValueError):
        pass
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rec, indent=2))
    return rec


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Compare two results.json files into a promotion record.")
    ap.add_argument("--champion", required=True)
    ap.add_argument("--challenger", required=True)
    ap.add_argument("--champion-storm")
    ap.add_argument("--challenger-storm")
    ap.add_argument("--out", default="out/archil/comparison.json")
    a = ap.parse_args(argv)
    test = {"lgbm": BacktestResult.read(a.champion), "challenger": BacktestResult.read(a.challenger)}
    storm = {}
    if a.champion_storm and a.challenger_storm:
        storm = {"lgbm": BacktestResult.read(a.champion_storm), "challenger": BacktestResult.read(a.challenger_storm)}
    rec = build_record(test, storm, note="compared from files")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(rec, indent=2))
    print(f"{rec['verdict']['status']}: {rec['verdict']['reason']} -> {a.out}")


if __name__ == "__main__":
    main()

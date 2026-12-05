"""archil_runner: promotion gate, comparison record, and the fork flow on a fake Archil SDK."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import types
from dataclasses import replace
from pathlib import Path

import pytest

from archil_runner import compare, run_forks
from contracts.schemas import BacktestResult, load_fixture

DATA = run_forks.REPO / run_forks.DATA


def _res(model_id: str, skill: float, cov: float, pinball: float = 800.0) -> BacktestResult:
    return BacktestResult(model_id=model_id, pinball_loss=pinball, coverage_80=cov, mape=0.02,
                          pjm_mape=0.021, skill_vs_pjm=skill, n_days=50)


def test_gate_keeps_champion_when_challenger_wins_only_coverage():
    g = compare.gate(_res("lgbm-v1", 0.05, 0.70), _res("pjm-band-v1", 0.04, 0.74))
    assert not g["promote"]
    assert g["checks"]["coverage_80"]["challenger_better"]
    assert "skill_vs_pjm" in g["reason"]


def test_gate_promotes_when_challenger_wins_both():
    g = compare.gate(_res("lgbm-v1", 0.05, 0.70), _res("pjm-band-v1", 0.08, 0.79))
    assert g["promote"]


def test_gate_coverage_is_distance_to_target_not_higher_is_better():
    # 0.95 is further from 0.80 than 0.75, so over-wide ranges do not win
    g = compare.gate(_res("a", 0.05, 0.75), _res("b", 0.10, 0.95))
    assert not g["promote"] and not g["checks"]["coverage_80"]["challenger_better"]


def test_gate_on_contract_fixture():
    fx = load_fixture("backtest_result")[0]
    g = compare.gate(fx, replace(fx, model_id="other", skill_vs_pjm=fx.skill_vs_pjm - 0.01))
    assert not g["promote"]


def test_record_storm_is_reported_not_decisive():
    test = {"lgbm": _res("lgbm-v1", 0.05, 0.70), "pjm-band": _res("pjm-band-v1", 0.04, 0.74)}
    storm = {"lgbm": _res("lgbm-v1", 0.18, 0.45), "pjm-band": _res("pjm-band-v1", 0.27, 0.65)}
    rec = compare.build_record(test, storm)
    assert rec["verdict"]["promoted_model"] == "lgbm-v1"
    assert "below the breach line" in rec["verdict"]["storm"]
    roles = {m["model"]: (m["role"], m["status"]) for m in rec["models"]}
    assert roles == {"lgbm": ("champion", "promoted"), "pjm-band": ("challenger", "not promoted")}
    assert [r["model_id"] for r in rec["results"]] == ["lgbm-v1", "pjm-band-v1"]
    for r in rec["results"]:
        BacktestResult.from_dict(r)  # contract: list of BacktestResult
    json.dumps(rec)


def test_backtest_cmd_is_the_contract_and_test_window_does_not_overlap_training():
    cmd = run_forks.backtest_cmd("lgbm", "d.parquet", "r.json", "test")
    assert cmd[:9] == ["python", "-m", "forecast.backtest", "--model", "lgbm", "--data", "d.parquet", "--out", "r.json"]
    assert run_forks.WINDOWS["test"][0] > run_forks.TRAIN_END
    assert run_forks.WINDOWS["test"][1] < "2026-01-23"  # before the demo week


def test_auto_falls_back_to_local_without_key(monkeypatch):
    monkeypatch.delenv("ARCHIL_API_KEY", raising=False)
    backend, note = run_forks.pick_backend("auto", keep=False)
    assert backend.name == "local" and "ARCHIL_API_KEY" in note
    backend.close()


# ---- fake Archil SDK: sandboxes are local directories; /work maps to the directory --------

class _Result:
    def __init__(self, p: subprocess.CompletedProcess):
        self.status, self.exit_code, self.stdout, self.stderr = "completed", p.returncode, p.stdout, p.stderr


class _Files:
    def __init__(self, sb: "_Sandbox"):
        self.sb = sb

    def upload_file(self, local, remote):
        dest = self.sb.local(remote)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(local, dest)

    def download_file(self, remote, local):
        Path(local).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.sb.local(remote), local)


class _Sandbox:
    count = 0

    def __init__(self, root: Path, log: list):
        _Sandbox.count += 1
        self.id, self.root, self.log, self.checkpoint, self.deleted = f"sbx-{_Sandbox.count}", root, log, None, False
        self.files = _Files(self)
        (root / "work").mkdir(parents=True, exist_ok=True)

    def local(self, remote: str) -> Path:
        return self.root / remote.lstrip("/")

    def exec(self, cmd, cwd=None, timeout_seconds=None):
        self.log.append((self.id, cmd))
        cmd = cmd.replace("/work", str(self.root / "work")).replace("pip install", "true")
        cmd = cmd.replace("python -m", f"{sys.executable} -m")
        if shutil.which("sha256sum") is None:  # macOS: the real sandbox is Linux, where sha256sum exists
            cmd = cmd.replace("sha256sum", "shasum -a 256")
        p = subprocess.run(cmd, shell=True, cwd=self.local(cwd or "/"), capture_output=True, text=True)
        return _Result(p)

    def pause(self):
        self.checkpoint = f"chk-{self.id}"
        return self

    def fork(self, name=None, labels=None):
        assert self.checkpoint, "fork of an unpaused sandbox"
        child = _Sandbox(self.root.parent / name, self.log)
        shutil.copytree(self.root / "work", child.root / "work", dirs_exist_ok=True)
        return child

    def delete(self):
        self.deleted = True


@pytest.fixture
def fake_archil(monkeypatch, tmp_path):
    log, made = [], []
    mod = types.ModuleType("archil")
    mod.configure = lambda **kw: None

    def create_sandbox(**kw):
        sb = _Sandbox(tmp_path / "sandboxes" / kw["name"], log)
        made.append(sb)
        return sb

    mod.create_sandbox = create_sandbox
    monkeypatch.setitem(sys.modules, "archil", mod)
    monkeypatch.setenv("ARCHIL_API_KEY", "test-key")
    return log, made


@pytest.mark.skipif(not DATA.exists(), reason="frozen snapshot not on disk")
def test_archil_flow_on_fake_sdk(fake_archil, tmp_path, monkeypatch):
    monkeypatch.setattr(run_forks, "WINDOWS", {"test": ("2025-12-01", "2025-12-10"),
                                               "storm": ("2026-01-26", "2026-01-29")})
    log, made = fake_archil
    backend, note = run_forks.pick_backend("archil", keep=False)
    assert backend.name == "archil"
    snap, runs = run_forks.run_all(backend, DATA, tmp_path / "out", models=("pjm-band",))
    assert snap.checkpoint == "chk-sbx-%d" % (_Sandbox.count - 1)
    assert snap.sha256 == run_forks.sha256(DATA)
    (run,) = runs
    assert run.fork_id != snap.sandbox_id and run.checkpoint == snap.checkpoint
    r = BacktestResult.read(run.results["test"])
    assert r.model_id == "pjm-band-v1" and r.n_days == 10
    # backtests ran in the fork, never in the snapshot sandbox; everything was cleaned up
    assert all(sid == run.fork_id for sid, c in log if "forecast.backtest" in c)
    assert all(sb.deleted for sb in made)


def test_dispose_stops_before_deleting():
    # Live Archil refuses to delete a running or paused sandbox ("Stop the sandbox before deleting
    # it unless it has exited or failed"); found by the first live probe on Dec 5.
    from archil_runner.run_forks import dispose

    calls = []

    class Sb:
        def __init__(self, stopped=False):
            self.stopped = stopped

        def stop(self):
            if self.stopped:
                raise RuntimeError("already exited")
            calls.append("stop")
            return Sb(stopped=True)

        def delete(self):
            if not self.stopped:
                raise RuntimeError("Stop the sandbox before deleting it")
            calls.append("delete")

    dispose(Sb())
    dispose(Sb(stopped=True))  # an exited sandbox: stop fails, delete still runs
    assert calls == ["stop", "delete", "delete"]

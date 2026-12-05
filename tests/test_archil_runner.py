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
        self.mounted, self.stopped = False, False
        self.files = _Files(self)
        (root / "work").mkdir(parents=True, exist_ok=True)

    def local(self, remote: str) -> Path:
        return self.root / remote.lstrip("/")

    def exec(self, cmd, cwd=None, timeout_seconds=None):
        self.log.append((self.id, cmd))
        cmd = cmd.replace("/work", str(self.root / "work")).replace("pip install", "true")
        cmd = cmd.replace("/data/", str(self.root / "data") + "/")
        cmd = cmd.replace("python -m", f"{sys.executable} -m")
        if shutil.which("sha256sum") is None:  # macOS: the real sandbox is Linux, where sha256sum exists
            cmd = cmd.replace("sha256sum", "shasum -a 256")
        p = subprocess.run(cmd, shell=True, cwd=self.local(cwd or "/"), capture_output=True, text=True)
        return _Result(p)

    def pause(self):
        self.checkpoint = f"chk-{self.id}"
        return self

    def stop(self):
        if self.stopped:
            raise RuntimeError("already stopped")
        self.checkpoint, self.stopped = f"chk-{self.id}", True
        return self

    def fork(self, name=None, labels=None):
        assert self.checkpoint, "fork of an unpaused sandbox"
        if self.mounted and not self.stopped:  # live Archil rule, found on Dec 5
            raise RuntimeError("sandbox has mounted disks; stop the sandbox before forking it")
        child = _Sandbox(self.root.parent / name, self.log)
        shutil.copytree(self.root / "work", child.root / "work", dirs_exist_ok=True)
        if self.mounted:  # the fork inherits the read-only mount
            shutil.copytree(self.root / "data", child.root / "data")
            child.mounted = True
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
    mod._log = log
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


# ---- fake Archil disks: the upload step and disk staging ------------------------------------

class _Head:
    def __init__(self, size):
        self.size = size


class _Disk:
    def __init__(self, root: Path, name: str):
        self.id, self.name, self.root, self.puts = f"dsk-{name}", name, root, []
        root.mkdir(parents=True, exist_ok=True)

    def put_object(self, key, body, content_type=None):
        self.puts.append(key)
        (self.root / key).parent.mkdir(parents=True, exist_ok=True)
        (self.root / key).write_bytes(body)

    def head_object(self, key):
        f = self.root / key
        return _Head(f.stat().st_size) if f.exists() else None

    def object_exists(self, key):
        return (self.root / key).exists()

    def get_object(self, key):
        return (self.root / key).read_bytes()

    def exec(self, cmd):
        cmd = cmd.replace("/mnt/archil", str(self.root))
        if shutil.which("sha256sum") is None:
            cmd = cmd.replace("sha256sum", "shasum -a 256")
        return _Result(subprocess.run(cmd, shell=True, capture_output=True, text=True))


class _MountSpec:
    def __init__(self, disk, path=None, read_only=False, **kw):
        self.disk, self.path, self.read_only = disk, path, read_only


@pytest.fixture
def fake_archil_disk(fake_archil, monkeypatch, tmp_path):
    mod = sys.modules["archil"]
    disks: dict[str, _Disk] = {}
    mod.list_disks = lambda name=None: [d for d in disks.values() if name in (None, d.name)]

    def create_disk(name):
        disks[name] = _Disk(tmp_path / "disks" / name, name)
        return types.SimpleNamespace(disk=disks[name])

    mod.create_disk = create_disk
    mod.SandboxMountSpec = _MountSpec
    plain = mod.create_sandbox

    def create_sandbox(mounts=None, **kw):
        sb = plain(**kw)
        for m in mounts or []:
            assert m.read_only and m.path == "/data"
            disk = next(d for d in disks.values() if d.id == m.disk)
            shutil.copytree(disk.root, sb.root / "data")
            sb.mounted = True
        return sb

    mod.create_sandbox = create_sandbox
    return disks


@pytest.mark.skipif(not DATA.exists(), reason="frozen snapshot not on disk")
def test_upload_creates_disk_verifies_and_is_idempotent(fake_archil_disk, tmp_path):
    from archil_runner import upload

    archil = sys.modules["archil"]
    rec = upload.upload(DATA, archil=archil, check_exec=True, out_dir=tmp_path)
    disk = fake_archil_disk[upload.DISK_NAME]
    assert rec["created"] and rec["uploaded"] and rec["exec_checked"]
    assert rec["manifest"]["data_sha256"] == run_forks.sha256(DATA)
    assert set(disk.puts) == {upload.snapshot_key(DATA), upload.BUNDLE_KEY, upload.MANIFEST}
    assert json.loads((tmp_path / "upload.json").read_text())["disk_id"] == disk.id
    # second run: same disk, same hashes, nothing sent
    again = upload.upload(DATA, archil=archil, out_dir=tmp_path)
    assert not again["created"] and not again["uploaded"] and len(disk.puts) == 3


@pytest.mark.skipif(not DATA.exists(), reason="frozen snapshot not on disk")
def test_upload_check_catches_a_truncated_file(fake_archil_disk, tmp_path):
    from archil_runner import upload

    archil = sys.modules["archil"]
    upload.upload(DATA, archil=archil, out_dir=tmp_path)
    disk = fake_archil_disk[upload.DISK_NAME]
    f = disk.root / upload.snapshot_key(DATA)
    f.write_bytes(f.read_bytes()[:100])
    problems = upload.verify(disk, json.loads(disk.get_object(upload.MANIFEST)))
    assert len(problems) == 1 and "bytes on disk" in problems[0]
    # and a re-run notices the hash no longer matches what it would upload? No: the manifest
    # still matches, so upload() relies on verify() to catch it and raise
    with pytest.raises(RuntimeError, match="upload check failed"):
        upload.upload(DATA, archil=archil, out_dir=tmp_path)


@pytest.mark.skipif(not DATA.exists(), reason="frozen snapshot not on disk")
def test_forks_start_from_the_uploaded_disk(fake_archil_disk, tmp_path, monkeypatch):
    monkeypatch.setattr(run_forks, "WINDOWS", {"test": ("2025-12-01", "2025-12-10")})
    monkeypatch.setattr(run_forks, "OUT_DIR", tmp_path / "out")
    monkeypatch.setenv("ARCHIL_REQUIRE_DISK", "1")
    import archil_runner.upload as up

    monkeypatch.setattr(up, "OUT_DIR", tmp_path / "out")
    backend, _ = run_forks.pick_backend("archil", keep=False)
    snap, (run,) = run_forks.run_all(backend, DATA, tmp_path / "out", models=("pjm-band",))
    assert snap.staged_from == "disk" and snap.disk_id == "dsk-ead-snapshot"
    assert BacktestResult.read(run.results["test"]).n_days == 10
    # the backtest read the parquet straight off the mounted disk, not a copy
    log = sys.modules["archil"]._log
    assert any("/data/snapshot/" in c for sid, c in log if sid == run.fork_id and "forecast.backtest" in c)


@pytest.mark.skipif(not DATA.exists(), reason="frozen snapshot not on disk")
def test_fetch_reads_the_snapshot_from_the_archil_disk(fake_archil_disk, tmp_path, monkeypatch):
    from archil_runner import fetch, upload

    archil = sys.modules["archil"]
    with pytest.raises(RuntimeError, match="no Archil disk"):
        fetch.fetch(archil=archil, dest_dir=tmp_path / "cache")
    upload.upload(DATA, archil=archil, out_dir=tmp_path)
    got = fetch.fetch(archil=archil, dest_dir=tmp_path / "cache")
    assert got.parent == tmp_path / "cache" and run_forks.sha256(got) == run_forks.sha256(DATA)
    # a good local copy is reused: only the manifest is read
    disk = fake_archil_disk[upload.DISK_NAME]
    reads = []
    monkeypatch.setattr(disk, "get_object", lambda k, _g=disk.get_object: reads.append(k) or _g(k))
    fetch.fetch(archil=archil, dest_dir=tmp_path / "cache")
    assert reads == [upload.MANIFEST]
    # a file on the disk that no longer matches its manifest is refused, never used
    got.unlink()
    (disk.root / upload.snapshot_key(DATA)).write_bytes(b"not the snapshot")
    with pytest.raises(RuntimeError, match="does not match"):
        fetch.fetch(archil=archil, dest_dir=tmp_path / "cache")
    assert not got.exists()

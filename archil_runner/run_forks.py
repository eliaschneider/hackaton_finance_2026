"""Owner: Person B.

Freeze the data snapshot, run each model's backtest on its own fork of it, collect results.json.

    python -m archil_runner.run_forks --backend auto      # Archil if ARCHIL_API_KEY works, else local
    python -m archil_runner.run_forks --backend local     # same comparison, no Archil
    python -m archil_runner.run_forks --probe             # Archil hello-world only

Archil route (archil SDK 0.26; run against the live service on Dec 5, 2026, results identical
to the local run): create one sandbox, upload the code and the parquet,
install dependencies, pause it. The pause gives the checkpoint that is the frozen snapshot.
Each model then gets `sandbox.fork()` of that checkpoint, runs the backtest command there, and
its results.json is downloaded. compare.py turns the results into out/archil/comparison.json.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

REPO = Path(__file__).resolve().parents[1]
DATA = "data/cache/hourly_eia_20241101_20260131.parquet"
OUT_DIR = Path("out/archil")
MODELS = ("lgbm", "pjm-band")
TRAIN_END = "2025-11-30"
# test: the weeks before the demo week, so the comparison is not hindsight (TEAM-PLAN section 9).
# --start is explicit: the backtest's default start is end - 61 days, which would overlap training.
# storm: Winter Storm Fern, reported next to the verdict but never used to decide it.
WINDOWS = {"test": ("2025-12-01", "2026-01-22"), "storm": ("2026-01-26", "2026-01-29")}
BUNDLE_DIRS = ("contracts", "forecast", "governor")
BUNDLE_FILES = ("policy.yaml",)
REMOTE_ROOT = "/work"
PIP_DEPS = "pandas>=2.2 pyarrow lightgbm scikit-learn pyyaml numpy"
CMD_TIMEOUT_S = 280  # Archil serverless commands stop at 5 minutes; stay under it
UNVERIFIED: list[str] = []  # all three earlier assumptions held in the live run on Dec 5


@dataclass
class ForkRun:
    """One model's backtests on one fork of the frozen snapshot."""
    model: str
    backend: str
    fork_id: str
    checkpoint: str
    seconds: float
    results: dict[str, str] = field(default_factory=dict)  # window -> local results.json path
    log: str = ""


@dataclass
class Snapshot:
    path: str
    sha256: str
    bytes: int
    checkpoint: str = ""
    sandbox_id: str = ""


class Backend(Protocol):
    name: str

    def freeze(self, data: Path) -> Snapshot: ...
    def run_fork(self, model: str, snap: Snapshot, out_dir: Path) -> ForkRun: ...
    def close(self) -> None: ...


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def backtest_cmd(model: str, data: str, out: str, window: str) -> list[str]:
    """The contract command (implementation-plan.md): python -m forecast.backtest --model NAME --data PATH --out results.json."""
    start, end = WINDOWS[window]
    return ["python", "-m", "forecast.backtest", "--model", model, "--data", data, "--out", out,
            "--train-end", TRAIN_END, "--start", start, "--end", end]


def result_name(model: str, window: str) -> str:
    return f"results_{model}_{window}.json"


class LocalBackend:
    """Same steps without Archil: each 'fork' is a private copy of the snapshot in a temp dir,
    checked against the frozen hash before the backtest reads it."""
    name = "local"

    def __init__(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="ead-forks-"))

    def freeze(self, data: Path) -> Snapshot:
        frozen = self._tmp / "snapshot" / data.name
        frozen.parent.mkdir(parents=True)
        shutil.copy2(data, frozen)
        frozen.chmod(0o444)
        digest = sha256(frozen)
        return Snapshot(path=str(data), sha256=digest, bytes=frozen.stat().st_size,
                        checkpoint=f"local:{digest[:12]}")

    def run_fork(self, model: str, snap: Snapshot, out_dir: Path) -> ForkRun:
        fork = self._tmp / f"fork-{model}"
        fork.mkdir()
        data = fork / Path(snap.path).name
        shutil.copy2(self._tmp / "snapshot" / Path(snap.path).name, data)
        if sha256(data) != snap.sha256:
            raise RuntimeError(f"fork {fork} does not match the frozen snapshot")
        t0, run, logs = time.monotonic(), ForkRun(model, self.name, f"local-fork-{model}", snap.checkpoint, 0.0), []
        for window in WINDOWS:
            out = out_dir / result_name(model, window)
            p = subprocess.run(backtest_cmd(model, str(data), str(out), window), cwd=REPO,
                               capture_output=True, text=True, timeout=CMD_TIMEOUT_S)
            logs.append(p.stdout.strip() or p.stderr.strip()[-500:])
            if p.returncode != 0:
                raise RuntimeError(f"{model} {window} backtest failed: {p.stderr[-800:]}")
            run.results[window] = str(out)
        run.seconds, run.log = round(time.monotonic() - t0, 1), "\n".join(logs)
        return run

    def close(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)


def make_bundle(data: Path, dest: Path) -> Path:
    """Code the backtest imports plus the snapshot, as one tarball to upload."""
    with tarfile.open(dest, "w:gz") as tar:
        for d in BUNDLE_DIRS:
            tar.add(REPO / d, arcname=d, filter=lambda t: None if "__pycache__" in t.name else t)
        for f in BUNDLE_FILES:
            tar.add(REPO / f, arcname=f)
        tar.add(data, arcname=f"snapshot/{data.name}")
    return dest


class ArchilBackend:
    """One sandbox staged and paused (its checkpoint is the frozen snapshot), one fork per model."""
    name = "archil"

    def __init__(self, keep: bool = False) -> None:
        import archil  # optional dependency: pip install archil

        archil.configure(api_key=os.environ["ARCHIL_API_KEY"],
                         region=os.environ.get("ARCHIL_REGION", "aws-us-east-1"))
        self._archil, self._keep, self._live = archil, keep, []
        self._base = None

    def _exec(self, sb, cmd: str, timeout: int = CMD_TIMEOUT_S) -> str:
        r = sb.exec(cmd, cwd=REMOTE_ROOT, timeout_seconds=timeout)
        if r.status != "completed" or r.exit_code != 0:
            raise RuntimeError(f"archil exec failed ({r.status}, exit {r.exit_code}): {cmd}\n{r.stderr[-800:]}")
        return r.stdout

    def freeze(self, data: Path) -> Snapshot:
        sb = self._archil.create_sandbox(
            name="ead-snapshot", base_image=os.environ.get("ARCHIL_BASE_IMAGE", "python:3.11"),
            labels={"project": "earned-authority-desk", "role": "snapshot"}, max_ttl_seconds=1800)
        self._live.append(sb)
        with tempfile.TemporaryDirectory() as tmp:
            bundle = make_bundle(data, Path(tmp) / "bundle.tgz")
            sb.exec(f"mkdir -p {REMOTE_ROOT}/out")
            sb.files.upload_file(bundle, f"{REMOTE_ROOT}/bundle.tgz")
        self._exec(sb, f"tar xzf bundle.tgz && rm bundle.tgz && pip install -q {PIP_DEPS}")
        digest = self._exec(sb, f"sha256sum snapshot/{data.name}").split()[0]
        if digest != sha256(data):
            raise RuntimeError("snapshot in the sandbox does not match the local file")
        self._base = sb = sb.pause()  # pause returns the checkpoint that forks start from
        return Snapshot(path=str(data), sha256=digest, bytes=data.stat().st_size,
                        checkpoint=sb.checkpoint or "", sandbox_id=sb.id)

    def run_fork(self, model: str, snap: Snapshot, out_dir: Path) -> ForkRun:
        t0 = time.monotonic()
        fork = self._base.fork(name=f"ead-{model}", labels={"project": "earned-authority-desk", "model": model})
        self._live.append(fork)
        run, logs = ForkRun(model, self.name, fork.id, snap.checkpoint, 0.0), []
        data = f"snapshot/{Path(snap.path).name}"
        for window in WINDOWS:
            name = result_name(model, window)
            logs.append(self._exec(fork, shlex.join(backtest_cmd(model, data, f"out/{name}", window))).strip())
            fork.files.download_file(f"{REMOTE_ROOT}/out/{name}", out_dir / name)
            run.results[window] = str(out_dir / name)
        run.seconds, run.log = round(time.monotonic() - t0, 1), "\n".join(logs)
        return run

    def close(self) -> None:
        if self._keep:
            return
        for sb in reversed(self._live):
            try:
                dispose(sb)
            except Exception as e:  # cleanup is best effort; the free plan stops idle sandboxes anyway
                print(f"warning: could not delete sandbox {sb.id}: {e}", file=sys.stderr)


def dispose(sb) -> None:
    """Archil refuses to delete a sandbox that is running or paused ("Stop the sandbox before
    deleting it unless it has exited or failed"), so stop it first. Stop errors are ignored:
    a sandbox that already exited cannot be stopped but can be deleted."""
    try:
        sb = sb.stop()
    except Exception:
        pass
    sb.delete()


def probe() -> None:
    """Ten-second check that the key, region and sandbox route work. Prints yes or no."""
    try:
        import archil

        archil.configure(api_key=os.environ["ARCHIL_API_KEY"], region=os.environ.get("ARCHIL_REGION", "aws-us-east-1"))
        sb = archil.create_sandbox(name="ead-probe", base_image=os.environ.get("ARCHIL_BASE_IMAGE", "python:3.11"))
        try:
            r = sb.exec("python -c 'import sys; print(sys.version)'", timeout_seconds=60)
            print(f"archil probe: yes. sandbox {sb.id}: {r.stdout.strip()} (exit {r.exit_code})")
        finally:
            dispose(sb)
    except Exception as e:
        print(f"archil probe: no. {type(e).__name__}: {e}")
        sys.exit(1)


def pick_backend(choice: str, keep: bool) -> tuple[Backend, str]:
    """auto: Archil when a key is set and the SDK imports, else local. Returns (backend, note)."""
    if choice == "local":
        return LocalBackend(), "local run requested"
    try:
        if not os.environ.get("ARCHIL_API_KEY"):
            raise RuntimeError("ARCHIL_API_KEY is not set")
        return ArchilBackend(keep=keep), "archil"
    except Exception as e:
        if choice == "archil":
            raise
        return LocalBackend(), f"archil unavailable ({e}); ran locally"


def run_all(backend: Backend, data: Path, out_dir: Path, models=MODELS) -> tuple[Snapshot, list[ForkRun]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        snap = backend.freeze(data)
        return snap, [backend.run_fork(m, snap, out_dir) for m in models]
    finally:
        backend.close()


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[2])
    ap.add_argument("--backend", choices=["auto", "archil", "local"], default="auto")
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--keep", action="store_true", help="leave the Archil sandboxes for inspection")
    ap.add_argument("--probe", action="store_true", help="Archil hello-world only")
    a = ap.parse_args(argv)
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    if a.probe:
        return probe()

    from archil_runner.compare import write_comparison

    out_dir = Path(a.out_dir)
    backend, note = pick_backend(a.backend, a.keep)
    print(f"backend: {backend.name} ({note})")
    try:
        snap, runs = run_all(backend, Path(a.data), out_dir)
    except Exception as e:
        if a.backend != "auto" or backend.name == "local":
            raise
        print(f"archil run failed ({type(e).__name__}: {e}); running locally instead", file=sys.stderr)
        note = f"archil run failed ({type(e).__name__}: {str(e)[:200]}); ran locally"
        snap, runs = run_all(LocalBackend(), Path(a.data), out_dir)
    for r in runs:
        print(f"[{r.backend} fork {r.fork_id}] {r.model}: {r.seconds}s\n{r.log}")
    rec = write_comparison(snap=asdict(snap), runs=[asdict(r) for r in runs], note=note,
                           unverified=UNVERIFIED if runs[0].backend == "archil" else [],
                           out=out_dir / "comparison.json")
    print(f"verdict: {rec['verdict']['status']}: {rec['verdict']['reason']} -> {out_dir / 'comparison.json'}")


if __name__ == "__main__":
    main()

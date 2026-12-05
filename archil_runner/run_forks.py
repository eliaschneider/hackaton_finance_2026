"""Owner: Person B.

Freeze the data snapshot, run each model's backtest on its own fork of it, collect results.json.

    python -m archil_runner.run_forks --backend auto      # Archil if ARCHIL_API_KEY works, else local
    python -m archil_runner.run_forks --backend local     # same comparison, no Archil
    python -m archil_runner.run_forks --probe             # Archil hello-world only
    python -m archil_runner.upload                        # upload step alone (run_forks does it too)

Data: by default the snapshot is read from the Archil disk `ead-snapshot` (archil_runner.fetch
downloads it and checks its sha256 against the disk's manifest), not from the repo copy.
`--data PATH` uses a local parquet instead (e.g. to push a new snapshot).

Archil route (archil SDK 0.26; run against the live service on Dec 5, 2026, results identical
to the local run): sync the code bundle to the disk and verify the hashes (archil_runner.upload),
create one sandbox with that disk mounted read-only at /data, unpack the code, install
dependencies, check the parquet hash on the disk, stop it. Archil forks a sandbox with a mounted
disk only when it is stopped; the stop checkpoint is the frozen snapshot. Each model then gets
`sandbox.fork()` of that checkpoint, inherits the mount, reads the parquet straight from /data,
and its results.json is downloaded. If disk staging fails, the files are sent straight to the
sandbox as in the first live run (set ARCHIL_REQUIRE_DISK=1 to fail instead). compare.py turns
the results into out/archil/comparison.json.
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
    disk_id: str = ""     # Archil disk the snapshot was uploaded to (archil_runner.upload)
    staged_from: str = ""  # "disk" (mounted read-only) or "upload" (sent straight to the sandbox)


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


def _no_cache(t: tarfile.TarInfo) -> tarfile.TarInfo | None:
    if "__pycache__" in t.name:
        return None
    t.mtime, t.uid, t.gid, t.uname, t.gname = 0, 0, 0, "", ""  # same code -> same hash, so re-uploads are skipped
    return t


def _add_code(tar: tarfile.TarFile) -> None:
    for d in BUNDLE_DIRS:
        for f in sorted((REPO / d).rglob("*")):
            if f.is_file():
                tar.add(f, arcname=str(f.relative_to(REPO)), filter=_no_cache)
    for f in BUNDLE_FILES:
        tar.add(REPO / f, arcname=f, filter=_no_cache)


def make_code_bundle(dest: Path) -> Path:
    """Code the backtest imports, as one tarball (uncompressed, so its hash depends on content only)."""
    with tarfile.open(dest, "w") as tar:
        _add_code(tar)
    return dest


def make_bundle(data: Path, dest: Path) -> Path:
    """Code plus the snapshot, as one tarball to upload straight to a sandbox."""
    with tarfile.open(dest, "w:gz") as tar:
        _add_code(tar)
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

    def _exec(self, sb, cmd: str, timeout: int = CMD_TIMEOUT_S, cwd: str = REMOTE_ROOT) -> str:
        r = sb.exec(cmd, cwd=cwd, timeout_seconds=timeout)
        if r.status != "completed" or r.exit_code != 0:
            raise RuntimeError(f"archil exec failed ({r.status}, exit {r.exit_code}): {cmd}\n{r.stderr[-800:]}")
        return r.stdout

    def _new_sandbox(self, mounts=None):
        sb = self._archil.create_sandbox(
            name="ead-snapshot", base_image=os.environ.get("ARCHIL_BASE_IMAGE", "python:3.11"),
            labels={"project": "earned-authority-desk", "role": "snapshot"}, max_ttl_seconds=3600,
            mounts=mounts)
        self._live.append(sb)
        return sb

    def _stage_from_disk(self, data: Path) -> tuple[object, str]:
        """Upload step (archil_runner.upload), then mount that disk read-only at /data and copy in."""
        from archil import SandboxMountSpec

        from archil_runner.upload import BUNDLE_KEY, snapshot_key, upload

        rec = upload(data, archil=self._archil)
        print(f"upload: disk {rec['disk_id']} {'uploaded' if rec['uploaded'] else 'already current'}, verified")
        sb = self._new_sandbox(mounts=[SandboxMountSpec(disk=rec["disk_id"], path="/data", read_only=True)])
        # Code is unpacked locally; the parquet stays on the disk and the forks read it from /data.
        self._exec(sb, f"mkdir -p {REMOTE_ROOT}/out && cd {REMOTE_ROOT} && tar xf /data/{BUNDLE_KEY}", cwd="/")
        return sb, rec["disk_id"]

    def _stage_by_upload(self, data: Path):
        """Route used in the first live run: send code and data straight to the sandbox."""
        sb = self._new_sandbox()
        with tempfile.TemporaryDirectory() as tmp:
            bundle = make_bundle(data, Path(tmp) / "bundle.tgz")
            sb.exec(f"mkdir -p {REMOTE_ROOT}/out")
            sb.files.upload_file(bundle, f"{REMOTE_ROOT}/bundle.tgz")
        self._exec(sb, "tar xzf bundle.tgz && rm bundle.tgz")
        return sb

    def freeze(self, data: Path) -> Snapshot:
        try:
            sb, disk_id, staged = *self._stage_from_disk(data), "disk"
        except Exception as e:
            if os.environ.get("ARCHIL_REQUIRE_DISK"):
                raise
            print(f"warning: disk staging failed ({type(e).__name__}: {e}); sending files to the sandbox instead",
                  file=sys.stderr)
            sb, disk_id, staged = self._stage_by_upload(data), "", "upload"
        self._exec(sb, f"pip install -q {PIP_DEPS}")
        digest = self._exec(sb, f"sha256sum {remote_data(staged, data.name)}").split()[0]
        if digest != sha256(data):
            raise RuntimeError("snapshot in the sandbox does not match the local file")
        # Live Archil refuses to fork a sandbox with a mounted disk unless it is stopped. The stop
        # checkpoint keeps the local files and pip installs, and every fork inherits the read-only
        # /data mount (checked live on Dec 5). The upload route has no mount, so pause is enough.
        self._base = sb = sb.stop() if staged == "disk" else sb.pause()
        return Snapshot(path=str(data), sha256=digest, bytes=data.stat().st_size,
                        checkpoint=sb.checkpoint or "", sandbox_id=sb.id, disk_id=disk_id, staged_from=staged)

    def run_fork(self, model: str, snap: Snapshot, out_dir: Path) -> ForkRun:
        t0 = time.monotonic()
        fork = self._base.fork(name=f"ead-{model}", labels={"project": "earned-authority-desk", "model": model})
        self._live.append(fork)
        run, logs = ForkRun(model, self.name, fork.id, snap.checkpoint, 0.0), []
        data = remote_data(snap.staged_from, Path(snap.path).name)
        if snap.staged_from == "disk" and self._exec(fork, f"sha256sum {data}").split()[0] != snap.sha256:
            raise RuntimeError(f"fork {fork.id}: {data} on the Archil disk does not match the frozen snapshot")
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


def remote_data(staged_from: str, name: str) -> str:
    """Where a sandbox reads the parquet: straight off the mounted Archil disk, or the uploaded copy."""
    return f"/data/snapshot/{name}" if staged_from == "disk" else f"snapshot/{name}"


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


def resolve_data(choice: str) -> Path:
    """'archil': the verified copy of the snapshot on the Archil disk (no fallback to the repo file)."""
    if choice != "archil":
        return Path(choice)
    from archil_runner.fetch import fetch

    path = fetch()
    return path.relative_to(REPO) if path.is_relative_to(REPO) else path


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[2])
    ap.add_argument("--backend", choices=["auto", "archil", "local"], default="auto")
    ap.add_argument("--data", default="archil",
                    help="'archil' (default): the snapshot on the Archil disk, via archil_runner.fetch; "
                         f"or a local parquet path, e.g. {DATA}")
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
    data = resolve_data(a.data)
    print(f"data: {data}")
    backend, note = pick_backend(a.backend, a.keep)
    print(f"backend: {backend.name} ({note})")
    try:
        snap, runs = run_all(backend, data, out_dir)
    except Exception as e:
        if a.backend != "auto" or backend.name == "local":
            raise
        print(f"archil run failed ({type(e).__name__}: {e}); running locally instead", file=sys.stderr)
        note = f"archil run failed ({type(e).__name__}: {str(e)[:200]}); ran locally"
        snap, runs = run_all(LocalBackend(), data, out_dir)
    for r in runs:
        print(f"[{r.backend} fork {r.fork_id}] {r.model}: {r.seconds}s\n{r.log}")
    rec = write_comparison(snap=asdict(snap), runs=[asdict(r) for r in runs], note=note,
                           unverified=UNVERIFIED if runs[0].backend == "archil" else [],
                           out=out_dir / "comparison.json")
    print(f"verdict: {rec['verdict']['status']}: {rec['verdict']['reason']} -> {out_dir / 'comparison.json'}")


if __name__ == "__main__":
    main()

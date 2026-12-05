"""Owner: Person B.

Upload the frozen data snapshot to an Archil disk and check it landed.

    python -m archil_runner.upload                 # create or reuse disk `ead-snapshot`, upload, verify
    python -m archil_runner.upload --exec-check    # also run sha256sum on Archil compute against the disk

The disk is the store of record for what the forks read. It holds:
    snapshot/<parquet>   the hourly table the backtest reads
    code/bundle.tgz      contracts/, forecast/, governor/, policy.yaml (what the backtest imports)
    manifest.json        sha256 and size of both, git commit, upload time

Upload is idempotent: when the manifest on the disk already has the same hashes, nothing is sent.
Verification reads back object sizes and the manifest (no compute). run_forks mounts this disk
read-only in the snapshot sandbox, unpacks the code, checks the parquet hash, then stops the
sandbox (Archil forks a sandbox with a mounted disk only when stopped): that checkpoint is what
every fork starts from, and each fork inherits the mount and reads the parquet from /data. Writes `out/archil/upload.json`.

Archil SDK 0.26 calls used: list_disks(name=), create_disk(name=).disk, disk.put_object,
disk.head_object, disk.get_object, disk.exec. Checkpoints of the disk itself have no SDK call
in 0.26 (only create_branch from an existing one), so the freeze stays the sandbox checkpoint.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from archil_runner.run_forks import DATA, OUT_DIR, REPO, make_code_bundle, sha256

DISK_NAME = "ead-snapshot"
MANIFEST = "manifest.json"
BUNDLE_KEY = "code/bundle.tgz"


def snapshot_key(data: Path) -> str:
    return f"snapshot/{data.name}"


def git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True,
                              text=True, check=True).stdout.strip()
    except Exception:
        return ""


def build_manifest(data: Path, bundle: Path) -> dict:
    return {
        "files": {
            snapshot_key(data): {"sha256": sha256(data), "bytes": data.stat().st_size},
            BUNDLE_KEY: {"sha256": sha256(bundle), "bytes": bundle.stat().st_size},
        },
        "data_sha256": sha256(data),
        "git_commit": git_commit(),
        "uploaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def connect():
    import archil  # optional dependency: pip install -e ".[archil]"

    archil.configure(api_key=os.environ["ARCHIL_API_KEY"], region=os.environ.get("ARCHIL_REGION", "aws-us-east-1"))
    return archil


def get_or_create_disk(archil, name: str = DISK_NAME):
    found = [d for d in archil.list_disks(name=name) if d.name == name]
    if found:
        return found[0], False
    return archil.create_disk(name=name).disk, True


def remote_manifest(disk) -> dict | None:
    try:
        if not disk.object_exists(MANIFEST):
            return None
        return json.loads(disk.get_object(MANIFEST).decode())
    except Exception:
        return None


def same_content(a: dict | None, b: dict) -> bool:
    if not a:
        return False
    return {k: v["sha256"] for k, v in a.get("files", {}).items()} == {k: v["sha256"] for k, v in b["files"].items()}


def verify(disk, manifest: dict) -> list[str]:
    """Problems found; empty means every file is there with the right size and the manifest reads back."""
    problems = []
    for key, meta in manifest["files"].items():
        head = disk.head_object(key)
        if head is None:
            problems.append(f"{key}: missing")
        elif head.size != meta["bytes"]:
            problems.append(f"{key}: {head.size} bytes on disk, expected {meta['bytes']}")
    back = remote_manifest(disk)
    if not same_content(back, manifest):
        problems.append("manifest.json on the disk does not match")
    return problems


def exec_check(disk, manifest: dict) -> list[str]:
    """sha256sum on Archil compute, with the disk mounted at /mnt/archil."""
    keys = list(manifest["files"])
    r = disk.exec("cd /mnt/archil && sha256sum " + " ".join(keys))
    if r.exit_code != 0:
        return [f"exec check failed (exit {r.exit_code}): {r.stderr[-400:]}"]
    got = {parts[1]: parts[0] for parts in (line.split() for line in r.stdout.splitlines()) if len(parts) == 2}
    return [f"{k}: sha256 differs on Archil" for k in keys if got.get(k) != manifest["files"][k]["sha256"]]


def upload(data: Path, archil=None, disk_name: str = DISK_NAME, force: bool = False,
           check_exec: bool = False, out_dir: Path | None = None) -> dict:
    """Upload if needed, verify, write out/archil/upload.json. Raises when verification fails."""
    archil = archil or connect()
    disk, created = get_or_create_disk(archil, disk_name)
    with tempfile.TemporaryDirectory() as tmp:
        bundle = make_code_bundle(Path(tmp) / "bundle.tgz")
        manifest = build_manifest(data, bundle)
        current = remote_manifest(disk)
        sent = force or not same_content(current, manifest)
        if sent:
            disk.put_object(snapshot_key(data), data.read_bytes())
            disk.put_object(BUNDLE_KEY, bundle.read_bytes())
            disk.put_object(MANIFEST, json.dumps(manifest, indent=2).encode(), content_type="application/json")
        else:
            manifest = current  # keep the original upload time and commit
    problems = verify(disk, manifest)
    if check_exec and not problems:
        problems += exec_check(disk, manifest)
    if problems:
        raise RuntimeError("upload check failed: " + "; ".join(problems))
    rec = {"disk_id": disk.id, "disk_name": disk_name, "created": created, "uploaded": sent,
           "exec_checked": check_exec, "data_key": snapshot_key(data), "bundle_key": BUNDLE_KEY,
           "manifest": manifest}
    out_dir = out_dir or OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "upload.json").write_text(json.dumps(rec, indent=2))
    return rec


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Upload the data snapshot to an Archil disk and verify it.")
    ap.add_argument("--data", default=DATA)
    ap.add_argument("--disk-name", default=DISK_NAME)
    ap.add_argument("--force", action="store_true", help="upload even if the disk already has these hashes")
    ap.add_argument("--exec-check", action="store_true", help="also hash the files on Archil compute")
    a = ap.parse_args(argv)
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    try:
        rec = upload(Path(a.data), disk_name=a.disk_name, force=a.force, check_exec=a.exec_check)
    except Exception as e:
        print(f"archil upload: no. {type(e).__name__}: {e}")
        sys.exit(1)
    m = rec["manifest"]
    print(f"archil upload: yes. disk {rec['disk_id']} ({rec['disk_name']}, "
          f"{'new' if rec['created'] else 'existing'}); "
          f"{'uploaded' if rec['uploaded'] else 'already there, nothing sent'}; "
          f"{rec['data_key']} sha256 {m['data_sha256'][:12]} verified"
          f"{' on Archil compute' if rec['exec_checked'] else ''} -> {OUT_DIR / 'upload.json'}")


if __name__ == "__main__":
    main()

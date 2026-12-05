"""Owner: Person B.

Read the data snapshot from the Archil disk instead of the copy in the repo.

    python -m archil_runner.fetch            # prints the local path of the verified copy
    python -m replay.run --data "$(python -m archil_runner.fetch)"

The disk `ead-snapshot` (filled by archil_runner.upload) is the source of truth. This reads its
manifest.json, downloads the parquet it names, checks the sha256 against the manifest and keeps
the copy in data/cache/archil/ (git-ignored). A copy that already has the right hash is reused,
so only the manifest is read. Anything that does not match raises: there is no silent fallback
to the repo file.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from archil_runner.run_forks import REPO, sha256
from archil_runner.upload import DISK_NAME, MANIFEST, connect, remote_manifest

CACHE = REPO / "data" / "cache" / "archil"


def data_key(manifest: dict) -> str:
    keys = [k for k in manifest["files"] if k.startswith("snapshot/")]
    if len(keys) != 1:
        raise RuntimeError(f"{MANIFEST} on the disk should name one snapshot/ file, found {keys}")
    return keys[0]


def fetch(archil=None, disk_name: str = DISK_NAME, dest_dir: Path = CACHE) -> Path:
    """Local path of the snapshot on the Archil disk, downloaded if needed and hash-checked."""
    archil = archil or connect()
    found = [d for d in archil.list_disks(name=disk_name) if d.name == disk_name]
    if not found:
        raise RuntimeError(f"no Archil disk named {disk_name}: run python -m archil_runner.upload first")
    disk = found[0]
    manifest = remote_manifest(disk)
    if not manifest:
        raise RuntimeError(f"disk {disk.id} has no readable {MANIFEST}")
    key = data_key(manifest)
    want = manifest["files"][key]["sha256"]
    dest = dest_dir / Path(key).name
    if dest.exists() and sha256(dest) == want:
        return dest
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    tmp.write_bytes(disk.get_object(key))
    if sha256(tmp) != want:
        tmp.unlink()
        raise RuntimeError(f"{key} downloaded from disk {disk.id} does not match its manifest sha256")
    tmp.replace(dest)
    return dest


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Download the data snapshot from the Archil disk and verify it.")
    ap.add_argument("--disk-name", default=DISK_NAME)
    a = ap.parse_args(argv)
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO / ".env")
    except ImportError:
        pass
    try:
        path = fetch(disk_name=a.disk_name)
    except Exception as e:
        print(f"archil fetch: no. {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
    print(path.relative_to(REPO) if path.is_relative_to(REPO) else path)  # stdout is only the path, for $(...)


if __name__ == "__main__":
    main()

# C1: Real Archil fork run

- **Owner:** Elia, in Coder
- **Slot:** now until **2:45 PM ET** (decision time), freeze 3:30 PM
- **Consumes:** `data/cache/hourly_eia_20241101_20260131.parquet`, the backtest command
- **Produces:** `out/archil/upload.json` (disk id, manifest), `out/archil/comparison.json` with `"backend": "archil"`, real sandbox and fork ids, plus the four `results_*.json`
- **Files:** none to edit unless a call fails; `archil_runner/run_forks.py` holds the Archil calls

## Steps in Coder

Order: **upload, then probe, then the fork run.** We have 24 hours of unlimited Archil access, so compute time is not a constraint; the 5-minute limit per command still applies.

1. Key and setup (once):
   ```bash
   git pull && . .venv/bin/activate
   pip install -e ".[dev,archil]"          # installs the archil SDK
   ```
   In `.env`: `ARCHIL_API_KEY=...`, `ARCHIL_REGION=aws-us-east-1` (optional `ARCHIL_BASE_IMAGE=python:3.11`).
2. **Upload the data to Archil** (creates or reuses the disk `ead-snapshot`):
   ```bash
   python -m archil_runner.upload --exec-check
   ```
   It uploads `snapshot/hourly_eia_20241101_20260131.parquet`, `code/bundle.tgz` (contracts, forecast, governor, policy.yaml) and `manifest.json` (sha256 and size of each, git commit), then checks every size and the manifest read back, and with `--exec-check` hashes the files on Archil compute. Expect `archil upload: yes. disk dsk-... ; uploaded; ... verified on Archil compute`. A second run says `already there, nothing sent`. The record is `out/archil/upload.json`.
3. **Probe** (creates and deletes one sandbox):
   ```bash
   python -m archil_runner.run_forks --probe
   ```
   Expect `archil probe: yes. sandbox <id>: 3.11...`.
4. **Fork run**, forced to Archil and to the disk so it cannot silently fall back:
   ```bash
   cp out/archil/comparison.json /tmp/comparison.local.json     # keep the current record
   ARCHIL_REQUIRE_DISK=1 python -m archil_runner.run_forks --backend archil --keep
   ```
   The data is read from the Archil disk, not the repo: `--data archil` is the default, and `archil_runner.fetch` downloads the parquet from `ead-snapshot` and checks its sha256 against the disk's manifest (it prints `data: data/cache/archil/...`). Pass `--data PATH` only to push a new snapshot.
   The snapshot sandbox mounts the disk read-only at `/data`, unpacks the code, checks the parquet's sha256 on the disk, installs dependencies and stops: that checkpoint is the frozen snapshot (live Archil refuses to fork a sandbox with a mounted disk unless it is stopped). Each fork inherits the read-only mount and reads the parquet straight off the Archil disk after re-checking its sha256. Verified live on Dec 5. Each model gets its own fork of it. The run re-checks the upload first (nothing is sent if the disk is current). `--keep` leaves the snapshot and the two forks in the Archil console for the video; dispose of the `ead-snapshot` sandbox before the next run (names must be unique).
5. **Other tools on the Archil copy** (forecast and replay take a path; fetch prints it):
   ```bash
   python -m forecast.champion --data "$(python -m archil_runner.fetch)" --train-end 2025-11-30 --start 2025-12-01 --end 2026-01-30
   python -m replay.run --data "$(python -m archil_runner.fetch)"
   ```
6. Check the record:
   ```bash
   python -c "import json;c=json.load(open('out/archil/comparison.json'));s=c['snapshot'];print(c['backend'],s['disk_id'],s['staged_from'],s['sandbox_id'],[m['fork_id'] for m in c['models']],c['verdict']['status'])"
   ```
   Expect `archil dsk-... disk <sandbox id> ['<fork>', '<fork>'] champion kept`. The numbers should match the local run (same data, same code).
7. Commit on a branch and open a PR: `git checkout -b b/archil-real && git add out/archil && git commit -m "Archil: upload and fork run" && git push -u origin b/archil-real`. Then update the Archil row in README.

## Capture on video (about 20 s)

- Terminal: the `--backend archil` run printing `backend: archil`, one line per fork, and the verdict.
- Archil console: the `ead-snapshot` disk with the parquet, then the snapshot sandbox and its two forks with the same checkpoint.
- Line to say: "Each model gets its own fork of the same frozen data, so the comparison cannot drift."

## If it fails

- Upload fails: the message names the file and the problem (missing, wrong size, hash differs). Re-run with `--force`. If the disk route itself fails, run step 4 without `ARCHIL_REQUIRE_DISK=1`: the files then go straight to the sandbox, as in the first live run, and the record says `"staged_from": "upload"`.
- `pip install` inside the sandbox fails (no outbound network): set `ARCHIL_BASE_IMAGE` to an image that already has pandas, pyarrow, lightgbm, scikit-learn, pyyaml, or drop the pip step and report it.
- Command timeout (5 minutes per command): run one window per fork by trimming `WINDOWS` locally; do not commit that change.
- **2:45 PM ET with no real run: stop.** Restore the local record (`cp /tmp/comparison.local.json out/archil/comparison.json`), keep README saying "local fallback", and show the probe output on video if the probe worked.

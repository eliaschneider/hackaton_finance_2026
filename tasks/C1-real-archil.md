# C1: Real Archil fork run

- **Owner:** Elia, in Coder
- **Slot:** now until **2:45 PM ET** (decision time), freeze 3:30 PM
- **Consumes:** `data/cache/hourly_eia_20241101_20260131.parquet`, the backtest command
- **Produces:** `out/archil/comparison.json` with `"backend": "archil"`, real sandbox and fork ids, plus the four `results_*.json`
- **Files:** none to edit unless a call fails; `archil_runner/run_forks.py` holds the Archil calls

## Steps in Coder

1. Get a key: Archil console → API keys, region `aws-us-east-1`. Free plan is 1 hour of sandbox compute per month; one full run should take a few minutes.
2. In the repo:
   ```bash
   git pull && . .venv/bin/activate
   pip install -e ".[dev,archil]"          # installs the archil SDK
   ```
   In `.env`: `ARCHIL_API_KEY=...`, `ARCHIL_REGION=aws-us-east-1` (optional `ARCHIL_BASE_IMAGE=python:3.11`).
3. Probe (10 seconds, creates and deletes one sandbox):
   ```bash
   python -m archil_runner.run_forks --probe
   ```
   Expect `archil probe: yes. sandbox <id>: 3.11...`. If `no`, the error says which part failed (key, region, image).
4. Real run, forced to Archil so it cannot silently fall back:
   ```bash
   cp out/archil/comparison.json /tmp/comparison.local.json     # keep the local record
   python -m archil_runner.run_forks --backend archil --keep
   ```
   `--keep` leaves the snapshot and the two forks so they show in the Archil console for the video. Delete them afterwards in the console.
5. Check the record:
   ```bash
   python -c "import json;c=json.load(open('out/archil/comparison.json'));print(c['backend'],c['snapshot']['sandbox_id'],[m['fork_id'] for m in c['models']],c['verdict']['status'])"
   ```
   Expect `archil <sandbox id> ['<fork>', '<fork>'] champion kept`. The numbers should match the local run (same data, same code); a difference means the sandbox installed different library versions, so note it.
6. Commit on a branch and open a PR: `git checkout -b b/archil-real && git add out/archil && git commit -m "Archil: real fork run" && git push -u origin b/archil-real`. Then update the Archil row in README (Sponsor tools and the "local fallback" sentence under Model comparison).

## Capture on video (about 20 s)

- Terminal: the `--backend archil` run printing `backend: archil`, one line per fork, and the verdict.
- Archil console: the snapshot sandbox and its two forks with the same checkpoint.
- Line to say: "Each model gets its own fork of the same frozen data, so the comparison cannot drift."

## If it fails

- `pip install` inside the sandbox fails (no outbound network): set `ARCHIL_BASE_IMAGE` to an image that already has pandas, pyarrow, lightgbm, scikit-learn, pyyaml, or drop the pip step and report it.
- Command timeout (5 minutes per command): run one window per fork by trimming `WINDOWS` locally; do not commit that change.
- **2:45 PM ET with no real run: stop.** Restore the local record (`cp /tmp/comparison.local.json out/archil/comparison.json`), keep README saying "local fallback", and show the probe output on video if the probe worked.

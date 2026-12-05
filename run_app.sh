#!/usr/bin/env bash
# Launch the Earned Authority Desk dashboard in one command.
#
#   ./run_app.sh              # start the dashboard on the existing out/ data
#   ./run_app.sh --rebuild    # seed -> MongoDB -> closure index -> replay, then start
#   ./run_app.sh --demo       # made-up demo week (DEMO=1)
#   ./run_app.sh --port 8502  # another port (NO_BROWSER=1 to not open a browser tab)
#   ./run_app.sh --share      # listen on the network, not only this laptop (needs APPROVE_PASSWORD)
#
# Set APPROVE_PASSWORD=... before sharing the link, so only you can approve trades.
set -euo pipefail

cd "$(dirname "$0")"
PORT=8501
REBUILD=0
DEMO=0
ADDRESS=localhost
DATA="data/cache/hourly_eia_20241101_20260131.parquet"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --rebuild) REBUILD=1 ;;
    --demo) DEMO=1 ;;
    --share) ADDRESS=0.0.0.0 ;;
    --port) PORT="$2"; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (try --help)"; exit 1 ;;
  esac
  shift
done

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

# 1. Python environment
if [[ ! -x .venv/bin/python ]]; then
  say "Creating .venv (Python 3.13) and installing dependencies"
  command -v uv >/dev/null || { echo "uv not found: brew install uv"; exit 1; }
  uv venv -q --python 3.13 .venv
  uv pip install -q -p .venv -e ".[dev]"
fi
PY=.venv/bin/python

# LightGBM on macOS needs libomp (only for --rebuild, which runs the replay)
if [[ "$(uname)" == "Darwin" && $REBUILD == 1 ]] && ! brew list libomp >/dev/null 2>&1; then
  say "Installing libomp (needed by LightGBM)"
  brew install libomp
fi

[[ -f .env ]] || echo "note: no .env, so MongoDB is skipped and the local seed file is used"

# 2. Optional: rebuild the data the dashboard reads
if [[ $REBUILD == 1 ]]; then
  say "Loading closure observations (MongoDB if MONGODB_URI is set)"
  $PY -m events.observations
  say "Computing the closure index -> out/index/"
  $PY -m events.index --start 2026-01-22 --end 2026-01-30
  if [[ -f "$DATA" ]]; then
    say "Running the replay -> out/replay/"
    $PY -m replay.run --start 2026-01-23 --end 2026-01-30 --data "$DATA"
  else
    echo "note: $DATA not found, so the replay is skipped (using the out/replay/ already on disk)"
  fi
fi

# 3. Check that something will be shown
if [[ $DEMO == 0 && ! -f out/replay/forecasts.parquet ]]; then
  echo "No replay output in out/replay/. Run with --rebuild, or --demo for the made-up week."
  exit 1
fi

# 4. Free the port if an old dashboard is still running there
if pid=$(lsof -ti "tcp:$PORT" 2>/dev/null) && [[ -n "$pid" ]]; then
  say "Port $PORT is in use (pid $pid), stopping it"
  kill $pid || true
  sleep 1
fi

say "Dashboard: http://localhost:$PORT   (Ctrl+C to stop)"
if [[ $ADDRESS != localhost && -z "${APPROVE_PASSWORD:-}" ]]; then
  echo "--share without APPROVE_PASSWORD would let anyone on the network approve trades."
  echo "Run: APPROVE_PASSWORD=yourpass ./run_app.sh --share"
  exit 1
fi
[[ $ADDRESS == localhost ]] && echo "Only reachable from this laptop (use --share to expose it on the network)."
export DEMO
# Open the browser once the server answers (headless mode skips Streamlit's first-run email prompt).
if [[ -z "${NO_BROWSER:-}" ]] && command -v open >/dev/null; then
  ( for _ in $(seq 1 60); do
      curl -s "http://localhost:$PORT/_stcore/health" 2>/dev/null | grep -q ok && { open "http://localhost:$PORT"; break; }
      sleep 0.5
    done ) &
fi
exec .venv/bin/streamlit run app/dashboard.py --server.port "$PORT" --server.headless true --server.address "$ADDRESS" \
  --browser.gatherUsageStats false

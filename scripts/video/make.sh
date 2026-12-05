#!/bin/sh
# Re-record the narrated walkthrough. Usage: scripts/video/make.sh [voice] [rate]
set -e
cd "$(dirname "$0")"
PY="../../.venv/bin/python"
[ -x "$PY" ] || PY=python3
curl -s -o /dev/null http://localhost:8501/_stcore/health || { echo "Start the dashboard on port 8501 first"; exit 1; }
"$PY" narration.py "${1:-Samantha}" "${2:-195}"
"$PY" record.py
"$PY" build.py
echo "Video: $(pwd)/walkthrough.mp4"

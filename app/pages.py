"""Owner: Person B.

Build a static copy of the dashboard for GitHub Pages.

    python -m app.pages            # writes site/ (git-ignored); open it with any static server
    python -m http.server -d site  # then http://localhost:8000

GitHub Pages serves files only, so the same app/dashboard.py runs in the browser with stlite
(Streamlit on Pyodide/WebAssembly), loaded from a CDN by site/index.html. The page mounts the
committed files the dashboard reads (the same set archil_runner.host_dashboard ships) and sets
READ_ONLY=1: on a public static page a password would sit in code anyone can read, so the
Approve/Reject buttons are hidden and the page links to the hosted copy on Archil for approvals.
No keys, no database, no network calls from Python. All trades are simulated.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STLITE = "1.12.2"  # @stlite/browser, pinned
# What the dashboard imports or reads (archil_runner.host_dashboard.PATHS, plus the docs tabs).
PATHS = ("app", "approval", "contracts", "events", "governor", "replay", "agent", "forecast", "out",
         "docs", "policy.yaml")
# Pyodide packages; zoneinfo needs tzdata in the browser.
REQUIREMENTS = ["pandas", "numpy", "pyarrow", "plotly", "pyyaml", "tzdata", "python-dotenv"]
ENTRY = "app/dashboard.py"
TITLE = "Earned Authority Desk"


def tracked_files() -> list[str]:
    """Committed files only (like the Archil deploy), tests left out."""
    # -z: NUL-separated and unquoted, so names with spaces survive (docs/ has some)
    out = [f for f in subprocess.run(["git", "ls-files", "-z", *PATHS], cwd=REPO, capture_output=True,
                                     text=True, check=True).stdout.split("\0") if f]
    return sorted(f for f in out if "/tests/" not in f and not f.startswith("tests/"))


def index_html(files: list[str], live_url: str) -> str:
    cfg = {
        "entrypoint": ENTRY,
        "requirements": REQUIREMENTS,
        "env": {"READ_ONLY": "1"},
    }
    banner = (f'Read-only copy running in your browser. Approvals happen on the '
              f'<a href="{live_url}">live dashboard</a>.' if live_url else
              "Read-only copy running in your browser. All trades are simulated.")
    cdn = f"https://cdn.jsdelivr.net/npm/@stlite/browser@{STLITE}/build"
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{TITLE}</title>
  <link rel="icon" href="data:," />
  <link rel="stylesheet" href="{cdn}/stlite.css" />
  <style>
    body {{ margin: 0; background: #fff; font-family: system-ui, sans-serif; }}
    #note {{ padding: 6px 16px; font-size: 13px; background: #f3f6fb; color: #333; border-bottom: 1px solid #dde3ec; }}
  </style>
</head>
<body>
  <div id="note">{banner} First load takes about 30 s while Python starts.</div>
  <div id="root"></div>
  <script type="module">
    import {{ mount }} from "{cdn}/stlite.js";
    // Absolute URLs: stlite fetches from a web worker, which would resolve "./x" against itself.
    const files = Object.fromEntries({json.dumps(files)}.map(f => [f, {{ url: new URL(f, location.href).href }}]));
    mount({{ ...{json.dumps(cfg)}, files }}, document.getElementById("root"));
  </script>
</body>
</html>
"""


def build(dest: Path, live_url: str = "") -> list[str]:
    files = tracked_files()
    if dest.exists():
        shutil.rmtree(dest)
    for f in files:
        (dest / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / f, dest / f)
    (dest / "index.html").write_text(index_html(files, live_url))
    (dest / ".nojekyll").write_text("")  # serve files as they are (no Jekyll on Pages)
    return files


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Build the static GitHub Pages copy of the dashboard.")
    ap.add_argument("--out", default=str(REPO / "site"))
    ap.add_argument("--live-url", default="", help="hosted dashboard with approvals, linked in the banner")
    a = ap.parse_args(argv)
    files = build(Path(a.out), a.live_url)
    print(f"site: {len(files)} files + index.html -> {a.out}")


if __name__ == "__main__":
    main()

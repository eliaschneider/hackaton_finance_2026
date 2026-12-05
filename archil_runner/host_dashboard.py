"""Owner: Person B.

Host the dashboard on Archil with a public URL that needs no login.

    python -m archil_runner.host_dashboard deploy   # create, or update in place (APPROVE_PASSWORD from env or .env)
    python -m archil_runner.host_dashboard status                        # URL and health
    python -m archil_runner.host_dashboard stop                          # stop and delete the sandbox

One sandbox named `ead-dashboard` (python:3.11) holds the committed demo files: the same
out/replay/, closure index and You.com cache the local dashboard reads, so no keys or database
are needed in the sandbox. Streamlit runs as a sandbox process started with `sandbox.run()`
(a backgrounded `exec` is killed when the exec returns), and `expose_port(8501)` gives a public
*.archil.app hostname.

`deploy` on an existing sandbox uploads the new files and restarts Streamlit, so the hostname,
and the link in the README and the video, stay the same.

Approve/Reject are public unless gated: deploy refuses to start without APPROVE_PASSWORD
(pass --open to allow it on purpose). The password goes to the sandbox process environment
only, never into a file or the bundle.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
NAME = "ead-dashboard"
PORT = 8501
SITE = "/site"
# Everything the dashboard imports or reads, from the committed tree (git archive HEAD).
PATHS = ("app", "approval", "contracts", "docs", "events", "governor", "replay", "agent", "forecast", "out",
         "policy.yaml")  # docs/: the Walkthrough and About tabs read docs/walkthrough.md and docs/about.md
PIP_DEPS = "streamlit plotly pandas pyarrow pyyaml python-dotenv numpy requests pymongo dnspython"
# Passed to the Streamlit process environment when set (never written to a file or the bundle):
# Oasis carries approvals, MongoDB Atlas keeps the permanent approval record.
FORWARD_ENV = ("APPROVE_PASSWORD", "OASIS_API_KEY", "OASIS_ROOM_ID", "MONGODB_URI", "MONGODB_DB")
TTL_SECONDS = 24 * 3600  # the hackathon credit window
LABELS = {"project": "earned-authority-desk", "role": "dashboard"}


def _load_env() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv(REPO / ".env")
    except ImportError:
        pass


def _archil():
    import archil  # optional dependency: pip install -e ".[archil]"

    _load_env()
    archil.configure(api_key=os.environ["ARCHIL_API_KEY"], region=os.environ.get("ARCHIL_REGION", "aws-us-east-1"))
    return archil


def find(archil):
    """The live dashboard sandbox, if any (newest first)."""
    live = [s for s in archil.list_sandboxes() if s.name == NAME and s.status in ("running", "pending", "paused")]
    return live[0] if live else None


def bundle(out: Path) -> Path:
    """Committed files only, so the hosted copy is exactly what is on the branch."""
    subprocess.run(["git", "archive", "--format=tar.gz", "-o", str(out), "HEAD", *PATHS], cwd=REPO, check=True)
    return out


def _exec(sb, cmd: str, timeout: int = 280) -> str:
    r = sb.exec(cmd, cwd=SITE, timeout_seconds=timeout)
    if r.exit_code != 0:
        raise RuntimeError(f"failed ({r.exit_code}): {cmd}\n{r.stderr[-800:]}")
    return r.stdout


def streamlit_cmd() -> str:
    return (f"python -m streamlit run app/dashboard.py --server.port {PORT} --server.address 0.0.0.0 "
            "--server.headless true --browser.gatherUsageStats false")


def public_health(host: str, tries: int = 30) -> bool:
    for _ in range(tries):
        try:
            with urllib.request.urlopen(f"https://{host}/_stcore/health", timeout=5) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(1)
    return False


def deploy(open_approvals: bool = False) -> str:
    _load_env()  # APPROVE_PASSWORD may live in .env
    password = os.environ.get("APPROVE_PASSWORD", "")
    if not password and not open_approvals:
        sys.exit("Set APPROVE_PASSWORD (or pass --open): the URL is public, so anyone could approve trades.")
    archil = _archil()
    sb = find(archil)
    if sb is None:
        sb = archil.create_sandbox(name=NAME, base_image="python:3.11", labels=LABELS, max_ttl_seconds=TTL_SECONDS)
        print(f"created sandbox {sb.id}")
        sb.exec(f"mkdir -p {SITE}")
        _exec(sb, f"pip install -q {PIP_DEPS}")
    else:
        if sb.status == "paused":
            sb = sb.resume()
        print(f"updating sandbox {sb.id} in place (same URL)")
        sb.exec("pkill -f 'streamlit run' || true")
        _exec(sb, f"pip install -q {PIP_DEPS}")
    with tempfile.TemporaryDirectory() as tmp:
        sb.files.upload_file(bundle(Path(tmp) / "site.tgz"), f"{SITE}/site.tgz")
    _exec(sb, "find . -mindepth 1 -maxdepth 1 ! -name site.tgz ! -name out -exec rm -rf {} + ; "
              "rm -rf out/replay out/index out/archil; tar xzf site.tgz && rm site.tgz")
    env = {k: os.environ[k] for k in FORWARD_ENV if os.environ.get(k)}
    sb.run(streamlit_cmd(), cwd=SITE, env=env, collect_output=False)
    host = sb.expose_port(PORT)
    ok = public_health(host)
    print(f"{'live' if ok else 'NOT ANSWERING'}: https://{host}")
    print("approvals: " + ("password required" if password else "OPEN to anyone with the link"))
    print("oasis: " + ("on" if env.get("OASIS_API_KEY") and env.get("OASIS_ROOM_ID") else "off")
          + " | approval record in MongoDB: " + ("on" if env.get("MONGODB_URI") else "off (sandbox file only)"))
    return host


def status() -> None:
    archil = _archil()
    sb = find(archil)
    if sb is None:
        print("no dashboard sandbox")
        return
    ports = sb.list_ports()
    hosts = [p.hostname for p in ports if p.port == PORT]
    print(f"sandbox {sb.id}: {sb.status}, ttl {sb.max_ttl_seconds // 3600} h")
    for h in hosts:
        print(f"https://{h}  health: {'ok' if public_health(h, tries=3) else 'not answering'}")


def stop() -> None:
    from archil_runner.run_forks import dispose

    archil = _archil()
    sb = find(archil)
    if sb is None:
        print("no dashboard sandbox")
        return
    dispose(sb)
    print(f"stopped and deleted {sb.id}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Host the dashboard on Archil (public URL, no login).")
    ap.add_argument("action", choices=("deploy", "status", "stop"))
    ap.add_argument("--open", action="store_true", help="allow deploy without APPROVE_PASSWORD")
    a = ap.parse_args()
    {"deploy": lambda: deploy(a.open), "status": status, "stop": stop}[a.action]()


if __name__ == "__main__":
    main()

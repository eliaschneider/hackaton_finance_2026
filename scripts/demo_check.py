"""One-command pre-demo check: will the dashboard work offline, and do documents match the data?

Run: python scripts/demo_check.py     (exit 1 if any check fails; WARN does not fail)

Each check is a small function returning (ok, message). Nothing here changes data or documents.
"""

from __future__ import annotations

import os
import socket
import sys
import tempfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Callable, Iterator

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

Result = tuple[bool, str]

REPLAY_DIR = ROOT / "out" / "replay"
INDEX_DIR = ROOT / "out" / "index"
DOCS = {"about": ROOT / "docs" / "about.md", "walkthrough": ROOT / "docs" / "walkthrough.md",
        "readme": ROOT / "README.md"}
INDEX_CMD = "python -m events.index --local --start 2026-01-22 --end 2026-01-30"
DEMO_DAYS = (date(2026, 1, 20), date(2026, 1, 25), date(2026, 1, 27), date(2026, 1, 30))
TIER_STORY = {"2026-01-20": 1, "2026-01-27": 0, "2026-01-30": 0}
NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
                "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
                "eighteen", "nineteen", "twenty")


def _table(replay_dir: Path, name: str):
    import pandas as pd
    return pd.read_parquet(Path(replay_dir) / f"{name}.parquet")


# --- 1. files ----------------------------------------------------------------------------------

def check_files(replay_dir: Path = REPLAY_DIR, index_dir: Path = INDEX_DIR,
                extra: tuple[Path, ...] = (ROOT / "policy.yaml", DOCS["about"], DOCS["walkthrough"])
                ) -> Result:
    from contracts.schemas import REPLAY_TABLES
    missing = [f"{Path(replay_dir).name}/{t}.parquet" for t in REPLAY_TABLES
               if not (Path(replay_dir) / f"{t}.parquet").is_file()]
    missing += [str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)
                for p in extra if not p.is_file()]
    if missing:
        return False, "missing: " + ", ".join(missing)
    return True, f"{len(REPLAY_TABLES)} replay tables and {len(extra)} files present"


def check_index(index_dir: Path = INDEX_DIR) -> tuple[str, str]:
    """('PASS'|'WARN', message). Missing index is a warning only."""
    names = ("index.parquet", "observations.parquet")
    missing = [n for n in names if not (Path(index_dir) / n).is_file()]
    if missing:
        return "WARN", f"{Path(index_dir).name}/ missing {', '.join(missing)}; create with: {INDEX_CMD}"
    return "PASS", "closure index present"


# --- 2. no network -----------------------------------------------------------------------------

class BlockedConnection(OSError):
    pass


def _is_loopback(address: object) -> bool:
    if isinstance(address, (str, bytes)):  # unix socket path
        return True
    host = str(address[0]) if isinstance(address, tuple) and address else ""
    return host in ("localhost", "::1", "") or host.startswith("127.")


@contextmanager
def network_blocked(attempts: list[str]) -> Iterator[None]:
    """Make socket.socket.connect raise for any non-loopback address; record each attempt."""
    real = socket.socket.connect

    def guard(self, address):  # type: ignore[no-untyped-def]
        if not _is_loopback(address):
            attempts.append(str(address))
            raise BlockedConnection(f"outbound connection blocked: {address}")
        return real(self, address)

    socket.socket.connect = guard  # type: ignore[method-assign]
    try:
        yield
    finally:
        socket.socket.connect = real  # type: ignore[method-assign]


def _run_dashboard(replay_dir: Path, days: tuple[date, ...], attempts: list[str]):
    """Render the dashboard on each day with the network blocked. Returns (problems, last AppTest)."""
    from streamlit.testing.v1 import AppTest
    problems: list[str] = []
    saved = {k: os.environ.get(k) for k in ("REPLAY_DIR", "APPROVAL_DIR", "INDEX_DIR", "DEMO")}
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["REPLAY_DIR"] = str(replay_dir)
        os.environ["APPROVAL_DIR"] = str(Path(tmp) / "approvals")
        os.environ["INDEX_DIR"] = str(INDEX_DIR)
        os.environ.pop("DEMO", None)
        at = None
        try:
            with network_blocked(attempts):
                at = AppTest.from_file(str(ROOT / "app" / "dashboard.py"), default_timeout=120).run()
                for d in days:
                    at.select_slider[0].set_value(d).run()
                    if at.exception:
                        problems.append(f"{d}: exception {at.exception[0].value}")
                    if at.error:
                        problems.append(f"{d}: st.error {at.error[0].value[:80]}")
        except Exception as e:  # noqa: BLE001 - any failure to render is a failed check
            problems.append(f"{type(e).__name__}: {e}")
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    if attempts:
        problems.append(f"{len(attempts)} blocked connection(s), first to {attempts[0]}")
    return problems, at


def check_offline(replay_dir: Path = REPLAY_DIR, days: tuple[date, ...] = DEMO_DAYS) -> Result:
    problems, _ = _run_dashboard(replay_dir, days, [])
    if problems:
        return False, "; ".join(problems[:3])
    return True, f"dashboard rendered {len(days)} days with no network and no errors"


# --- 3. numbers --------------------------------------------------------------------------------

def _count_forms(n: int) -> list[str]:
    forms = [str(n)]
    if n < len(NUMBER_WORDS):
        forms.append(NUMBER_WORDS[n])
    return forms


def check_numbers(replay_dir: Path = REPLAY_DIR, about: Path = DOCS["about"],
                  walkthrough: Path = DOCS["walkthrough"], readme: Path = DOCS["readme"]) -> Result:
    total = f"${float(_table(replay_dir, 'pnl')['pnl_cum'].iloc[-1]):,.0f}"
    s = _table(replay_dir, "settlements")
    filled = int((s["status"] == "FILLED").sum())
    forms = _count_forms(filled)
    bad: list[str] = []
    for label, path in (("about.md", about), ("walkthrough.md", walkthrough), ("README.md", readme)):
        if total not in Path(path).read_text():
            bad.append(f"{label} lacks {total}")
    about_lines = [ln.lower() for ln in Path(about).read_text().splitlines() if total in ln]
    words = {w.strip(".,;:()*") for ln in about_lines for w in ln.split()}
    if about_lines and not words & set(forms):
        bad.append(f"about.md: no '{forms[-1]}' ({filled} filled) on the line with {total}")
    if bad:
        return False, "; ".join(bad)
    return True, f"{total} and {filled} filled orders match about.md, walkthrough.md, README.md"


# --- 4. tier story -----------------------------------------------------------------------------

def check_tiers(replay_dir: Path = REPLAY_DIR, story: dict[str, int] = TIER_STORY) -> Result:
    t = _table(replay_dir, "tiers")
    by_day = {str(d): int(v) for d, v in zip(t["day"], t["tier_in_force"])}
    wrong = [f"{d}: expected {want}, got {by_day.get(d, 'no row')}" for d, want in story.items()
             if by_day.get(d) != want]
    if wrong:
        return False, "; ".join(wrong)
    return True, "tier_in_force " + ", ".join(f"{d[5:]}={v}" for d, v in story.items())


# --- 5. labels ---------------------------------------------------------------------------------

def check_labels(replay_dir: Path = REPLAY_DIR) -> Result:
    problems, at = _run_dashboard(replay_dir, (DEMO_DAYS[-1],), [])
    if at is None:
        return False, "dashboard did not render: " + "; ".join(problems[:2])
    labels = [m.label for m in at.metric]
    money = [lb for lb in labels if "p&l" in lb.lower() or "profit" in lb.lower()]
    bad = [lb for lb in money if "simulated" not in lb.lower()]
    if bad:
        return False, "metric label without 'Simulated': " + "; ".join(bad)
    if not money:
        return False, "no P&L or profit metric found to check"
    return True, f"{len(money)} P&L/profit metric labels all say Simulated"


# --- runner ------------------------------------------------------------------------------------

def run_all() -> int:
    checks: list[tuple[str, Callable[[], Result]]] = [
        ("files", check_files), ("no network", check_offline), ("numbers", check_numbers),
        ("tier story", check_tiers), ("labels", check_labels)]
    failed = 0
    for name, fn in checks:
        try:
            ok, msg = fn()
        except Exception as e:  # noqa: BLE001 - a crashing check is a failed check
            ok, msg = False, f"{type(e).__name__}: {e}"
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'} {name}: {msg}")
        if name == "files":
            status, imsg = check_index()
            print(f"{status} index: {imsg}")
    print(f"{len(checks) - failed}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run_all())

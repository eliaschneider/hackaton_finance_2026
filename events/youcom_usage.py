"""Owner: Person B.

What You.com did in this project, counted from committed files only (no key, no network):
events/verifications.json (closure checks), events/miss_explanations.json (miss explanations)
and events/youcom_cache/ (one file per API call). Read by the "Powered by You.com" panel.

The agent and the governor never read any of it (pre-trade signals are dashboard context).
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent
from events.search import PRICE_USD as _LIST

# List prices for the spend estimate (events/search.py; Research calls here are "standard"). Not an invoice.
PRICE_USD = {"search": _LIST["search"], "research": _LIST["research_standard"]}


def _kind(endpoint: str) -> str:
    return "research" if "/research" in endpoint else "search" if "/search" in endpoint else "other"


def usage(root: Path = HERE) -> dict:
    checks = json.loads((root / "verifications.json").read_text()) if (root / "verifications.json").exists() else []
    misses = json.loads((root / "miss_explanations.json").read_text()) if (root / "miss_explanations.json").exists() else []
    calls = Counter(_kind(json.loads(f.read_text()).get("endpoint", ""))
                    for f in sorted((root / "youcom_cache").glob("*.json")))
    sources = {c["source_url"] for c in checks if c.get("source_url") and c.get("verdict") != "unconfirmed"}
    sources |= {e["url"] for m in misses for e in m.get("evidence", []) if e.get("url")}
    return {
        "verdicts": dict(Counter(c.get("verdict", "unknown") for c in checks)),
        "checks": len(checks),
        "misses": len(misses),
        "calls": dict(calls),
        "n_calls": sum(calls.values()),
        "sources": len(sources),
        "pretrade": len(json.loads((root / "pretrade_signals.json").read_text()).get("signals", []))
        if (root / "pretrade_signals.json").exists() else 0,
        "spend_usd": round(sum(PRICE_USD.get(k, 0.0) * n for k, n in calls.items()), 2),
    }

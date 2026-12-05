"""Owner: Person B.

You.com client with a file cache, so the demo runs offline and a rerun never pays twice.

Every request is keyed by a hash of (endpoint, body). The raw JSON reply is saved to
events/youcom_cache/<hash>.json together with the request, and returned from there next time.
With no API key, only cached replies are served (a cache miss raises NoCache).

Key: YOUCOM_API_KEY (or YDC_API_KEY) in .env. Prices (Dec 2026): Search and Answer $5 per 1k
calls, Research lite $12 / standard $50 per 1k.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

CACHE_DIR = Path(__file__).parent / "youcom_cache"
SEARCH_URL = "https://ydc-index.io/v1/search"
RESEARCH_URL = "https://api.you.com/v1/research"
PRICE_USD = {"search": 0.005, "research_lite": 0.012, "research_standard": 0.05}


class NoCache(RuntimeError):
    """No cached reply and no API key to fetch one."""


@dataclass(frozen=True)
class Hit:
    url: str
    title: str
    text: str  # description + snippets + highlights, joined
    page_age: str = ""


def api_key() -> str | None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass
    return os.getenv("YOUCOM_API_KEY") or os.getenv("YDC_API_KEY") or None


def request_key(endpoint: str, body: dict) -> str:
    raw = json.dumps({"endpoint": endpoint, "body": body}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass
class YouClient:
    key: str | None = None
    cache_dir: Path = CACHE_DIR
    offline: bool = False
    calls: dict[str, int] = field(default_factory=dict)  # paid calls made by this client

    def cached(self, endpoint: str, body: dict) -> dict | None:
        path = self.cache_dir / f"{request_key(endpoint, body)}.json"
        return json.loads(path.read_text())["response"] if path.exists() else None

    def save(self, endpoint: str, body: dict, response: dict, via: str) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        rec = {"endpoint": endpoint, "body": body, "via": via,
               "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "response": response}
        path = self.cache_dir / f"{request_key(endpoint, body)}.json"
        path.write_text(json.dumps(rec, indent=1, ensure_ascii=False))

    def post(self, endpoint: str, body: dict, price: str, timeout: int = 30) -> dict:
        hit = self.cached(endpoint, body)
        if hit is not None:
            return hit
        if self.offline or not self.key:
            raise NoCache(f"no cached reply for {endpoint} {body.get('query') or body.get('input')!r}")
        import requests

        r = requests.post(endpoint, headers={"X-API-Key": self.key}, json=body, timeout=timeout)
        r.raise_for_status()
        out = r.json()
        self.calls[price] = self.calls.get(price, 0) + 1
        self.save(endpoint, body, out, via="api")
        return out

    def search(self, query: str, freshness: str, include_domains: list[str] | None = None,
               count: int = 5) -> list[Hit]:
        return parse_hits(self.post(SEARCH_URL, search_body(query, freshness, include_domains, count), "search"))

    def spend_usd(self) -> float:
        return sum(PRICE_USD[k] * n for k, n in self.calls.items())


def search_body(query: str, freshness: str, include_domains: list[str] | None, count: int) -> dict:
    body: dict = {"query": query, "freshness": freshness, "count": count, "country": "US"}
    if include_domains:
        body["include_domains"] = sorted(include_domains)
    return body


def parse_hits(response: dict) -> list[Hit]:
    """Web results of a Search reply. Tolerates missing fields (snippets vs contents.highlights)."""
    web = (response.get("results") or {}).get("web") or []
    hits = []
    for h in web:
        url = h.get("url") or ""
        if not url.startswith("http"):
            continue
        parts = [h.get("description") or ""]
        parts += h.get("snippets") or []
        parts += (h.get("contents") or {}).get("highlights") or []
        text = "\n".join(p for p in parts if p)
        hits.append(Hit(url=url, title=h.get("title") or "", text=text, page_age=h.get("page_age") or ""))
    return hits

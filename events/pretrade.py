"""Owner: Person B.

Pre-trade grid-event signal from You.com: what was publicly announced about the grid BEFORE the
day-ahead deadline for each delivery day. Dashboard context only: the agent and the governor do
not read it (feeding the governor would be Person A's code and a contract change).

For each delivery day D:
  - You.com Search, freshness D-7 to D-1, include_domains limited to grid and energy sources
    (insidelines.pjm.com, pjm.com, energy.gov, ferc.gov, utilitydive.com, reuters.com)
  - keep a hit only if its page_age is before 11:00 ET on D-1 (the day-ahead deadline) and not
    before D-7 (the freshness filter alone let a 2022 page through); no page date: dropped
  - a hit whose title names a date after D-1 ("Jan. 27 ... Update") is dropped: its page date
    is wrong (found live: "Jan. 25 Update" dated Jan 22)
  - fixed keyword rules map the hit to an event type; a hit that matches none is dropped
No language model decides anything.

Limit (say it in the demo): page_age is the date You.com reports for the page. Pages can be
edited after the event, so this filter shows what was dated before the deadline, not proof of
what was knowable then.

    python -m events.pretrade            # fetch what is not cached (needs YDC_API_KEY), then store
    python -m events.pretrade --offline  # cached replies only
writes events/pretrade_signals.json, which the dashboard reads.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import urlparse

from contracts.schemas import ET
from events.search import Hit, NoCache, YouClient, api_key

HERE = Path(__file__).parent
STORE_PATH = HERE / "pretrade_signals.json"
DOMAINS = ["insidelines.pjm.com", "pjm.com", "energy.gov", "ferc.gov", "utilitydive.com", "reuters.com"]
QUERIES = [
    "PJM cold weather alert hot weather alert maximum generation emergency",
    "PJM pre-emergency load management demand response",
    "DOE 202(c) emergency order PJM",
    "PJM winter peak load forecast record",
]
# Event type -> patterns (lowercase). First match wins, in this order.
EVENTS: list[tuple[str, list[str]]] = [
    ("DOE 202(c) order", [r"202\s*\(c\)", r"order no\. 202-"]),
    ("Maximum generation alert", [r"maximum generation", r"max gen"]),
    ("Pre-emergency demand response", [r"pre-emergency", r"load management", r"demand response"]),
    ("Cold weather alert", [r"cold weather alert", r"cold weather advisory"]),
    ("Record peak forecast", [r"record", r"peak (load|demand) forecast", r"forecast.*peak"]),
]
FIRST, LAST = date(2026, 1, 18), date(2026, 1, 30)


def deadline(day: date) -> datetime:
    """11:00 ET on D-1: the day-ahead deadline for delivery day `day`."""
    return datetime.combine(day - timedelta(days=1), time(11, 0), tzinfo=ET)


def window(day: date) -> str:
    return f"{day - timedelta(days=7):%Y-%m-%d}to{day - timedelta(days=1):%Y-%m-%d}"


def page_time(page_age: str) -> datetime | None:
    """You.com page_age as an aware datetime (a bare date counts as midnight ET), else None."""
    if not page_age:
        return None
    try:
        t = datetime.fromisoformat(page_age.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=ET)


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                        "nov", "dec"], start=1)}


def title_dates(title: str, year: int) -> list[date]:
    """Dates named in a title, like "Jan. 27" or "January 27"."""
    out = []
    for m, d in re.findall(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\b", title.lower()):
        try:
            out.append(date(year, MONTHS[m], int(d)))
        except ValueError:
            pass
    return out


def classify(hit: Hit) -> str | None:
    text = f"{hit.title}\n{hit.text}".lower()
    for event, pats in EVENTS:
        if any(re.search(p, text) for p in pats):
            return event
    return None


def keep(hit: Hit, day: date) -> dict | None:
    """The signal row for this hit, or None when it fails the deadline, domain or event rule."""
    t = page_time(hit.page_age)
    host = urlparse(hit.url).hostname or ""
    earliest = datetime.combine(day - timedelta(days=7), time(0, 0), tzinfo=ET)  # You.com's freshness is loose
    if t is None or not earliest <= t < deadline(day) or not any(host == d or host.endswith("." + d) for d in DOMAINS):
        return None
    if any(d > day - timedelta(days=1) for d in title_dates(hit.title, day.year)):
        return None  # the title is about a later day than the page date says
    event = classify(hit)
    if event is None:
        return None
    return {"day": day.isoformat(), "event": event, "title": hit.title, "url": hit.url, "source": host,
            "announced_at": t.isoformat(), "deadline": deadline(day).isoformat()}


def signals_for(client: YouClient, day: date) -> tuple[list[dict], int]:
    """(kept rows for `day`, hits seen). Deduplicated by URL; earliest announcement first."""
    rows, seen = {}, 0
    for q in QUERIES:
        hits = client.search(q, window(day), include_domains=DOMAINS, count=10)
        seen += len(hits)
        for h in hits:
            r = keep(h, day)
            if r and r["url"] not in rows:
                rows[r["url"]] = dict(r, query=q)
    return sorted(rows.values(), key=lambda r: r["announced_at"]), seen


def build(client: YouClient, first: date = FIRST, last: date = LAST) -> dict:
    out, seen, missing = [], 0, 0
    d = first
    while d <= last:
        try:
            rows, n = signals_for(client, d)
            out += rows
            seen += n
        except NoCache:
            missing += 1
        d += timedelta(days=1)
    return {"label": "Pre-trade context: pages dated before 11:00 ET the day before delivery (You.com page "
                     "date; pages can be edited later). Shown to people only; the agent and the governor do "
                     "not read it.",
            "domains": DOMAINS, "queries": QUERIES, "hits_seen": seen, "days_missing": missing,
            "signals": out}


def load(path: Path = STORE_PATH) -> dict:
    return json.loads(path.read_text()) if path.exists() else {"signals": []}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="You.com pre-trade grid-event signal (dashboard context).")
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args(argv)
    client = YouClient(key=api_key(), offline=a.offline)
    rec = build(client)
    STORE_PATH.write_text(json.dumps(rec, indent=1, ensure_ascii=False))
    print(f"{len(rec['signals'])} signals kept from {rec['hits_seen']} hits "
          f"({rec['days_missing']} days not cached); paid calls {client.calls}, ${client.spend_usd():.2f} -> {STORE_PATH}")
    for r in rec["signals"]:
        print(f"  {r['day']}  {r['event']:<30} {r['announced_at'][:16]}  {r['source']}  {r['title'][:70]}")


if __name__ == "__main__":
    main()

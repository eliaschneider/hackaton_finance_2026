"""Owner: Person B.

After-the-fact "why did the forecast miss?" explanations for the replay's biggest miss days,
written by the You.com Research API with citations, cached for the offline demo.

These are retrospective: the sources may be dated after the delivery day, so the trading agent
never sees them and the governor never reads them. They are shown on the escalation card and
the dashboard, labelled "After the fact".

    python -m events.explain                 # pick the miss days from out/replay, fetch, store
    python -m events.explain --offline       # cached replies only
    python -m events.explain --days 2026-01-27 2026-01-28

Cost: Research "standard" is $0.05 a call; four days is $0.20. Replies are cached in
events/youcom_cache/, results in events/miss_explanations.json.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from events.search import RESEARCH_URL, NoCache, YouClient, api_key

HERE = Path(__file__).parent
STORE_PATH = HERE / "miss_explanations.json"
FORECASTS = Path("out/replay/forecasts.parquet")
LABEL = "After the fact: written from sources that may postdate the trade. Not used by the agent or the governor."

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["primary_cause", "load_direction", "confidence", "evidence"],
    "properties": {
        "primary_cause": {"type": "string"},
        "load_direction": {"type": "string", "enum": ["higher", "lower", "unclear"]},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "evidence": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["claim", "url"],
            "properties": {"claim": {"type": "string"}, "url": {"type": "string"}}}},
    },
}


def miss_days(path: Path = FORECASTS, start: str = "2026-01-23", end: str = "2026-01-30",
              n: int = 4) -> list[dict]:
    """The n delivery days with the largest mean error (actual - PJM forecast), with the error."""
    import pandas as pd

    f = pd.read_parquet(path)
    f["hour"] = pd.to_datetime(f["hour"], utc=True).dt.tz_convert("America/New_York")
    f["day"] = f["hour"].dt.date
    f = f[(f["day"] >= date.fromisoformat(start)) & (f["day"] <= date.fromisoformat(end))]
    f = f.assign(err=f["actual"] - f["pjm_forecast"], model_err=f["actual"] - f["q50"])
    g = f.groupby("day").agg(err_mw=("err", "mean"), model_err_mw=("model_err", "mean"),
                             peak_mw=("actual", "max"))
    g = g.reindex(g["err_mw"].abs().sort_values(ascending=False).index).head(n)
    return [{"day": d.isoformat(), **{k: round(float(v)) for k, v in row.items()}} for d, row in g.iterrows()]


def research_body(day: str, err_mw: float) -> dict:
    d = date.fromisoformat(day)
    direction = "above" if err_mw > 0 else "below"
    q = (f"On {d:%A, %B} {d.day}, {d.year}, actual PJM RTO electricity load averaged about "
         f"{abs(err_mw):,.0f} MW {direction} PJM's day-ahead load forecast, during and after Winter Storm Fern. "
         "What explains the gap? Consider school and government closures, telework, business closures, "
         "temperatures versus forecast, power outages, demand response and PJM emergency procedures. "
         "Cite sources.")
    return {"input": q, "research_effort": "standard",
            "source_control": {"freshness": f"2026-01-20to{d + timedelta(days=3):%Y-%m-%d}", "country": "US"},
            "output_schema": SCHEMA}


def parse_research(response: dict) -> dict:
    """Pull the structured answer and sources out of a Research reply; tolerant of shape changes
    (content as a JSON string or an object; schema ignored and markdown returned)."""
    out = response.get("output") or response
    content = out.get("content")
    parsed: dict = {}
    if isinstance(content, dict):
        parsed = content
    elif isinstance(content, str):
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            parsed = {"primary_cause": content.strip()}
    sources = [{"url": s.get("url", ""), "title": s.get("title", "")}
               for s in (out.get("sources") or []) if isinstance(s, dict) and s.get("url")]
    evidence = [e for e in parsed.get("evidence") or [] if isinstance(e, dict) and e.get("url")]
    return {"primary_cause": parsed.get("primary_cause", ""),
            "load_direction": parsed.get("load_direction", "unclear"),
            "confidence": parsed.get("confidence", "low"),
            "evidence": evidence, "sources": sources}


def explain(client: YouClient, miss: dict) -> dict:
    body = research_body(miss["day"], miss["err_mw"])
    rec = {**miss, "label": LABEL, "provider": "you.com research (standard)", "question": body["input"]}
    try:
        return {**rec, **parse_research(client.post(RESEARCH_URL, body, "research_standard", timeout=180)),
                "status": "ok"}
    except NoCache:
        return {**rec, "status": "not_fetched"}


def save(rows: list[dict], path: Path = STORE_PATH) -> None:
    path.write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")


def explanation_for(day: date | str, path: Path = STORE_PATH) -> dict | None:
    """Cached explanation for one delivery day (status "ok"), or None. For the escalation card."""
    d = day.isoformat() if isinstance(day, date) else str(day)[:10]
    rows = json.loads(path.read_text()) if path.exists() else []
    return next((r for r in rows if r["day"] == d and r.get("status") == "ok"), None)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--offline", action="store_true", help="cached replies only; no paid calls")
    ap.add_argument("--days", nargs="*", help="explain these days instead of the largest misses")
    ap.add_argument("--forecasts", type=Path, default=FORECASTS)
    args = ap.parse_args()
    misses = miss_days(args.forecasts)
    if args.days:
        misses = [m for m in miss_days(args.forecasts, n=99) if m["day"] in args.days]
    client = YouClient(key=None if args.offline else api_key(), offline=args.offline)
    rows = [explain(client, m) for m in misses]
    save(rows)
    for r in rows:
        print(f"{r['day']}: error {r['err_mw']:+,} MW -> {r['status']}: {r.get('primary_cause', '')[:100]}")
    print(f"{sum(client.calls.values())} paid calls (${client.spend_usd():.2f})")


if __name__ == "__main__":
    main()

"""Exploratory: is there a repeatable pattern in the Western Hub day-ahead minus real-time price gap
around PJM cold-weather events?

    python -m analysis.storm_pattern            # prints the tables and writes docs/storm-pattern.md

Rules tested, each net of a flat cost per MWh:
  H1  from the second day of an event onward, sell day-ahead (profit = gap - cost)
  H2  on the first day of an event, buy day-ahead (profit = -gap - cost)
gap = daily on-peak (hours ending 8 to 23 Eastern) average of day-ahead minus real-time price.

This describes history only. Four events can disprove a pattern; they cannot establish one.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from data.eia import prices_from_csv

CACHE = Path("data/cache")
FILES = [  # (day-ahead export, real-time export) from PJM Data Miner, pnode 51288 WESTERN HUB
    ("da_hrl_lmps_2022-12_hubs.csv", "rt_hrl_lmps_2022-12_hubs.csv"),
    ("da_hrl_lmps_2024-01_hubs.csv", "rt_hrl_lmps_2024-01_hubs.csv"),
    ("da_hrl_lmps_2025-01_western_hub.csv", "rt_hrl_lmps_2025-01_western_hub.csv"),
    ("da_hrl_lmps.csv", "rt_hrl_lmps.csv"),
]
EVENTS = {  # alert periods; approximate except Fern, whose alert posting we hold
    "Elliott, Dec 2022": (date(2022, 12, 23), date(2022, 12, 26)),
    "Jan 2024": (date(2024, 1, 14), date(2024, 1, 22)),
    "Jan 2025": (date(2025, 1, 18), date(2025, 1, 23)),
    "Fern, Jan 2026": (date(2026, 1, 24), date(2026, 1, 30)),
}
COSTS = (1.0, 3.0)
ON_PEAK = range(7, 23)  # hour beginning 7..22 = hours ending 8..23


READING = [  # written by hand for the data on hand at the hackathon; re-read the tables if the data changes
    "## Reading", "",
    "- **H1 is not disproved, and is weakly supported.** Selling day-ahead from the second day of an event made "
    "money in three of four events and on about 70% of days. Without Fern the average falls from about $57 to "
    "about $10 per MWh, so most of the size of the effect is one storm.",
    "- **The tail is severe.** On December 24, 2022 real-time averaged $646 against $178 day-ahead: the rule lost "
    "$468 per MWh in one day, and Elliott as a whole lost money.",
    "- **H2 fails.** Buying on the first day worked in two of four events; nearly all its profit is one day in 2022.",
    "- **Ordinary days:** day-ahead was above real-time on 58% of days by an average of about $4 per MWh, close to "
    "the cost of trading.", "",
    "## Limits", "",
    "- Four events. Event dates before 2026 are approximate and taken from published reports, not from alert postings.",
    "- A real rule needs the alert posted before 11:00 AM the day before. For Fern it was (posted January 21 for "
    "January 24 onward); for the earlier events this was not checked.",
    "- One hub, flat costs. Actual charges on storm days were far higher than $3 per MWh.",
    "- Several rules and thresholds could have been tried; only these two were, and nothing was tuned.",
    "- This rule is not in the agent. It is evidence for the About tab, not a trading strategy.",
]


def daily_gap() -> pd.DataFrame:
    px = pd.concat([prices_from_csv(CACHE / da, CACHE / rt) for da, rt in FILES]).drop_duplicates("hour")
    px = px.dropna(subset=["da_lmp", "rt_lmp"])
    px = px[px["hour"].dt.hour.isin(ON_PEAK)]
    g = px.assign(day=px["hour"].dt.date).groupby("day").agg(da=("da_lmp", "mean"), rt=("rt_lmp", "mean"), n=("da_lmp", "size"))
    g = g[g["n"] == len(ON_PEAK)]
    g["gap"] = g["da"] - g["rt"]
    g["event"], g["event_day"] = None, 0
    for name, (start, end) in EVENTS.items():
        for i in range((end - start).days + 1):
            d = start + timedelta(days=i)
            if d in g.index:
                g.loc[d, ["event", "event_day"]] = [name, i + 1]
    return g


def _stats(pnl: pd.Series) -> dict:
    if pnl.empty:
        return {"days": 0, "share profitable": None, "mean": None, "median": None, "total": 0.0}
    return {"days": len(pnl), "share profitable": round(float((pnl > 0).mean()), 2), "mean": round(pnl.mean(), 1),
            "median": round(pnl.median(), 1), "total": round(pnl.sum(), 0)}


def rule_table(g: pd.DataFrame, rule: str, cost: float) -> pd.DataFrame:
    ev = g[g["event"].notna()]
    sel = ev[ev["event_day"] >= 2] if rule == "H1" else ev[ev["event_day"] == 1]
    pnl = (sel["gap"] if rule == "H1" else -sel["gap"]) - cost
    rows = {"All four events": _stats(pnl)}
    for name in EVENTS:
        rows[f"only {name}"] = _stats(pnl[sel["event"] == name])
    for name in EVENTS:
        rows[f"without {name}"] = _stats(pnl[sel["event"] != name])
    if len(pnl) > 1:
        rows["without the single best day"] = _stats(pnl.drop(pnl.idxmax()))
    return pd.DataFrame(rows).T


def baseline(g: pd.DataFrame) -> dict:
    b = g[g["event"].isna()]["gap"]
    return {"days": len(b), "share with day-ahead above real-time": round(float((b > 0).mean()), 2),
            "mean gap": round(b.mean(), 1), "median gap": round(b.median(), 1)}


def main() -> None:
    g = daily_gap()
    ev = g[g["event"].notna()][["event", "event_day", "da", "rt", "gap"]].round(0)
    out = ["# Storm pattern test: Western Hub day-ahead minus real-time around cold-weather events", "",
           "Exploratory. Produced by `python -m analysis.storm_pattern`. Dollars per MWh, daily on-peak average.", "",
           "## Event days", "", ev.reset_index().to_markdown(index=False), "",
           "## Ordinary winter days in the same months (baseline)", "", pd.Series(baseline(g)).to_frame("value").to_markdown(), ""]
    for rule, text in (("H1", "sell day-ahead from the second day of an event"), ("H2", "buy day-ahead on the first day of an event")):
        for c in COSTS:
            out += [f"## {rule}: {text}, cost ${c:g} per MWh", "", rule_table(g, rule, c).to_markdown(), ""]
    out += READING
    Path("docs/storm-pattern.md").write_text("\n".join(out))
    print("\n".join(out))


if __name__ == "__main__":
    main()

"""Owner: Person B.

Check each seeded closure observation against You.com search results (date-limited, official
domains first) and store a verdict, a quoted excerpt and the source URL next to it.

The verdict is decided by fixed text rules, not by a language model: a search hit supports an
observation when its text names the institution, the operating day, and a word that matches the
status (closed, remote, delayed, ...). A supporting hit on an official domain gives "verified";
on any other site "corroborated"; no supporting hit gives "unconfirmed". Verification does not
change the index: it is shown next to the observation.

Stored in MongoDB collection `observation_checks` (keyed by the observation key) when MONGODB_URI
is set, and always in events/verifications.json, which the dashboard reads (offline demo).

    python -m events.verify            # fetch what is not cached (needs YOUCOM_API_KEY), then store
    python -m events.verify --offline  # cached replies only
"""

from __future__ import annotations

import argparse
import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from events.observations import Observation, load_seed
from events.search import Hit, NoCache, YouClient, api_key

HERE = Path(__file__).parent
STORE_PATH = HERE / "verifications.json"
COLLECTION = "observation_checks"

# Canonical subject for each seeded institution: (search name, name patterns, official domains).
# One search covers every row that shares a subject and a day (e.g. the federal "shares").
SUBJECTS: dict[str, tuple[str, list[str], list[str]]] = {
    "Chicago Public Schools": ("Chicago Public Schools", ["chicago public schools"], ["cps.edu"]),
    "Columbus City Schools": ("Columbus City Schools", ["columbus city schools"], ["ccsoh.us"]),
    "Baltimore City Public Schools": ("Baltimore City Public Schools",
                                      ["baltimore city public schools", "baltimore city schools", "city schools"],
                                      ["baltimorecityschools.org"]),
    "Baltimore County Public Schools": ("Baltimore County Public Schools",
                                        ["baltimore county public schools", "bcps", "baltimore county schools"],
                                        ["bcps.org"]),
    "Maryland state offices": ("Maryland state government offices",
                               ["state of maryland", "state employees", "state offices", "state agencies",
                                "maryland state government", "maryland state offices"],
                               ["maryland.gov", "governor.maryland.gov", "dbm.maryland.gov"]),
    "Cincinnati Public Schools": ("Cincinnati Public Schools", ["cincinnati public schools"], ["cps-k12.org"]),
    "Fairfax County Public Schools": ("Fairfax County Public Schools", ["fairfax county public schools", "fcps",
                                                                        "fairfax county schools"], ["fcps.edu"]),
    "Federal offices, DC area": ("OPM federal offices Washington DC area operating status",
                                 ["opm", "federal offices", "federal government", "federal employees",
                                  "federal agencies", "operating status"], ["opm.gov"]),
    "Loudoun County Public Schools": ("Loudoun County Public Schools", ["loudoun county public schools", "lcps",
                                                                        "loudoun county schools"], ["lcps.org"]),
    "Prince William County Public Schools": ("Prince William County Public Schools",
                                             ["prince william county public schools", "pwcs",
                                              "prince william county schools"], ["pwcs.edu"]),
    "Pittsburgh Public Schools": ("Pittsburgh Public Schools", ["pittsburgh public schools", "pittsburgh schools"],
                                  ["pghschools.org"]),
    "School District of Philadelphia": ("School District of Philadelphia schools",
                                        ["school district of philadelphia", "philadelphia schools",
                                         "philadelphia public schools"], ["philasd.org", "phila.gov"]),
    "DC Public Schools": ("DC Public Schools", ["dc public schools", "dcps"], ["dcps.dc.gov", "dc.gov"]),
    "DC government offices": ("DC government offices operating status", ["dc government", "district government"],
                              ["dc.gov", "mayor.dc.gov"]),
    "Montgomery County Public Schools": ("Montgomery County Public Schools",
                                         ["montgomery county public schools", "mcps"],
                                         ["montgomeryschoolsmd.org"]),
    "Prince George's County Public Schools": ("Prince George's County Public Schools",
                                              ["prince george's county public schools", "pgcps",
                                               "prince george's county schools", "prince george’s county public schools"],
                                              ["pgcps.org"]),
}

STATUS_WORDS: dict[str, list[str]] = {
    "closed": ["closed", "closing", "closure", "cancel", "no school", "called off"],
    "remote": ["remote", "virtual", "telework", "closed", "online learning"],
    "delayed": ["delay", "late opening", "late start", "opening late", "hours late", "-hour"],
    "early_dismissal": ["early dismissal", "dismiss early", "close early"],
    "optional_telework": ["unscheduled leave", "unscheduled telework", "option for", "telework"],
    "open": ["open", "resume", "in session", "will be held", "return"],
}


@dataclass(frozen=True)
class Check:
    key: str  # Observation.key()
    day: str
    zone: str
    institution: str
    status: str
    verdict: str  # verified | corroborated | unconfirmed | not_checked
    verified: bool  # verdict in (verified, corroborated)
    excerpt: str
    source_url: str
    source_title: str
    page_age: str
    query: str
    freshness: str
    checked_at: str
    provider: str = "you.com search"
    note: str = "Checked after the fact; does not change the index."


def subject_of(institution: str) -> str:
    """Seed names carry zone shares in brackets: 'Federal offices, DC area (Virginia share)'."""
    return re.sub(r"\s*\(.*\)\s*$", "", institution).strip()


def window(day: date) -> str:
    """Announcements land a few days before the operating day; allow one day after for recaps."""
    return f"{day - timedelta(days=4):%Y-%m-%d}to{day + timedelta(days=1):%Y-%m-%d}"


def query_for(name: str, day: date, status: str) -> str:
    word = {"open": "open", "delayed": "delayed opening", "remote": "closed",
            "optional_telework": "unscheduled telework"}.get(status, "closed")
    return f"{name} {word} {day:%A} {day:%B} {day.day} {day.year} winter storm"


def date_patterns(day: date) -> list[str]:
    m, d = day.strftime("%B").lower(), day.day
    return [f"{m} {d}", f"{m[:3]} {d}", f"{m[:3]}. {d}", f"{day.month}/{d}", day.strftime("%A").lower()]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("’", "'")).lower()


def is_official(url: str, domains: list[str]) -> bool:
    host = urlparse(url).netloc.lower()
    return any(host == d or host.endswith("." + d) for d in domains) or host.endswith(".gov")


def supporting_sentence(hit: Hit, names: list[str], day: date, status: str, seed_url: str) -> str | None:
    found = supporting_passage(hit, names, day, status, seed_url)
    return found[1] if found else None


def supporting_passage(hit: Hit, names: list[str], day: date, status: str,
                       seed_url: str) -> tuple[tuple, str] | None:
    """The passage of `hit` that supports the observation, or None.
    The name may come from the title or URL (pages rarely repeat it), but date and status must
    appear in one sentence (or two adjacent ones), so 'closed Monday' on a page about Tuesday does
    not count. Passages that also name the institution are preferred."""
    whole = _norm(hit.title + " " + hit.text + " " + hit.url.replace("-", " "))
    if not any(n in whole for n in names) and hit.url != seed_url:
        return None
    dates, words = date_patterns(day), STATUS_WORDS[status]
    sents = [x.strip().strip("#*- ") for x in re.split(r"(?<=[.!?])\s+|\n+", hit.title + "\n" + hit.text)]
    sents = [x for x in sents if x]
    cands = sents + [a + " " + b for a, b in zip(sents, sents[1:])]
    best = None
    for c in cands:
        s = _norm(c)
        if any(p in s for p in dates) and any(w in s for w in words):
            explicit = any(p in s for p in dates[:-1])  # a calendar date, not only the weekday
            rank = (not any(n in s for n in names), not explicit, len(c) > 300, len(c))
            if best is None or rank < best[0]:
                best = (rank, c)
    return (best[0], best[1][:400]) if best else None


def judge(obs: list[Observation], hits: list[Hit], query: str, freshness: str) -> list[Check]:
    """Same verdict for every row of one subject and day; best hit is official first."""
    o = obs[0]
    _, names, domains = SUBJECTS[subject_of(o.institution)]
    names = [_norm(n) for n in names]
    found = [(h, p) for h in hits if (p := supporting_passage(h, names, o.day, o.status, o.url))]
    found.sort(key=lambda hp: (not is_official(hp[0].url, domains), hp[1][0]))  # official, then best passage
    found = [(h, p[1]) for h, p in found]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if found:
        h, s = found[0]
        verdict = "verified" if is_official(h.url, domains) else "corroborated"
        extra = dict(verdict=verdict, verified=True, excerpt=s, source_url=h.url, source_title=h.title,
                     page_age=h.page_age)
    else:
        extra = dict(verdict="unconfirmed", verified=False, excerpt="", source_url="", source_title="", page_age="")
    return [Check(key=x.key(), day=x.day.isoformat(), zone=x.zone, institution=x.institution, status=x.status,
                  query=query, freshness=freshness, checked_at=now, **extra) for x in obs]


def groups(obs: list[Observation]) -> dict[tuple[str, date, str], list[Observation]]:
    out: dict[tuple[str, date, str], list[Observation]] = {}
    for o in obs:
        out.setdefault((subject_of(o.institution), o.day, o.status), []).append(o)
    return out


def check_group(client: YouClient, rows: list[Observation]) -> list[Check]:
    """Official domains first (one call); without the filter only if that found nothing."""
    o = rows[0]
    name, _, domains = SUBJECTS[subject_of(o.institution)]
    q, fresh = query_for(name, o.day, o.status), window(o.day)
    checks: list[Check] = []
    for doms in (domains, None):
        try:
            checks = judge(rows, client.search(q, fresh, doms), q, fresh)
        except NoCache:
            continue  # offline: this pass was never fetched; try the next one
        if checks[0].verified:
            break
    if not checks:
        raise NoCache(q)
    return checks


def run(client: YouClient, obs: list[Observation]) -> list[Check]:
    out: list[Check] = []
    for (subj, day, status), rows in sorted(groups(obs).items(), key=lambda kv: (kv[0][1], kv[0][0])):
        try:
            out += check_group(client, rows)
        except NoCache:
            q, fresh = query_for(SUBJECTS[subj][0], day, status), window(day)
            out += [Check(key=x.key(), day=x.day.isoformat(), zone=x.zone, institution=x.institution,
                          status=x.status, verdict="not_checked", verified=False, excerpt="", source_url="",
                          source_title="", page_age="", query=q, freshness=fresh, checked_at="")
                    for x in rows]
    return out


# ---- store ---------------------------------------------------------------------------------

def save(checks: list[Check], path: Path = STORE_PATH) -> str:
    path.write_text(json.dumps([asdict(c) for c in checks], indent=1, ensure_ascii=False) + "\n")
    uri = os.getenv("MONGODB_URI")
    if not uri:
        return "json"
    try:
        from pymongo import MongoClient, UpdateOne

        coll = MongoClient(uri, serverSelectionTimeoutMS=5000)[os.getenv("MONGODB_DB", "ead")][COLLECTION]
        coll.bulk_write([UpdateOne({"key": c.key}, {"$set": asdict(c)}, upsert=True) for c in checks])
        coll.create_index("key", unique=True)
        return "json+mongo"
    except Exception as e:  # the JSON copy is the demo's read path; Mongo is best effort
        print(f"MongoDB write skipped ({type(e).__name__}: {e})")
        return "json"


def load_checks(path: Path = STORE_PATH) -> list[dict]:
    return json.loads(path.read_text()) if path.exists() else []


# ---- dashboard hook ------------------------------------------------------------------------

BADGES = {"verified": "✅ Verified (official source)", "corroborated": "☑️ Corroborated (news source)",
          "unconfirmed": "⚠️ Not confirmed by search", "not_checked": "Not checked"}


def verification_for(day: date | str, institution: str, path: Path = STORE_PATH) -> dict | None:
    """The check for one observation row (day, institution), with a ready `badge` label, or None.
    Reads events/verifications.json only, so the dashboard stays offline."""
    d = day.isoformat() if isinstance(day, date) else str(day)[:10]
    for c in load_checks(path):
        if c["day"] == d and c["institution"] == institution:
            return {**c, "badge": BADGES.get(c["verdict"], c["verdict"])}
    return None


def verification_table(path: Path = STORE_PATH):
    """All checks as a DataFrame (day, institution, verdict, badge, excerpt, source_url, ...)
    for a merge onto the observations table on (day, institution)."""
    import pandas as pd

    df = pd.DataFrame(load_checks(path))
    if len(df):
        df["badge"] = df["verdict"].map(BADGES)
    return df


def with_badges(observations, path: Path = STORE_PATH):
    """Observations table plus `check` (badge label), `check_url` and `check_excerpt` columns,
    matched on (day, institution). Rows with no stored check get "Not checked"."""
    df = observations.copy()
    found = [verification_for(d, i, path) or {} for d, i in zip(df["day"], df["institution"])]
    df["check"] = [f.get("badge", BADGES["not_checked"]) for f in found]
    df["check_url"] = [f.get("source_url") or None for f in found]
    df["check_excerpt"] = [f.get("excerpt", "") for f in found]
    return df


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--offline", action="store_true", help="cached replies only; no paid calls")
    args = ap.parse_args()
    client = YouClient(key=None if args.offline else api_key(), offline=args.offline)
    if not args.offline and not client.key:
        print("No YOUCOM_API_KEY: using cached replies only.")
    checks = run(client, load_seed())
    where = save(checks)
    counts: dict[str, int] = {}
    for c in checks:
        counts[c.verdict] = counts.get(c.verdict, 0) + 1
    print(f"{len(checks)} observations -> {counts}; stored in {where}; "
          f"{sum(client.calls.values())} paid calls (${client.spend_usd():.3f})")


if __name__ == "__main__":
    main()

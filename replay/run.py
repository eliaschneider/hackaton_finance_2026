"""Owner: Person A.

python -m replay.run --start 2026-01-23 --end 2026-01-30
Steps day by day from the warm-up start: tier -> propose -> governor -> settle. Writes
out/replay/{forecasts,orders,decisions,tiers,pnl,settlements}.parquet (rows are Record.to_dict(),
so dates are ISO strings and Record.from_dict reads them back) and an audit log.

Timing (no leakage): orders for delivery day D are decided at 10:50 ET on D-1. The tier and the
loss stops read outcomes through D-2 only. The event level reads closure_da for D and closure_rt
for D-1. Replay never waits for a human: escalated orders are settled as PENDING_HUMAN.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from agent.propose import propose
from contracts.schemas import MARKET_TZ, REPLAY_DIR, ZONES, Decision, ForecastRow, IndexRow, Order, Settlement, TierRow
from forecast.score import day_scores
from governor import checks, tiers
from governor import log as audit
from governor.types import DayScore, GovernorState, TierState
from replay.settle import pnl as pnl_per_mw
from replay.settle import pnl_rows, settle

ET = ZoneInfo(MARKET_TZ)
DECISION_TIME = time(10, 50)


def _day(r: ForecastRow) -> date:
    return r.hour.astimezone(ET).date()


def zone_weights(path: Path = Path("events/institutions.json")) -> dict[str, float]:
    """Total tracked headcount per zone, from B's roster. Empty (so equal weights) if the file is absent."""
    if not path.exists():
        return {}
    out: dict[str, float] = {}
    data = json.loads(path.read_text())
    for inst in data["institutions"] if isinstance(data, dict) else data:
        out[inst["zone"]] = out.get(inst["zone"], 0.0) + float(inst["headcount"])
    return out


def event_level(index: dict[tuple[date, str], IndexRow], day: date, weights: dict[str, float] | None = None) -> tuple[float, float, str]:
    """(headline, max zone level, its zone) known at 11:00 ET on day-1:
    zone level = max(closure_da for `day`, closure_rt for day-1); headline = mean over all zones,
    weighted by tracked headcount when `weights` is given (equal weights otherwise)."""
    levels = {}
    for z in ZONES:
        today, prev = index.get((day, z)), index.get((day - timedelta(days=1), z))
        levels[z] = max(today.closure_da if today else 0.0, prev.closure_rt if prev else 0.0)
    top = max(levels, key=lambda z: levels[z])
    w = {z: (weights or {}).get(z, 0.0) for z in ZONES} if weights else {z: 1.0 for z in ZONES}
    total = sum(w.values())
    headline = sum(levels[z] * w[z] for z in ZONES) / total if total else 0.0
    return headline, levels[top], top


def promoted_model(policy: dict) -> str:
    """policy.yaml only. A comparison record must not switch the champion inside a replay: its
    backtest window can include the replayed days, which would be hindsight."""
    return policy["promoted_model"]


def run(
    forecasts: list[ForecastRow],
    prices: pd.DataFrame,
    index_rows: list[IndexRow],
    policy: dict,
    start: date,
    end: date,
    published_at: dict[date, datetime] | None = None,
    audit_path: Path | None = None,
    weights: dict[str, float] | None = None,
) -> dict[str, list]:
    """Pure replay over [start, end] (start should be the warm-up start). prices: hour, da_lmp, rt_lmp."""
    by_day: dict[date, list[ForecastRow]] = {}
    for r in forecasts:
        by_day.setdefault(_day(r), []).append(r)
    scores: dict[date, DayScore] = {s.day: s for s in day_scores(forecasts, policy["sizing"]["min_ratio"])}
    px = {pd.Timestamp(h).tz_convert(MARKET_TZ).to_pydatetime().replace(tzinfo=None): (da, rt)
          for h, da, rt in zip(prices["hour"], prices["da_lmp"], prices["rt_lmp"])}
    index = {(r.day, r.zone): r for r in index_rows}
    champion = promoted_model(policy)
    stop = policy["checks"]["daily_loss_stop_usd"]
    cost = float(policy.get("costs", {}).get("uplift_usd_per_mwh", 0.0))

    state = TierState()
    orders_out: list[Order] = []
    decisions_out: list[Decision] = []
    tiers_out: list[TierRow] = []
    settlements: list[Settlement] = []
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    for d in days:
        rows = sorted(by_day.get(d, []), key=lambda r: r.hour)
        state, tier_row = tiers.step(state, scores, d, policy, model_promoted=bool(rows) and rows[0].model_id == champion)
        known = d - timedelta(days=policy["score_lag_days"])          # latest day whose outcome is known
        pnl_known = pnl_rows(settlements, [x for x in days if x <= known])
        now = datetime.combine(d - timedelta(days=1), DECISION_TIME, tzinfo=ET)
        headline, top, top_zone = event_level(index, d, weights)
        gstate = GovernorState(
            now=now,
            data_asof=(published_at or {}).get(d, now),
            promoted_model=champion,
            earned_tier=state.earned_tier,
            event_headline=headline, event_max_zone=top, event_max_zone_name=top_zone,
            pnl_last_day=pnl_known[-1].pnl_day if pnl_known else 0.0,
            drawdown=pnl_known[-1].drawdown if pnl_known else 0.0,
        )
        in_force, regime = checks.tier_in_force(gstate, policy)
        reason = tier_row.reason
        if regime:
            reason += f" Event regime: closure level {top:.0f} in {top_zone} lowers the tier in force to {in_force}."
        tiers_out.append(dataclasses.replace(
            tier_row, tier_in_force=in_force, limit_mw=float(policy["tiers"][in_force]["limit_mw"]), reason=reason))

        orders = propose(rows, policy)
        decisions = checks.evaluate_day(orders, gstate, policy)
        day_pnl = 0.0
        paper = []                                                   # every proposal at 1 MW, whatever the verdict
        for o, dec in zip(orders, decisions):
            if audit_path:
                audit.append(audit_path, o, dec, gstate)
            da, rt = px.get(datetime.combine(d, time(o.hour)), (float("nan"), float("nan")))
            s = settle(o, dec, da, rt, cost)
            if s:
                settlements.append(s)
                day_pnl += s.pnl if s.status.value == "FILLED" else 0.0
            if da == da and rt == rt:
                paper.append(pnl_per_mw(o.direction, 1.0, da, rt, cost))
        orders_out += orders
        decisions_out += decisions
        if d in scores:                                              # becomes visible to the tier two days later
            scores[d] = dataclasses.replace(
                scores[d], loss_stop_hit=day_pnl <= -stop,
                paper_n=len(paper), paper_wins=sum(x > 0 for x in paper), paper_pnl=round(sum(paper), 2))

    return {
        "forecasts": [r for d in days for r in sorted(by_day.get(d, []), key=lambda r: r.hour)],
        "orders": orders_out, "decisions": decisions_out, "tiers": tiers_out,
        "pnl": pnl_rows(settlements, days), "settlements": settlements,
    }


def write_tables(tables: dict[str, list], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        pd.DataFrame([r.to_dict() for r in rows]).to_parquet(out / f"{name}.parquet", index=False)


def read_table(path: Path, cls) -> list:
    def clean(v):
        if hasattr(v, "tolist"):
            return list(v)
        return None if isinstance(v, float) and v != v else v  # NaN is a missing optional value

    names = {f.name for f in dataclasses.fields(cls)}  # the index export carries extra columns (coverage, ...)
    return [cls.from_dict({k: clean(v) for k, v in rec.items() if k in names}) for rec in pd.read_parquet(path).to_dict("records")]


def main(argv: list[str] | None = None) -> None:
    from forecast.champion import frame_to_rows

    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--policy", default="policy.yaml")
    policy_path = pre.parse_known_args(argv)[0].policy
    policy = checks.load_policy(policy_path)
    ap = argparse.ArgumentParser(description="Replay the governed trading loop on cached data.")
    ap.add_argument("--policy", default="policy.yaml", help="risk policy file; try policy_strict.yaml")
    ap.add_argument("--start", default="2026-01-23", help="first day shown in the demo (kept for the record)")
    ap.add_argument("--end", default="2026-01-30")
    ap.add_argument("--warmup-start", default=str(policy["replay"]["warmup_start"]))
    ap.add_argument("--forecasts", default=f"out/forecasts_{policy['promoted_model']}.parquet")
    ap.add_argument("--data", required=True, help="hourly parquet from data.loaders (prices and publish times)")
    ap.add_argument("--index", default="out/index/index.parquet")
    ap.add_argument("--out", default=str(REPLAY_DIR))
    a = ap.parse_args(argv)

    hourly = pd.read_parquet(a.data)
    hourly["hour"] = pd.to_datetime(hourly["hour"]).dt.tz_convert(MARKET_TZ)
    pub_col = "pjm_real_published_at" if "pjm_real_published_at" in hourly.columns else "pjm_published_at"
    published = (hourly.dropna(subset=[pub_col])
                 .assign(day=lambda x: x["hour"].dt.date).groupby("day")[pub_col].max())
    published_at = {d: pd.Timestamp(t).tz_convert(MARKET_TZ).to_pydatetime() for d, t in published.items()}
    index_rows = read_table(Path(a.index), IndexRow) if Path(a.index).exists() else []
    if not index_rows:
        print(f"note: no index at {a.index}; event level is 0 on every day")
    out = Path(a.out)
    audit_path = out / "audit.jsonl"
    audit_path.unlink(missing_ok=True)
    tables = run(frame_to_rows(pd.read_parquet(a.forecasts)), hourly[["hour", "da_lmp", "rt_lmp"]], index_rows, policy,
                 date.fromisoformat(a.warmup_start), date.fromisoformat(a.end), published_at, audit_path, zone_weights())
    write_tables(tables, out)
    verdicts = pd.Series([d.verdict.value for d in tables["decisions"]]).value_counts().to_dict()
    print(f"{len(tables['orders'])} orders {verdicts}; tiers by day:")
    for t in tables["tiers"]:
        if t.day >= date.fromisoformat(a.start):
            print(f"  {t.day} earned {t.earned_tier} in force {t.tier_in_force} ({t.limit_mw:g} MW)  {t.reason}")
    print(f"simulated P&L: {tables['pnl'][-1].pnl_cum:,.0f} USD -> {out}")


if __name__ == "__main__":
    main()

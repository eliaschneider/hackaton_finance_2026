"""Person A: the replay loop end to end on synthetic data, and its timing rules."""
from datetime import date, timedelta

import pandas as pd
import pytest

from contracts.schemas import REPLAY_TABLES, Decision, ForecastRow, IndexRow, Order, PnlRow, Settlement, TierRow
from forecast import champion
from forecast.features import build_features
from governor.checks import load_policy
from replay import run as R
from tests.test_forecast import synthetic_hourly

START, END = date(2025, 12, 20), date(2026, 1, 27)
CLS = {"forecasts": ForecastRow, "orders": Order, "decisions": Decision, "tiers": TierRow, "pnl": PnlRow, "settlements": Settlement}


@pytest.fixture(scope="module")
def world():
    hourly = synthetic_hourly()
    feats = build_features(hourly)
    model = champion.fit(feats, START - timedelta(days=1), n_estimators=40)
    return hourly, champion.predict(model, feats, START, END)


def test_replay_writes_every_table_and_round_trips(world, tmp_path):
    hourly, rows = world
    tables = R.run(rows, hourly[["hour", "da_lmp", "rt_lmp"]], [], load_policy(), START, END, audit_path=tmp_path / "audit.jsonl")
    assert set(tables) == set(REPLAY_TABLES)
    assert len(tables["tiers"]) == len(tables["pnl"]) == (END - START).days + 1
    assert len(tables["orders"]) == len(tables["decisions"]) > 0
    R.write_tables(tables, tmp_path)
    for name in REPLAY_TABLES:
        back = R.read_table(tmp_path / f"{name}.parquet", CLS[name])
        assert back == tables[name], name


def test_outcomes_after_day_minus_2_do_not_change_that_days_decisions(world):
    """Decisions for day D are made on D-1: actuals and prices from D-1 on must not matter."""
    hourly, rows = world
    policy, d = load_policy(), date(2026, 1, 20)
    px = hourly[["hour", "da_lmp", "rt_lmp"]].copy()
    base = R.run(rows, px, [], policy, START, END)

    late = pd.to_datetime(px["hour"]).dt.date >= d - timedelta(days=1)
    px.loc[late, ["da_lmp", "rt_lmp"]] = [9999.0, -9999.0]
    import dataclasses
    rows2 = [dataclasses.replace(r, actual=0.0) if r.hour.date() >= d - timedelta(days=1) else r for r in rows]
    changed = R.run(rows2, px, [], policy, START, END)

    pick = lambda t, name: [x for x in t[name] if getattr(x, "day", None) == d]
    assert pick(base, "tiers") == pick(changed, "tiers")
    ids = {o.id for o in pick(base, "orders")}
    assert [x for x in base["decisions"] if x.order_id in ids] == [x for x in changed["decisions"] if x.order_id in ids]


def test_event_level_uses_day_ahead_for_today_and_morning_for_yesterday():
    d = date(2026, 1, 27)
    idx = {(d, "PEPCO"): IndexRow(d, "PEPCO", 20.0, 95.0, 1.0, 3),                 # 95 is not known yet
           (d - timedelta(days=1), "BGE"): IndexRow(d - timedelta(days=1), "BGE", 0.0, 80.0, 1.0, 2)}
    headline, top, zone = R.event_level(idx, d)
    assert (top, zone) == (80.0, "BGE") and headline == pytest.approx(100 / 8)


def test_headline_weights_zones_by_headcount():
    d = date(2026, 1, 27)
    idx = {(d, z): IndexRow(d, z, 45.0, 0.0, 1.0, 1) for z in ("COMED", "DOM", "AEP", "PECO")}
    assert R.event_level(idx, d)[0] == pytest.approx(22.5)
    big = {"COMED": 4.0, "DOM": 3.0, "AEP": 2.0, "PECO": 1.0, "BGE": 0.5, "PEPCO": 0.5}
    assert R.event_level(idx, d, big)[0] == pytest.approx(45 * 10 / 11)


def test_read_table_ignores_extra_export_columns(tmp_path):
    from contracts.schemas import IndexRow
    from replay.run import read_table

    row = {"day": "2026-01-27", "zone": "BGE", "closure_da": 1.0, "closure_rt": 2.0, "confidence": 1.0,
           "n_observations": 1, "coverage": 0.9, "confidence_da": 1.0}
    pd.DataFrame([row]).to_parquet(tmp_path / "index.parquet", index=False)
    assert read_table(tmp_path / "index.parquet", IndexRow)[0].zone == "BGE"


def test_strict_policy_differs_only_where_intended_and_cuts_limits(world):
    import yaml
    base, strict = load_policy(), load_policy("policy_strict.yaml")
    assert strict["tiers"][1]["limit_mw"] < base["tiers"][1]["limit_mw"]
    assert strict["promotion"] == base["promotion"] and strict["sizing"] == base["sizing"]
    hourly, rows = world
    px = hourly[["hour", "da_lmp", "rt_lmp"]]
    a, b = R.run(rows, px, [], base, START, END), R.run(rows, px, [], strict, START, END)
    assert [o.id for o in a["orders"]] == [o.id for o in b["orders"]]          # the agent proposes the same orders
    assert max((d.approved_mw for d in b["decisions"]), default=0) <= max((d.approved_mw for d in a["decisions"]), default=0)

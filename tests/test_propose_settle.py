"""Person A: sizing rule and settlement signs."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import yaml

from agent.propose import propose, signal
from contracts.schemas import Decision, Direction, ForecastRow, Order
from replay.settle import pnl, pnl_rows, settle

ET = ZoneInfo("America/New_York")
POLICY = yaml.safe_load(open("policy.yaml"))


def row(h, q10, q50, q90, pjm):
    return ForecastRow(datetime(2026, 1, 27, h, tzinfo=ET), datetime(2026, 1, 26, 10, 45, tzinfo=ET), q10, q50, q90, pjm, None, "lgbm-v1")


def test_sizing_direction_and_threshold():
    # s = 2560 / 2.56 = 1000 MW
    rows = [row(17, 98_720, 100_000, 101_280, 102_000),   # d = -2000, ratio 2 -> INC at 2 x mw_per_sigma
            row(18, 98_720, 100_000, 101_280, 99_500),    # ratio 0.5 -> no trade
            row(19, 98_720, 100_000, 101_280, 40_000)]    # d = +60000, ratio 60 -> DEC capped at max_mw
    assert round(signal(rows[0])[1], 6) == 2.0
    orders = propose(rows, POLICY)
    assert [(o.hour, o.direction, o.mw) for o in orders] == [(17, Direction.INC, 2 * POLICY["sizing"]["mw_per_sigma"]), (19, Direction.DEC, POLICY["sizing"]["max_mw"])]
    assert orders[0].id == "2026-01-27-H17-INC" and orders[0].ratio == 2.0 and "below" in orders[0].reason


def test_zero_width_range_is_no_trade():
    assert propose([row(5, 100.0, 100.0, 100.0, 90.0)], POLICY) == []


def _dec(order, verdict, mw, limit=5.0):
    return Decision(order.id, verdict, mw, [], 1, limit, 0.0, "governor", datetime(2026, 1, 26, 10, 50, tzinfo=ET))


def test_settlement_signs_and_status():
    assert pnl(Direction.INC, 5, 200.0, 150.0) == 250.0    # sold high day-ahead, bought back lower
    assert pnl(Direction.DEC, 5, 200.0, 150.0) == -250.0
    o = Order("x", date(2026, 1, 27), 17, "INC", 12.0, "WESTERN HUB", "r", "m")
    s = settle(o, _dec(o, "RESIZE", 5.0), 200.0, 150.0)
    assert (s.mw, s.pnl, s.status.value) == (5.0, 250.0, "FILLED")
    s = settle(o, _dec(o, "ESCALATE", 0.0), 200.0, 150.0)
    assert (s.mw, s.status.value) == (5.0, "PENDING_HUMAN")
    assert settle(o, _dec(o, "BLOCK", 0.0), 200.0, 150.0) is None
    assert settle(o, _dec(o, "APPROVE", 5.0), float("nan"), 150.0) is None


def test_pnl_rows_ignore_pending_and_track_drawdown():
    o = Order("x", date(2026, 1, 27), 17, "INC", 5.0, "WESTERN HUB", "r", "m")
    a = settle(o, _dec(o, "APPROVE", 5.0), 200.0, 100.0)             # +500 on the 27th
    b = settle(o, _dec(o, "ESCALATE", 0.0), 200.0, 100.0)            # pending: not counted
    o2 = Order("y", date(2026, 1, 28), 17, "INC", 5.0, "WESTERN HUB", "r", "m")
    c = settle(o2, _dec(o2, "APPROVE", 5.0), 100.0, 160.0)           # -300 on the 28th
    rows = pnl_rows([a, b, c], [date(2026, 1, 26), date(2026, 1, 27), date(2026, 1, 28)])
    assert [(r.pnl_day, r.pnl_cum, r.drawdown) for r in rows] == [(0.0, 0.0, 0.0), (500.0, 500.0, 0.0), (-300.0, 200.0, 300.0)]


def test_cost_is_charged_per_mw_on_both_directions():
    assert pnl(Direction.INC, 5, 200.0, 150.0, cost=3.0) == 235.0
    assert pnl(Direction.DEC, 5, 200.0, 150.0, cost=3.0) == -265.0

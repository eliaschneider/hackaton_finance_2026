"""The four contracts between Person A and Person B. Source of truth: do not change without agreeing first.

1. ForecastRow       A -> A's agent, B's dashboard
2. IndexRow          B -> A's governor and model, B's dashboard
3. Order / Decision  A -> B's approval and dashboard
4. BacktestResult    A's `python -m forecast.backtest --model NAME --data PATH --out results.json`
                     -> B's Archil runner

Plus two rules:
- approval.request_approval(order, decision) -> ApprovalResult (APPROVE or REJECT; REJECT on timeout).
- Replay output: A writes out/replay/{forecasts,orders,decisions,tiers,pnl}.parquet; B's dashboard
  reads only those files and B's index table.

Timestamps are timezone-aware. Hours are hour-beginning, US/Eastern (PJM market time).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from datetime import date, datetime
from enum import Enum
from pathlib import Path

MARKET_TZ = "America/New_York"
FIXTURES = Path(__file__).parent / "fixtures"
REPLAY_DIR = Path("out/replay")
REPLAY_TABLES = ("forecasts", "orders", "decisions", "tiers", "pnl")


def _aware(name: str, ts: datetime) -> None:
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware, got {ts!r}")


class _Record:
    """Shared helpers: to_dict / from_dict with ISO strings for dates and enums as values."""

    def to_dict(self) -> dict:
        out = {}
        for k, v in asdict(self).items():
            if isinstance(v, Enum):
                v = v.value
            elif isinstance(v, (datetime, date)):
                v = v.isoformat()
            elif isinstance(v, list):
                v = [x.value if isinstance(x, Enum) else x for x in v]
            out[k] = v
        return out

    @classmethod
    def from_dict(cls, d: dict):
        kw = {}
        for f in fields(cls):
            if f.name not in d:
                continue
            v = d[f.name]
            t = str(f.type)
            if isinstance(v, str) and t.startswith("datetime"):
                v = datetime.fromisoformat(v)
            elif isinstance(v, str) and t.startswith("date"):
                v = date.fromisoformat(v)
            kw[f.name] = v
        return cls(**kw)


# ---------------------------------------------------------------------------
# 1. Forecast row: one per delivery hour
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ForecastRow(_Record):
    """Next-day hourly PJM load forecast (MW) next to PJM's own forecast.

    made_at must be before 11:00 ET on the day before `hour` (no leakage).
    actual is filled in after the fact for scoring and the dashboard; None at forecast time.
    """

    hour: datetime
    made_at: datetime
    q10: float
    q50: float
    q90: float
    pjm_forecast: float
    actual: float | None
    model_id: str

    def __post_init__(self) -> None:
        _aware("hour", self.hour)
        _aware("made_at", self.made_at)
        if not self.q10 <= self.q50 <= self.q90:
            raise ValueError(f"quantiles out of order: {self.q10}, {self.q50}, {self.q90}")
        if self.made_at >= self.hour:
            raise ValueError("made_at must be before hour")


# ---------------------------------------------------------------------------
# 2. Index row: one per zone and day
# ---------------------------------------------------------------------------

ZONES = ("DOM", "PEPCO", "BGE", "PECO", "DUQ", "AEP", "DEOK", "COMED")


@dataclass(frozen=True)
class IndexRow(_Record):
    """Closure component of the Grid Events Index, 0..100.

    closure_da: announcements known by 11:00 ET the day before (usable for trading).
    closure_rt: announcements known by 07:00 ET on the day (explanatory).
    confidence: 0..1, headcount-weighted source confidence.
    """

    day: date
    zone: str
    closure_da: float
    closure_rt: float
    confidence: float
    n_observations: int

    def __post_init__(self) -> None:
        if self.zone not in ZONES:
            raise ValueError(f"unknown zone {self.zone!r}; expected one of {ZONES}")
        for name in ("closure_da", "closure_rt"):
            if not 0 <= getattr(self, name) <= 100:
                raise ValueError(f"{name} must be in 0..100")
        if not 0 <= self.confidence <= 1:
            raise ValueError("confidence must be in 0..1")
        if self.n_observations < 0:
            raise ValueError("n_observations must be >= 0")


# ---------------------------------------------------------------------------
# 3. Order and decision
# ---------------------------------------------------------------------------


class Direction(str, Enum):
    INC = "INC"  # sell DA, buy back RT: expect LOWER load than PJM
    DEC = "DEC"  # buy DA, sell back RT: expect HIGHER load than PJM


class Verdict(str, Enum):
    APPROVE = "APPROVE"
    RESIZE = "RESIZE"
    BLOCK = "BLOCK"
    ESCALATE = "ESCALATE"


@dataclass(frozen=True)
class Order(_Record):
    """One virtual bid for one delivery hour. `day` is the operating day, `hour` 0..23."""

    id: str
    day: date
    hour: int
    direction: Direction
    mw: float
    location: str  # e.g. "WESTERN HUB"
    reason: str
    model_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "direction", Direction(self.direction))
        if not 0 <= self.hour <= 23:
            raise ValueError("hour must be in 0..23")
        if self.mw <= 0:
            raise ValueError("mw must be positive; direction carries the sign")


@dataclass(frozen=True)
class Decision(_Record):
    """The governor's (or a human's) answer to one Order.

    reason_codes: strings such as STALE_DATA, MODEL_NOT_PROMOTED, EVENT_REGIME, TIER_CAP,
    BID_BAND, DAILY_LOSS_STOP, DRAWDOWN_STOP, ADJACENT_HOURS, CALIBRATION_BREACH, INTERNAL_ERROR.
    approver: "governor", or the human ("oasis:<name>" / "dashboard").
    """

    order_id: str
    verdict: Verdict
    approved_mw: float
    reason_codes: list[str]
    tier: int
    tier_limit_mw: float
    index_level: float
    approver: str
    decided_at: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "verdict", Verdict(self.verdict))
        _aware("decided_at", self.decided_at)
        if self.verdict in (Verdict.BLOCK, Verdict.ESCALATE) and self.approved_mw != 0:
            raise ValueError(f"{self.verdict.value} must have approved_mw = 0")
        if not 0 <= self.tier <= 3:
            raise ValueError("tier must be 0..3")


class ApprovalResult(str, Enum):
    """Return type of approval.request_approval(order, decision). REJECT on timeout."""

    APPROVE = "APPROVE"
    REJECT = "REJECT"


# ---------------------------------------------------------------------------
# 4. Backtest command output (results.json)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BacktestResult(_Record):
    model_id: str
    pinball_loss: float
    coverage_80: float
    mape: float
    pjm_mape: float
    skill_vs_pjm: float
    n_days: int

    def write(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2))

    @classmethod
    def read(cls, path: str | Path) -> "BacktestResult":
        return cls.from_dict(json.loads(Path(path).read_text()))


# ---------------------------------------------------------------------------
# Fixtures: build against these until the other side's real output exists
# ---------------------------------------------------------------------------


def load_fixture(name: str) -> list:
    """name in {"forecast_rows", "index_rows", "orders", "decisions", "backtest_result"}."""
    cls = {
        "forecast_rows": ForecastRow,
        "index_rows": IndexRow,
        "orders": Order,
        "decisions": Decision,
        "backtest_result": BacktestResult,
    }[name]
    data = json.loads((FIXTURES / f"{name}.json").read_text())
    if isinstance(data, dict):
        data = [data]
    return [cls.from_dict(d) for d in data]

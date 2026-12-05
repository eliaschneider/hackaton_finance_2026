"""The four contracts between Person A and Person B. Source of truth: do not change without agreeing first.

See TEAM-PLAN.md section 3 for the amendments (TierRow, PnlRow, Settlement, Observation, Order.ratio).

1. ForecastRow       A -> A's agent, B's dashboard
2. IndexRow          B -> A's governor and model, B's dashboard
3. Order / Decision  A -> B's approval and dashboard
4. BacktestResult    A's `python -m forecast.backtest --model NAME --data PATH --out results.json`
                     -> B's Archil runner
5. TierRow, PnlRow, Settlement   A's replay tables (TEAM-PLAN section 3)
6. Observation       B's closure observations (what the index is built from)

Plus two rules:
- approval.request_approval(order, decision) -> ApprovalResult (APPROVE or REJECT; REJECT on timeout).
  Called by the dashboard's approval card (answer_now / start_approval), never by replay: replay does not
  wait for a human.
- Replay output: A writes out/replay/{forecasts,orders,decisions,tiers,pnl,settlements}.parquet; B's
  dashboard reads only those files and B's index table.

Timestamps are timezone-aware. Hours are hour-beginning, US/Eastern (PJM market time).
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, time, timedelta
from enum import Enum
from pathlib import Path
from zoneinfo import ZoneInfo

MARKET_TZ = "America/New_York"
ET = ZoneInfo(MARKET_TZ)
DA_DEADLINE = time(11, 0)  # day-ahead market closes 11:00 ET on D-1
FIXTURES = Path(__file__).parent / "fixtures"
REPLAY_DIR = Path("out/replay")
REPLAY_TABLES = ("forecasts", "orders", "decisions", "tiers", "pnl", "settlements")

# Governor reason codes (TEAM-PLAN fix 14). BID_BAND and ADJACENT_HOURS are not evaluated (fix 13).
REASON_CODES = (
    "STALE_DATA", "MODEL_NOT_PROMOTED", "EVENT_REGIME", "TIER_CAP", "TIER_HOURS",
    "DAILY_LOSS_STOP", "DRAWDOWN_STOP", "CALIBRATION_BREACH", "INTERNAL_ERROR",
    "HUMAN_APPROVED", "HUMAN_REJECTED",
)
APPROVALS_FILE = Path("out/approvals/decisions.jsonl")


def _aware(name: str, ts: datetime) -> None:
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware, got {ts!r}")


def _finite(name: str, x: float | None) -> None:
    """Reject NaN and infinity (a NaN passes every ordinary comparison check)."""
    if x is None:
        return
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ValueError(f"{name} must be a finite number, got {x!r}")


def _as_date(name: str, v: object) -> date:
    """date, datetime / pd.Timestamp, or an ISO string (date or datetime) -> plain date.

    A pd.Timestamp is not equal to the date of the same day, so day keys are always normalised.
    """
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v).date()
        except ValueError as e:
            raise ValueError(f"{name} is not an ISO date: {v!r}") from e
    raise ValueError(f"{name} must be a date, got {v!r}")


def _normalise_day(obj: object) -> None:
    object.__setattr__(obj, "day", _as_date("day", obj.day))  # type: ignore[attr-defined]


def da_deadline(hour: datetime) -> datetime:
    """11:00 ET on the calendar day before `hour`'s ET day: the latest a forecast for it may be made."""
    day = hour.astimezone(ET).date() - timedelta(days=1)
    return datetime.combine(day, DA_DEADLINE, tzinfo=ET)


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
        unknown = set(d) - {f.name for f in fields(cls)}
        if unknown:
            raise ValueError(f"{cls.__name__}: unknown field(s) {sorted(unknown)}")
        kw = {}
        for f in fields(cls):
            if f.name not in d:
                continue
            v = d[f.name]
            t = str(f.type).split("|")[0].strip()
            if isinstance(v, str) and t == "datetime":
                v = datetime.fromisoformat(v)
            elif isinstance(v, str) and t == "date":
                v = _as_date(f.name, v)
            kw[f.name] = v
        return cls(**kw)


# ---------------------------------------------------------------------------
# 1. Forecast row: one per delivery hour
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ForecastRow(_Record):
    """Next-day hourly PJM load forecast (MW) next to PJM's own forecast.

    made_at must be before 11:00 ET on the day before `hour`'s ET calendar day (no leakage); the
    contract enforces it.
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
        for name in ("q10", "q50", "q90", "pjm_forecast", "actual"):
            _finite(name, getattr(self, name))
        if not self.q10 <= self.q50 <= self.q90:
            raise ValueError(f"quantiles out of order: {self.q10}, {self.q50}, {self.q90}")
        if self.made_at >= self.hour:
            raise ValueError("made_at must be before hour")
        if self.made_at >= da_deadline(self.hour):
            raise ValueError(f"leakage: made_at {self.made_at} is not before {da_deadline(self.hour)}")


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
        _normalise_day(self)
        if self.zone not in ZONES:
            raise ValueError(f"unknown zone {self.zone!r}; expected one of {ZONES}")
        for name in ("closure_da", "closure_rt"):
            _finite(name, getattr(self, name))
            if not 0 <= getattr(self, name) <= 100:
                raise ValueError(f"{name} must be in 0..100")
        _finite("confidence", self.confidence)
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
    ratio: float = 0.0  # |d| / s, the agent's conviction; the governor keeps the highest when hours are limited

    def __post_init__(self) -> None:
        _normalise_day(self)
        object.__setattr__(self, "direction", Direction(self.direction))
        if not 0 <= self.hour <= 23:
            raise ValueError("hour must be in 0..23")
        # mw and ratio may be NaN/inf here on purpose: governor.checks.evaluate blocks such an order
        # (INTERNAL_ERROR) and is tested with them, so the contract must not refuse to build one.
        if self.mw <= 0:
            raise ValueError("mw must be positive; direction carries the sign")
        if self.ratio < 0:
            raise ValueError("ratio must be >= 0")


@dataclass(frozen=True)
class Decision(_Record):
    """The governor's (or a human's) answer to one Order.

    reason_codes: any of REASON_CODES. The first failing check decides, so a governor decision lists one.
    approver: "governor", or the human ("oasis:<name>" / "dashboard").
    A human's answer to an ESCALATE is a second Decision for the same order_id: APPROVE with
    HUMAN_APPROVED, or BLOCK with HUMAN_REJECTED. The dashboard appends it to APPROVALS_FILE.
    RESIZE has 0 < approved_mw <= tier_limit_mw; APPROVE has approved_mw <= tier_limit_mw.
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
        for name in ("approved_mw", "tier_limit_mw", "index_level"):
            _finite(name, getattr(self, name))
        if self.verdict in (Verdict.BLOCK, Verdict.ESCALATE) and self.approved_mw != 0:
            raise ValueError(f"{self.verdict.value} must have approved_mw = 0")
        if self.verdict is Verdict.RESIZE and not 0 < self.approved_mw <= self.tier_limit_mw:
            raise ValueError("RESIZE must have 0 < approved_mw <= tier_limit_mw")
        if self.verdict is Verdict.APPROVE and not 0 <= self.approved_mw <= self.tier_limit_mw:
            raise ValueError("APPROVE must have 0 <= approved_mw <= tier_limit_mw")
        if not 0 <= self.tier <= 3:
            raise ValueError("tier must be 0..3")


class ApprovalResult(str, Enum):
    """Return type of approval.request_approval(order, decision). REJECT on timeout."""

    APPROVE = "APPROVE"
    REJECT = "REJECT"


# ---------------------------------------------------------------------------
# 5. Replay tables: tiers, profit and loss, settlements (TEAM-PLAN section 3)
# ---------------------------------------------------------------------------


def _unit(name: str, x: float | None) -> None:
    _finite(name, x)
    if x is not None and not 0 <= x <= 1:
        raise ValueError(f"{name} must be in 0..1")


@dataclass(frozen=True)
class TierRow(_Record):
    """One per delivery day. tier_in_force applies to orders FOR `day`; it is set at 11:00 ET on
    day-1 from scores through day-2 (later outcomes are not known yet). earned_tier is before any
    event-regime step down. coverage_80, skill_vs_pjm, sign_rate are the rolling-window values used
    (None while the window is empty)."""

    day: date
    earned_tier: int
    tier_in_force: int
    limit_mw: float
    coverage_80: float | None
    skill_vs_pjm: float | None
    sign_rate: float | None
    breach: bool
    reason: str
    # Paper record over the same window: proposals settled at 1 MW net of cost, whatever the governor said.
    paper_trades: int = 0
    paper_win_rate: float | None = None
    paper_pnl_per_mw: float | None = None  # USD per MW, summed over the window

    def __post_init__(self) -> None:
        _normalise_day(self)
        for name in ("earned_tier", "tier_in_force"):
            if not 0 <= getattr(self, name) <= 3:
                raise ValueError(f"{name} must be 0..3")
        _finite("limit_mw", self.limit_mw)
        if self.limit_mw < 0:
            raise ValueError("limit_mw must be >= 0")
        _unit("coverage_80", self.coverage_80)
        _unit("sign_rate", self.sign_rate)
        _finite("skill_vs_pjm", self.skill_vs_pjm)


@dataclass(frozen=True)
class PnlRow(_Record):
    """Simulated profit and loss per delivery day, FILLED settlements only (USD). drawdown is a magnitude (>= 0)."""

    day: date
    pnl_day: float
    pnl_cum: float
    drawdown: float

    def __post_init__(self) -> None:
        _normalise_day(self)
        for name in ("pnl_day", "pnl_cum", "drawdown"):
            _finite(name, getattr(self, name))
        if self.drawdown < 0:
            raise ValueError("drawdown must be >= 0")


class SettlementStatus(str, Enum):
    FILLED = "FILLED"
    PENDING_HUMAN = "PENDING_HUMAN"  # escalated; pnl is what it earns IF a human approves


@dataclass(frozen=True)
class Settlement(_Record):
    """One per order that is filled or could be. INC pnl = (da - rt) x mw; DEC = (rt - da) x mw,
    less the trading cost per MWh in policy.yaml (costs.uplift_usd_per_mwh).
    For PENDING_HUMAN, mw = min(order.mw, limit in force)."""

    order_id: str
    day: date
    hour: int
    mw: float
    da_lmp: float
    rt_lmp: float
    pnl: float
    status: SettlementStatus

    def __post_init__(self) -> None:
        _normalise_day(self)
        object.__setattr__(self, "status", SettlementStatus(self.status))
        if not 0 <= self.hour <= 23:
            raise ValueError("hour must be in 0..23")
        for name in ("mw", "da_lmp", "rt_lmp", "pnl"):
            _finite(name, getattr(self, name))
        if self.mw < 0:
            raise ValueError("mw must be >= 0")


# ---------------------------------------------------------------------------
# 6. Closure observation: one status per institution and announcement
# ---------------------------------------------------------------------------


STATUS_SCORES = {"closed": 1.0, "remote": 1.0, "delayed": 0.4, "early_dismissal": 0.3, "optional_telework": 0.25, "open": 0.0}
SOURCE_CONFIDENCE = {"official": 1.0, "local_news": 0.7, "aggregator": 0.4}


@dataclass(frozen=True)
class Observation(_Record):
    """One closure announcement for one institution and day.

    events/observations.py extends this with provenance fields (announced_at_exact, needs_check, note).
    """

    day: date
    zone: str
    institution: str
    status: str
    score: float  # 0..1 from the status (closed/remote 1.0 ... open 0.0)
    headcount: int
    announced_at: datetime
    url: str
    quote: str
    confidence: float
    source_type: str

    def __post_init__(self) -> None:
        _normalise_day(self)
        _aware("announced_at", self.announced_at)
        if self.zone not in ZONES:
            raise ValueError(f"unknown zone {self.zone!r}; expected one of {ZONES}")
        if self.status not in STATUS_SCORES:
            raise ValueError(f"unknown status {self.status!r}")
        if self.source_type not in SOURCE_CONFIDENCE:
            raise ValueError(f"unknown source_type {self.source_type!r}")
        _unit("score", self.score)
        _unit("confidence", self.confidence)
        if self.headcount < 0:
            raise ValueError("headcount must be >= 0")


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
    """name in {"forecast_rows", "index_rows", "orders", "decisions", "backtest_result",
    "tiers", "pnl", "settlements", "observations"}."""
    cls = {
        "forecast_rows": ForecastRow,
        "index_rows": IndexRow,
        "orders": Order,
        "decisions": Decision,
        "backtest_result": BacktestResult,
        "tiers": TierRow,
        "pnl": PnlRow,
        "settlements": Settlement,
        "observations": Observation,
    }[name]
    data = json.loads((FIXTURES / f"{name}.json").read_text())
    if isinstance(data, dict):
        data = [data]
    return [cls.from_dict(d) for d in data]

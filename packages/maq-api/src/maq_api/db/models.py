"""The dashboard's persistence model (SQLAlchemy 2.0, PostgreSQL or SQLite).

Conventions:

* Stable string ids (UUID4 hex, or a deterministic key for ingested records
  so a re-ingest is idempotent).
* Every timestamp is timezone-aware UTC (``UtcDateTime``).
* Free-form JSON is redacted (``maq_api.redaction``) before it is stored.
* ``data_origin`` on every financial record says where the *market data* came
  from (demo / real / paper / synthetic / fixture / unknown), so simulated
  numbers are never shown as broker numbers.
* ``AnalysisRun.simulated`` says whether the *agents* were simulated. A
  simulation on real Demo bars has origin ``demo`` and ``simulated = True``;
  statistics about real providers count only ``simulated = False``.
* The trading event log (``logs/events.db``, hash-chained) is *not* copied
  here; the API reads it read-only. This database is the dashboard's view.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    false,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator[datetime]):
    """Stores UTC, always returns timezone-aware UTC (SQLite drops the zone otherwise)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetimes are not stored; use UTC")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


JsonType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    type_annotation_map: ClassVar[dict[Any, Any]] = {
        datetime: UtcDateTime,
        dict[str, Any]: JsonType,
    }


class Agent(Base):
    """One research or trading agent, as configured (no prompts, no commands' secrets)."""

    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # "gpt", "deepseek", ...
    display_name: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))  # research | trading
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    transport: Mapped[str] = mapped_column(String(16))  # cli | api
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    configured: Mapped[bool] = mapped_column(Boolean, default=False)
    configuration_detail: Mapped[str | None] = mapped_column(String(255))
    last_run_at: Mapped[datetime | None]
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_latency_ms: Mapped[float | None] = mapped_column(Float)
    last_success_at: Mapped[datetime | None]
    last_failure_at: Mapped[datetime | None]
    last_failure: Mapped[str | None] = mapped_column(Text)
    # Connectivity probe (operator-triggered, free: `<cli> --version` / the provider's /models).
    availability: Mapped[str | None] = mapped_column(String(16))  # available | unavailable
    availability_detail: Mapped[str | None] = mapped_column(String(255))
    availability_checked_at: Mapped[datetime | None]
    availability_latency_ms: Mapped[float | None] = mapped_column(Float)
    # Phase 2.5: per-dimension readiness from the free probes
    # {"installed": {"state": "yes|no|unverified|not_applicable", "detail": ...}, ...}
    readiness: Mapped[dict[str, Any] | None]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class AnalysisRun(Base):
    """One analysis cycle for one instrument (a cycle file, or a fixture)."""

    __tablename__ = "analysis_runs"
    __table_args__ = (
        Index("ix_runs_instrument_started", "instrument", "started_at"),
        Index("ix_runs_started", "started_at"),
        Index("ix_runs_simulated_started", "simulated", "started_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    source_key: Mapped[str] = mapped_column(String(128), unique=True)  # idempotent ingest
    source: Mapped[str] = mapped_column(String(32))  # cycle_file | fixture
    source_ref: Mapped[str | None] = mapped_column(String(255))  # file name, never a path
    data_origin: Mapped[str] = mapped_column(String(16))
    instrument: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str | None] = mapped_column(String(8))
    started_at: Mapped[datetime]
    completed_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(String(16))
    error: Mapped[str | None] = mapped_column(Text)
    agents_ok: Mapped[int] = mapped_column(Integer, default=0)
    agents_failed: Mapped[int] = mapped_column(Integer, default=0)
    mode: Mapped[str | None] = mapped_column(
        String(32)
    )  # operator runs: research | offline_simulation
    duration_ms: Mapped[float | None] = mapped_column(Float)
    data_source: Mapped[str | None] = mapped_column(
        String(32)
    )  # mt5-gateway | synthetic | cycle_file ("simulated" in rows before 0003)
    data_age_seconds: Mapped[float | None] = mapped_column(Float)  # quote age when analysed
    request_id: Mapped[str | None] = mapped_column(String(64), index=True)
    # True when the agents were simulated (offline simulation, fixtures): never real AI.
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    provenance: Mapped[dict[str, Any] | None]  # providers, market data, config, code
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    outputs: Mapped[list[AgentOutput]] = relationship(
        back_populates="run", cascade="all, delete-orphan", order_by="AgentOutput.agent_id"
    )
    fusion: Mapped[FusionDecision | None] = relationship(
        back_populates="run", cascade="all, delete-orphan", uselist=False
    )
    signal: Mapped[Signal | None] = relationship(
        back_populates="run", cascade="all, delete-orphan", uselist=False
    )


class AgentOutput(Base):
    __tablename__ = "agent_outputs"
    __table_args__ = (Index("ix_outputs_agent_created", "agent_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), index=True
    )
    agent_id: Mapped[str] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16))  # AgentState value
    action: Mapped[str | None] = mapped_column(String(8))
    confidence: Mapped[float | None] = mapped_column(Float)
    regime: Mapped[str | None] = mapped_column(String(32))
    stop_loss_pips: Mapped[float | None] = mapped_column(Float)
    take_profit_pips: Mapped[float | None] = mapped_column(Float)
    rationale: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[float | None] = mapped_column(Float)
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    payload: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    run: Mapped[AnalysisRun] = relationship(back_populates="outputs")


class AnalysisRequest(Base):
    """An operator-requested analysis and its lifecycle. Rows are never overwritten after they end.

    awaiting_confirmation -> queued -> running -> completed | partial | failed
    awaiting_confirmation -> discarded | expired
    queued | running -> interrupted   (the API stopped mid-run; never resumed automatically)
    """

    __tablename__ = "analysis_requests"
    __table_args__ = (
        Index("ix_requests_created", "created_at"),
        Index("ix_requests_state", "state"),
        Index("ix_requests_idempotency_key", "idempotency_key", unique=True),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    instrument: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str] = mapped_column(String(8))
    mode: Mapped[str] = mapped_column(String(32))
    agents: Mapped[dict[str, Any]]  # {"ids": [...]}
    state: Mapped[str] = mapped_column(String(24))
    paid_calls: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float)
    confirmation_hash: Mapped[str | None] = mapped_column(
        String(64)
    )  # sha256; the code is never stored
    confirmation_expires_at: Mapped[datetime | None]
    cost_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    confirmed_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    duration_ms: Mapped[float | None] = mapped_column(Float)
    data_source: Mapped[str | None] = mapped_column(String(32))
    data_age_seconds: Mapped[float | None] = mapped_column(Float)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("analysis_runs.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(Text)
    progress: Mapped[dict[str, Any] | None]  # {"agents": {"gpt": "running", ...}}
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    provenance: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class FusionDecision(Base):
    __tablename__ = "fusion_decisions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), unique=True
    )
    instrument: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(8))
    agreement_ratio: Mapped[float | None] = mapped_column(Float)
    directional_score: Mapped[float | None] = mapped_column(Float)
    average_confidence: Mapped[float | None] = mapped_column(Float)
    regime_ok: Mapped[bool | None] = mapped_column(Boolean)
    regime: Mapped[str | None] = mapped_column(String(32))
    details: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    run: Mapped[AnalysisRun] = relationship(back_populates="fusion")


class Signal(Base):
    """The tradeable outcome of a run and its lifecycle (research -> risk -> execution)."""

    __tablename__ = "signals"
    __table_args__ = (
        Index("ix_signals_instrument_created", "instrument", "created_at"),
        Index("ix_signals_final_created", "final_action", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_runs.id", ondelete="CASCADE"), unique=True
    )
    instrument: Mapped[str] = mapped_column(String(32))
    research_action: Mapped[str] = mapped_column(String(8))  # what fusion decided
    final_action: Mapped[str] = mapped_column(String(8))  # after the risk layer
    confidence: Mapped[float | None] = mapped_column(Float)
    risk_outcome: Mapped[str] = mapped_column(String(16))
    trading_decision: Mapped[str | None] = mapped_column(String(16))
    execution_status: Mapped[str | None] = mapped_column(String(32))
    lifecycle: Mapped[dict[str, Any] | None]
    warnings: Mapped[dict[str, Any] | None]
    data_origin: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    run: Mapped[AnalysisRun] = relationship(back_populates="signal")
    risk: Mapped[RiskEvaluation | None] = relationship(
        back_populates="signal", cascade="all, delete-orphan", uselist=False
    )


class RiskEvaluation(Base):
    __tablename__ = "risk_evaluations"
    __table_args__ = (Index("ix_risk_created", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    signal_id: Mapped[str] = mapped_column(
        ForeignKey("signals.id", ondelete="CASCADE"), unique=True
    )
    instrument: Mapped[str] = mapped_column(String(32))
    outcome: Mapped[str] = mapped_column(String(16))
    notes: Mapped[dict[str, Any] | None]  # {"notes": [...]}
    daily_stats: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    signal: Mapped[Signal] = relationship(back_populates="risk")


class PaperOrder(Base):
    """A simulated position opened by the paper trader (data_origin is always paper)."""

    __tablename__ = "paper_orders"
    __table_args__ = (Index("ix_paper_orders_opened", "opened_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # source:id
    instrument: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(8))
    volume: Mapped[float] = mapped_column(Float)
    entry_price: Mapped[float | None] = mapped_column(Float)
    stop_loss: Mapped[float | None] = mapped_column(Float)
    take_profit: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16))  # open | closed
    exit_price: Mapped[float | None] = mapped_column(Float)
    profit: Mapped[float | None] = mapped_column(Float)
    close_reason: Mapped[str | None] = mapped_column(String(32))
    opened_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    data_origin: Mapped[str] = mapped_column(String(16), default="paper")
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    fills: Mapped[list[PaperFill]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="PaperFill.filled_at"
    )


class PaperFill(Base):
    __tablename__ = "paper_fills"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # order id + entry/exit
    order_id: Mapped[str] = mapped_column(
        ForeignKey("paper_orders.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(8))  # entry | exit
    price: Mapped[float] = mapped_column(Float)
    volume: Mapped[float] = mapped_column(Float)
    filled_at: Mapped[datetime | None]

    order: Mapped[PaperOrder] = relationship(back_populates="fills")


class PaperEquityPoint(Base):
    __tablename__ = "paper_equity_points"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(unique=True)
    balance: Mapped[float] = mapped_column(Float)
    equity: Mapped[float] = mapped_column(Float)
    data_origin: Mapped[str] = mapped_column(String(16), default="paper")


class SystemEvent(Base):
    """Operational history: safety refusals, kill switch, broker links, ingest, errors."""

    __tablename__ = "system_events"
    __table_args__ = (
        Index("ix_events_ts", "ts"),
        Index("ix_events_category_ts", "category", "ts"),
        Index("ix_events_severity_ts", "severity", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(default=utcnow)
    category: Mapped[str] = mapped_column(String(16))
    severity: Mapped[str] = mapped_column(String(16))
    code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any] | None]


class BrokerStatus(Base):
    """Changes of the gateway link (only transitions are stored, not every poll)."""

    __tablename__ = "broker_status"
    __table_args__ = (Index("ix_broker_status_ts", "ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(default=utcnow)
    venue: Mapped[str] = mapped_column(String(32))
    state: Mapped[str] = mapped_column(String(16))
    account_kind: Mapped[str | None] = mapped_column(String(16))
    server: Mapped[str | None] = mapped_column(String(128))
    latency_ms: Mapped[float | None] = mapped_column(Float)
    detail: Mapped[str | None] = mapped_column(Text)


class MarketSnapshot(Base):
    __tablename__ = "market_snapshots"
    __table_args__ = (Index("ix_snapshots_instrument_observed", "instrument", "observed_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument: Mapped[str] = mapped_column(String(32))
    bid: Mapped[float] = mapped_column(Float)
    ask: Mapped[float] = mapped_column(Float)
    quote_time: Mapped[datetime]  # the broker's tick time
    observed_at: Mapped[datetime] = mapped_column(default=utcnow)  # when we read it
    source: Mapped[str] = mapped_column(String(32))  # mt5-gateway | fixture
    data_origin: Mapped[str] = mapped_column(String(16))


class DashboardSetting(Base):
    """UI preferences only. Risk limits and safety rules are never stored here."""

    __tablename__ = "dashboard_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

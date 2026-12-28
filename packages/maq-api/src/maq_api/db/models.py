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
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    event,
    false,
    text,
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
    __table_args__ = (
        Index("ix_outputs_agent_created", "agent_id", "created_at"),
        Index("ix_outputs_account_created", "ai_account_id", "created_at"),
    )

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
    # 0005: the AI account a real call used (soft reference; agent_id stays the history key)
    ai_account_id: Mapped[str | None] = mapped_column(String(64))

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
    """A recorded quote. Provenance (migration 0013, v03.4.8 F-02): the gateway's live account
    identity when the quote was read; NULL = unknown (legacy rows, Binance rows). Server-scoped
    readers (``maq_api.market_provenance.server_clause``) never count a NULL row."""

    __tablename__ = "market_snapshots"
    __table_args__ = (
        Index("ix_snapshots_instrument_observed", "instrument", "observed_at"),
        Index("ix_snapshots_instrument_server_observed", "instrument", "broker_server",
              "observed_at"),
    )  # fmt: skip

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument: Mapped[str] = mapped_column(String(32))
    bid: Mapped[float] = mapped_column(Float)
    ask: Mapped[float] = mapped_column(Float)
    quote_time: Mapped[datetime]  # the broker's tick time
    observed_at: Mapped[datetime] = mapped_column(default=utcnow)  # when we read it
    source: Mapped[str] = mapped_column(String(32))  # mt5-gateway | fixture
    data_origin: Mapped[str] = mapped_column(String(16))
    broker_server: Mapped[str | None] = mapped_column(String(128))
    broker_company: Mapped[str | None] = mapped_column(String(128))
    account_kind: Mapped[str | None] = mapped_column(String(16))
    account_login_masked: Mapped[str | None] = mapped_column(String(32))  # never the raw login


class DashboardSetting(Base):
    """UI preferences, plus the panel's paid-analysis switch (``paid_analysis_switch``; it can
    only turn real AI analysis off or, within the server switch, on). Risk limits and safety
    rules are never stored here."""

    __tablename__ = "dashboard_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]]
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


# =========================================================================== 0004 operator_auth
# Phase 3.2a / M5 (ADR-0015 §1-2, §9, §14; M0-D6). Create order: operators ->
# operator_sessions -> operator_recovery_codes -> credentials -> config_audit_events. Every FK
# points backwards; there is no operators -> credentials FK (the TOTP secret is located by
# owner_type/owner_id/kind), so the graph is acyclic and `db copy` has a plain insert order.


class Operator(Base):
    __tablename__ = "operators"
    __table_args__ = (CheckConstraint("role IN ('admin')", name="ck_operators_role"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(64), unique=True)  # case-folded
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(16), default="admin")
    disabled_at: Mapped[datetime | None]
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    lockouts: Mapped[int] = mapped_column(Integer, default=0)  # drives the exponential lock
    locked_until: Mapped[datetime | None]
    password_changed_at: Mapped[datetime] = mapped_column(default=utcnow)
    totp_enabled_at: Mapped[datetime | None]  # NULL: enrolment not completed
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)  # replay guard (RFC 6238 T)
    enrolment_expires_at: Mapped[datetime | None]  # 24 h after create / reset-mfa
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class OperatorSession(Base):
    """A session row stores only SHA-256(token). ``stage``: pre_auth | enrolment | full."""

    __tablename__ = "operator_sessions"
    __table_args__ = (
        Index("ix_operator_sessions_operator", "operator_id"),
        Index("ix_operator_sessions_expires", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    operator_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("operators.id", ondelete="CASCADE")
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    stage: Mapped[str] = mapped_column(String(16))
    totp_attempts: Mapped[int] = mapped_column(Integer, default=0)
    mfa_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]  # idle expiry, moved forward on use
    absolute_expires_at: Mapped[datetime]
    reauth_at: Mapped[datetime | None]
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    revoked_at: Mapped[datetime | None]


class OperatorRecoveryCode(Base):
    __tablename__ = "operator_recovery_codes"
    __table_args__ = (Index("ix_operator_recovery_codes_operator", "operator_id"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    operator_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("operators.id", ondelete="CASCADE")
    )
    code_hash: Mapped[str] = mapped_column(Text)  # Argon2id; the code itself is shown once
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    used_at: Mapped[datetime | None]


class ResearchJob(Base):
    """IRE-2: one typed research job (``maq_api.research.jobs``; migration 0019). Never deleted."""

    __tablename__ = "research_jobs"
    __table_args__ = (
        Index("ix_research_jobs_state_created", "state", "created_at"),
        CheckConstraint(
            "state IN ('queued', 'leased', 'succeeded', 'failed')", name="ck_research_jobs_state"
        ),
        CheckConstraint("kind IN ('backtest', 'ea_build', 'screen')", name="ck_research_jobs_kind"),  # 0023
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(16))
    spec: Mapped[dict[str, Any]]
    spec_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    state: Mapped[str] = mapped_column(String(16))
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None]
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    result_sha256: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict[str, Any] | None]
    error: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("operators.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]


class CampaignJob(Base):
    """P1-10: one explicit campaign -> research job link (``maq_api.research.campaign_jobs``; migration 0022).

    A job shared by several campaigns (identical specification hash) has one row per campaign. Append-only."""

    __tablename__ = "campaign_jobs"
    __table_args__ = (
        UniqueConstraint("campaign_key", "job_id", "role", name="uq_campaign_jobs_link"),
        CheckConstraint(
            "role IN ('development', 'robustness', 'recovery', 'optimization', 'retry')",
            name="ck_campaign_jobs_role",
        ),
        CheckConstraint(
            "recorded_by IN ('campaign_tick', 'backfill')", name="ck_campaign_jobs_recorded_by"
        ),
        Index("ix_campaign_jobs_job", "job_id"),
        Index("ix_campaign_jobs_campaign", "campaign_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_key: Mapped[str] = mapped_column(String(64))
    job_id: Mapped[str] = mapped_column(String(64), ForeignKey("research_jobs.id"))
    role: Mapped[str] = mapped_column(String(16))
    recorded_by: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


def _campaign_job_append_only(*_: Any) -> None:
    raise RuntimeError("campaign_jobs is append-only")


event.listen(CampaignJob, "before_update", _campaign_job_append_only)
event.listen(CampaignJob, "before_delete", _campaign_job_append_only)


class EvolutionMember(Base):
    """SF2: one unique candidate hypothesis a campaign screened (migration 0023). Append-only; never evidence."""

    __tablename__ = "evolution_members"
    __table_args__ = (
        UniqueConstraint("campaign_key", "member_key", name="uq_evolution_members_campaign_member"),
        CheckConstraint(
            "origin IN ('random', 'mutation', 'crossover', 'immigrant', 'hypothesis', 'ai_seed', 'director_seed')",
            name="ck_evolution_members_origin",
        ),
        CheckConstraint("status IN ('screened', 'error')", name="ck_evolution_members_status"),
        Index("ix_evolution_members_campaign", "campaign_key", "generation"),
        Index("ix_evolution_members_member", "member_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_key: Mapped[str] = mapped_column(String(64))
    member_key: Mapped[str] = mapped_column(String(64))
    version_id: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int] = mapped_column(Integer)
    origin: Mapped[str] = mapped_column(String(16))
    niche: Mapped[str] = mapped_column(String(200))
    parents: Mapped[list[Any]] = mapped_column(JsonType)
    spec: Mapped[dict[str, Any]] = mapped_column(JsonType)
    candidate: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    screen_job_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("research_jobs.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    objectives: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class EvolutionGeneration(Base):
    """SF2: one completed generation, finalist freeze or selection look of a campaign (migration 0023). Append-only."""

    __tablename__ = "evolution_generations"
    __table_args__ = (
        UniqueConstraint("campaign_key", "generation", "kind", name="uq_evolution_generations_step"),
        CheckConstraint("kind IN ('generation', 'finalists', 'selection')", name="ck_evolution_generations_kind"),
        Index("ix_evolution_generations_campaign", "campaign_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_key: Mapped[str] = mapped_column(String(64))
    generation: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    seed: Mapped[str] = mapped_column(String(64))
    population: Mapped[list[Any]] = mapped_column(JsonType)
    ledger: Mapped[dict[str, Any]] = mapped_column(JsonType)
    stats: Mapped[dict[str, Any]] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


def _evolution_append_only(*_: Any) -> None:
    raise RuntimeError("the evolution store is append-only")


for _model in (EvolutionMember, EvolutionGeneration):
    event.listen(_model, "before_update", _evolution_append_only)
    event.listen(_model, "before_delete", _evolution_append_only)


class ResearchPackageIssue(Base):
    """A4-1: a ``techi-windows-test-package/1`` native evidence is accepted for (migration 0020). Append-only."""

    __tablename__ = "research_package_issues"

    package_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(128), unique=True)
    package_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    manifest_sha256: Mapped[str] = mapped_column(String(64))
    revision: Mapped[int] = mapped_column(Integer)
    ex5_sha256: Mapped[str] = mapped_column(String(64))
    holdout_boundary: Mapped[datetime]
    manifest: Mapped[dict[str, Any]]
    created_at: Mapped[datetime]
    registered_by: Mapped[str | None] = mapped_column(String(64))
    registered_at: Mapped[datetime] = mapped_column(default=utcnow)


class ResearchEvidence(Base):
    """A4-1: one validated ``techi-research-evidence/1`` bundle (migration 0020). Append-only; never a permission."""

    __tablename__ = "research_evidence"
    __table_args__ = (
        Index("ix_research_evidence_strategy", "strategy_version", "imported_at"),
        CheckConstraint(
            "source IN ('docker_engine', 'mt5_native_tester')", name="ck_research_evidence_source"
        ),
        CheckConstraint("promotion_eligible = false", name="ck_research_evidence_no_promotion"),
    )

    evidence_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    format: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(24))
    duplicate_key: Mapped[str] = mapped_column(String(64), unique=True)
    package_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("research_package_issues.package_id")
    )
    nonce: Mapped[str | None] = mapped_column(String(128), unique=True)
    job_spec_sha256: Mapped[str | None] = mapped_column(String(64))
    strategy_version: Mapped[str] = mapped_column(String(64))
    cost_model_sha256: Mapped[str | None] = mapped_column(String(64))
    config_sha256: Mapped[str] = mapped_column(String(64))
    engine_kind: Mapped[str] = mapped_column(String(32))
    ex5_sha256: Mapped[str | None] = mapped_column(String(64))
    terminal_build: Mapped[int | None] = mapped_column(Integer)
    tester_model: Mapped[str | None] = mapped_column(String(64))
    engine_image: Mapped[str | None] = mapped_column(String(80))
    engine_sha256: Mapped[str | None] = mapped_column(String(64))
    instrument: Mapped[str] = mapped_column(String(16))
    timeframe: Mapped[str] = mapped_column(String(8))
    dataset_sha256: Mapped[str] = mapped_column(String(64))
    window_start: Mapped[datetime]
    window_end: Mapped[datetime]
    data_authorization: Mapped[str] = mapped_column(String(16))
    holdout_boundary: Mapped[datetime]
    trades: Mapped[int] = mapped_column(Integer)
    net: Mapped[float] = mapped_column(Float)
    metrics: Mapped[dict[str, Any]]
    eligibility: Mapped[dict[str, Any]]
    eligibility_status: Mapped[str] = mapped_column(String(24))
    engineering_verdict: Mapped[str] = mapped_column(String(16))
    financial_verdict: Mapped[str] = mapped_column(String(16))
    learning_eligible: Mapped[bool] = mapped_column(Boolean)
    promotion_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    manifest: Mapped[dict[str, Any]]
    bundle_sha256: Mapped[str] = mapped_column(String(64), unique=True)
    bundle_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_ref: Mapped[str] = mapped_column(String(160))
    generated_at: Mapped[datetime]
    imported_by: Mapped[str | None] = mapped_column(String(64))
    imported_at: Mapped[datetime] = mapped_column(default=utcnow)


class ResearchEvidenceTrade(Base):
    """A4-1: one ``trades.csv`` row of a research evidence bundle, values as the exact strings (migration 0020)."""

    __tablename__ = "research_evidence_trades"

    evidence_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("research_evidence.evidence_id"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    trade_id: Mapped[str] = mapped_column(Text)
    side: Mapped[str] = mapped_column(Text)
    entry_time: Mapped[str] = mapped_column(Text)
    entry_price: Mapped[str] = mapped_column(Text)
    exit_time: Mapped[str] = mapped_column(Text)
    exit_price: Mapped[str] = mapped_column(Text)
    volume: Mapped[str] = mapped_column(Text)
    stop: Mapped[str] = mapped_column(Text)
    target: Mapped[str] = mapped_column(Text)
    entry_reason: Mapped[str] = mapped_column(Text)
    exit_reason: Mapped[str] = mapped_column(Text)
    gross: Mapped[str] = mapped_column(Text)
    commission: Mapped[str] = mapped_column(Text)
    swap: Mapped[str] = mapped_column(Text)
    spread_cost: Mapped[str] = mapped_column(Text)
    slippage_cost: Mapped[str] = mapped_column(Text)
    net: Mapped[str] = mapped_column(Text)
    mfe: Mapped[str] = mapped_column(Text)
    mae: Mapped[str] = mapped_column(Text)
    entry_at: Mapped[datetime | None]
    exit_at: Mapped[datetime | None]
    net_value: Mapped[float | None] = mapped_column(Float)


class ResearchLegacyEvidence(Base):
    """A4-1: an archive that predates the evidence contract (W8): LEGACY_UNVERIFIED, never eligible (migration 0020)."""

    __tablename__ = "research_legacy_evidence"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # the archive sha256
    label: Mapped[str] = mapped_column(String(64), unique=True)
    strategy_id: Mapped[str | None] = mapped_column(String(64))
    original_name: Mapped[str] = mapped_column(String(255))
    archive_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_ref: Mapped[str] = mapped_column(String(160))
    entries: Mapped[Any] = mapped_column(JsonType)
    summary: Mapped[dict[str, Any]]
    classification: Mapped[str] = mapped_column(String(24), default="LEGACY_UNVERIFIED")
    learning_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    promotion_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str] = mapped_column(Text)
    registered_by: Mapped[str | None] = mapped_column(String(64))
    registered_at: Mapped[datetime] = mapped_column(default=utcnow)


class TradingTerminal(Base):
    """0021: a terminal (``primary`` = the AI Quant gateway). REAL is representable, never installable. Never deleted."""

    __tablename__ = "trading_terminals"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    label: Mapped[str] = mapped_column(String(64))
    broker_name: Mapped[str | None] = mapped_column(String(64))
    broker_server: Mapped[str | None] = mapped_column(String(128))
    environment: Mapped[str] = mapped_column(String(8))
    service: Mapped[str | None] = mapped_column(String(64))
    installed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class TerminalAccountBinding(Base):
    """0021: which account a terminal is bound to, over time (one live per terminal and per account)."""

    __tablename__ = "terminal_account_bindings"
    __table_args__ = (
        Index("uq_binding_live_terminal", "terminal_id", unique=True,
              postgresql_where=text("unbound_at IS NULL"), sqlite_where=text("unbound_at IS NULL")),
        Index("uq_binding_live_account", "account_id", unique=True,
              postgresql_where=text("unbound_at IS NULL"), sqlite_where=text("unbound_at IS NULL")),
    )  # fmt: skip

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    terminal_id: Mapped[str] = mapped_column(String(32), ForeignKey("trading_terminals.id"))
    account_id: Mapped[str] = mapped_column(String(64), ForeignKey("broker_accounts.id"))
    bound_at: Mapped[datetime] = mapped_column(default=utcnow)
    unbound_at: Mapped[datetime | None]
    reason: Mapped[str] = mapped_column(Text)
    recorded_by: Mapped[str | None] = mapped_column(String(64))
    audit_event_id: Mapped[int | None] = mapped_column(Integer)


class AccountRiskLimit(Base):
    """0021: declared limits per account and scope (``ai_quant`` | ``ea``); never enforced by 0021. Append-only."""

    __tablename__ = "account_risk_limits"
    __table_args__ = (
        Index("ix_account_risk_limits_account", "account_id", "scope", "effective_from"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String(64), ForeignKey("broker_accounts.id"))
    scope: Mapped[str] = mapped_column(String(16))
    max_risk_per_trade: Mapped[Decimal] = mapped_column(Numeric(7, 6))
    max_open_risk: Mapped[Decimal] = mapped_column(Numeric(7, 6))
    max_account_drawdown: Mapped[Decimal] = mapped_column(Numeric(7, 6))
    max_exposure_lots: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    max_positions: Mapped[int] = mapped_column(Integer)
    enforced: Mapped[bool] = mapped_column(Boolean, default=False)
    effective_from: Mapped[datetime] = mapped_column(default=utcnow)
    recorded_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ExecutionOrder(Base):
    """0021: an order event (idempotent per terminal, account, client order id and state). Append-only."""

    __tablename__ = "execution_orders"
    __table_args__ = (UniqueConstraint("terminal_id", "account_id", "client_order_id", "state",
                                       name="uq_execution_orders_event"),)  # fmt: skip

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    terminal_id: Mapped[str] = mapped_column(String(32), ForeignKey("trading_terminals.id"))
    account_id: Mapped[str] = mapped_column(String(64), ForeignKey("broker_accounts.id"))
    client_order_id: Mapped[str] = mapped_column(String(64))
    ticket: Mapped[int | None] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(4))
    volume: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    price: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    magic: Mapped[int | None] = mapped_column(BigInteger)
    strategy_version_id: Mapped[str | None] = mapped_column(String(64))
    execution_source: Mapped[str] = mapped_column(String(24))
    environment: Mapped[str] = mapped_column(String(8))
    portfolio_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("ea_portfolios.id"))
    event_at: Mapped[datetime] = mapped_column(default=utcnow)
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)


class ExecutionDeal(Base):
    """0021: one deal of one account (duplicate-proof per terminal, account and ticket). Append-only."""

    __tablename__ = "execution_deals"
    __table_args__ = (
        UniqueConstraint("terminal_id", "account_id", "ticket", name="uq_execution_deals_ticket"),
        Index("ix_execution_deals_account_time", "account_id", "time_utc"),
        Index("ix_execution_deals_strategy_time", "strategy_version_id", "time_utc"),
        Index("ix_execution_deals_magic", "terminal_id", "magic"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    terminal_id: Mapped[str] = mapped_column(String(32), ForeignKey("trading_terminals.id"))
    account_id: Mapped[str] = mapped_column(String(64), ForeignKey("broker_accounts.id"))
    ticket: Mapped[int] = mapped_column(BigInteger)
    order_ticket: Mapped[int | None] = mapped_column(BigInteger)
    position_id: Mapped[str | None] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(4))
    entry: Mapped[str] = mapped_column(String(5))
    volume: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    price: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    profit: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    commission: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=0)
    swap: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=0)
    magic: Mapped[int | None] = mapped_column(BigInteger)
    strategy_version_id: Mapped[str | None] = mapped_column(String(64))
    execution_source: Mapped[str | None] = mapped_column(String(24))
    environment: Mapped[str] = mapped_column(String(8))
    portfolio_id: Mapped[str | None] = mapped_column(String(64), ForeignKey("ea_portfolios.id"))
    time_utc: Mapped[datetime]
    recorded_at: Mapped[datetime] = mapped_column(default=utcnow)
    raw: Mapped[dict[str, Any]] = mapped_column(default=dict)


class AccountPositionSnapshot(Base):
    """0021: the positions of one account at one observation (exposure history). Append-only."""

    __tablename__ = "account_position_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "terminal_id", "account_id", "observed_at", name="uq_account_position_snapshot"
        ),
        Index("ix_account_position_snapshots", "account_id", "observed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    terminal_id: Mapped[str] = mapped_column(String(32), ForeignKey("trading_terminals.id"))
    account_id: Mapped[str] = mapped_column(String(64), ForeignKey("broker_accounts.id"))
    observed_at: Mapped[datetime]
    balance: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    equity: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    margin: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    positions: Mapped[Any] = mapped_column(JsonType)
    positions_sha256: Mapped[str] = mapped_column(String(64))


class OperatorPasskey(Base):
    """A WebAuthn credential (passkey) of an operator (OD-36 A; migration 0017a).

    Public key material only (no secret, no KEK). Rows are never deleted: a removal sets
    ``revoked_at`` (database trigger: identity and key columns never change, a revocation is final).
    """

    __tablename__ = "operator_passkeys"
    __table_args__ = (Index("ix_operator_passkeys_operator", "operator_id"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    operator_id: Mapped[str] = mapped_column(String(64), ForeignKey("operators.id"))
    credential_id: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    public_key: Mapped[bytes] = mapped_column(LargeBinary)  # COSE key as the authenticator sent it
    alg: Mapped[int] = mapped_column(Integer)
    sign_count: Mapped[int] = mapped_column(BigInteger, default=0)
    backup_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    backed_up: Mapped[bool] = mapped_column(Boolean, default=False)
    aaguid: Mapped[str | None] = mapped_column(String(36))
    transports: Mapped[str | None] = mapped_column(String(128))
    label: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class Credential(Base):
    """An encrypted secret (AES-256-GCM; ADR-0015 §9). There is no plaintext column."""

    __tablename__ = "credentials"
    __table_args__ = (
        Index("ix_credentials_owner", "owner_type", "owner_id"),
        Index(
            "uq_credentials_active_owner_kind", "owner_type", "owner_id", "kind", unique=True,
            postgresql_where=text("deleted_at IS NULL"), sqlite_where=text("deleted_at IS NULL"),
        ),
    )  # fmt: skip

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(32))
    owner_type: Mapped[str] = mapped_column(String(32))
    owner_id: Mapped[str] = mapped_column(String(64))
    kek_provider: Mapped[str] = mapped_column(String(16))
    key_version: Mapped[int] = mapped_column(Integer)
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    display_hint: Mapped[str | None] = mapped_column(String(16))
    fingerprint: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("operators.id", ondelete="SET NULL")
    )
    rotated_at: Mapped[datetime | None]
    last_used_at: Mapped[datetime | None]
    deleted_at: Mapped[datetime | None]

    def __repr__(self) -> str:  # never ciphertext or nonce
        return f"Credential(id={self.id!r}, kind={self.kind!r}, key_version={self.key_version})"


class ConfigAuditEvent(Base):
    """Append-only, hash-chained audit log (DATABASE_DESIGN §3.6). Never pruned."""

    __tablename__ = "config_audit_events"
    __table_args__ = (
        Index("ix_config_audit_events_ts", "ts"),
        Index("ix_config_audit_events_target", "target_type", "target_id", "ts"),
        Index("ix_config_audit_events_action", "action", "ts"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(default=utcnow)
    actor_operator_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("operators.id", ondelete="SET NULL")
    )
    actor_ip: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(48))
    severity: Mapped[str] = mapped_column(String(16), default="info")
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(String(255))
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64), unique=True)  # one successor per link
    hash: Mapped[str] = mapped_column(String(64), unique=True)


@event.listens_for(ConfigAuditEvent, "before_update")
def _audit_is_append_only_update(*_: Any) -> None:
    raise RuntimeError("config_audit_events is append-only")


@event.listens_for(ConfigAuditEvent, "before_delete")
def _audit_is_append_only_delete(*_: Any) -> None:
    raise RuntimeError("config_audit_events is append-only")


# =========================================================================== 0005 config_center
# ADR-0018 / CONFIGURATION_CENTER §4: AI accounts. The API key lives in `credentials`
# (kind "ai_api_key"); this table holds only non-secret settings and state.
AI_PROVIDERS = ("gpt", "claude", "gemini", "deepseek", "nvidia")


class AiAccount(Base):
    __tablename__ = "ai_accounts"
    __table_args__ = (
        CheckConstraint("provider IN ('gpt', 'claude', 'gemini', 'deepseek', 'nvidia')",
                        name="ck_ai_accounts_provider"),
        CheckConstraint("auth_method IN ('api_key', 'cli_subscription')",
                        name="ck_ai_accounts_auth_method"),
        CheckConstraint("daily_call_limit >= 0", name="ck_ai_accounts_daily_limit"),
        CheckConstraint("timeout_seconds BETWEEN 5 AND 900", name="ck_ai_accounts_timeout"),
        Index("ix_ai_accounts_provider", "provider"),
        Index("uq_ai_accounts_active_name", "name", unique=True,
              postgresql_where=text("deleted_at IS NULL"), sqlite_where=text("deleted_at IS NULL")),
    )  # fmt: skip

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    provider: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(64))
    auth_method: Mapped[str] = mapped_column(String(24), default="api_key")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    default_model: Mapped[str | None] = mapped_column(String(64))
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=120)
    daily_call_limit: Mapped[int] = mapped_column(Integer, default=10)
    credential_id: Mapped[str | None] = mapped_column(
        ForeignKey("credentials.id", ondelete="SET NULL")
    )
    readiness: Mapped[dict[str, Any] | None]
    status: Mapped[str | None] = mapped_column(String(16))
    status_detail: Mapped[str | None] = mapped_column(String(255))
    last_checked_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    updated_by: Mapped[str | None] = mapped_column(ForeignKey("operators.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    deleted_at: Mapped[datetime | None]


class AiAccountTest(Base):
    __tablename__ = "ai_account_tests"
    __table_args__ = (
        CheckConstraint("kind IN ('free', 'inference')", name="ck_ai_account_tests_kind"),
        CheckConstraint("state IN ('yes', 'no', 'unverified')", name="ck_ai_account_tests_state"),
        Index("ix_ai_account_tests_account", "ai_account_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    ai_account_id: Mapped[str] = mapped_column(ForeignKey("ai_accounts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(String(255))
    latency_ms: Mapped[float | None] = mapped_column(Float)
    models: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("operators.id", ondelete="SET NULL"))


# =========================================================================== 0005a broker_accounts
# ADR-0018 §5: MT5 DEMO accounts. The password lives in `credentials` (kind "mt5_password");
# the login is served masked only. One active row at most; an active row is always DEMO.
class BrokerAccount(Base):
    __tablename__ = "broker_accounts"
    __table_args__ = (
        CheckConstraint("status IN ('untested', 'connected', 'failed', 'rejected')",
                        name="ck_broker_accounts_status"),
        CheckConstraint("NOT is_active OR account_kind = 'demo'",
                        name="ck_broker_accounts_active_is_demo"),
        CheckConstraint("account_type IN ('standard', 'raw_spread')", name="ck_broker_accounts_type"),
        Index("uq_broker_accounts_one_active", "is_active", unique=True,
              postgresql_where=text("is_active AND deleted_at IS NULL"),
              sqlite_where=text("is_active AND deleted_at IS NULL")),
        Index("uq_broker_accounts_server_login", "server", "login", unique=True,
              postgresql_where=text("deleted_at IS NULL"), sqlite_where=text("deleted_at IS NULL")),
    )  # fmt: skip

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    label: Mapped[str] = mapped_column(String(64))
    server: Mapped[str] = mapped_column(String(128))
    login: Mapped[str] = mapped_column(String(20))
    credential_id: Mapped[str | None] = mapped_column(
        ForeignKey("credentials.id", ondelete="SET NULL")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="untested")
    status_detail: Mapped[str | None] = mapped_column(String(255))
    account_kind: Mapped[str | None] = mapped_column(String(16))
    last_checked_at: Mapped[datetime | None]
    last_success_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
    updated_by: Mapped[str | None] = mapped_column(ForeignKey("operators.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    deleted_at: Mapped[datetime | None]

    def __repr__(self) -> str:  # never the login
        return f"BrokerAccount(id={self.id!r}, server={self.server!r}, active={self.is_active})"

    broker_company: Mapped[str | None] = mapped_column(String(128))  # 0021
    # 0027: standard | raw_spread, declared by the operator (MT5 does not report it); NULL = not declared
    account_type: Mapped[str | None] = mapped_column(String(16))


# =========================================================================== 0006 signal paper
class SignalPaperTrade(Base):
    """A paper position opened from an approved real AI signal. Never a broker order."""

    __tablename__ = "signal_paper_trades"
    __table_args__ = (
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_signal_paper_side"),
        CheckConstraint("status IN ('open', 'closed')", name="ck_signal_paper_status"),
        CheckConstraint("data_origin = 'paper'", name="ck_signal_paper_origin"),
        CheckConstraint("volume > 0", name="ck_signal_paper_volume"),
        CheckConstraint(
            "engine IN ('mt5', 'binance_spot', 'binance_rule', 'binance_veto')",
            name="ck_signal_paper_engine",
        ),  # 0009: crypto plan phase 2 ledgers
        Index("ix_signal_paper_status", "status", "opened_at"),
        Index("ix_signal_paper_instrument", "instrument", "opened_at"),
        Index("ix_signal_paper_engine_status", "engine", "status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("analysis_runs.id", ondelete="SET NULL"))
    request_id: Mapped[str | None] = mapped_column(String(64))
    instrument: Mapped[str] = mapped_column(String(32))
    broker_symbol: Mapped[str | None] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    volume: Mapped[float] = mapped_column(Float)
    entry_price: Mapped[float] = mapped_column(Float)
    stop_loss: Mapped[float] = mapped_column(Float)
    take_profit: Mapped[float | None] = mapped_column(Float)
    risk_money: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float | None] = mapped_column(Float)
    opened_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(8), default="open")
    exit_price: Mapped[float | None] = mapped_column(Float)
    closed_at: Mapped[datetime | None]
    close_reason: Mapped[str | None] = mapped_column(String(24))
    profit: Mapped[float | None] = mapped_column(Float)
    last_price: Mapped[float | None] = mapped_column(Float)
    last_checked_at: Mapped[datetime | None]
    details: Mapped[dict[str, Any] | None]
    data_origin: Mapped[str] = mapped_column(String(16), default="paper")
    # 0008 (Phase 3.5): which PAPER ledger: "mt5" or "binance_spot" (crypto, long only)
    engine: Mapped[str] = mapped_column(String(16), default="mt5", server_default="mt5")
    # 0021 attribution (NULL on history)
    execution_source: Mapped[str | None] = mapped_column(String(24))
    strategy_version_id: Mapped[str | None] = mapped_column(String(64))


# =========================================================================== 0007 market data
# Phase 3.4 (PHASE_3_4_BINANCE_PLAN): Binance Spot public market data. Public prices only: no
# account, no balances, nothing here is ever a broker or paper record. ``engine`` replaces the
# planned connection foreign key (decision B-5: the engine tables were never built).
PRICE = Numeric(28, 10)


class MarketInstrument(Base):
    """An instrument of a market-data engine and the exchange's rules for it (exchangeInfo)."""

    __tablename__ = "instruments"
    __table_args__ = (
        UniqueConstraint("engine", "symbol", name="uq_instruments_engine_symbol"),
        CheckConstraint("engine IN ('mt5', 'binance_spot')", name="ck_instruments_engine"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # "<engine>:<symbol>"
    engine: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(32))
    broker_symbol: Mapped[str | None] = mapped_column(String(32))
    asset_class: Mapped[str] = mapped_column(String(16))
    base_asset: Mapped[str | None] = mapped_column(String(16))
    quote_asset: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    filters: Mapped[dict[str, Any] | None]
    metadata_fetched_at: Mapped[datetime]


class MarketCandle(Base):
    """A **closed**, validated candle. The forming candle is never stored (kept in memory)."""

    __tablename__ = "market_candles"
    __table_args__ = (
        UniqueConstraint(
            "engine", "symbol", "timeframe", "open_time", name="uq_market_candles_key"
        ),
        CheckConstraint("engine IN ('mt5', 'binance_spot')", name="ck_market_candles_engine"),
        CheckConstraint("source IN ('rest', 'ws')", name="ck_market_candles_source"),
        CheckConstraint("low <= high AND low > 0", name="ck_market_candles_ohlc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    engine: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str] = mapped_column(String(8))
    open_time: Mapped[datetime]
    close_time: Mapped[datetime]
    open: Mapped[Decimal] = mapped_column(PRICE)
    high: Mapped[Decimal] = mapped_column(PRICE)
    low: Mapped[Decimal] = mapped_column(PRICE)
    close: Mapped[Decimal] = mapped_column(PRICE)
    volume: Mapped[Decimal] = mapped_column(PRICE)
    quote_volume: Mapped[Decimal | None] = mapped_column(PRICE)
    trades: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(8))
    received_at: Mapped[datetime] = mapped_column(default=utcnow)


class ProviderStatus(Base):
    """State changes of a market-data provider (not every poll): transport, clock, rules."""

    __tablename__ = "provider_status"
    __table_args__ = (Index("ix_provider_status_engine_ts", "engine", "ts"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(default=utcnow)
    engine: Mapped[str] = mapped_column(String(16))
    component: Mapped[str] = mapped_column(String(16))  # rest | clock | rules | candles
    state: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[float | None] = mapped_column(Float)
    rate_limit: Mapped[dict[str, Any] | None]


# =========================================================================== 0010 strategy_factory
# Strategy Factory SF-1 (docs/phase-3/SF_1_FORMAT_REGISTRY.md): research records only. All five
# tables are append-only (ORM listeners here, database triggers in 0010): a registered version,
# a dataset, a trial, an approval or a cost profile is never edited or deleted.
FACTORY_TABLES = ("factory_strategy_versions", "factory_datasets", "factory_trials",
                  "factory_approvals", "factory_cost_profiles")  # fmt: skip


class FactoryStrategyVersion(Base):
    """An immutable strategy version; ``id`` is the SHA-256 of its canonical specification."""

    __tablename__ = "factory_strategy_versions"
    __table_args__ = (
        UniqueConstraint("strategy_id", "version_label", name="uq_factory_version_label"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    strategy_id: Mapped[str] = mapped_column(String(48), index=True)
    version_label: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    engine: Mapped[str] = mapped_column(String(16))
    instrument: Mapped[str] = mapped_column(String(16))
    timeframe: Mapped[str] = mapped_column(String(8))
    spec: Mapped[dict[str, Any]]
    source_file: Mapped[str | None] = mapped_column(String(128))
    registered_at: Mapped[datetime] = mapped_column(default=utcnow)
    registered_by: Mapped[str | None] = mapped_column(String(64))


class FactoryDataset(Base):
    """A registered market-data set (SF-2): its hash, source and span, never the data itself."""

    __tablename__ = "factory_datasets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # SHA-256 of the data file
    instrument: Mapped[str] = mapped_column(String(16))
    timeframe: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(String(64))
    first_bar: Mapped[datetime]
    last_bar: Mapped[datetime]
    rows: Mapped[int] = mapped_column(Integer)
    quality: Mapped[dict[str, Any] | None]
    registered_at: Mapped[datetime] = mapped_column(default=utcnow)
    registered_by: Mapped[str | None] = mapped_column(String(64))


class FactoryTrial(Base):
    """One evaluation of one version (SF-2), failures included; hash-chained."""

    __tablename__ = "factory_trials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_version_id: Mapped[str] = mapped_column(
        ForeignKey("factory_strategy_versions.id"), index=True
    )
    dataset_id: Mapped[str | None] = mapped_column(ForeignKey("factory_datasets.id"))
    kind: Mapped[str] = mapped_column(String(32))
    settings: Mapped[dict[str, Any]]
    result: Mapped[dict[str, Any] | None]
    verdict: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    prev_hash: Mapped[str | None] = mapped_column(String(64))
    row_hash: Mapped[str] = mapped_column(String(64), unique=True)


class FactoryApproval(Base):
    """An operator decision on a version (for example "approved for PAPER" in SF-3)."""

    __tablename__ = "factory_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_version_id: Mapped[str] = mapped_column(
        ForeignKey("factory_strategy_versions.id"), index=True
    )
    stage: Mapped[str] = mapped_column(String(24))
    decision: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    operator_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class FactoryCostProfile(Base):
    """A stored spread profile per UTC hour; ``id`` is the SHA-256 of its content."""

    __tablename__ = "factory_cost_profiles"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instrument: Mapped[str] = mapped_column(String(16), index=True)
    source: Mapped[str] = mapped_column(String(32))
    window_start: Mapped[datetime]
    window_end: Mapped[datetime]
    samples: Mapped[int] = mapped_column(Integer)
    profile: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(64))


class FactoryCampaign(Base):
    """The pre-registration of an AI research campaign (Phase B), fixed before any generation."""

    __tablename__ = "factory_campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    program: Mapped[str] = mapped_column(String(48))
    template_version_id: Mapped[str] = mapped_column(ForeignKey("factory_strategy_versions.id"))
    dataset_id: Mapped[str] = mapped_column(ForeignKey("factory_datasets.id"))
    server: Mapped[str] = mapped_column(String(64))
    preregistration: Mapped[dict[str, Any]]
    preregistration_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(64))


class FactoryGenerationRun(Base):
    """A budget reservation before a paid generation call, or that call's outcome."""

    __tablename__ = "factory_generation_runs"
    __table_args__ = (
        Index("uq_factory_generation_slot", "campaign_id", "reservation_slot", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("factory_campaigns.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # reserved | completed | failed
    reservation_id: Mapped[int | None] = mapped_column(Integer)
    reservation_slot: Mapped[int | None] = mapped_column(Integer)  # unique per campaign (0011)
    provider: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(64))
    details: Mapped[dict[str, Any]]
    cost_usd: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class FactoryCandidate(Base):
    """One proposed candidate (accepted or refused) with its research metadata and hashes."""

    __tablename__ = "factory_candidates"
    __table_args__ = (
        Index("uq_factory_candidate_position", "generation_run_id", "position", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("factory_campaigns.id"), index=True)
    generation_run_id: Mapped[int] = mapped_column(ForeignKey("factory_generation_runs.id"))
    position: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))  # accepted | refused
    strategy_id: Mapped[str | None] = mapped_column(String(48))
    spec: Mapped[dict[str, Any] | None]
    spec_sha256: Mapped[str | None] = mapped_column(String(64))
    rule_fingerprint: Mapped[str | None] = mapped_column(String(64))
    research: Mapped[dict[str, Any]]
    problems: Mapped[list[str]] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class FactoryCandidateEvent(Base):
    """A lifecycle event of a candidate, or of the whole campaign (``candidate_id`` None)."""

    __tablename__ = "factory_candidate_events"
    __table_args__ = (
        Index("uq_factory_candidate_event", "candidate_id", "event", unique=True,
              postgresql_where=text("candidate_id IS NOT NULL"),
              sqlite_where=text("candidate_id IS NOT NULL")),
        Index("uq_factory_campaign_event", "campaign_id", "event", unique=True,
              postgresql_where=text("candidate_id IS NULL"), sqlite_where=text("candidate_id IS NULL")),
    )  # fmt: skip

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("factory_campaigns.id"), index=True)
    candidate_id: Mapped[int | None] = mapped_column(ForeignKey("factory_candidates.id"))
    event: Mapped[str] = mapped_column(String(24))
    details: Mapped[dict[str, Any]]
    actor: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


def _factory_append_only(*_: Any) -> None:
    raise RuntimeError("Strategy Factory records are append-only")


for _factory_model in (FactoryStrategyVersion, FactoryDataset, FactoryTrial, FactoryApproval,
               FactoryCostProfile, FactoryCampaign, FactoryGenerationRun, FactoryCandidate,
               FactoryCandidateEvent):  # fmt: skip
    event.listen(_factory_model, "before_update", _factory_append_only)
    event.listen(_factory_model, "before_delete", _factory_append_only)


# =========================================================================== 0012 strategy router
# P4 (docs/phase-3/SF_ROUTER_SINGLE_MT5.md, ADR-0020 Proposed): which strategy version is assigned
# to the single MT5 gateway, in which mode. Append-only (ORM listener here, triggers in 0012): the
# current assignment of a version is its latest row; no row means ``disabled``. The mode is a
# record only: nothing reads it to trade. ``requested_by`` has no foreign key (a SET NULL would
# rewrite append-only rows).
ROUTER_MODES = ("disabled", "paper_shadow", "demo_manual", "demo_auto")


class StrategyAssignment(Base):
    """One assignment event of a strategy version on a gateway (``primary``)."""

    __tablename__ = "strategy_assignments"
    __table_args__ = (
        CheckConstraint(
            "mode IN ('disabled', 'paper_shadow', 'demo_manual', 'demo_auto')",
            name="ck_strategy_assignments_mode",
        ),
        Index("ix_strategy_assignments_version_gateway", "strategy_version_id", "gateway_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_version_id: Mapped[str] = mapped_column(ForeignKey("factory_strategy_versions.id"))
    gateway_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("trading_terminals.id", name="fk_strategy_assignments_terminal"),
        default="primary",
        server_default="primary",
    )  # 0021: the terminal registry
    mode: Mapped[str] = mapped_column(String(16), default="disabled")
    requested_by: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)


def _assignment_append_only(*_: Any) -> None:
    raise RuntimeError("strategy_assignments is append-only")


event.listen(StrategyAssignment, "before_update", _assignment_append_only)
event.listen(StrategyAssignment, "before_delete", _assignment_append_only)


# =========================================================================== 0015 strategy lifecycle
# v03.5.0 (factory/lifecycle.py): the lifecycle of a registered strategy version. Its state is DERIVED
# from the recorded evidence (registered / backtested / qualification_failed / qualification_passed) and
# from these append-only operator transitions (hash-chained, each linked to a ``config_audit_events``
# event). ``strategy_holdout_evaluations`` is the persisted once-only guard of the hold-out evaluation
# (UNIQUE version + kind). ``strategy_drafts`` are research drafts that are NOT registered versions: the
# only Strategy Factory records that may be deleted (manager.delete_draft refuses any draft that is
# registered, has evidence or has dependents). No foreign key points at an operator or an audit event
# (an ON DELETE SET NULL would rewrite append-only rows).
LIFECYCLE_STATES = (
    "draft", "registered", "backtested", "qualification_failed", "qualification_passed",
    "holdout_pending", "holdout_validated", "experimental_paper", "qualified_paper_eligible",
    "paper_active", "paper_paused", "paper_completed", "demo_eligible", "disabled", "archived",
)  # fmt: skip
_STATE_LIST = ", ".join(f"'{s}'" for s in LIFECYCLE_STATES)


class StrategyLifecycleEvent(Base):
    """One recorded lifecycle transition of a strategy version (append-only, hash-chained)."""

    __tablename__ = "strategy_lifecycle_events"
    __table_args__ = (
        CheckConstraint(f"from_state IN ({_STATE_LIST})", name="ck_lifecycle_from_state"),
        CheckConstraint(f"to_state IN ({_STATE_LIST})", name="ck_lifecycle_to_state"),
        Index("ix_strategy_lifecycle_version", "strategy_version_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_version_id: Mapped[str] = mapped_column(ForeignKey("factory_strategy_versions.id"))
    action: Mapped[str] = mapped_column(String(32))
    from_state: Mapped[str] = mapped_column(String(32))
    to_state: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(String(64))
    audit_event_id: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    prev_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    row_hash: Mapped[str] = mapped_column(String(64), unique=True)


class StrategyHoldoutEvaluation(Base):
    """The once-only hold-out guard: ``claimed`` before the evaluation, ``completed`` with its outcome."""

    __tablename__ = "strategy_holdout_evaluations"
    __table_args__ = (
        UniqueConstraint("strategy_version_id", "kind", name="uq_strategy_holdout_once"),
        CheckConstraint("kind IN ('claimed', 'completed')", name="ck_strategy_holdout_kind"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_version_id: Mapped[str] = mapped_column(ForeignKey("factory_strategy_versions.id"))
    kind: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[str | None] = mapped_column(String(16))  # validated | failed (completed only)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=False)
    actor: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class StrategyDraft(Base):
    """A research draft (never a registered version): e.g. a clone of a version with a new label."""

    __tablename__ = "strategy_drafts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    strategy_id: Mapped[str] = mapped_column(String(48), index=True)
    version_label: Mapped[str] = mapped_column(String(16))
    spec: Mapped[dict[str, Any]]
    spec_sha256: Mapped[str] = mapped_column(String(64), index=True)  # the version id it would get
    source_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("factory_strategy_versions.id")
    )
    source_draft_id: Mapped[str | None] = mapped_column(String(32))  # no FK: no self-reference
    note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


def _lifecycle_append_only(*_: Any) -> None:
    raise RuntimeError("strategy lifecycle records are append-only")


for _lc_model in (StrategyLifecycleEvent, StrategyHoldoutEvaluation):
    event.listen(_lc_model, "before_update", _lifecycle_append_only)
    event.listen(_lc_model, "before_delete", _lifecycle_append_only)


# =========================================================================== 0018 strategy promotion
# v03.5.1 (factory/holdout_dataset.py, factory/promotion.py): the sealed hold-out dataset descriptors
# (registered WITHOUT reading a bar) and the two-step operator approvals of a promotion (request ->
# decision). All three tables are append-only (ORM listeners here, triggers in 0018): an approval is
# never edited or deleted; a decision is a new row and there is at most one per request. No foreign
# key points at an operator or an audit event (an ON DELETE SET NULL would rewrite append-only rows).
APPROVAL_ACTIONS = (
    "mark_paper_eligible",
    "mark_demo_eligible",
    "evaluate_holdout",
)  # the last: OD-P1 only
APPROVAL_DECISIONS = ("approved", "rejected")


class StrategyHoldoutDataset(Base):
    """A sealed hold-out dataset: its descriptor (sha256, server, window, provenance), never its bars."""

    __tablename__ = "strategy_holdout_datasets"
    __table_args__ = (UniqueConstraint("data_sha256", name="uq_holdout_dataset_data"),)

    id: Mapped[str] = mapped_column(
        String(64), primary_key=True
    )  # sha256 of the canonical descriptor
    format: Mapped[str] = mapped_column(String(32))
    instrument: Mapped[str] = mapped_column(String(16))
    timeframe: Mapped[str] = mapped_column(String(8))
    server: Mapped[str] = mapped_column(String(128))
    window_start: Mapped[datetime]
    window_end: Mapped[datetime]
    data_sha256: Mapped[str] = mapped_column(String(64))
    data_bytes: Mapped[int] = mapped_column(BigInteger)
    rows: Mapped[int] = mapped_column(Integer)
    synthetic: Mapped[bool] = mapped_column(Boolean)
    descriptor: Mapped[dict[str, Any]]
    registered_by: Mapped[str | None] = mapped_column(String(64))
    audit_event_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


_ACTION_LIST = ", ".join(f"'{a}'" for a in APPROVAL_ACTIONS)


class StrategyApprovalRequest(Base):
    """Step 1 of an operator approval: what transition of which version, on which evidence (hash)."""

    __tablename__ = "strategy_approval_requests"
    __table_args__ = (
        CheckConstraint(f"action IN ({_ACTION_LIST})", name="ck_approval_request_action"),
        Index("ix_strategy_approval_requests_version", "strategy_version_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    strategy_version_id: Mapped[str] = mapped_column(ForeignKey("factory_strategy_versions.id"))
    action: Mapped[str] = mapped_column(String(32))
    from_state: Mapped[str] = mapped_column(String(32))
    to_state: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[dict[str, Any]]
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    requested_by: Mapped[str | None] = mapped_column(String(64))
    policy: Mapped[dict[str, Any]]
    audit_event_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class StrategyApprovalDecision(Base):
    """Step 2: the decision on one request (at most one, UNIQUE request id), never edited."""

    __tablename__ = "strategy_approval_decisions"
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_approval_decision_request"),
        CheckConstraint("decision IN ('approved', 'rejected')", name="ck_approval_decision"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("strategy_approval_requests.id"))
    strategy_version_id: Mapped[str] = mapped_column(ForeignKey("factory_strategy_versions.id"))
    decision: Mapped[str] = mapped_column(String(16))
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    decided_by: Mapped[str | None] = mapped_column(String(64))
    self_approval: Mapped[bool] = mapped_column(Boolean)
    policy: Mapped[dict[str, Any]]
    lifecycle_event_id: Mapped[int | None] = mapped_column(Integer)
    audit_event_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


def _promotion_append_only(mapper: Any, *_: Any) -> None:
    raise RuntimeError(f"{mapper.local_table.name} is append-only")


for _pr_model in (StrategyHoldoutDataset, StrategyApprovalRequest, StrategyApprovalDecision):
    event.listen(_pr_model, "before_update", _promotion_append_only)
    event.listen(_pr_model, "before_delete", _promotion_append_only)
# --------------------------------------------------------------------------- TECHI EA bridge (0014)
EA_PORTFOLIO_KINDS = ("experimental_paper", "qualified_paper", "demo")
EA_TRADING_MODES = ("STRATEGY_ONLY", "HYBRID")
EA_ASSIGNMENT_STATUSES = ("active", "withdrawn")


class EaPortfolio(Base):
    """A virtual EA portfolio (append-only; archiving is an ``ea_events`` row). ``id`` is the
    protocol ``portfolio_id`` (``^[a-z0-9][a-z0-9-]{2,47}$``), the EA's file name."""

    __tablename__ = "ea_portfolios"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('experimental_paper', 'qualified_paper', 'demo')",
            name="ck_ea_portfolios_kind",
        ),
        CheckConstraint("initial_capital > 0", name="ck_ea_portfolios_capital"),
    )

    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(24))
    initial_capital: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3))
    created_by: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)


class EaAssignment(Base):
    """One assignment event of a strategy version to an EA portfolio (append-only). The latest row
    of a portfolio is its current assignment; ``withdrawn`` ends it."""

    __tablename__ = "ea_assignments"
    __table_args__ = (
        CheckConstraint(
            "mode IN ('experimental_paper', 'qualified_paper', 'demo')",
            name="ck_ea_assignments_mode",
        ),
        CheckConstraint(
            "trading_mode IN ('STRATEGY_ONLY', 'HYBRID')", name="ck_ea_assignments_trading_mode"
        ),
        CheckConstraint("status IN ('active', 'withdrawn')", name="ck_ea_assignments_status"),
        Index("ix_ea_assignments_portfolio", "portfolio_id", "id"),
        # 0027: one live magic per terminal is kept by the trigger ``ea_assignments_magic_guard``. The partial unique index
        # of 0021 also covered replaced and withdrawn assignments: the rows are append-only and keep status 'active'.
        Index("ix_ea_assignments_magic", "terminal_id", "magic"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[str] = mapped_column(ForeignKey("ea_portfolios.id"))
    strategy_version_id: Mapped[str] = mapped_column(ForeignKey("factory_strategy_versions.id"))
    mode: Mapped[str] = mapped_column(String(24))
    trading_mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(32))
    risk_policy: Mapped[dict[str, Any]]
    sessions: Mapped[dict[str, Any]]
    costs: Mapped[dict[str, Any]]
    manifest_hours: Mapped[int] = mapped_column(Integer, default=24)
    valid_until: Mapped[datetime | None]
    qualification: Mapped[str] = mapped_column(String(32))
    requested_by: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # 0021 attribution (nullable; one live magic per terminal)
    terminal_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("trading_terminals.id", name="fk_ea_assignments_terminal")
    )
    account_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("broker_accounts.id", name="fk_ea_assignments_account")
    )
    magic: Mapped[int | None] = mapped_column(BigInteger)


class EaEvent(Base):
    """Append-only control record of an EA portfolio: archive, control actions and their delivery
    to the gateway (``seq``/``digest`` of the signed file), refusals."""

    __tablename__ = "ea_events"
    __table_args__ = (Index("ix_ea_events_portfolio", "portfolio_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[str] = mapped_column(ForeignKey("ea_portfolios.id"))
    assignment_id: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))  # archive | control
    action: Mapped[str] = mapped_column(String(24))
    outcome: Mapped[str] = mapped_column(String(16))  # recorded | delivered | failed | refused
    seq: Mapped[int | None] = mapped_column(BigInteger)
    digest: Mapped[str | None] = mapped_column(String(64))
    file_id: Mapped[str | None] = mapped_column(String(36))  # manifest_id / command_id
    valid_until: Mapped[datetime | None]
    requested_by: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)


class EaStatusSnapshot(Base):
    """EA telemetry (``techi-ea-status/1``) as imported from the gateway (throttled history)."""

    __tablename__ = "ea_status_snapshots"
    __table_args__ = (Index("ix_ea_status_snapshots_portfolio", "portfolio_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[str] = mapped_column(String(48))
    received_at: Mapped[datetime] = mapped_column(default=utcnow)
    heartbeat_at: Mapped[datetime | None]
    state: Mapped[str | None] = mapped_column(String(24))
    digest: Mapped[str] = mapped_column(String(64))
    body: Mapped[dict[str, Any]]


class EaTrade(Base):
    """One closed VIRTUAL trade of the EA's ledger (append-only, imported once per trade_seq).
    Experimental/qualified PAPER results: never a Strategy Factory trial, never counted in DSR."""

    __tablename__ = "ea_trades"
    __table_args__ = (UniqueConstraint("portfolio_id", "trade_seq", name="uq_ea_trades_seq"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    portfolio_id: Mapped[str] = mapped_column(String(48))
    trade_seq: Mapped[int] = mapped_column(BigInteger)
    ticket: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    volume: Mapped[float] = mapped_column(Float)
    entry_price: Mapped[float] = mapped_column(Float)
    entry_time: Mapped[datetime]
    exit_price: Mapped[float] = mapped_column(Float)
    exit_time: Mapped[datetime]
    exit_reason: Mapped[str] = mapped_column(String(16))
    gross: Mapped[float] = mapped_column(Float)
    commission: Mapped[float] = mapped_column(Float)
    swap: Mapped[float] = mapped_column(Float)
    slippage_cost: Mapped[float] = mapped_column(Float)
    net: Mapped[float] = mapped_column(Float)
    balance_after: Mapped[float] = mapped_column(Float)
    manifest_id: Mapped[str] = mapped_column(String(64))
    version_id: Mapped[str] = mapped_column(String(64))
    bar_open_time: Mapped[datetime]
    imported_at: Mapped[datetime] = mapped_column(default=utcnow)
    raw: Mapped[dict[str, Any]]
    # 0021 attribution (nullable, never back-filled)
    terminal_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("trading_terminals.id", name="fk_ea_trades_terminal")
    )
    account_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("broker_accounts.id", name="fk_ea_trades_account")
    )
    magic: Mapped[int | None] = mapped_column(BigInteger)
    environment: Mapped[str | None] = mapped_column(String(8))


def _ea_append_only(mapper: Any, *_: Any) -> None:
    raise RuntimeError(f"{mapper.local_table.name} is append-only")


for _ea_model in (EaPortfolio, EaAssignment, EaEvent, EaTrade):
    event.listen(_ea_model, "before_update", _ea_append_only)
    event.listen(_ea_model, "before_delete", _ea_append_only)
# v03.5.0 (migration 0016_ai_model_registry): versioned configuration documents
# (``services/config_versions.py``). A version's identity and content never change; only its
# status moves (pending -> active -> superseded, pending -> discarded; library kinds are
# ``published`` at once). One active version per (kind, doc_key).
CONFIG_VERSION_STATUSES = ("pending", "active", "superseded", "published", "discarded")


class ConfigVersion(Base):
    __tablename__ = "config_versions"
    __table_args__ = (
        UniqueConstraint("kind", "doc_key", "version", name="uq_config_versions_kind_key_version"),
        CheckConstraint(
            "status IN ('pending', 'active', 'superseded', 'published', 'discarded')",
            name="ck_config_versions_status",
        ),
        CheckConstraint("version >= 1", name="ck_config_versions_version"),
        Index("uq_config_versions_one_active", "kind", "doc_key", unique=True,
              postgresql_where=text("status = 'active'"), sqlite_where=text("status = 'active'")),
        Index("ix_config_versions_kind_status", "kind", "status"),
    )  # fmt: skip

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(32))
    doc_key: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    content: Mapped[dict[str, Any]]
    content_sha256: Mapped[str] = mapped_column(String(64))
    parent_version: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("operators.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None]
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("operators.id", ondelete="SET NULL"))


IMMUTABLE_VERSION_FIELDS = ("kind", "doc_key", "version", "content", "content_sha256",
                            "parent_version", "created_at")  # fmt: skip


def _config_version_immutable(_: Any, __: Any, target: ConfigVersion) -> None:
    from sqlalchemy import inspect as sa_inspect

    state = sa_inspect(target)
    changed = [f for f in IMMUTABLE_VERSION_FIELDS if state.attrs[f].history.has_changes()]
    if changed:
        raise RuntimeError(f"config_versions: {', '.join(changed)} never change")


def _config_version_no_delete(*_: Any) -> None:
    raise RuntimeError("config_versions rows are never deleted")


event.listen(ConfigVersion, "before_update", _config_version_immutable)
event.listen(ConfigVersion, "before_delete", _config_version_no_delete)
# =========================================================================== 0017 scheduler context
# v03.5.0 (scheduler modes, local): the techi-ai-context/1 objects built from analysis runs and the
# deterministic scanner's event log. Neither is a trading record: a context never authorizes a
# trade by itself (the EA's HYBRID rule does), and a scanner event never starts anything on its own.
CONTEXT_STATES = ("ACTIONABLE", "WATCH", "HOLD")


class AiMarketContext(Base):
    """One ``techi-ai-context/1`` body per analysis request (TECHI EA protocol v1, section 8).

    ``body`` is exactly what the EA bridge sends (the gateway adds seq/issued_at/digest/hmac);
    ``details`` holds the standardized HOLD reasons, the risk status and the checks. The body, its
    state and timestamps never change after insert; only ``delivery`` (the sender's answer) does.
    """

    __tablename__ = "ai_market_contexts"
    __table_args__ = (
        CheckConstraint("state IN ('ACTIONABLE', 'WATCH', 'HOLD')", name="ck_ai_contexts_state"),
        Index("ix_ai_contexts_symbol_created", "symbol", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # = body.context_id
    symbol: Mapped[str] = mapped_column(String(32))
    request_id: Mapped[str] = mapped_column(String(64), unique=True)  # = body.analysis_id
    run_id: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(12))
    body: Mapped[dict[str, Any]]
    details: Mapped[dict[str, Any] | None]
    market_data_at: Mapped[datetime | None]
    analysed_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    delivery: Mapped[dict[str, Any] | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


def _context_immutable(_mapper: Any, _connection: Any, target: AiMarketContext) -> None:
    from sqlalchemy import inspect

    state = inspect(target)
    changed = [a.key for a in state.attrs if a.key != "delivery" and a.history.has_changes()]
    if changed:
        raise RuntimeError(f"ai_market_contexts: {', '.join(changed)} never change after insert")


event.listen(AiMarketContext, "before_update", _context_immutable)
event.listen(AiMarketContext, "before_delete", _assignment_append_only)


class SchedulerScanEvent(Base):
    """A deterministic scanner event (no AI call) and, for a trigger candidate, the gate's decision."""

    __tablename__ = "scheduler_scan_events"
    __table_args__ = (
        Index("ix_scan_events_created", "created_at"),
        Index("ix_scan_events_kind_created", "kind", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedup_key: Mapped[str] = mapped_column(String(200), unique=True)
    symbol: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str | None] = mapped_column(String(8))
    kind: Mapped[str] = mapped_column(String(32))
    direction: Mapped[str | None] = mapped_column(String(8))
    at: Mapped[datetime]
    bar_time: Mapped[datetime | None]
    detail: Mapped[dict[str, Any] | None]
    decision: Mapped[str | None] = mapped_column(String(32))  # gate code when it was the trigger
    mode: Mapped[str] = mapped_column(String(24))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


# =========================================================================== 0024 AI Fusion 2.0
# v03.23.0: local entry plans, the isolated shadow ledger and their append-only event log. None of these tables
# is read by the baseline PAPER engine, its risk state, the fusion weights or any learning export.
PLAN_STATES = ("CREATED", "VALIDATED", "ARMED", "TRIGGERED", "EXECUTED", "REJECTED", "EXPIRED", "INVALIDATED",
               "CANCELLED")  # fmt: skip
PLAN_ACTIVE = ("CREATED", "VALIDATED", "ARMED", "TRIGGERED")
_ACTIVE_SQL = "state IN ('CREATED', 'VALIDATED', 'ARMED', 'TRIGGERED')"


class ShadowExperiment(Base):
    """One started shadow experiment. The frozen protocol never changes; only its status does."""

    __tablename__ = "shadow_experiments"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'stopped')", name="ck_shadow_experiments_status"),
        CheckConstraint("kind IN ('exit_pair', 'entry_plan')", name="ck_shadow_experiments_kind"),
    )

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    protocol: Mapped[dict[str, Any]]
    protocol_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12), default="running")
    observation_start: Mapped[datetime]
    data_use_reference: Mapped[str] = mapped_column(String(255))
    started_by: Mapped[str | None] = mapped_column(String(64))
    stopped_at: Mapped[datetime | None]
    stop_reason: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AiTradePlan(Base):
    """A structured local entry plan (``techi-entry-plan/1``) and its lifecycle state."""

    __tablename__ = "ai_trade_plans"
    __table_args__ = (
        UniqueConstraint("experiment_key", "run_id", name="uq_ai_trade_plans_run"),
        CheckConstraint("state IN ({})".format(", ".join(f"'{s}'" for s in PLAN_STATES)),
                        name="ck_ai_trade_plans_state"),
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_ai_trade_plans_side"),
        CheckConstraint("instrument = 'XAUUSD'", name="ck_ai_trade_plans_instrument"),
        CheckConstraint("state_version >= 1", name="ck_ai_trade_plans_version"),
        Index("uq_ai_trade_plans_one_active", "experiment_key", "instrument", unique=True,
              postgresql_where=text(_ACTIVE_SQL), sqlite_where=text(_ACTIVE_SQL)),
    )  # fmt: skip

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    experiment_key: Mapped[str] = mapped_column(ForeignKey("shadow_experiments.key"))
    analysis_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(64))
    fusion_decision_id: Mapped[str | None] = mapped_column(String(64))
    instrument: Mapped[str] = mapped_column(String(32))
    profile: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(4))
    entry_type: Mapped[str] = mapped_column(String(8))
    body: Mapped[dict[str, Any]]
    body_sha256: Mapped[str] = mapped_column(String(64))
    valid_from: Mapped[datetime]
    valid_until: Mapped[datetime]
    state: Mapped[str] = mapped_column(String(12), default="CREATED")
    state_version: Mapped[int] = mapped_column(Integer, default=1)
    reason: Mapped[str | None] = mapped_column(String(255))
    armed_at: Mapped[datetime | None]
    last_observed_at: Mapped[datetime | None]
    max_gap_seconds: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class ShadowPosition(Base):
    """One virtual position of one experiment arm. Never a PAPER row, never a broker order."""

    __tablename__ = "shadow_positions"
    __table_args__ = (
        UniqueConstraint("experiment_key", "arm", "pair_id", name="uq_shadow_positions_pair"),
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_shadow_positions_side"),
        CheckConstraint("status IN ('open', 'closed')", name="ck_shadow_positions_status"),
        CheckConstraint("volume > 0 AND initial_risk > 0", name="ck_shadow_positions_size"),
        CheckConstraint("(side = 'BUY' AND stop >= initial_stop) OR (side = 'SELL' AND stop <= initial_stop)",
                        name="ck_shadow_positions_stop_never_widened"),
        Index("ix_shadow_positions_status", "experiment_key", "status"),
    )  # fmt: skip

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    experiment_key: Mapped[str] = mapped_column(ForeignKey("shadow_experiments.key"))
    arm: Mapped[str] = mapped_column(String(8))
    pair_id: Mapped[str] = mapped_column(String(64))  # the baseline trade or the plan it came from
    instrument: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(4))
    volume: Mapped[float] = mapped_column(Float)
    entry_price: Mapped[float] = mapped_column(Float)
    initial_stop: Mapped[float] = mapped_column(Float)
    stop: Mapped[float] = mapped_column(Float)
    take_profit: Mapped[float | None] = mapped_column(Float)
    initial_risk: Mapped[float] = mapped_column(Float)
    money_per_price: Mapped[float] = mapped_column(Float)
    opened_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(8), default="open")
    state_version: Mapped[int] = mapped_column(Integer, default=1)
    breakeven_done: Mapped[bool] = mapped_column(default=False)
    stop_moved_at: Mapped[datetime | None]
    best_price: Mapped[float | None] = mapped_column(Float)
    worst_price: Mapped[float | None] = mapped_column(Float)
    last_observed_at: Mapped[datetime | None]
    max_gap_seconds: Mapped[float | None] = mapped_column(Float)
    exit_price: Mapped[float | None] = mapped_column(Float)
    closed_at: Mapped[datetime | None]
    close_reason: Mapped[str | None] = mapped_column(String(24))
    gross: Mapped[float | None] = mapped_column(Float)
    net: Mapped[float | None] = mapped_column(Float)
    realized_r: Mapped[float | None] = mapped_column(Float)
    details: Mapped[dict[str, Any] | None]


class Fusion2Event(Base):
    """Append-only: every plan, shadow position and experiment transition, and S0 measurement buckets."""

    __tablename__ = "fusion2_events"
    __table_args__ = (
        UniqueConstraint("entity_kind", "entity_id", "seq", name="uq_fusion2_events_seq"),
        CheckConstraint("entity_kind IN ('experiment', 'plan', 'position', 'measurement')",
                        name="ck_fusion2_events_kind"),
        Index("ix_fusion2_events_at", "at"),
    )  # fmt: skip

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_kind: Mapped[str] = mapped_column(String(16))
    entity_id: Mapped[str] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(Integer)
    event: Mapped[str] = mapped_column(String(48))
    at: Mapped[datetime]
    details: Mapped[dict[str, Any] | None]


def _frozen_fields(*names: str) -> Any:
    def check(_mapper: Any, _connection: Any, target: Any) -> None:
        from sqlalchemy import inspect

        state = inspect(target)
        changed = [n for n in names if state.attrs[n].history.has_changes()]
        if changed:
            raise RuntimeError(f"{target.__tablename__}: {', '.join(changed)} never change after insert")

    return check


event.listen(Fusion2Event, "before_update", _factory_append_only)
event.listen(Fusion2Event, "before_delete", _factory_append_only)
event.listen(ShadowExperiment, "before_update",
             _frozen_fields("key", "kind", "protocol", "protocol_sha256", "observation_start",
                            "data_use_reference"))  # fmt: skip
event.listen(AiTradePlan, "before_update",
             _frozen_fields("experiment_key", "run_id", "side", "entry_type", "body", "body_sha256", "valid_from",
                            "valid_until"))  # fmt: skip
event.listen(ShadowPosition, "before_update",
             _frozen_fields("experiment_key", "arm", "pair_id", "side", "volume", "entry_price", "initial_stop",
                            "take_profit", "initial_risk", "money_per_price", "opened_at", "expires_at"))  # fmt: skip


# =========================================================================== 0026 Scalping Experimental PAPER
# v03.26.0 (AQ #32): one virtual account of its own. No Intraday PAPER, shadow, risk, fusion or learning code reads these
# tables, and the scalping engine writes no other table except the operator's audit records.
SCALP_ACTIVE = "status IN ('reserved', 'open')"


class ScalpAccount(Base):
    """The single virtual scalping account. A missing row means the engine was never activated (OFF)."""

    __tablename__ = "scalp_account"
    __table_args__ = (
        CheckConstraint("key = 'xauusd-paper'", name="ck_scalp_account_single"),
        CheckConstraint("status IN ('off', 'running', 'stopped', 'halted')", name="ck_scalp_account_status"),
        CheckConstraint("status <> 'running' OR (experiment_id IS NOT NULL AND flatten_requested = false)",
                        name="ck_scalp_account_running"),
    )  # fmt: skip

    key: Mapped[str] = mapped_column(String(16), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, default=1)  # every writer moves it first: that serialises them
    status: Mapped[str] = mapped_column(String(8), default="off")
    status_reason: Mapped[str | None] = mapped_column(String(255))
    status_at: Mapped[datetime]
    flatten_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    initial_balance: Mapped[float] = mapped_column(Float)
    balance: Mapped[float] = mapped_column(Float)  # initial + the net of every closed position; checked on every tick
    peak_balance: Mapped[float] = mapped_column(Float)
    experiment_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ScalpExperiment(Base):
    """One activation: the exact protocol and configuration the operator approved. Never changed or deleted."""

    __tablename__ = "scalp_experiments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    protocol: Mapped[dict[str, Any]]
    protocol_sha256: Mapped[str] = mapped_column(String(64))
    config: Mapped[dict[str, Any]]
    config_sha256: Mapped[str] = mapped_column(String(64))
    eligibility: Mapped[dict[str, Any]]  # the gates as they were at the approval
    data_use_reference: Mapped[str] = mapped_column(String(255))
    activated_by: Mapped[str | None] = mapped_column(String(64))
    activated_at: Mapped[datetime]


class ScalpDay(Base):
    """One UTC day: its start equity never changes and a tripped breaker never resets (triggers)."""

    __tablename__ = "scalp_days"
    __table_args__ = (CheckConstraint("baseline_equity > 0", name="ck_scalp_days_baseline"),)

    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    baseline_equity: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime]
    breaker_at: Mapped[datetime | None]
    breaker_equity: Mapped[float | None] = mapped_column(Float)


class ScalpPosition(Base):
    """One intent and the virtual position it became: reserved -> open -> closed, or reserved -> cancelled."""

    __tablename__ = "scalp_positions"
    __table_args__ = (
        UniqueConstraint("signal_id", name="uq_scalp_positions_signal"),
        CheckConstraint("instrument = 'XAUUSD'", name="ck_scalp_positions_instrument"),
        CheckConstraint("side IN ('BUY', 'SELL')", name="ck_scalp_positions_side"),
        CheckConstraint("status IN ('reserved', 'open', 'closed', 'cancelled')", name="ck_scalp_positions_status"),
        CheckConstraint("slot BETWEEN 1 AND 5", name="ck_scalp_positions_slot"),
        CheckConstraint("volume > 0 AND risk_money > 0 AND money_per_price > 0 AND stop_distance > 0 "
                        "AND target_distance > 0 AND reward_risk >= 1", name="ck_scalp_positions_plan"),
        CheckConstraint("status IN ('reserved', 'cancelled') OR (entry_price IS NOT NULL AND opened_at IS NOT NULL "
                        "AND stop_loss IS NOT NULL AND take_profit IS NOT NULL AND expires_at > opened_at AND "
                        "((side = 'BUY' AND stop_loss < entry_price AND take_profit > entry_price) OR "
                        "(side = 'SELL' AND stop_loss > entry_price AND take_profit < entry_price)))",
                        name="ck_scalp_positions_protected"),
        CheckConstraint("status <> 'closed' OR (exit_price IS NOT NULL AND net IS NOT NULL AND closed_at IS NOT NULL "
                        "AND close_reason IS NOT NULL)", name="ck_scalp_positions_closed"),
        Index("uq_scalp_positions_active_slot", "slot", unique=True, postgresql_where=text(SCALP_ACTIVE),
              sqlite_where=text(SCALP_ACTIVE)),
        Index("ix_scalp_positions_status", "status"),
        Index("ix_scalp_positions_reserved_at", "reserved_at"),
        Index("ix_scalp_positions_closed_at", "closed_at"),
    )  # fmt: skip

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    experiment_id: Mapped[str] = mapped_column(ForeignKey("scalp_experiments.id"))
    signal_id: Mapped[str] = mapped_column(String(64))
    strategy: Mapped[str] = mapped_column(String(32))
    instrument: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(10))
    slot: Mapped[int] = mapped_column(Integer)
    # the plan, frozen with the reservation
    volume: Mapped[float] = mapped_column(Float)
    stop_distance: Mapped[float] = mapped_column(Float)
    target_distance: Mapped[float] = mapped_column(Float)
    risk_money: Mapped[float] = mapped_column(Float)  # planned loss at the stop, modelled costs included
    reward_risk: Mapped[float] = mapped_column(Float)
    money_per_price: Mapped[float] = mapped_column(Float)
    margin: Mapped[float] = mapped_column(Float)
    signal_bid: Mapped[float] = mapped_column(Float)
    signal_ask: Mapped[float] = mapped_column(Float)
    signal_quote_time: Mapped[datetime]
    reserved_at: Mapped[datetime]
    reserve_expires_at: Mapped[datetime]
    # the virtual fill
    entry_bid: Mapped[float | None] = mapped_column(Float)
    entry_ask: Mapped[float | None] = mapped_column(Float)
    entry_quote_time: Mapped[datetime | None]
    entry_quote_age: Mapped[float | None] = mapped_column(Float)
    entry_price: Mapped[float | None] = mapped_column(Float)
    stop_loss: Mapped[float | None] = mapped_column(Float)
    take_profit: Mapped[float | None] = mapped_column(Float)
    opened_at: Mapped[datetime | None]
    expires_at: Mapped[datetime | None]
    # observation
    last_bid: Mapped[float | None] = mapped_column(Float)
    last_ask: Mapped[float | None] = mapped_column(Float)
    last_observed_at: Mapped[datetime | None]
    max_gap_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    observations: Mapped[int] = mapped_column(Integer, default=0)
    best_price: Mapped[float | None] = mapped_column(Float)
    worst_price: Mapped[float | None] = mapped_column(Float)
    # the result
    exit_price: Mapped[float | None] = mapped_column(Float)
    closed_at: Mapped[datetime | None]
    close_reason: Mapped[str | None] = mapped_column(String(32))
    gross: Mapped[float | None] = mapped_column(Float)
    commission: Mapped[float | None] = mapped_column(Float)
    net: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[str | None] = mapped_column(String(16))  # reliable | inconclusive | administrative
    details: Mapped[dict[str, Any] | None]


class ScalpEvent(Base):
    """Append-only: every accepted and refused decision, lifecycle step and operator action."""

    __tablename__ = "scalp_events"
    __table_args__ = (Index("ix_scalp_events_kind_id", "kind", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime]
    kind: Mapped[str] = mapped_column(String(16))  # decision | position | day | account
    event: Mapped[str] = mapped_column(String(48))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    code: Mapped[str | None] = mapped_column(String(48))
    details: Mapped[dict[str, Any] | None]


for _scalp_model in (ScalpEvent, ScalpExperiment):
    event.listen(_scalp_model, "before_update", _factory_append_only)
    event.listen(_scalp_model, "before_delete", _factory_append_only)


# =========================================================================== 0028 global AI assistant
class AssistantConversation(Base):
    """One chat of the operator. ``kind`` never changes: a research chat never reads results of the protected period."""

    __tablename__ = "assistant_conversations"
    __table_args__ = (
        CheckConstraint("kind IN ('general', 'research')", name="ck_assistant_conversations_kind"),
        Index("ix_assistant_conversations_updated", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    operator_id: Mapped[str | None] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(120))
    #: the runtime's own session id, for a later resume; never a credential
    runtime_session: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class AssistantMessage(Base):
    __tablename__ = "assistant_messages"
    __table_args__ = (
        CheckConstraint("role IN ('operator', 'assistant', 'notice')", name="ck_assistant_messages_role"),
        UniqueConstraint("conversation_id", "seq", name="uq_assistant_messages_seq"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("assistant_conversations.id", ondelete="CASCADE")
    )
    seq: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="complete")
    turn_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict[str, Any] | None]  # tools used, tasks prepared, model as reported
    at: Mapped[datetime] = mapped_column(default=utcnow)


class AssistantTask(Base):
    """What the assistant prepared for the operator. The text of a chat is never an approval: a decision is made here,
    on ``params_sha256``, with a fresh password and code. No foreign key to the chat: deleting a chat keeps its tasks."""

    __tablename__ = "assistant_tasks"
    __table_args__ = (Index("ix_assistant_tasks_status", "status", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_id)
    conversation_id: Mapped[str | None] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(160))
    summary: Mapped[str] = mapped_column(Text, default="")
    params: Mapped[dict[str, Any]]
    params_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="awaiting_approval")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]
    decided_by: Mapped[str | None] = mapped_column(String(64))
    result: Mapped[dict[str, Any] | None]

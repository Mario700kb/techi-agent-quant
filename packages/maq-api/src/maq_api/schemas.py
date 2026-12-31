"""Response and request models of the ``/api/v1`` routes (the dashboard's contract).

``dashboard/src/api/types.ts`` mirrors these; change both together.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from maq_api.settings import AI_AGENTS


class Model(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --------------------------------------------------------------------------- shared
class ExecutionAuthorization(Model):
    phase: str
    mode: str
    broker_writes_locked: bool
    broker_writes_permitted: bool
    allowed_account_kinds: list[str]
    rules: list[str]
    label: Literal["DISABLED"] = "DISABLED"


class KillSwitchView(Model):
    engaged: bool
    mode: str | None = None
    reason: str | None = None
    engaged_at: datetime | None = None
    engaged_by: str | None = None
    file: str  # file name only (the path stays private)


class MessageRefView(Model):
    """A server message code with its parameters (``maq_api.messages``, v03.4.7)."""

    code: str
    params: dict[str, str | int | float | MessageRefView] = Field(default_factory=dict)


class ComponentHealth(Model):
    name: str
    state: str  # ServiceState / ConnectionState value
    detail: str | None = None
    detail_msg: MessageRefView | None = None  # v03.4.7: code + params of ``detail``
    latency_ms: float | None = None
    checked_at: datetime | None = None


class EventView(Model):
    id: int
    ts: datetime
    category: str
    severity: str
    code: str
    message: str
    source: str
    details: dict[str, Any] | None = None


T = TypeVar("T")


class Page(Model, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


# --------------------------------------------------------------------------- agents
class AgentStats(Model):
    outputs: int
    successes: int
    failures: int
    success_rate: float | None  # usable answers of all calls: every failure counts
    left_out: int = 0  # scheduled runs made without it because it could not be called
    availability_rate: float | None = None  # answered, of the runs that wanted it (left_out included)
    validity_rate: float | None = None  # usable, of the answers
    avg_latency_ms: float | None
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: float | None


class ReadinessDimension(Model):
    state: str
    detail: str | None = None


class AgentView(Model):
    id: str
    display_name: str
    role: str
    provider: str
    model: str
    transport: str
    enabled: bool
    configured: bool
    configuration_detail: str | None
    state: str  # AgentState value
    last_run_at: datetime | None
    last_status: str | None
    last_error: str | None
    last_latency_ms: float | None
    stats: AgentStats
    # Phase 2: four separate dimensions -- enabled (config), configured (CLI/key present),
    # availability (an operator-run probe answered), activity (what it is doing now).
    availability: Literal["available", "unavailable", "unknown"] = "unknown"
    availability_detail: str | None = None
    availability_checked_at: datetime | None = None
    availability_latency_ms: float | None = None
    activity: Literal["running", "idle", "error"] = "idle"
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_failure: str | None = None
    analysis_selectable: bool = False
    analysis_reason: str | None = None
    paused_until: datetime | None = None  # temporary exclusion after repeated permanent errors
    # Phase 2.5: readiness dimensions, each {"state": yes|no|unverified|not_checked|
    # not_applicable, "detail": ...}: installed, authenticated, reachable, model_accessible,
    # enabled, running, last_real_success.
    readiness: dict[str, ReadinessDimension] = Field(default_factory=dict)
    readiness_checked_at: datetime | None = None


class AgentOutputView(Model):
    id: str
    run_id: str
    agent_id: str
    model: str | None
    status: str
    action: str | None
    confidence: float | None
    regime: str | None
    stop_loss_pips: float | None
    take_profit_pips: float | None
    rationale: str | None
    error: str | None
    latency_ms: float | None
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: float | None
    created_at: datetime
    instrument: str | None = None
    simulated: bool = False
    # simulated_heuristic (offline simulation) | model_self_reported (a real provider's own
    # number; not a calibrated probability either)
    confidence_basis: str = "model_self_reported"
    hold_reason: str | None = None  # the agent's own reason for a HOLD (``ai_diagnostics.hold_reason_of``)


class AgentDetail(Model):
    agent: AgentView
    recent_outputs: list[AgentOutputView]


# --------------------------------------------------------------------------- runs / fusion / signals
class FusionView(Model):
    id: str
    run_id: str
    instrument: str
    action: str
    agreement_ratio: float | None
    directional_score: float | None
    average_confidence: float | None
    regime_ok: bool | None
    regime: str | None
    details: dict[str, Any] | None
    created_at: datetime
    simulated: bool = False
    # independent_providers | simulated_agents_not_independent
    consensus_basis: str = "independent_providers"


class RiskEvaluationView(Model):
    id: str
    signal_id: str
    instrument: str
    outcome: str
    notes: dict[str, Any] | None
    daily_stats: dict[str, Any] | None
    created_at: datetime


class PaperStep(Model):
    key: Literal["fusion", "risk", "entry", "paper"]
    state: Literal["passed", "stopped", "not_reached", "waiting", "unknown"]


class PaperExecution(Model):
    """AF21-08: the baseline PAPER result of a decision, from recorded evidence only (``services.paper_outcome``)."""

    status: Literal["EXECUTED", "REJECTED", "NOT_EXECUTED", "PENDING", "UNKNOWN"]
    code: str
    reason: str | None = None  # the recorded English text
    facts: dict[str, float] = Field(default_factory=dict)  # distances from the entry and reward/risk
    trade_id: str | None = None
    trade_status: str | None = None
    ledger: Literal["baseline_paper"] = "baseline_paper"
    steps: list[PaperStep]


class SignalView(Model):
    id: str
    run_id: str
    instrument: str
    research_action: str
    final_action: str
    confidence: float | None
    risk_outcome: str
    trading_decision: str | None
    execution_status: str | None
    lifecycle: dict[str, Any] | None
    warnings: dict[str, Any] | None
    data_origin: str
    created_at: datetime
    agents: list[AgentOutputView] = Field(default_factory=list)
    fusion: FusionView | None = None
    simulated: bool = False
    paper_execution: PaperExecution | None = None
    # A risk approval is never an execution permission: broker writes are locked.
    execution_permitted: Literal[False] = False


class RunSummary(Model):
    id: str
    source: str
    source_ref: str | None
    data_origin: str
    instrument: str
    timeframe: str | None
    started_at: datetime
    completed_at: datetime | None
    status: str
    error: str | None
    agents_ok: int
    agents_failed: int
    fusion_action: str | None = None
    final_action: str | None = None
    simulated: bool = False
    mode: str | None = None
    data_source: str | None = None
    data_age_seconds: float | None = None
    duration_ms: float | None = None
    request_id: str | None = None
    # estimated AI spend of the run (ai_costs: tokens x list price); None for simulated runs
    cost_usd: float | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None


class Vote(Model):
    agent_id: str
    status: str
    action: str | None
    confidence: float | None
    weight: float | None
    error: str | None


class RiskReason(Model):
    code: str
    title: str
    detail: str


class RunDetail(Model):
    run: RunSummary
    outputs: list[AgentOutputView]
    fusion: FusionView | None
    signal: SignalView | None
    risk: RiskEvaluationView | None
    votes: list[Vote] = Field(default_factory=list)
    fusion_explanation: list[str] = Field(default_factory=list)
    risk_reasons: list[RiskReason] = Field(default_factory=list)
    provenance: dict[str, Any] | None = None
    execution_permitted: Literal[False] = False


# --------------------------------------------------------------------------- broker / market / paper
class AccountView(Model):
    kind: str
    origin: str
    currency: str
    balance: float
    equity: float
    margin: float
    margin_free: float
    margin_level: float | None
    leverage: int
    login_masked: str | None
    server: str | None
    trade_allowed_by_broker: bool
    as_of: datetime | None
    age_seconds: float | None


class BrokerView(Model):
    state: str
    configured: bool
    venue: str = "mt5-gateway"
    detail: str | None
    checked_at: datetime | None
    last_ok_at: datetime | None
    latency_ms: float | None
    gateway_version: str | None
    gateway_execution: str | None
    account: AccountView | None
    execution: Literal["DISABLED"] = "DISABLED"
    last_error_at: datetime | None = None
    consecutive_failures: int = 0
    next_retry_at: datetime | None = None
    gateway_reachable: bool | None = None
    rejected_account_kind: str | None = None
    terminal_connected: bool | None = None
    terminal_ping_ms: float | None = None
    terminal_build: int | None = None  # MT5 terminal build, from the gateway's /status
    terminal_company: str | None = None
    endpoint_transport: str | None = None
    endpoint_warning: str | None = None
    # P-02: transport, encryption and TLS certificate check of the gateway link (None = not configured)
    endpoint_security: dict[str, Any] | None = None
    available_symbols: int | None = None
    server_time: dict[str, Any] | None = None
    gateway_platform: str | None = None
    gateway_uptime_seconds: float | None = None
    # ADR-0018 §5: is the terminal on the dashboard's active MT5 account? None = none stored.
    managed_account: dict[str, Any] | None = None
    # v03.4.8 F-01/F-03: the MT5 account transition state (services.account_transition)
    account_transition: dict[str, Any] | None = None


class QuoteView(Model):
    instrument: str
    broker_symbol: str | None = None
    bid: float | None
    ask: float | None
    spread: float | None
    quote_time: datetime | None
    observed_at: datetime | None
    age_seconds: float | None
    freshness: Literal["fresh", "stale", "market_closed", "unavailable"]
    origin: str
    error: str | None = None
    freshness_reason: str | None = None  # ok | no_quote | future_timestamp | too_old | weekend ...
    freshness_detail: str | None = None
    threshold_seconds: int | None = None
    session: str | None = None  # open | closed | always_open | unknown
    next_open_at: datetime | None = None
    market_status: dict[str, Any] | None = None  # OD-66: services.market_status, XAUUSD only


class MarketView(Model):
    broker_state: str
    stale_after_seconds: int
    instruments: list[QuoteView]
    summary: dict[str, int] = Field(default_factory=dict)  # freshness -> count
    server_time: dict[str, Any] | None = None  # the gateway's trade-server offset report
    timezone: str = "UTC"


class SymbolSpecView(Model):
    instrument: str
    broker_symbol: str | None
    available: bool
    digits: int | None = None
    point: float | None = None
    contract_size: float | None = None
    volume_min: float | None = None
    volume_max: float | None = None
    volume_step: float | None = None
    tick_value: float | None = None
    currency_profit: str | None = None
    trade_allowed_by_broker: bool | None = None
    origin: str
    tick_size: float | None = None
    # tick_size x contract_size in the account currency, when derivable (2026-11-18 check)
    tick_value_contract: float | None = None
    # None: cannot be checked; False: the reported tick value contradicts the contract (> 10 %)
    tick_value_consistent: bool | None = None


class DiagnosticStep(Model):
    name: str
    ok: bool | None
    detail: str
    latency_ms: float | None = None


class GatewayDiagnostics(Model):
    ran_at: datetime
    configured: bool
    endpoint_transport: str | None
    steps: list[DiagnosticStep]
    passed: bool


class SnapshotView(Model):
    instrument: str
    bid: float
    ask: float
    quote_time: datetime
    observed_at: datetime
    source: str
    data_origin: str
    broker_server: str | None = None  # provenance (v03.4.8); None = unknown or not a broker
    broker_company: str | None = None
    account_kind: str | None = None
    account_login_masked: str | None = None


class BarView(Model):
    """One completed OHLC bar; ``time`` is the bar's open time (UTC)."""

    time: datetime
    open: float
    high: float
    low: float
    close: float
    tick_volume: float = 0.0


class MarketSourceView(Model):
    """Where prices come from. A server alone does not say it: two accounts on one server can have other spreads."""

    terminal_id: str
    broker_server: str | None = None
    account_type: str | None = None  # standard | raw_spread; None = not declared, never guessed
    account_login_masked: str | None = None


class BarsView(Model):
    """Completed bars read through the gateway (read-only, never stored).

    ``available`` is false with a ``detail`` whenever no DEMO data could be read:
    an unknown series is never shown as an empty chart.
    """

    instrument: str
    broker_symbol: str | None
    timeframe: str
    state: str
    origin: str
    available: bool
    detail: str | None
    bars: list[BarView]
    # the bar still forming (completed M1 bars since its open + the live bid); None when unknown
    forming: BarView | None = None
    source: MarketSourceView | None = None


class LiveTickView(Model):
    """One fresh quote read from the terminal at request time (read-only, never stored)."""

    instrument: str
    broker_symbol: str | None
    bid: float | None
    ask: float | None
    time: datetime | None
    age_seconds: float | None
    available: bool
    detail: str | None
    # fresh | stale | market_closed | unavailable; only ``fresh`` is a current price (services.freshness)
    freshness: str


class LiveTicksView(Model):
    state: str
    origin: str
    observed_at: datetime
    source: MarketSourceView | None = None
    ticks: list[LiveTickView]


class FreshnessView(Model):
    state: str  # fresh | stale | market_closed | unavailable
    reason: str
    detail: str
    age_seconds: float | None
    threshold_seconds: int
    session: str  # always_open | closed | open | unknown


class CryptoInstrumentView(Model):
    """A Binance Spot symbol: public market data only (no account, no balance, no order)."""

    symbol: str
    engine: str
    base_asset: str | None
    quote_asset: str | None
    status: str | None  # Binance's exchangeInfo status (TRADING, HALT, BREAK ...)
    tick_size: float | None
    step_size: float | None
    min_notional: float | None
    unknown_filters: list[str]
    bid: float | None
    ask: float | None
    quote_time: datetime | None
    freshness: FreshnessView
    last_closed_candle: datetime | None
    open_gaps: int
    origin: str


class PositionView(Model):
    position_id: str
    symbol: str
    side: str
    volume: float
    open_price: float
    open_time: datetime
    sl: float | None
    tp: float | None
    profit: float | None = None
    magic: int | None = None


class PositionsView(Model):
    state: str
    origin: str
    available: bool
    detail: str | None
    items: list[PositionView]


class DealView(Model):
    position_id: str
    symbol: str
    side: str
    volume: float
    open_price: float
    close_price: float
    open_time: datetime
    close_time: datetime
    profit: float
    reason: str | None = None


class DealsView(Model):
    state: str
    origin: str
    available: bool
    detail: str | None
    items: list[DealView]


class PaperOrderView(Model):
    id: str
    instrument: str
    side: str
    volume: float
    entry_price: float | None
    stop_loss: float | None
    take_profit: float | None
    status: str
    exit_price: float | None
    profit: float | None
    close_reason: str | None
    opened_at: datetime | None
    closed_at: datetime | None
    data_origin: str


class EquityPoint(Model):
    ts: datetime
    balance: float
    equity: float
    data_origin: str


class PaperView(Model):
    available: bool
    origin: Literal["paper"] = "paper"
    source: str | None
    initial_balance: float | None
    balance: float | None
    equity: float | None
    realized_pnl: float | None
    closed_trades: int
    open_orders: list[PaperOrderView]
    recent_closed: list[PaperOrderView]
    equity_curve: list[EquityPoint]
    updated_at: datetime | None
    note: str | None = None


# --------------------------------------------------------------------------- risk
class RiskOverview(Model):
    execution: ExecutionAuthorization
    kill_switch: KillSwitchView
    enforcement_enabled: bool | None
    limits: dict[str, Any] | None
    hard_limits: dict[str, Any]
    sizing: dict[str, Any] | None
    breakers: dict[str, Any] | None
    config_error: str | None
    daily: dict[str, Any] | None
    account_state: dict[str, Any] | None
    exposure: dict[str, Any]
    decisions_today: dict[str, int]
    recent_decisions: list[RiskEvaluationView]
    safety_events: list[EventView]
    refused_executions: int
    live_daily: dict[str, Any] | None = None  # from DEMO closed trades via the gateway
    rejection_reasons: dict[str, int] = Field(default_factory=dict)  # last 7 days


# --------------------------------------------------------------------------- overview / health
class SignalsToday(Model):
    total: int
    buy: int
    sell: int
    hold: int
    risk_rejected: int
    simulated: int = 0  # simulated runs today (not counted above)


class AgentSummary(Model):
    total: int
    enabled: int
    configured: int
    ok: int
    failing: int
    never_run: int
    # UI-1 (A7-07): enabled agents that cannot run, and agents switched off.
    unavailable: int = 0
    disabled: int = 0


class Overview(Model):
    generated_at: datetime
    system_status: str
    execution: ExecutionAuthorization
    broker: BrokerView
    agents: AgentSummary
    latest_fusion: FusionView | None
    latest_signal: SignalView | None
    signals_today: SignalsToday
    kill_switch: KillSwitchView
    risk_status: str
    paper: PaperView
    recent_activity: list[EventView]
    services: list[ComponentHealth]


class ProviderStatus(Model):
    agent_id: str
    provider: str
    enabled: bool
    configured: bool
    detail: str | None
    detail_msg: MessageRefView | None = None  # v03.4.7: code + params of ``detail``


class BuildView(Model):
    version: str
    build: str
    commit: str | None
    short_commit: str | None
    branch: str | None
    dirty: bool | None
    commit_time: datetime | None
    source: str  # git | env | unknown


class Health(Model):
    status: str
    version: str
    git_commit: str | None
    started_at: datetime
    uptime_seconds: float
    database: str
    schema_revision: str | None
    schema_head: str | None
    components: list[ComponentHealth]
    providers: list[ProviderStatus]
    execution: ExecutionAuthorization
    last_successful_analysis_at: datetime | None  # real (non-simulated) runs only
    last_ingest_at: datetime | None
    recent_errors: list[EventView]
    build: BuildView | None = None
    checkout_commit: str | None = None  # current HEAD of the checkout (may differ: restart)
    restart_required: bool | None = None
    last_simulated_analysis_at: datetime | None = None


class RuntimeView(Model):
    generated_at: datetime
    build: BuildView
    checkout_commit: str | None
    restart_required: bool | None
    started_at: datetime
    uptime_seconds: float
    database: dict[str, Any]
    gateway: dict[str, Any]
    topology: dict[str, Any]
    timezone: dict[str, Any]
    dashboard: dict[str, Any]


# --------------------------------------------------------------------------- settings
_SYMBOL = re.compile(r"^[A-Z0-9._#-]{2,20}$")


def clean_symbols(value: list[str]) -> list[str]:
    cleaned = list(dict.fromkeys(item.strip().upper() for item in value if item.strip()))
    bad = [item for item in cleaned if not _SYMBOL.match(item)]
    if bad:
        raise ValueError(f"not instrument symbols: {', '.join(bad)}")
    return cleaned


class Preferences(Model):
    theme: Literal["dark", "light"] = "dark"
    price_colors: Literal["green_up", "red_up", "colorblind"] = "green_up"
    refresh_seconds: int = Field(default=15, ge=5, le=300)
    instruments: list[str] = Field(default_factory=list, max_length=30)
    timezone: Literal["utc", "local"] = "utc"
    # dashboard language (2026-11-21): English by default, Albanian on request
    language: Literal["en", "sq"] = "en"

    @field_validator("instruments")
    @classmethod
    def _symbols(cls, value: list[str]) -> list[str]:
        return clean_symbols(value)


class PreferencesUpdate(Model):
    model_config = ConfigDict(extra="forbid")

    theme: Literal["dark", "light"] | None = None
    price_colors: Literal["green_up", "red_up", "colorblind"] | None = None
    refresh_seconds: int | None = Field(default=None, ge=5, le=300)
    instruments: list[str] | None = Field(default=None, max_length=30)
    timezone: Literal["utc", "local"] | None = None
    language: Literal["en", "sq"] | None = None

    @field_validator("instruments")
    @classmethod
    def _symbols(cls, value: list[str] | None) -> list[str] | None:
        return clean_symbols(value) if value is not None else None


class SettingsView(Model):
    preferences: Preferences
    instruments: list[str]
    agents: list[dict[str, Any]]
    schedules: dict[str, Any]
    risk: dict[str, Any] | None
    execution: ExecutionAuthorization
    refresh: dict[str, int]
    config_error: str | None
    read_only_notice: str


class IngestResult(Model):
    cycles_scanned: int
    cycles_ingested: int
    cycles_failed: int
    paper_available: bool
    paper_orders: int
    errors: list[str]


# --------------------------------------------------------------------------- operator analysis
class ProbeResultView(Model):
    agent_id: str
    available: bool | None
    detail: str
    latency_ms: float | None
    checked_at: datetime


class AnalysisPreferences(Model):
    model_config = ConfigDict(extra="forbid")

    default_agents: list[str] = Field(default_factory=list, max_length=5)
    default_timeframe: Literal["M5", "M15", "M30", "H1", "H4", "D1"] = "M15"
    default_mode: Literal["research", "offline_simulation"] = "offline_simulation"
    cost_per_call_usd: dict[str, Annotated[float, Field(ge=0, le=100)]] = Field(
        default_factory=dict
    )

    @field_validator("default_agents")
    @classmethod
    def _agents(cls, value: list[str]) -> list[str]:
        bad = [a for a in value if a not in AI_AGENTS]
        if bad:
            raise ValueError(f"not research agents: {', '.join(bad)}")
        return list(dict.fromkeys(value))

    @field_validator("cost_per_call_usd")
    @classmethod
    def _cost_keys(cls, value: dict[str, float]) -> dict[str, float]:
        bad = [k for k in value if k not in AI_AGENTS]
        if bad:
            raise ValueError(f"not research agents: {', '.join(bad)}")
        return value


class AnalysisRequestCreate(Model):
    model_config = ConfigDict(extra="forbid")

    instrument: str = Field(min_length=2, max_length=20)
    timeframe: str
    mode: str
    agents: list[str] = Field(min_length=1, max_length=5)
    # Idempotency: a repeated create with the same id returns the first request (no second run,
    # no second charge). The Idempotency-Key header does the same.
    client_request_id: str | None = Field(default=None, min_length=8, max_length=64)


class AnalysisConfirm(Model):
    model_config = ConfigDict(extra="forbid")

    confirmation_code: str = Field(min_length=4, max_length=12)
    acknowledge_costs: bool


class ModelPrice(Model):
    input_per_mtok: Annotated[float, Field(ge=0, le=1000)]
    output_per_mtok: Annotated[float, Field(ge=0, le=1000)]


class AiPricesBody(Model):
    """Operator prices per model, USD per 1M tokens (display only: they enable nothing)."""

    prices: dict[str, ModelPrice] = Field(default_factory=dict, max_length=40)

    @field_validator("prices")
    @classmethod
    def _model_names(cls, value: dict[str, ModelPrice]) -> dict[str, ModelPrice]:
        import re

        bad = [m for m in value if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,64}", m)]
        if bad:
            raise ValueError(f"not model names: {', '.join(bad)[:120]}")
        return value


class AnalysisRequestView(Model):
    id: str
    instrument: str
    timeframe: str
    mode: str
    agents: dict[str, Any]
    state: str
    paid_calls: int
    estimated_cost_usd: float | None
    cost_acknowledged: bool
    confirmation_expires_at: datetime | None
    confirmed_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: float | None
    data_source: str | None
    data_age_seconds: float | None
    run_id: str | None
    error: str | None
    progress: dict[str, Any] | None
    created_at: datetime
    provenance: dict[str, Any] | None = None


class AnalysisRequestCreated(AnalysisRequestView):
    confirmation_code: str | None = None  # shown once, for the operator to type back
    replayed: bool = False  # an earlier request with the same idempotency key was returned


class AnalysisMode(Model):
    id: str
    label: str
    paid: bool
    description: str
    available: bool
    reason: str | None


class AnalysisAgentOption(Model):
    id: str
    display_name: str
    selectable: bool
    reason: str | None


class AnalysisConfigView(Model):
    paid_enabled: bool
    modes: list[AnalysisMode]
    timeframes: list[str]
    instruments: list[str]
    agents: list[AnalysisAgentOption]
    active_request: AnalysisRequestView | None
    preferences: AnalysisPreferences
    market_data: str
    notice: str

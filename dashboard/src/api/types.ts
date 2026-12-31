// Mirrors packages/maq-api/src/maq_api/schemas.py. Change both together.
// Timestamps are ISO-8601 UTC strings; `null` always means "not known", never zero.

export type ConnectionState = "connected" | "disconnected" | "stale" | "error" | "not_configured" | "rejected";
export type ServiceState = "ok" | "degraded" | "down" | "not_configured";
export type DataOrigin = "demo" | "real" | "contest" | "paper" | "synthetic" | "fixture" | "market" | "unknown" | "unavailable";
export type AgentState = "ok" | "error" | "timeout" | "unavailable" | "disabled" | "never_run";
export type Action = "BUY" | "SELL" | "HOLD";
export type RiskOutcome = "approved" | "rejected" | "not_applicable";
export type Freshness = "fresh" | "stale" | "market_closed" | "unavailable";
/** One provider-readiness dimension. "unverified": no free check can prove it (never assumed). */
export type ReadinessState = "yes" | "no" | "unverified" | "not_checked" | "not_applicable";
export interface ReadinessDimension {
  state: ReadinessState;
  detail: string | null;
}
export type ReadinessKey = "installed" | "authenticated" | "reachable" | "model_accessible" | "enabled" | "running" | "last_real_success";

export interface ExecutionAuthorization {
  phase: string;
  mode: string;
  broker_writes_locked: boolean;
  broker_writes_permitted: boolean;
  allowed_account_kinds: string[];
  rules: string[];
  label: "DISABLED";
}

export interface KillSwitchView {
  engaged: boolean;
  mode: string | null;
  reason: string | null;
  engaged_at: string | null;
  engaged_by: string | null;
  file: string;
}

/** v03.4.7 server message code (maq_api.messages): code + params next to the unchanged English text. */
export interface MessageRef { code: string; params: Record<string, string | number | MessageRef> }

export interface ComponentHealth {
  name: string;
  state: string;
  detail: string | null;
  detail_msg?: MessageRef | null;
  latency_ms: number | null;
  checked_at: string | null;
}

export interface EventView {
  id: number;
  ts: string;
  category: string;
  severity: "info" | "warning" | "error" | "critical";
  code: string;
  message: string;
  source: string;
  details: Record<string, unknown> | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface AgentStats {
  outputs: number;
  successes: number;
  failures: number;
  /** usable answers of all calls: every failure counts */
  success_rate: number | null;
  /** scheduled runs made without the agent because it could not be called */
  left_out: number;
  /** answered, of the runs that wanted the agent (left_out included) */
  availability_rate: number | null;
  /** usable, of the answers */
  validity_rate: number | null;
  avg_latency_ms: number | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_usd: number | null;
}

export interface AgentView {
  id: string;
  display_name: string;
  role: string;
  provider: string;
  model: string;
  transport: string;
  enabled: boolean;
  configured: boolean;
  configuration_detail: string | null;
  state: AgentState;
  last_run_at: string | null;
  last_status: string | null;
  last_error: string | null;
  last_latency_ms: number | null;
  stats: AgentStats;
  availability: "available" | "unavailable" | "unknown";
  availability_detail: string | null;
  availability_checked_at: string | null;
  availability_latency_ms: number | null;
  activity: "running" | "idle" | "error";
  last_success_at: string | null;
  last_failure_at: string | null;
  last_failure: string | null;
  analysis_selectable: boolean;
  analysis_reason: string | null;
  /** temporary exclusion after repeated permanent provider errors; the reason is analysis_reason */
  paused_until: string | null;
  readiness: Partial<Record<ReadinessKey, ReadinessDimension>>;
  readiness_checked_at: string | null;
}

export interface AgentOutputView {
  id: string;
  run_id: string;
  agent_id: string;
  model: string | null;
  status: string;
  action: Action | null;
  confidence: number | null;
  regime: string | null;
  stop_loss_pips: number | null;
  take_profit_pips: number | null;
  rationale: string | null;
  error: string | null;
  latency_ms: number | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_usd: number | null;
  created_at: string;
  instrument: string | null;
  simulated: boolean;
  /** simulated_heuristic | model_self_reported (neither is a calibrated probability) */
  confidence_basis: string;
  /** the agent's own reason for its HOLD; "not_stated" without one, null for any other answer */
  hold_reason: string | null;
}

export interface AgentDetail {
  agent: AgentView;
  recent_outputs: AgentOutputView[];
}

export interface FusionView {
  id: string;
  run_id: string;
  instrument: string;
  action: Action;
  agreement_ratio: number | null;
  directional_score: number | null;
  average_confidence: number | null;
  regime_ok: boolean | null;
  regime: string | null;
  details: Record<string, unknown> | null;
  created_at: string;
  simulated: boolean;
  /** independent_providers | simulated_agents_not_independent */
  consensus_basis: string;
}

export interface RiskEvaluationView {
  id: string;
  signal_id: string;
  instrument: string;
  outcome: RiskOutcome;
  notes: { notes?: string[] } | null;
  daily_stats: Record<string, unknown> | null;
  created_at: string;
}

export interface LifecycleStage {
  stage: string;
  status: string;
  detail: string | null;
}

export interface PaperStep { key: "fusion" | "risk" | "entry" | "paper"; state: "passed" | "stopped" | "not_reached" | "waiting" | "unknown" }
/** AF21-08: the baseline PAPER result of a decision, from recorded evidence only. */
export interface PaperExecution {
  status: "EXECUTED" | "REJECTED" | "NOT_EXECUTED" | "PENDING" | "UNKNOWN"; code: string; reason: string | null;
  facts: Partial<Record<"proposed_stop_distance" | "effective_stop_distance" | "min_stop_distance" | "max_stop_distance" | "target_distance" | "reward_risk" | "min_reward_risk", number>>;
  trade_id: string | null; trade_status: string | null; ledger: "baseline_paper"; steps: PaperStep[];
}

export interface SignalView {
  id: string;
  run_id: string;
  instrument: string;
  research_action: Action;
  final_action: Action;
  confidence: number | null;
  risk_outcome: RiskOutcome;
  trading_decision: string | null;
  execution_status: string | null;
  lifecycle: { stages?: LifecycleStage[] } | null;
  warnings: { items?: string[] } | null;
  data_origin: DataOrigin;
  created_at: string;
  agents: AgentOutputView[];
  fusion: FusionView | null;
  simulated: boolean;
  paper_execution: PaperExecution | null;
  /** Always false: a risk approval is never an execution permission. */
  execution_permitted: false;
}

export interface RunSummary {
  id: string;
  source: string;
  source_ref: string | null;
  data_origin: DataOrigin;
  instrument: string;
  timeframe: string | null;
  started_at: string;
  completed_at: string | null;
  status: "completed" | "failed" | "partial";
  error: string | null;
  agents_ok: number;
  agents_failed: number;
  fusion_action: Action | null;
  final_action: Action | null;
  simulated: boolean;
  mode: string | null;
  data_source: string | null;
  data_age_seconds: number | null;
  duration_ms: number | null;
  request_id: string | null;
  /** Estimated AI spend of the run (tokens x list price per model); null for simulated runs. */
  cost_usd?: number | null;
  tokens_in?: number | null;
  tokens_out?: number | null;
}

export interface Vote {
  agent_id: string;
  status: string;
  action: Action | null;
  confidence: number | null;
  weight: number | null;
  error: string | null;
}

export interface RiskReason {
  code: string;
  title: string;
  detail: string;
}

export interface ProviderCall {
  agent: string;
  model: string;
  provider: string;
  transport: string;
  timeout_seconds: number;
  called_at: string | null;
  latency_ms: number | null;
  status: string;
  attempts: number;
  error: string | null;
  /** The UI-managed AI account (Settings → AI Providers) the call used; absent for CLI calls. */
  ai_account_id?: string | null;
}

export interface MarketProvenance {
  kind: "live_demo" | "historical_demo" | "synthetic";
  label: string;
  source: string;
  origin: string;
  freshness?: string;
  freshness_detail?: string;
  quote_time?: string | null;
  quote_age_seconds?: number | null;
  threshold_seconds?: number;
  bars?: number;
  first_bar_time?: string | null;
  last_bar_time?: string | null;
  bars_current?: boolean;
  reason?: string;
  snapshot_taken_at?: string | null;
}

export interface RunProvenance {
  mode: string;
  simulated: boolean;
  agents_kind: "real_providers" | "simulated";
  confidence_basis: string;
  consensus_basis: string;
  confirmed_at: string | null;
  cost_acknowledged: boolean;
  retries: number;
  calls: ProviderCall[];
  market_data: MarketProvenance;
  config: Record<string, string | null>;
  code: BuildView | null;
  execution: { authorized: false; broker_writes_locked: boolean; note: string };
  /** PAPER position for this run (plan step 3): opened, or why not. Absent on older runs. */
  paper_trade?: {
    opened: boolean; trade_id?: string; reason?: string; reason_code?: string;
    /** the leading plan was refused as a plan: whose plan opened instead, and what was refused before it */
    plan_fallback?: { agent: string; model: string | null; refused: RefusedPlan[] };
    plans_refused?: RefusedPlan[];
  };
  plan_source?: { agent: string | null; model: string | null; instead_of?: string };
}

export interface RefusedPlan { agent: string | null; code: string | null }

export interface RunDetail {
  run: RunSummary;
  outputs: AgentOutputView[];
  fusion: FusionView | null;
  signal: SignalView | null;
  risk: RiskEvaluationView | null;
  votes: Vote[];
  fusion_explanation: string[];
  risk_reasons: RiskReason[];
  provenance: RunProvenance | null;
  execution_permitted: false;
}

export interface AccountView {
  kind: string;
  origin: DataOrigin;
  currency: string;
  balance: number;
  equity: number;
  margin: number;
  margin_free: number;
  margin_level: number | null;
  leverage: number;
  login_masked: string | null;
  server: string | null;
  trade_allowed_by_broker: boolean;
  as_of: string | null;
  age_seconds: number | null;
}

export interface BrokerView {
  state: ConnectionState;
  configured: boolean;
  venue: string;
  detail: string | null;
  checked_at: string | null;
  last_ok_at: string | null;
  latency_ms: number | null;
  gateway_version: string | null;
  gateway_execution: string | null;
  account: AccountView | null;
  execution: "DISABLED";
  last_error_at: string | null;
  consecutive_failures: number;
  next_retry_at: string | null;
  gateway_reachable: boolean | null;
  rejected_account_kind: string | null;
  terminal_connected: boolean | null;
  terminal_ping_ms: number | null;
  terminal_build: number | null;
  terminal_company: string | null;
  endpoint_transport: string | null;
  endpoint_warning: string | null;
  /** P-02: what the gateway link protects; absent on servers before v03.4.7. */
  endpoint_security?: EndpointSecurity | null;
  available_symbols: number | null;
  server_time: ServerTime | null;
  gateway_platform: string | null;
  gateway_uptime_seconds: number | null;
  /** Is the terminal on the dashboard's active MT5 account (ADR-0018 §5)? null = no account stored. */
  managed_account?: { state: "managed" | "switching" | "not_managed"; terminal_label: string | null; active_label: string | null } | null;
  /** v03.4.8: the MT5 account transition state (one switch at a time; degraded = data held). */
  account_transition?: AccountTransitionView | null;
}

/** v03.4.8 F-01/F-03: the api's MT5 account transition state (services/account_transition.py). */
export interface AccountTransitionView {
  state: "idle" | "activating" | "reconciling" | "verifying" | "rolling_back" | "degraded";
  since: string;
  /** Why it is degraded (server text). */
  detail: string | null;
  operation: "activation" | "reconcile" | null;
  account_label: string | null;
  started_at: string | null;
  last: { operation: string; account_label: string | null; result: string; finished_at: string } | null;
}

/** The gateway's report of the trade server's UTC offset. */
export interface ServerTime {
  configured_offset_hours: number;
  offset_source: "manual" | "auto" | "auto_unverified" | "server_rule";
  detail: string | null;
  last_tick_skew_seconds: number | null;
  last_tick_symbol: string | null;
  observed_at: string | null;
  suggested_offset_hours: number | null;
  warning: string | null;
}

/** OD-66 (services/market_status): one terminal's XAUUSD market. ``entries_from`` null = not known, or nothing to wait for. */
export interface MarketStatusView {
  state: "open" | "closed" | "session_break" | "stream_unsettled" | "stale_quotes" | "unknown"; reason: string | null; detail: string | null; terminal_id: string;
  checked_at: string; holiday: boolean; published: "normal" | "closed" | "early_close" | null; closes_at: string | null; reopens_at: string | null;
  basis: "notice" | "schedule" | "expected"; entries_from: string | null; trade_allowed: boolean | null; trade_checked_at: string | null; quote_age_seconds: number | null;
}

export interface QuoteView {
  instrument: string;
  broker_symbol: string | null;
  bid: number | null;
  ask: number | null;
  spread: number | null;
  quote_time: string | null;
  observed_at: string | null;
  age_seconds: number | null;
  freshness: Freshness;
  origin: DataOrigin;
  error: string | null;
  freshness_reason: string | null;
  freshness_detail: string | null;
  threshold_seconds: number | null;
  session: "open" | "closed" | "always_open" | "unknown" | null;
  next_open_at: string | null;
  /** Gold only; null for the other instruments. */
  market_status: MarketStatusView | null;
}

export interface MarketView {
  broker_state: ConnectionState;
  stale_after_seconds: number;
  instruments: QuoteView[];
  summary: Partial<Record<Freshness, number>>;
  server_time: ServerTime | null;
  timezone: string;
}

export interface SnapshotView {
  instrument: string;
  bid: number;
  ask: number;
  quote_time: string;
  observed_at: string;
  source: string;
  data_origin: DataOrigin;
  /** Provenance (v03.4.8): the broker account the quote was read under; null = unknown or not a broker. */
  broker_server: string | null;
  broker_company: string | null;
  account_kind: string | null;
  account_login_masked: string | null;
}

/** One completed OHLC bar from the DEMO account (open time, UTC). */
export interface BarView {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  tick_volume: number;
}

/** Completed bars read through the gateway; never stored, never invented (available=false + detail). */
export interface BarsView {
  instrument: string;
  broker_symbol: string | null;
  timeframe: string;
  state: ConnectionState;
  origin: DataOrigin;
  available: boolean;
  detail: string | null;
  bars: BarView[];
  /** The bar still forming (completed M1 bars + the live bid); null when it cannot be built honestly. */
  forming?: BarView | null;
  /** Which terminal/account the bars came from; absent in older payloads. */
  source?: MarketSource | null;
}

/** The terminal and account a quote or bar series was read from. */
export interface MarketSource {
  terminal_id: string;
  broker_server: string | null;
  account_type: string | null;
  account_login_masked: string | null;
}

/** One quote read from the terminal at request time (never stored). */
export interface LiveTickView {
  instrument: string;
  broker_symbol: string | null;
  bid: number | null;
  ask: number | null;
  time: string | null;
  age_seconds: number | null;
  available: boolean;
  detail: string | null;
  /** Server verdict on the age; only "fresh" may be shown as the current price. Absent in older payloads. */
  freshness?: "fresh" | "stale" | "market_closed" | "unavailable";
}

/** Phase 3.4: a Binance Spot symbol, public market data only (no account, no order). */
export interface CryptoInstrumentView {
  symbol: string;
  engine: "binance_spot";
  base_asset: string | null;
  quote_asset: string | null;
  status: string | null;
  tick_size: number | null;
  step_size: number | null;
  min_notional: number | null;
  unknown_filters: string[];
  bid: number | null;
  ask: number | null;
  quote_time: string | null;
  freshness: { state: Freshness; reason: string; detail: string; age_seconds: number | null; threshold_seconds: number; session: string };
  last_closed_candle: string | null;
  open_gaps: number;
  origin: DataOrigin;
}

export interface CryptoHealth {
  engine: "binance_spot";
  enabled: boolean;
  gate_passed_on: string | null;
  host: string;
  state: ConnectionState;
  detail: string;
  checked_at: string | null;
  last_success_at: string | null;
  next_attempt_at: string | null;
  clock_skew_ms: number | null;
  latency_ms: number | null;
  rate_limit: { used_share: number; limit: number; budget: string; blocked_until: string | null } | null;
  deferred: string | null;
  candles_stored: number;
  invalid_rows: number;
  conflicts: number;
  gaps: Record<string, number>;
  symbols: string[];
  /** Crypto plan phase 0: the kill switches that stop the crypto engine. */
  halt?: { halted: boolean; crypto: KillSwitchState | null; global: KillSwitchState | null };
}

/** Crypto plan phase 2: the daily trend decision per coin and the three crypto PAPER ledgers. */
export type CryptoLedger = "binance_spot" | "binance_rule" | "binance_veto";

export interface CryptoStrategyView {
  strategy: string;
  enabled: boolean;
  settings: { stop_atr: number; atr_period: number; slippage: number; veto: { enabled: boolean; agents: string[]; block_at: number; halve_at: number } };
  symbols: Record<string, {
    day: string;
    decided_at: string;
    close: number;
    rules_long: string[];
    share: number;
    wants_long: boolean;
    atr: number | null;
    ledgers: Partial<Record<CryptoLedger, string>>;
    veto: { outcome?: string; against?: number; votes?: Record<string, string>; error?: string } | null;
  }>;
  ledgers: Record<CryptoLedger, {
    balance: number;
    pnl_today: number;
    open_positions: number;
    open_risk: number;
    drawdown: number;
    closed_trades: number;
    win_rate: number | null;
    realized_pnl: number;
  }>;
}

export interface KillSwitchState {
  mode: "halt_new" | "flatten";
  reason: string;
  engaged_at: string;
  engaged_by: string;
}

export interface LiveTicksView {
  state: ConnectionState;
  origin: DataOrigin;
  observed_at: string;
  ticks: LiveTickView[];
  source?: MarketSource | null;
}

export interface PositionView {
  position_id: string;
  symbol: string;
  side: string;
  volume: number;
  open_price: number;
  open_time: string;
  sl: number | null;
  tp: number | null;
  profit: number | null;
  magic: number | null;
}

export interface PositionsView {
  state: ConnectionState;
  origin: DataOrigin;
  available: boolean;
  detail: string | null;
  items: PositionView[];
}

export interface DealView {
  position_id: string;
  symbol: string;
  side: string;
  volume: number;
  open_price: number;
  close_price: number;
  open_time: string;
  close_time: string;
  profit: number;
  reason: string | null;
}

export interface DealsView {
  state: ConnectionState;
  origin: DataOrigin;
  available: boolean;
  detail: string | null;
  items: DealView[];
}

export interface PaperOrderView {
  id: string;
  instrument: string;
  side: string;
  volume: number;
  entry_price: number | null;
  stop_loss: number | null;
  take_profit: number | null;
  status: "open" | "closed";
  exit_price: number | null;
  profit: number | null;
  close_reason: string | null;
  opened_at: string | null;
  closed_at: string | null;
  data_origin: DataOrigin;
}

export interface EquityPoint {
  ts: string;
  balance: number;
  equity: number;
  data_origin: DataOrigin;
}

export interface PaperView {
  available: boolean;
  origin: "paper";
  source: string | null;
  initial_balance: number | null;
  balance: number | null;
  equity: number | null;
  realized_pnl: number | null;
  closed_trades: number;
  open_orders: PaperOrderView[];
  recent_closed: PaperOrderView[];
  equity_curve: EquityPoint[];
  updated_at: string | null;
  note: string | null;
}

export interface RiskOverview {
  execution: ExecutionAuthorization;
  kill_switch: KillSwitchView;
  enforcement_enabled: boolean | null;
  limits: Record<string, Record<string, unknown>> | null;
  hard_limits: Record<string, number>;
  sizing: Record<string, unknown> | null;
  breakers: Record<string, unknown> | null;
  config_error: string | null;
  daily: Record<string, unknown> | null;
  account_state: Record<string, unknown> | null;
  exposure: {
    available: boolean;
    origin: DataOrigin;
    detail?: string;
    open_positions?: number;
    net_lots_by_symbol?: Record<string, number>;
    max_concurrent_positions?: number | null;
  };
  decisions_today: Record<RiskOutcome, number>;
  recent_decisions: RiskEvaluationView[];
  safety_events: EventView[];
  refused_executions: number;
  live_daily: {
    trades_today: number;
    pnl_today: number;
    pnl_today_fraction: number | null;
    volume_today: number;
    daily_loss_limit: number | null;
    origin: DataOrigin;
    as_of: string | null;
    source: string;
  } | null;
  rejection_reasons: Record<string, number>;
}

export interface Overview {
  generated_at: string;
  system_status: ServiceState;
  execution: ExecutionAuthorization;
  broker: BrokerView;
  agents: {
    total: number;
    enabled: number;
    configured: number;
    ok: number;
    failing: number;
    never_run: number;
    unavailable: number;
    disabled: number;
  };
  latest_fusion: FusionView | null;
  latest_signal: SignalView | null;
  /** Real (non-simulated) runs only; `simulated` counts today's simulated runs separately. */
  signals_today: { total: number; buy: number; sell: number; hold: number; risk_rejected: number; simulated: number };
  kill_switch: KillSwitchView;
  risk_status: "enforced" | "halted" | "enforcement_off" | "unknown";
  paper: PaperView;
  recent_activity: EventView[];
  services: ComponentHealth[];
}

export interface ProviderStatus {
  agent_id: string;
  provider: string;
  enabled: boolean;
  configured: boolean;
  detail: string | null;
  detail_msg?: MessageRef | null;
}

export interface Health {
  status: ServiceState;
  version: string;
  git_commit: string | null;
  started_at: string;
  uptime_seconds: number;
  database: string;
  schema_revision: string | null;
  schema_head: string | null;
  components: ComponentHealth[];
  providers: ProviderStatus[];
  execution: ExecutionAuthorization;
  /** Real (non-simulated) runs only. */
  last_successful_analysis_at: string | null;
  last_ingest_at: string | null;
  recent_errors: EventView[];
  build: BuildView | null;
  checkout_commit: string | null;
  restart_required: boolean | null;
  last_simulated_analysis_at: string | null;
}

export interface BuildView {
  version: string;
  build: string;
  commit: string | null;
  short_commit: string | null;
  branch: string | null;
  dirty: boolean | null;
  commit_time: string | null;
  source: "git" | "env" | "unknown";
}

export interface TopologyNode {
  role: "mt5_terminal" | "gateway" | "backend" | "dashboard";
  label: string;
  platform: string | null;
  address?: string | null;
  location: string | null;
  reachable?: boolean | null;
}

export interface Topology {
  kind: "single_host" | "split" | "backend_only" | "unknown";
  detected: string;
  override: string | null;
  backend_platform: string;
  gateway_platform: string | null;
  gateway_link: string | null;
  gateway_transport: string | null;
  nodes: TopologyNode[];
  warnings: string[];
}

export interface RuntimeView {
  generated_at: string;
  build: BuildView;
  checkout_commit: string | null;
  restart_required: boolean | null;
  started_at: string;
  uptime_seconds: number;
  database: { backend: string; revision: string | null; head: string | null };
  gateway: {
    configured: boolean;
    state: string;
    version: string | null;
    platform: string | null;
    uptime_seconds: number | null;
    execution: string | null;
    last_ok_at: string | null;
  };
  topology: Topology;
  timezone: { api: string; note: string; trade_server: ServerTime | null };
  dashboard: { served_by_api: boolean };
}

export interface Preferences {
  theme: "dark" | "light";
  price_colors: "green_up" | "red_up" | "colorblind";
  refresh_seconds: number;
  instruments: string[];
  timezone: "utc" | "local";
  /** Dashboard language; English by default. */
  language?: "en" | "sq";
}

export interface SettingsView {
  preferences: Preferences;
  instruments: string[];
  agents: Array<Record<string, unknown>>;
  schedules: Record<string, unknown>;
  risk: Record<string, unknown> | null;
  execution: ExecutionAuthorization;
  refresh: Record<string, number>;
  config_error: string | null;
  read_only_notice: string;
}

export interface IngestResult {
  cycles_scanned: number;
  cycles_ingested: number;
  cycles_failed: number;
  paper_available: boolean;
  paper_orders: number;
  errors: string[];
}

export interface EngineEvents {
  available: boolean;
  source: string;
  items: Array<{
    seq: number;
    event_id: string;
    ts: string;
    kind: string;
    cycle_id: string | null;
    hash: string;
    payload: Record<string, unknown>;
  }>;
}

export interface SignalFilters {
  instrument?: string;
  timeframe?: string;
  agent?: string;
  outcome?: Action | "";
  risk?: RiskOutcome | "";
  kind?: "real" | "simulated" | "";
  date_from?: string;
  date_to?: string;
  limit?: number;
  offset?: number;
}

export interface SymbolSpecView {
  instrument: string;
  broker_symbol: string | null;
  available: boolean;
  digits: number | null;
  point: number | null;
  contract_size: number | null;
  volume_min: number | null;
  volume_max: number | null;
  volume_step: number | null;
  tick_value: number | null;
  currency_profit: string | null;
  trade_allowed_by_broker: boolean | null;
  origin: DataOrigin;
  tick_size?: number | null;
  /** tick_size x contract_size in the account currency, when it can be derived. */
  tick_value_contract?: number | null;
  /** false: the reported tick value contradicts the contract (> 10 %); null: not checkable. */
  tick_value_consistent?: boolean | null;
}

export interface DiagnosticStep {
  name: string;
  ok: boolean | null;
  detail: string;
  latency_ms: number | null;
}

export interface GatewayDiagnostics {
  ran_at: string;
  configured: boolean;
  endpoint_transport: string | null;
  steps: DiagnosticStep[];
  passed: boolean;
}

export interface ProbeResult {
  agent_id: string;
  available: boolean | null;
  detail: string;
  latency_ms: number | null;
  checked_at: string;
}

export type AnalysisMode = "research" | "offline_simulation";
export type AnalysisState =
  | "awaiting_confirmation"
  | "queued"
  | "running"
  | "completed"
  | "partial"
  | "failed"
  | "discarded"
  | "expired"
  | "interrupted";

export interface AnalysisPreferences {
  default_agents: string[];
  default_timeframe: string;
  default_mode: AnalysisMode;
  cost_per_call_usd: Record<string, number>;
}

export interface AnalysisRequestView {
  id: string;
  instrument: string;
  timeframe: string;
  mode: AnalysisMode;
  agents: { ids?: string[] };
  state: AnalysisState;
  paid_calls: number;
  estimated_cost_usd: number | null;
  cost_acknowledged: boolean;
  confirmation_expires_at: string | null;
  confirmed_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  data_source: string | null;
  data_age_seconds: number | null;
  run_id: string | null;
  error: string | null;
  progress: { agents?: Record<string, string> } | null;
  created_at: string;
  provenance: {
    simulated?: boolean;
    agents?: Array<{
      agent: string;
      provider: string;
      timeout_seconds: number;
      ai_account_id?: string | null;
    }>;
    market_data?: MarketProvenance;
    calls?: ProviderCall[];
  } | null;
}

export interface AnalysisRequestCreated extends AnalysisRequestView {
  confirmation_code: string | null;
  /** True when an earlier request with the same idempotency key was returned (nothing started). */
  replayed: boolean;
}

export interface RunFilters {
  instrument?: string;
  status?: string;
  timeframe?: string;
  source?: "cycle_file" | "operator" | "fixture" | "";
  kind?: "real" | "simulated" | "";
  date_from?: string;
  date_to?: string;
  limit?: number;
  offset?: number;
}

export interface AnalysisConfigView {
  paid_enabled: boolean;
  modes: Array<{ id: AnalysisMode; label: string; paid: boolean; description: string; available: boolean; reason: string | null }>;
  timeframes: string[];
  instruments: string[];
  agents: Array<{ id: string; display_name: string; selectable: boolean; reason: string | null }>;
  active_request: AnalysisRequestView | null;
  preferences: AnalysisPreferences;
  market_data: string;
  notice: string;
}

// ---------------------------------------------------------------- Settings → AI Providers (ADR-0018)
export type AiProviderId = "claude" | "gpt" | "gemini" | "deepseek" | "nvidia";

export interface AiProviderInfo {
  id: AiProviderId;
  label: string;
  vendor: string;
  default_model: string | null;
  key_hint: string;
}

export interface PaidSwitch {
  enabled: boolean;
  updated_at: string | null;
  updated_by: string | null;
}

export interface AiProvidersView {
  providers: AiProviderInfo[];
  /** Server switch (MAQ_API_ENABLE_PAID_ANALYSIS): the ceiling. */
  paid_analysis_allowed: boolean;
  /** Panel switch (ADR-0018 Amendment 2). */
  paid_analysis_switch: PaidSwitch;
  /** Both on: real AI analysis can be requested (each run still needs its confirmation). */
  paid_analysis_enabled: boolean;
  notice: string;
}

export interface AiAccountTestView {
  state: "yes" | "no" | "unverified";
  detail: string | null;
  latency_ms: number | null;
  models: string[];
  at: string | null;
}

/** Write-only key: only the last four characters and a fingerprint are ever served. */
export interface AiAccountView {
  id: string;
  provider: AiProviderId;
  provider_label: string;
  name: string;
  auth_method: "api_key" | "cli_subscription";
  billing_mode: "api_metered" | "subscription";
  enabled: boolean;
  default_model: string | null;
  timeout_seconds: number;
  daily_call_limit: number;
  calls_today: number;
  key: { hint: string | null; fingerprint: string; created_at: string | null } | null;
  status: string | null;
  status_detail: string | null;
  last_checked_at: string | null;
  last_success_at: string | null;
  last_test: AiAccountTestView | null;
  /** the latest real analysis call: what a free test cannot show */
  last_call: { status: string; error: string | null; at: string } | null;
  version: number;
  updated_at: string | null;
}

export interface AiAccountsView {
  accounts: AiAccountView[];
  /** End of this session's reauth window (ADR-0018 Amendment 1); in the past or null = none. */
  reauth_expires_at: string | null;
  reauth_window_seconds: number;
}

/** Password + authenticator code; both left out inside the session's reauth window. */
export interface Reauth {
  password?: string;
  code?: string;
}

export interface AiAccountSettings {
  name?: string;
  default_model?: string | null;
  timeout_seconds?: number;
  daily_call_limit?: number;
  enabled?: boolean;
  /** Needed only to enable an NVIDIA account; recorded in the audit log. */
  usage_basis?: "subscription" | "evaluation";
  data_handling_confirmed?: boolean;
}

// ---------------------------------------------------------------- Settings → MT5 accounts (ADR-0018 §5)
/** Write-only password; the login is only ever served masked. At most one account is active. */
export interface Mt5AccountView {
  id: string;
  label: string;
  server: string;
  login_masked: string | null;
  is_active: boolean;
  password: { fingerprint: string; created_at: string | null; mode?: "master" | "investor" } | null;
  /** Multi-terminal: the terminal this account is bound to (null: none). */
  terminal?: string | null;
  status: "untested" | "connected" | "failed" | "rejected";
  status_detail: string | null;
  account_kind: string | null;
  /** The operator's declaration (MT5 does not report it); null: not declared. */
  account_type?: "standard" | "raw_spread" | null;
  last_checked_at: string | null;
  last_success_at: string | null;
  version: number;
  updated_at: string | null;
  /** v03.4.8 F-04: the server is on the DEMO server allowlist (otherwise it can never be activated). */
  server_allowed?: boolean;
}

export interface Mt5AccountsView {
  accounts: Mt5AccountView[];
  /** The gateway admin route is configured (MAQ_GATEWAY_ADMIN_TOKEN_FILE). */
  gateway_admin: boolean;
  /** v03.4.8 F-04: the exact DEMO trade servers accounts may be stored for (MAQ_MT5_DEMO_SERVERS). */
  demo_servers?: string[];
  /** v03.4.8 F-01/F-03: the account transition state. */
  transition?: AccountTransitionView;
  reauth_expires_at: string | null;
  reauth_window_seconds: number;
  notice: string;
}

/** Short text for the management state of the terminal's account, or null when nothing to say. */
export function managementNote(broker: { managed_account?: BrokerView["managed_account"] } | null | undefined): string | null {
  const m = broker?.managed_account;
  if (!m || m.state === "managed") return null;
  return m.state === "switching" ? "switching account" : "not managed";
}

// ---------------------------------------------------------------- PAPER positions from AI signals (plan step 3)
export interface SignalPaperTradeView {
  id: string;
  run_id: string | null;
  instrument: string;
  side: "BUY" | "SELL";
  volume: number;
  entry_price: number;
  stop_loss: number;
  take_profit: number | null;
  risk_money: number | null;
  confidence: number | null;
  opened_at: string;
  expires_at: string;
  status: "open" | "closed";
  exit_price: number | null;
  closed_at: string | null;
  close_reason: "take_profit" | "stop_loss" | "expired" | "opposite_signal" | null;
  /** Realized for closed positions, unrealized (last price) for open ones. */
  profit: number | null;
  last_price: number | null;
  /** How the volume was sized (2026-11-18 check); empty for positions sized before it. */
  sizing?: {
    contract_size: number | null; tick_size: number | null; tick_value_reported: number | null;
    tick_value_used: number | null; loss_at_stop: number | null; risk_pct: number | null; account_currency: string | null;
    tick_value_source?: string | null; spread_at_entry?: number | null; atr_at_entry?: number | null;
    proposed_sl_distance?: number | null; minimum_sl_distance?: number | null;
    /** F17-B3: the stop distance used after the swing rule, and the rule's record. */
    used_sl_distance?: number | null;
    structure_stop?: { adjusted: boolean; level: { price: number; time: string | null } | null; required_distance?: number; note?: string } | null;
    /** Price beyond the SL/TP when the close was seen (positive = worse). */
    exit_slippage?: number | null;
  };
}

export interface SignalPaperView {
  data_origin: "paper";
  /** Phase 3.5: which PAPER ledger ("mt5" or the crypto "binance_spot"). */
  engine?: "mt5" | "binance_spot";
  currency?: string | null;
  initial_balance: number;
  balance: number;
  realized_pnl: number;
  closed_trades: number;
  win_rate: number | null;
  by_reason: Record<string, number>;
  open: SignalPaperTradeView[];
  recent_closed: SignalPaperTradeView[];
  /** Left out of every statistic (e.g. sized before the tick-value check). */
  excluded?: SignalPaperTradeView[];
  /** Balance after each close, then "now" with the open positions (equity). */
  equity_curve?: { ts: string; balance: number; equity: number }[];
  /** One per closed position, for chart markers. */
  equity_marks?: { ts: string; profit: number; reason: string | null; instrument: string; side: string; balance_after?: number }[];
  /** F17-B1: the PAPER ledger the risk guards decide on (manual DEMO trades never enter it). */
  risk?: SignalPaperRisk;
  notice: string;
}

export interface SignalPaperRisk {
  source: string;
  day: string;
  balance: number;
  start_balance: number;
  pnl_today: number;
  pnl_today_fraction: number | null;
  trades_today: number;
  volume_today: number;
  open_positions: number;
  open_risk: number;
  open_risk_fraction: number | null;
  peak_balance: number;
  drawdown: number;
}

// ---------------------------------------------------------------- symbol diagnostics (read-only)
export interface SymbolDiagnosticsView {
  instrument: string;
  symbol: string;
  fields: Record<string, number | string | null>;
  move: number;
  bid: number;
  ask: number;
  calc: { side: "BUY" | "SELL"; volume: number; price_open: number; price_close: number; profit: number | null; implied_tick_value: number | null; error: string | null }[];
  account_currency: string | null;
  tick_value_contract: number | null;
  tick_value_mt5_calc: number | null;
  matches: Record<string, boolean | null>;
  verdict: string;
  note: string;
}

// ---------------------------------------------------------------- scheduled real analysis (ADR-0018 A3)
export interface AnalysisScheduleConfig {
  enabled: boolean;
  interval_minutes: number;
  instruments: string[];
  timeframe: string;
  agents: string[];
  max_runs_per_day: number;
  enabled_by?: string | null;
  enabled_at?: string | null;
  updated_at?: string | null;
}

export interface AnalysisScheduleView {
  /** Crypto plan phase 0: "mt5" (the original schedule) or "binance_spot". */
  profile?: "mt5" | "binance_spot";
  label?: string;
  /** The instruments this profile may schedule (its own market only). */
  instruments?: string[] | null;
  /** Instruments of the other market stored before the split: dropped, never run. */
  dropped_instruments?: string[];
  config: AnalysisScheduleConfig;
  state: { next_run_at?: string | null; last_run_at?: string | null; last_result?: string | null; last_checked_at?: string | null; queue?: string[] };
  runs_today: number;
  paid_analysis_enabled: boolean;
  limits: { min_interval: number; max_interval: number; max_runs_cap: number; max_per_hour?: number; reachable_per_day?: number };
  /** What bounds each research agent's scheduled runs a day (server rule: analysis_schedule.quota_problems). */
  agent_quotas?: Record<string, ScheduleAgentQuota>;
  /** The stored configuration checked with that rule (empty: every chosen agent can carry the daily maximum). */
  quota_problems?: Record<string, { code: string; message: string }>;
  /** Agent -> the daily maximum the other schedule profile keeps on the same account (counted in the check). */
  shared_runs?: Record<string, number>;
}

export interface ScheduleAgentQuota {
  account: boolean;
  daily_call_limit: number | null;
  calls_today: number | null;
  model: string | null;
  daily_budget_usd: number | null;
  /** Mean cost of one real call in the last 7 days (USD); null from too few priced calls. */
  per_call_usd: number | null;
  priced_calls: number;
}

/** Estimated AI spend: tokens reported by each provider x a list price per model (USD). */
export interface AiCostPrice { input_per_mtok: number; output_per_mtok: number; source: "default" | "operator" }
export interface AiCostTotals {
  usd: number; calls: number; analyses: number; unpriced_calls: number;
  /** P-03 (v03.4.7): calls without reported usage (cost unknown) and whether usd covers every call. */
  unknown_cost_calls?: number; complete?: boolean;
}
export interface AiCostSummary {
  currency: "USD";
  basis: string;
  prices_as_of: string;
  totals: Record<"today" | "last_7_days" | "last_30_days" | "all_time", AiCostTotals>;
  by_model: Array<{ agent_id: string; model: string; calls: number; tokens_in: number; tokens_out: number; usd: number; priced: boolean; price: AiCostPrice | null }>;
  by_day: Array<{ day: string; usd: number; calls: number }>;
  latest: Array<{ run_id: string; instrument: string; timeframe: string | null; started_at: string; usd: number | null; tokens_in: number | null; tokens_out: number | null; agents: Record<string, number | null> }>;
  prices: Array<{ model: string; input_per_mtok: number; output_per_mtok: number; source: "default" | "operator"; used: boolean }>;
  unpriced_models: string[];
}

/** Strategy Factory SF-1: declarative strategy versions (research only) and spread profiles. */
export interface FactoryVersionSummary {
  version_id: string;
  strategy_id: string;
  version: string;
  status: string;
  engine: string;
  instrument: string;
  timeframe: string;
  type: string;
  backtest_ready: boolean;
  blockers: string[];
  open_conventions: number;
  /** null when evidence of several broker servers exists: see evidence_needed_by_server (IC-2a). */
  evidence_needed?: number | null;
  evidence_needed_by_server?: Record<string, number>;
  ready_servers?: string[];
  /** false: registered by a newer build in a format this build cannot read (never a page crash) */
  readable?: boolean;
}
export interface FactoryBundled extends Partial<FactoryVersionSummary> { file: string; valid: boolean; registered?: boolean; error?: string }
export interface FactoryRegistered extends FactoryVersionSummary { registered_at: string; registered_by: string | null; source_file: string | null }
export interface FactoryStrategies { versions: FactoryRegistered[]; bundled: FactoryBundled[] }
export interface FactoryCondition { op: "gt" | "lt" | "ge" | "le" | "between"; left: string; right?: number | string | { factor: number; of: string } | null; low?: number | null; high?: number | null; bounds?: "inclusive" | "exclusive" | null }
export interface FactoryConvention { id: string; topic: string; question: string; options: string[]; proposal: string | null; affects: string[]; status: "unresolved" | "resolved"; decision: string | null; requires?: string[] | null }
export interface FactorySpec {
  strategy_id: string; version: string; status: string; engine: string; instrument: string; timeframe: string; type: string; description: string;
  indicators: Record<string, { kind: string; period: number; source: string; exclude_current: boolean }>;
  entries: Array<{ side: "buy" | "sell"; all: FactoryCondition[] }>;
  exits: { atr: string; stop_loss_atr: number; take_profit_atr: number | null; max_bars: number | null; trailing: string };
  risk: { risk_per_trade: number; max_positions: number; max_trades_per_day: number | null; max_daily_loss: number | null; cooldown_bars: number };
  execution: { closed_bars_only: boolean; entry: string; buy: { entry: string; exit: string }; sell: { entry: string; exit: string }; intrabar_conflict: string };
  costs: Record<string, string>;
  optimisation: string;
  conventions: FactoryConvention[];
}
/** IC-2a: the evidence status of one broker server (never merged with another server's). */
export interface FactoryServerStatus {
  satisfied: Record<string, { trial: number; kind: string; verdict: string; at: string }>;
  open: string[];
  timezone: { status: string; rule?: string | null; trial?: number };
  backtest_ready: boolean;
  evidence_rows: number;
}
export interface FactoryVersionDetail extends FactoryRegistered {
  spec: FactorySpec;
  evidence?: Array<{ trial: number; kind: string; verdict: string; dataset: string | null; server?: string | null; at: string }>;
  satisfied?: Record<string, { trial: number; kind: string; verdict: string; at: string }>;
  server?: string | null;
  by_server?: Record<string, FactoryServerStatus>;
}
export interface SpreadStats { n: number; median: number; p75: number; p95: number; max: number }
export interface FactoryCostProfile {
  instrument: string; source: string; unit: string; window_start: string | null; window_end: string | null;
  rows_read: number; repeated_ticks: number; invalid: number; samples: number; days: number; weekdays: number[];
  representative: boolean; overall: SpreadStats | null; by_hour: Record<string, SpreadStats>; days_window: number;
  /** v03.4.8 (F-02): the profile is of ONE broker server; quotes of unknown provenance or other servers are excluded. */
  server: string | null; server_basis: 'requested' | 'active account' | 'observed gateway account' | null; provenance: string;
  excluded: { unknown_provenance: number; other_servers: number };
}
/** `server` is null for a profile stored before v03.4.8 (unknown provenance). */
export interface FactoryStoredProfile { id: string; instrument: string; window_start: string; window_end: string; samples: number; representative: boolean; median: number | null; created_at: string; created_by: string | null; server: string | null }

// ---------------------------------------------------------------- Strategy Factory research (v03.4)
export type GateKey = "G1_expectancy" | "G2_benchmark" | "G3_drawdown" | "G4_dsr" | "G5_trades";
export interface ResearchDailyPoint extends Array<string | number> { 0: string; 1: number; 2: number }
export interface ResearchSeries {
  daily: ResearchDailyPoint[];
  monthly_net: Record<string, number>;
  costs: { spread: number; slippage: number; swap: number; commission: number };
}
export interface ResearchGateRow {
  scenario: string;
  slippage: number;
  verdict: string | null;
  gates: Record<GateKey, boolean>;
  values: {
    expectancy: number | null; net: number | null; benchmark_p95: number | null; max_drawdown: number | null;
    trades: number | null; dsr_recorded: number | null; dsr_corrected: number | null; benchmark_median?: number | null;
  };
}
export interface ResearchBacktest {
  row: number; version_id: string; strategy_id: string | null; version: string | null; verdict: string;
  created_at: string; server: string | null; trial_sha256: string | null; runs: number; gate_runs: number;
  dsr_basis: string | null; corrected_dsr_n: number | null; corrected_dsr_max: number | null;
  corrected_verdict: string | null; gate_matrix: ResearchGateRow[];
  series: Array<{ scenario: string; slippage: number; in_sample: ResearchSeries | null; out_of_sample: ResearchSeries | null }>;
  split: { bars: number; is_end: number; oos_end: number; first_utc?: string; holdout_from_utc?: string } | null;
  campaign?: string | null; candidate?: number | null; snapshot_sha256?: string | null; recorded_verdict?: string | null;
}
export interface ResearchArtifact {
  row: number; kind: string; version_id: string; bound_trial_row: number | null; label: string | null;
  verified_digests: number | null; created_at: string;
  gate_runs: Array<{
    scenario: string; slippage: number; in_sample: Record<string, number> | null; out_of_sample: Record<string, number> | null;
    oos_summary: Record<string, number | null>;
  }>;
}
export interface ResearchVersionStatus {
  version_id: string; strategy_id: string; version: string; status: string; source: "bundled" | "generated";
  /** v03.4.5 (read-only): market of the version and the campaign a generated version came from (null: bundled). */
  instrument?: string; timeframe?: string; campaign?: string | null;
  readiness: { label: "BACKTEST READY" | "NOT READY"; by_server: Record<string, boolean> };
  outcome: { label: string; trial_row: number | null };
  eligibility: { eligible: false; label: "NOT ELIGIBLE"; reason: string };
  /** v03.5.0: the lifecycle state (factory/lifecycle.py; derived from the evidence + recorded transitions). */
  lifecycle?: LifecycleState;
}
export interface ResearchCampaign {
  name: string; program: string; server: string; created_at: string; preregistration_sha256: string; model: string | null;
  template_version_id: string; prior_runs_at_creation: number | null;
  /** v03.4.1: the pre-registered AI-research policy (null = pre-registered before v03.4.1) and the one applied. */
  ai_research: "excluded" | "eligible_only" | null;
  ai_research_effective: "excluded" | "eligible_only";
  /** v03.4.2: the generator contract each call used and the recorded change, if any. */
  generator?: {
    calls: Array<{ reservation: number; version: string; structured_output: boolean }>;
    change: { from: string[]; to: string; reason: string; at: string } | null;
  };
  budget: { calls_used: number; max_calls: number; usd_spent: number; max_usd: number; candidates_accepted: number;
            max_candidates: number; pending_reservations: number[]; frozen: boolean };
  /** v03.4.9: the pre-registered research model (read-only; created with the host command). */
  research_model?: ResearchModelView;
  candidates: { accepted: number; refused: number };
  lifecycle: Record<string, number>;
  snapshot: {
    sha256: string; taken_at: string; engine_commit: string; dsr_basis_n: number; historical_trial_count: number;
    planned_trial_count: number; candidates: number; ranking_criteria: string; dataset_sha256: string;
    cost_profile_sha256: string | null; broker: { server: string; account_type: string };
    research_sources?: {
      ai_research: "excluded" | "eligible_only"; dataset_statistics: string[]; exploratory_trials: string[];
      ai_research_refs: string[]; generation_contexts: Array<{ generation_run: number; context_sha256: string | null; refs: number }>;
    } | null;
  } | null;
  results: {
    label: "NO QUALIFIED CANDIDATES" | "QUALIFIED CANDIDATES"; dsr_basis_n: number; snapshot_sha256: string; bundle_sha256: string;
    verdicts: Record<string, number>; not_evaluated: number; recorded_at: string; ranking_criteria: string;
    ranking: Array<{ rank: number; candidate_id: number; strategy_id: string; verdict: string; trial_row: number; key: number[] }>;
    results: Array<{ candidate_id: number; strategy_id: string; status: string; verdict: string | null; reason?: string; trial_row?: number }>;
  } | null;
}
export interface ResearchModelView {
  model: string | null; effort: string | null; profile: boolean; effective_effort: string | null;
  api_default_effort: string | null; transport: string; max_output_tokens: number | null; max_usd: number | null;
  max_calls: number | null; max_candidates: number | null;
  budget_override: { max_usd: number; max_output_tokens: number; reason: string } | null;
  pricing: { input_per_mtok: number; output_per_mtok: number; source: string; verified_on: string } | null;
  requires_30_day_retention: boolean | null;
  calls: Array<{ reservation: number; request_sha256: string | null; estimate_usd: number; cost_usd: number | null;
                 outcome: string; response_model: string | null; model_mismatch: boolean;
                 thinking_tokens: number | null; output_tokens: number | null }>;
}
export interface ResearchCandidate {
  id: number; campaign_id: number; status: "accepted" | "refused"; strategy_id: string | null; family: string | null;
  lifecycle: string | null; version_id: string | null; evidence: Record<string, string>;
  context_sha256?: string | null; regime_assumptions?: string[] | null; known_limitations?: string[] | null;
  generator_version?: string | null;
  hypothesis: string | null; evidence_refs: string[] | null; model: string | null; spec_sha256: string | null;
  problems: string[]; created_at: string;
}
export interface ResearchOverview {
  versions: ResearchVersionStatus[];
  backtests: ResearchBacktest[];
  artifacts: ResearchArtifact[];
  campaigns: ResearchCampaign[];
  candidates: ResearchCandidate[];
  activity: Array<{ at: string; what: string; ref: string; hash: string | null }>;
  cost_profiles: Array<{
    row: number; server: string | null; account_type: string | null; verdict: string; representativeness: string | null;
    profile_sha256: string | null; overall: Record<string, number> | null; markup: Record<string, unknown> | null; created_at: string;
  }>;
  /** Per program; ``backtest_runs`` is the program FAMILY's count (the same N for every member). */
  accounting: Array<{ program: string; backtest_trials: number; backtest_runs: number; family?: string }>;
  /** v03.5.0: the overview counters, each from its record (family N counted once; campaigns as recorded rows). */
  counters?: FactoryCounters;
  /** v03.4.4 (R-6): recorded in-sample market-research snapshots, newest first; identity re-verified on read. */
  market_research?: MarketResearchSnapshot[];
  /** v03.4.3: ``attested`` lists rows accepted through a row-specific signed-zero attestation. */
  chain: { rows: number; ok: boolean; first_bad: number | null; head: string | null; attested?: number[] };
}

/** v03.4.4: a ``techi-market-research/1`` snapshot (descriptive in-sample statistics; sections are open maps). */
export interface MarketResearchSnapshot {
  row: number;
  row_hash: string;
  sha256: string | null;
  verified: boolean;
  created_at: string;
  recorded_by: string | null;
  format: string | null;
  window: string | null;
  source: {
    dataset_sha256: string; instrument: string | null; timeframe: string | null; server: string; rule: string;
    is_first_bar_utc: string; is_last_bar_utc: string; oos_from_utc: string; holdout_from_utc: string; is_bars: number;
    complete_days: number; warmup_bars: number; gate_scenarios: string[]; slippage_scenarios: number[];
    cost_profile: { row: number; row_hash: string; profile_sha256: string | null; label: string; provenance: string };
    trial_rows: Array<{ row: number; row_hash: string }>;
  } | null;
  sections: Record<string, Record<string, unknown>> | null;
  limitations: string[] | null;
}

// ---------------------------------------------------------------- Strategy Router (P4)
/** P4: the single-MT5 Strategy Router (GET /router). A record only: nothing here can execute. */
export type RouterMode = "disabled" | "paper_shadow" | "demo_manual" | "demo_auto";
export type RouterCheckState = "pass" | "fail" | "unknown";
export interface RouterCheck { id: string; label: string; state: RouterCheckState; detail: string; detail_msg?: MessageRef | null }
export interface RouterAssignment {
  mode: RouterMode;
  /** false: never recorded (the default, disabled). */
  explicit: boolean;
  id: number | null;
  gateway_id: string;
  requested_by: string | null;
  reason: string | null;
  created_at: string | null;
}
export interface RouterStrategy {
  version_id: string;
  strategy_id: string;
  version_label: string;
  status: string;
  engine: string;
  instrument: string;
  timeframe: string;
  assignment: RouterAssignment;
  qualification: { qualified: boolean; checks: RouterCheck[] };
  compatibility: {
    state: "compatible" | "incompatible" | "unknown";
    compatible: boolean;
    gateway_server: string | null;
    evidence_servers: string[];
    ready_servers: string[];
    checks: RouterCheck[];
  };
  /** Reason codes per non-disabled mode (empty: nothing blocks it). */
  blocked: Record<Exclude<RouterMode, "disabled">, string[]>;
}
export interface RouterStatus {
  generated_at: string;
  gateway: {
    id: string;
    configured: boolean;
    connection: string;
    checked_at: string | null;
    account_server: string | null;
    account_server_source: "terminal" | "broker_account" | null;
    account_kind: string | null;
    terminal_server: string | null;
    active_account_server: string | null;
    active_account_since: string | null;
    server_mismatch: boolean;
    /** R-1 (v03.4.7): the terminal identity counts only from a live (connected, recent) snapshot. */
    terminal_live?: boolean;
    terminal_reason?: string | null;
    terminal_reason_msg?: MessageRef | null;
    /** the server of a snapshot that is not live (unconfirmed) */
    last_terminal_server?: string | null;
  };
  locks: {
    broker_writes_locked: boolean;
    manual_demo_writes_enabled: boolean;
    auto_demo_writes_enabled: boolean;
    paper_shadow_enabled: boolean;
    kill_switch_engaged: boolean;
    kill_switch_reason: string | null;
    activation_available: boolean;
    activation_blocked_reason: string | null;
  };
  modes: RouterMode[];
  strategies: RouterStrategy[];
  history: Array<RouterAssignment & { version_id: string }>;
  recent_refusals: Array<{ id: number; at: string; version_id: string | null; mode: RouterMode | null; reasons: string[] }>;
  notice: string;
  reauth_expires_at: string | null;
  reauth_window_seconds: number;
}
export interface RouterAssignmentOutcome {
  accepted: boolean;
  created: boolean;
  mode: RouterMode;
  version_id: string;
  gateway_id: string;
  reasons: Array<{ code: string; message: string }>;
  assignment: RouterAssignment;
  audit_event_id: number | null;
}

export interface EndpointSecurity {
  transport: string;
  encryption: "tls" | "wireguard" | "none" | "loopback" | "unknown";
  certificate_check: "ca_bundle" | "system_trust" | null;
  certificate_verified: boolean | null;
}

// ------------------------------------------------------------------ v03.5 research laboratory
export interface LabModel {
  id: string; provider: string; display_name: string; effort_levels: string[]; default_effort: string;
  max_output_tokens: number; input_per_mtok: number; output_per_mtok: number; pricing_source: string;
  verified_on: string; requires_30_day_retention: boolean; transport: string; default: boolean;
  /** v03.9.5-rc2: the output-token budget per effort (registry policy, thinking included) */
  output_tokens_by_effort?: Record<string, number>;
}
export interface LabTemplate {
  version_id: string; strategy_id: string; version: string; instrument: string; timeframe: string; family: string;
  family_members: string[]; ready_servers: string[]; account_type: string | null; generator_supported: boolean;
}
export interface LabSnapshot {
  sha256: string; row: number; format: string | null; template_version_id: string; dataset_sha256: string | null;
  server: string | null; timeframe: string | null; derived: boolean; window: string | null; usable_by_lab: boolean;
}
export interface LabSpreadStats { minutes?: number; p50?: number; p95?: number; p99?: number; max?: number; mean?: number; covered_days?: number }
export interface StandardCostView {
  format: "techi-cost-profile/1"; kind: string; server: string; account_type: string | null; template_version_id: string; verified: boolean;
  spread: {
    profile_sha256: string | null; base_profile_sha256: string | null; tick_file_sha256: string | null; markup_spread_adjust: number | null;
    overall: LabSpreadStats | null; hours: Record<string, LabSpreadStats> | null; windows: Record<string, LabSpreadStats & { window_minutes?: number }> | null;
    row: number; row_hash: string; verdict: string; representativeness: string | null; status: string; source: string;
  };
  commission: { round_turn_usd: number | null; status: string; row: number | null; source: string | null };
  swap: Record<string, string | number | null> | null;
  unverified_assumptions: string[];
}
export interface RawAssumption { id: string; status: "verified" | "unverified"; statement: string; source: string }
export interface RawCostDocument {
  format: "techi-cost-profile/2"; kind: string; instrument: string; server: string; account_type: string; template_version_id: string; label: string;
  spread: { profile_sha256: string; tick_file_sha256: string | null; derived_from_row: number; standard_profile_sha256: string | null;
            standard_markup_spread_adjust: number; status: string; scenarios: Array<{ name: string; rule: string }> };
  commission: { per_lot_per_side_usd: number; round_turn_usd: number; currency: string; source: string; status: string; note: string };
  slippage: { scenarios_price_units: number[]; status: string };
  swap: Record<string, string | number | null> & { status: string };
  rollover: { daily_break: Record<string, unknown> | null; timezone_rule: string | null; triple_swap_day: string | number | null;
              pre_break_minutes: number; post_open_minutes: number; status: string };
  session_costs: { by_server_hour: Record<string, LabSpreadStats> | null; windows: Record<string, LabSpreadStats & { window_minutes?: number }> | null; status: string };
  contract: Record<string, string | number | null> & { status: string };
  assumptions: RawAssumption[];
  unverified_assumptions: string[];
  historical_raw_execution_costs: string;
}
export interface RawRecorded {
  row: number; row_hash: string; sha256: string | null; format: string | null; kind: string | null; server: string | null;
  account_type: string | null; unverified_assumptions: string[] | null; intact: boolean; created_at: string; operator: string | null;
}
export interface LabOptions {
  format: string; generator: string; models: LabModel[]; efforts: string[]; templates: LabTemplate[]; snapshots: LabSnapshot[];
  cost_profiles: { standard: StandardCostView[]; raw_recorded: RawRecorded[]; default: "standard" };
  limits: { max_candidates: number; max_calls: number; default_max_usd: number; default_max_output_tokens: number;
            absolute_max_usd: number; absolute_max_output_tokens: number; objective_max_chars: number };
  paid_generation: { from_ui: false; host_command: string };
  family_dsr: Record<string, string[]>;
  scheduled_research: { key: string; enabled: false; released: false; can_run: false; stored: unknown; note: string };
}
export interface CostModelsView {
  standard: StandardCostView[]; raw_recorded: RawRecorded[]; default: "standard"; record_command: string;
  raw_candidates: Array<{ template_version_id: string; server: string; available: boolean; reason?: string; sha256?: string;
                          recorded?: boolean; document?: RawCostDocument }>;
}
export interface LabForm {
  name: string; template_version_id: string; server: string; research_snapshot_sha256: string; model: string;
  effort?: string | null; objective?: string | null; cost_profile: "standard" | "raw"; raw_cost_model_sha256?: string | null;
  acknowledge_unverified?: boolean; max_candidates: number; max_calls: number; max_usd: number; max_output_tokens: number;
  override_reason?: string | null;
}
export interface LabPreview {
  format: string; campaign: string; preregistration: Record<string, unknown>; preregistration_sha256: string;
  request_sha256: string; request_bytes: number; request_canonical: string; generator_version: string; model: string;
  effort: string | null; transport: string; candidates_this_call: number | null;
  cost: { first_call_worst_case_usd: number; later_call_bound_usd: number; calls_worst_case_usd: number; budget_usd: number;
          campaign_worst_case_usd: number; basis: string };
  dsr: { n_now: number; planned_runs_max: number; n_max: number; method: string; note: string };
  budget_approval: { approve_usd: number; override: { max_usd: number; max_output_tokens: number; reason: string } | null;
                     default_caps: { max_usd: number; max_output_tokens: number }; absolute_ceilings: { max_usd: number; max_output_tokens: number } };
  cost_profile: { kind: string; unverified_assumptions: string[]; verified: boolean };
  paid_generation: { from_ui: false; host_command: string };
  sent: false;
}
export interface LabCreated {
  campaign: string; id: number; preregistration_sha256: string; request_sha256: string; approved_budget_usd: number;
  prior_runs_at_creation: number; paid_generation: { from_ui: false; host_command: string };
}
// ------------------------------------------------------------------------------------------ v03.5.0 lifecycle
export type LifecycleState =
  | "draft" | "registered" | "backtested" | "qualification_failed" | "qualification_passed" | "holdout_pending"
  | "holdout_validated" | "experimental_paper" | "qualified_paper_eligible" | "paper_active" | "paper_paused"
  | "paper_completed" | "demo_eligible" | "disabled" | "archived";
export type LifecycleAction =
  | "request_holdout" | "start_experimental_paper" | "mark_paper_eligible" | "start_paper" | "pause_paper"
  | "resume_paper" | "complete_paper" | "mark_demo_eligible" | "disable" | "enable" | "archive" | "restore";
export interface FactoryCounters {
  versions: number; chain_rows: number; backtest_trials: number; evidence_rows: number; campaigns: number;
  campaign_names: string[]; dsr_n: number; qualified: number; failed: number; archived: number; drafts: number;
  dsr_families: Array<{ family: string; members: string[]; backtest_trials: number; backtest_runs: number; next_campaign_basis: number }>;
}
export interface LifecycleView {
  version_id: string; state: LifecycleState; source: "evidence" | "recorded";
  derived: { state: LifecycleState; basis: string; basis_msg?: MessageRef | null; trial_rows: number[]; passing_trial: number | null;
             campaign: string | null; results_event: number | null };
  /** ``approval``: v03.5.1, recorded only through an approved operator approval (``allowed``: it may be requested). */
  actions: Array<{ action: LifecycleAction; to: LifecycleState | null; allowed: boolean; blocked: string | null; blocked_msg?: MessageRef | null; approval?: boolean }>;
  events: Array<{ id: number; action: string; from: LifecycleState; to: LifecycleState; reason: string; actor: string | null;
                  audit_event_id: number | null; at: string; row_hash: string }>;
  holdout: Array<{ kind: "claimed" | "completed"; outcome: string | null; synthetic: boolean; at: string }>;
  paper: { started_at: string | null; active_weeks: number; closed_trades: number | null; trades_source: string;
           min_weeks: number; min_closed_trades: number; met: boolean };
  assignments: Array<Record<string, unknown>>;
  runtime: boolean;
}
export interface ManagerRow {
  version_id: string; strategy_id: string; version: string; program: string; program_family: string; family: string | null;
  campaign: string | null; instrument: string; timeframe: string; engine: string; source: "bundled" | "generated";
  registered_at: string; state: LifecycleState; state_source: "evidence" | "recorded"; archived: boolean; trials: number;
  verdict: string | null; trial_row: number | null; dsr_max: number | null;
  /** C1/C2 (OD-45): the research result, computed on read; never a lifecycle transition */
  research?: StrategyResearchResult | null;
}
export interface StrategyResearchResult {
  stage: string | null; next_blocked_by: string | null; development: string | null; robustness: string | null;
  preregistered: Array<{ hypothesis: string; metric: string; direction: string; size: number; value: number | null; result: string; evidence_id?: string }>;
  evidence: number; campaigns: string[]; qualification: string | null;
  lineage: { campaign: string; parent: string | null; hypothesis: string | null; lessons: number; factory_campaign: string | null } | null;
  /** C3: the PAPER relationship (exploratory research replay, EA experimental / qualified PAPER portfolios) */
  paper?: { exploratory: { key: string; status: string; released: boolean } | null;
    ea: Array<{ portfolio: string; kind: string | null; mode: string; status: string }>;
    exploratory_eligible: boolean; ea_compatible: { compatible: boolean; reason: string | null } };
}
export interface DraftRow {
  id: string; strategy_id: string; version: string; spec_sha256: string; source_version_id: string | null;
  source_draft_id: string | null; note: string; created_by: string | null; created_at: string; state: "draft"; registered: boolean;
}
export interface DeletionEligibility { eligible: boolean; reasons: string[]; reasons_msg?: MessageRef[] }
export interface DraftDetail extends DraftRow { spec: Record<string, unknown>; deletion: DeletionEligibility }
export interface ManagerList {
  view: "active" | "archived" | "all"; versions: ManagerRow[]; total: number; archived: number;
  facets: { state: string[]; family: string[]; timeframe: string[]; campaign: string[]; verdict: string[] };
  drafts: DraftRow[]; reauth_expires_at: string | null;
}
export interface ManagerFilters { view?: "active" | "archived"; q?: string; state?: string; family?: string; timeframe?: string; campaign?: string; verdict?: string }
export interface CompareVersion {
  version_id: string; strategy_id: string; version: string; instrument: string; timeframe: string; state: LifecycleState;
  indicators: string[]; entries: number; exits: Record<string, unknown> | null; risk: Record<string, unknown> | null; trials: number;
  latest: null | { row: number; verdict: string; campaign: string | null; gate_runs: number; gates_passed: Record<string, number>;
                   net_min: number | null; net_max: number | null; trades_min: number | null; max_drawdown_max: number | null;
                   expectancy_min: number | null; dsr_corrected_max: number | null; dsr_n: number | null };
}
export interface ManagerVersionDetail extends FactoryVersionDetail {
  family: string | null; campaign: string | null; lifecycle: LifecycleView; backtests: ResearchBacktest[];
}
export interface LifecycleRefusal { error: string; detail: string; detail_msg?: MessageRef | null }
// ---------------------------------------------------------------- v03.5.1 strategy promotion + operator approvals
export type ApprovalAction = "mark_paper_eligible" | "mark_demo_eligible" | "evaluate_holdout"; // the last: decision OD-P1
export type PromotionStepKey =
  | "qualification" | "approval_holdout" | "holdout" | "approval_paper" | "qualified_paper_eligible" | "paper_active" | "paper_requirement"
  | "paper_completed" | "approval_demo" | "demo_eligible" | "execution";
export type PromotionStepStatus = "met" | "pending" | "missing" | "failed" | "blocked" | "locked";
export interface PromotionStep { key: PromotionStepKey; status: PromotionStepStatus; detail: string; detail_msg?: MessageRef | null }
/** The operator's decisions OD-P1..OD-P4 in force (maq_api.factory.promotion_decisions), recorded with every approval. */
export interface PromotionDecisions {
  holdout_needs_approval: boolean; holdout_timeframes: string[]; holdout_min_trades: number;
  self_approval: "allowed" | "forbidden" | "forbidden_if_multiple_operators";
}
export interface ApprovalPolicy {
  self_approval: "allowed" | "forbidden"; operators: number | null; synthetic_seam: boolean;
  rule?: PromotionDecisions["self_approval"]; decisions?: PromotionDecisions;
}
export interface HoldoutDatasetView {
  dataset_id: string; instrument: string; timeframe: string; server: string; window: { start: string; end: string };
  data_sha256: string; bytes: number; rows: number; synthetic: boolean; provenance: Record<string, unknown> | null;
  registered_by: string | null; audit_event_id: number | null; registered_at: string;
}
export interface ApprovalRequest {
  id: number; version_id: string; strategy_id: string | null; version: string | null; action: ApprovalAction;
  from: LifecycleState; to: LifecycleState; reason: string; requested_by: string | null; requested_at: string;
  evidence: Record<string, unknown>; evidence_sha256: string; policy: ApprovalPolicy; audit_event_id: number | null;
  status: "pending" | "approved" | "rejected";
  decision: null | { id: number; decision: "approved" | "rejected"; reason: string; decided_by: string | null; decided_at: string;
                     self_approval: boolean; policy: ApprovalPolicy; lifecycle_event_id: number | null; audit_event_id: number | null };
}
export interface ApprovalList { approvals: ApprovalRequest[]; policy: ApprovalPolicy; reauth_expires_at: string | null }
export interface PromotionChain {
  version_id: string; state: LifecycleState; steps: PromotionStep[]; next: PromotionStepKey | null;
  holdout: { status: "unused" | "claimed" | "validated" | "failed" | "error"; synthetic: boolean | null; claimed_at: string | null;
             completed_at: string | null; verdict: string | null; dataset: HoldoutDatasetView | null };
  paper: LifecycleView["paper"];
  locks: { broker_writes_locked: boolean; manual_demo_writes_enabled: boolean; auto_demo_writes_enabled: boolean };
  policy: ApprovalPolicy; approvals: ApprovalRequest[]; decisions?: PromotionDecisions;
}
// ---------------------------------------------------------------- Trading Control Center (v03.5.0, TECHI EA)
export type EaKind = "experimental_paper" | "qualified_paper" | "demo";
export type EaTradingMode = "STRATEGY_ONLY" | "HYBRID";
export type EaAction = "start" | "pause" | "resume" | "stop" | "emergency_stop";
export type EaControlState = "not_started" | "running" | "paused" | "stopped" | "emergency_stopped" | "revoked" | "expired";
export interface EaEffects { new_entries: "allowed" | "blocked"; positions: "managed" | "managed_until_closed" | "closed_now" }
export interface EaRisk {
  policy_version: string; risk_per_trade: number; max_positions: number; max_trades_per_day: number;
  max_daily_loss: number; max_drawdown: number; cooldown_bars: number; max_margin_usage: number; leverage_cap: number;
}
export interface EaSessions { rule: string; before_break_minutes: number; after_open_minutes: number; weekend_close_buffer_minutes: number }
export interface EaCosts { profile_id: string | null; commission_per_lot_round_turn: number; slippage_points: number; spread_gate: { rule: string; max_points?: number } }
export interface EaAssignment {
  id: number; status: "active" | "withdrawn"; mode: EaKind; trading_mode: EaTradingMode; version_id: string;
  strategy_id: string | null; version_label: string | null; timeframe: string | null; symbol: string;
  risk: EaRisk; sessions: EaSessions; costs: EaCosts; manifest_hours: number; valid_until: string | null;
  qualification: string; counts_as_qualification: boolean; requested_by: string | null; reason: string; created_at: string;
  details?: { risk_loosened_vs_version?: Record<string, { version: number; assigned: number }>; risk_increase_confirmed?: { default: number; assigned: number } | null; [key: string]: unknown };
}
export interface EaEvent {
  id: number; action: string; outcome: "recorded" | "delivered" | "failed" | "refused"; seq: number | null; digest: string | null;
  file_id: string | null; assignment_id: number | null; valid_until: string | null; requested_by: string | null; reason: string;
  created_at: string; details: Record<string, unknown>;
}
export interface EaPosition { ticket: string; side: "buy" | "sell"; volume: number; entry_price: number; sl: number; tp: number; opened_at: string; bars_held: number; unrealized: number }
export interface EaStatus {
  format: string; portfolio_id: string; ea_version?: string; ea_build?: string; heartbeat_at: string; terminal_connected?: boolean;
  state: string;
  manifest?: { manifest_id?: string; seq?: number; digest?: string; accepted_at?: string; refusal?: string | null } | null;
  last_command?: { command_id?: string; seq?: number; action?: string; applied_at?: string; refusal?: string | null } | null;
  market?: { symbol?: string; bid?: number; ask?: number; quote_time?: string; stale?: boolean } | null;
  last_bar?: { timeframe?: string; open_time?: string; evaluated_at?: string } | null;
  last_signal?: { bar_open_time?: string; side?: string; reasons?: string[] } | null;
  last_risk_decision?: { at?: string; decision?: string; code?: string; volume?: number; detail?: string } | null;
  ledger?: {
    initial_capital?: number; balance?: number; equity?: number; realized_pnl?: number; unrealized_pnl?: number; daily_pnl?: number;
    max_drawdown?: number; open_positions?: EaPosition[]; closed_trades?: number; last_trade_seq?: number;
  } | null;
  errors?: string[];
}
export interface EaTelemetry {
  health: "ok" | "stale" | "unreadable" | "no_telemetry"; heartbeat_age_seconds?: number | null; received_at?: string;
  status: EaStatus | null; status_error?: string | null;
}
export interface EaPortfolio {
  id: string; name: string; kind: EaKind; initial_capital: number; currency: string; virtual: true;
  created_by: string | null; created_at: string; archived_at: string | null; assignment: EaAssignment | null;
  control: { state: EaControlState; manifest: EaEvent | null; last_action: EaEvent | null; effects: EaEffects | null };
  ea: EaTelemetry; ledger: { closed_trades: number; realized_pnl: number };
}
export interface EaPortfolioDetail extends EaPortfolio { assignments: EaAssignment[]; events: EaEvent[] }
export interface EaVersion {
  version_id: string; strategy_id: string; version_label: string; instrument: string; timeframe: string; status: string;
  readable: boolean; lifecycle_state: string; allowed: Record<EaKind, boolean>;
}
export interface EaOverview {
  environment: "production" | "lab" | "test";
  locks: { broker_writes_locked: boolean; manual_demo_writes_enabled: boolean; auto_demo_writes_enabled: boolean;
    demo_available: boolean; demo_blocked_reason: string | null; real_available: false };
  gateway: {
    configured: boolean; connection: ConnectionState; checked_at: string | null; detail: string | null;
    account: { broker_server: string | null; broker_company: string | null; account_kind: string | null; account_login_masked: string | null } | null;
    terminal_live: boolean; terminal_problem: string | null;
    ea_bridge: { configured: boolean; writable: boolean; last_run_at: string | null; last_ok_at: string | null; last_error: string | null;
      bridge: { files_dir_configured: boolean; key: "missing" | "invalid" | "configured"; writes: "available" | "refused"; refusal: string | null } | null };
  };
  kinds: EaKind[]; trading_modes: EaTradingMode[]; actions: EaAction[]; effects: Record<string, EaEffects>;
  heartbeat_stale_seconds: number; portfolios: EaPortfolio[]; versions: EaVersion[];
  reauth_expires_at: string | null; reauth_window_seconds: number; reauth_actions: EaAction[]; generated_at: string;
}
export interface EaTrade {
  trade_seq: number; ticket: string; side: "buy" | "sell"; volume: number; entry_price: number; entry_time: string;
  exit_price: number; exit_time: string; exit_reason: string; gross: number; commission: number; swap: number;
  slippage_cost: number; net: number; balance_after: number; manifest_id: string; version_id: string; bar_open_time: string;
}
export interface EaEquity {
  portfolio_id: string; currency: string; initial_capital: number; basis: string;
  points: Array<{ t: string; balance: number; drawdown: number; kind: string; trade_seq?: number }>;
  max_drawdown: number; current_drawdown: number;
  live: { t: string; equity: number; balance: number | null; unrealized_pnl: number | null } | null;
}
export interface EaControlOutcome { action: string; delivered: boolean; event: EaEvent; effects: EaEffects; gateway: { status: number; error?: string; code?: string; detail?: string } | null }
// ---------------------------------------------------------------- v03.5.0 AI Models / AI Profiles / history
export type AiSlot = "gpt" | "claude" | "gemini" | "deepseek";

export interface AiModelCapabilities {
  structured_output: boolean | null;
  reasoning_effort_levels: string[];
  thinking_mode: string;
  max_input_tokens: number | null;
  max_output_tokens: number | null;
}

export interface AiModelPricing {
  currency: "USD";
  input_per_mtok: number;
  output_per_mtok: number;
  cache_read_per_mtok: number | null;
  cache_write_per_mtok: number | null;
  source: string | null;
  verified_on: string | null;
  verified: boolean;
}

/** The registry entry document (techi-ai-model/1) as it is saved. */
export interface AiModelEntry {
  format?: "techi-ai-model/1";
  provider: AiSlot;
  model_id: string;
  display_name: string;
  aliases: string[];
  enabled: boolean;
  capabilities: AiModelCapabilities;
  request: { timeout_seconds: number | null; max_retries: number };
  pricing: AiModelPricing | null;
  budgets: { daily_usd: number | null; monthly_usd: number | null };
  roles: string[];
  research_capable: boolean;
  notes: string;
}

export interface AiBudgetPeriod {
  limit_usd: number | null;
  spent_usd: number;
  calls: number;
  unpriced_calls: number;
  reached: boolean;
}

export interface AiModelTestResult {
  kind: "free" | "paid";
  state: "yes" | "no" | "unverified";
  detail: string;
  prompt_sent: boolean;
  cost_usd?: number;
  latency_ms?: number | null;
  authenticated?: { state: string; detail: string };
  reachable?: { state: string; detail: string };
  model_accessible?: { state: string; detail: string };
  at?: string;
}

export interface AiModelView extends AiModelEntry {
  key: string;
  version: number | null;
  updated_at: string | null;
  effective_price: { input_per_mtok: number; output_per_mtok: number; source: string } | null;
  budget: { daily: AiBudgetPeriod; monthly: AiBudgetPeriod };
  account_default: boolean;
  retry_note: string | null;
  last_test: AiModelTestResult | null;
}

export interface AiResearchOption {
  key: string;
  model_id: string;
  display_name: string;
  provider: string;
  pricing: AiModelPricing;
  review_state: string;
  preregistrable: boolean;
}

export interface AiModelsView {
  models: AiModelView[];
  providers: AiSlot[];
  roles: string[];
  effort_levels: string[];
  thinking_modes: string[];
  max_retries_bound: number;
  retry_policy: string;
  research_options: AiResearchOption[];
  reauth_expires_at: string | null;
  reauth_window_seconds: number;
}

export interface AiResearchExport {
  exportable: boolean;
  issues: string[];
  yaml: string | null;
}

export type ConfigVersionStatus = "pending" | "active" | "superseded" | "published" | "discarded";

export interface ConfigVersionView {
  kind: string;
  key: string;
  version: number;
  status: ConfigVersionStatus;
  sha256: string;
  parent_version: number | null;
  note: string | null;
  created_at: string | null;
  created_by: string | null;
  decided_at: string | null;
  decided_by: string | null;
  content?: Record<string, unknown>;
}

export interface ConfigDocumentSummary {
  key: string;
  versions: number;
  latest_version: number;
  active_version: number | null;
  pending_versions: number[];
  updated_at: string | null;
}

export interface ConfigKindsView {
  kinds: Array<{ kind: string; mode: "single" | "library"; label: string; documents: ConfigDocumentSummary[] }>;
  reauth_expires_at: string | null;
  reauth_window_seconds: number;
}

export interface ConfigHistoryView {
  kind: string;
  key: string;
  mode: "single" | "library";
  versions: ConfigVersionView[];
}

export interface ConfigDiffChange {
  path: string;
  op: "added" | "removed" | "changed";
  old: unknown;
  new: unknown;
  lines?: string[];
}

export interface ConfigDiffView {
  kind: string;
  key: string;
  from: ConfigVersionView;
  to: ConfigVersionView;
  changes: ConfigDiffChange[];
}

export interface AiPromptRef { key: string; version: number }

export interface AiSlotSettings {
  enabled: boolean;
  role: "research_analyst";
  model: string; // "account_default" or a registry key
  prompt: "builtin" | AiPromptRef;
}

export interface AiThresholds { strong_buy: number; buy: number; sell: number; strong_sell: number }

export interface AiFusionOverrides {
  weights: Partial<Record<AiSlot, number>> | null;
  min_agreeing_agents: number | null;
  thresholds: AiThresholds | null;
  regime_min_agreement_ratio: number | null;
}

export interface AiProfileContent {
  format?: "techi-ai-profile/1";
  name: string;
  style: "imported" | "scalping" | "intraday" | "swing" | "custom";
  description: string;
  slots: Record<AiSlot, AiSlotSettings>;
  fusion: AiFusionOverrides | null;
  scheduler: { schedule_profile: "mt5" | "binance_spot" | null; mode: string | null; settings: Record<string, string | number | boolean | null> };
  context: { expiration_minutes: number | null };
}

export interface AiPromptVersionView extends ConfigVersionView {
  origin: string | null;
  chars: number;
  text: string | null;
}

export interface AiProfilesView {
  live: {
    key: string;
    version: number | null;
    name: string;
    style: string;
    sha256: string;
    selection_version: number | null;
    slots: Record<string, { enabled: boolean; model: string; prompt_ref: AiPromptRef | null }>;
    fusion_patch: Record<string, unknown> | null;
    is_default: boolean;
    scheduler: Record<string, unknown>;
    context_expiration_minutes: number | null;
  };
  selection: ConfigVersionView | null;
  profiles: Array<ConfigDocumentSummary & { latest: Omit<ConfigVersionView, "content"> & { content: AiProfileContent }; live_version: number | null }>;
  prompts: Array<ConfigDocumentSummary & { versions_list: AiPromptVersionView[] }>;
  slots: AiSlot[];
  floors: { min_agreeing_agents: number; regime_min_agreement_ratio: number };
  not_editable: string[];
  account_models: Partial<Record<AiSlot, string | null>>;
  models: Array<{ key: string; provider: string; model_id: string; display_name: string; enabled: boolean; roles: string[] }>;
  fusion_file: { weights: Record<string, number>; thresholds: AiThresholds & Record<string, number>; min_agreeing_agents: number; regime_min_agreement_ratio: number } | null;
  reauth_expires_at: string | null;
  reauth_window_seconds: number;
}
// --------------------------------------------------------------------------- v03.5.0 scheduler modes
export type SchedulerMode = "FIXED_INTERVAL" | "EVENT_DRIVEN" | "ADAPTIVE_HYBRID";

export interface ControlState {
  scheduler: {
    mode: SchedulerMode;
    dry_run: boolean;
    master_switch: boolean;
    last_actual_run_at: string | null;
    status: "off" | "halted" | "worker_off" | "paid_off" | "dry_run" | "waiting" | "overdue" | "recent";
  };
  paid_execution_enabled: boolean;
  kill_switch_engaged: boolean;
  ea_bridge_status: "inert" | "unverified" | "waiting" | "stale" | "ready";
  mt5_login_masked: string | null;
  release: string | null;
  build: string;
  commit: string | null;
}
export type ContextState = "ACTIONABLE" | "WATCH" | "HOLD";
export type RiskStatus = "risk_not_evaluated" | "risk_passed" | "risk_rejected";

export interface SchedulerSettings {
  mode: SchedulerMode;
  dry_run: boolean;
  entry_timeframe: string;
  context_timeframes: string[];
  periodic_context_minutes: number;
  cooldown_minutes: number;
  dedup_minutes: number;
  max_cycles_per_hour: number;
  retry_budget: number;
  trigger_events: string[];
  atr_expansion_factor: number;
  spread_wide_multiple: number;
  breakout_lookback: number;
  context_enabled: boolean;
  context_ttl_minutes: number;
}

export interface SchedulerProfile {
  name: string;
  label: string;
  settings: Partial<SchedulerSettings>;
  notes: string[];
  active: boolean;
}

export interface SchedulerAccountQuota {
  agent: string;
  account: string;
  used: number;
  limit: number;
  reserved_for_schedule: number;
  left: number;
  left_for_manual: number;
  selected: boolean;
}

export interface SchedulerQuota {
  runs_today: number;
  max_runs_per_day: number;
  planned_runs: number;
  starts_last_hour: number;
  max_cycles_per_hour: number;
  cooldown_minutes: number;
  cooldown_until: string | null;
  retry_budget: number;
  accounts: SchedulerAccountQuota[];
  scope: Record<string, string>;
}

export interface SchedulerNextAction {
  code: string;
  at: string | null;
  [key: string]: unknown;
}

export interface SchedulerEvent {
  id: number;
  kind: string;
  symbol: string;
  timeframe: string | null;
  direction: string | null;
  at: string | null;
  bar_time: string | null;
  detail: Record<string, unknown> | null;
  decision: string | null;
  mode: string;
}

export interface AiContextBody {
  format: "techi-ai-context/1";
  context_id: string;
  symbol: string;
  analysis_id: string;
  regime: string;
  trend: string;
  momentum: string;
  volatility: string;
  preferred_direction: "buy" | "sell" | "none";
  allowed_directions: Array<"buy" | "sell">;
  state: ContextState;
  confidence: number;
  market_data_at: string | null;
  analysed_at: string;
  expires_at: string;
  invalidation: { price_above: number | null; price_below: number | null };
}

export interface AiContextView {
  context_id: string;
  symbol: string;
  state: ContextState;
  body: AiContextBody;
  details: {
    hold_reasons: string[];
    risk_status: RiskStatus;
    conditional_setup: string[];
    agent_hold_themes: Record<string, number>;
    provenance: { verified: boolean; problems: string[] };
    ttl_minutes: number;
    units_check: string | null;
  } | null;
  delivery: { sent: boolean; detail: string; seq: number | null; at: string } | null;
  expires_at: string | null;
  analysed_at: string | null;
  expired: boolean;
  executable: boolean;
  created_at: string | null;
  request_id: string;
}

export interface SchedulerDecision {
  at: string;
  code: string;
  detail: string;
  trigger: { kind: string | null; timeframe: string | null; direction: string | null; version_id: string | null; key: string | null } | null;
}

export interface SchedulerView {
  now: string;
  settings: SchedulerSettings;
  stored: boolean;
  updated_by: string | null;
  updated_at: string | null;
  applied_profile: string | null;
  modes: SchedulerMode[];
  defaults: SchedulerSettings;
  profiles: SchedulerProfile[];
  event_kinds: string[];
  trigger_kinds: string[];
  scan_timeframes: string[];
  limits: Record<string, number>;
  schedule: { enabled: boolean; interval_minutes: number; instruments: string[]; timeframe: string; agents: string[]; max_runs_per_day: number };
  fixed_state: { next_run_at: string | null; last_run_at: string | null; last_result: string | null; last_checked_at: string | null };
  state: {
    mode_since: string | null;
    last_decision: SchedulerDecision | null;
    pending: Record<string, unknown> | null;
    last_periodic_at: string | null;
    scan: Record<string, { scanned_at: string | null; session: string | null; last_bar: Record<string, string> | null; features: Record<string, Record<string, unknown>> | null; spread_wide: boolean | null }>;
  };
  quota: SchedulerQuota;
  next_actions: SchedulerNextAction[];
  events: SchedulerEvent[];
  event_counts_24h: Record<string, number>;
  contexts: { latest: AiContextView[]; recent: AiContextView[]; counts_24h: Record<string, number>; sender_configured: boolean };
  paid_analysis_enabled: boolean;
  scheduled_requests_today: number;
  reauth_expires_at: string | null;
  reauth_window_seconds: number;
}

export interface HoldAnalytics {
  window: { days: number; since: string; until: string; instrument: string | null; runs: number; truncated: boolean };
  fused: { total: number; /** runs with a fused decision: the base of hold_pct */ decided: number; hold: number; hold_pct: number | null; by_reason: Record<string, number> };
  agents: Array<{ agent: string; ok: number; failed: number; buy: number; sell: number; hold: number; hold_pct: number | null;
    confidence_hold: number | null; confidence_directional: number | null; latency_p50_s: number | null; latency_p90_s: number | null }>;
  risk: Record<RiskStatus, number>;
  paper: Record<string, number>;
  timing: { samples: number; after_close_p50_s: number | null; after_close_p90_s: number | null; over_5_min: number };
  hold_themes: { hold_outputs: number; themes: Record<string, number> };
}

export type SchedulerChanges = Partial<SchedulerSettings> & { apply_profile?: string };

export type BackupStatus = "SUCCESS" | "RUNNING" | "FAILED" | "STALE" | "NEVER_RUN" | "UNKNOWN";
export type CleanupStatus = "SUCCESS" | "NOTHING_TO_DELETE" | "FAILED" | "SKIPPED" | "RUNNING" | "NEVER_RUN" | "UNKNOWN";

export interface BackupAttempt {
  status: BackupStatus;
  attempted_at: string | null;
  succeeded_at: string | null;
  duration_seconds: number | null;
  size_bytes: number | null;
  integrity: "VERIFIED" | "FAILED" | null;
  encrypted: boolean | null;
  reason: string | null;
}

export type HostLevel = "ok" | "warn" | "crit";
export interface HostHealthView {
  configured: boolean;
  available: boolean;
  stale: boolean;
  generated_at: string | null;
  age_seconds: number | null;
  status: HostLevel | null;
  checks: Array<{ name: string; status: HostLevel; detail: string }>;
}

export interface BackupView {
  backup: BackupAttempt;
  cleanup: {
    status: CleanupStatus;
    attempted_at: string | null;
    succeeded_at: string | null;
    removed_sets: number | null;
    reclaimed_bytes: number | null;
    reason: string | null;
  };
  backup_type: "FULL_APPLICATION" | null;
  location: "LOCAL" | null;
  capacity_bytes: number | null;
  used_bytes: number | null;
  retained_sets: number | null;
  next_at: string | null;
  history: BackupAttempt[];
  retention_days: number;
  minimum_verified_sets: number;
  freshness_hours: number;
}

// A7 AI diagnostics (read only; services/ai_diagnostics.py)
export interface DiagOutcome {
  trades: number;
  wins: number;
  win_rate: number | null;
  avg_r: number | null;
  total_r: number | null;
  profit: number;
  profit_factor: number | null;
  sample_ok: boolean;
}
export interface DiagAgent {
  agent_id: string;
  models: string[];
  trades_seen: number;
  aligned: number;
  opposed: number;
  hold: number;
  failed: number;
  directional_hit_rate: number | null;
  aligned_win_rate: number | null;
  aligned_avg_r: number | null;
  aligned_total_r: number | null;
  opposed_trades_lost: number;
  confidence_on_wins: number | null;
  confidence_on_losses: number | null;
  sample_ok: boolean;
}
export interface DiagActivity {
  agent_id: string;
  outputs: number;
  ok_rate: number | null;
  buy: number;
  sell: number;
  hold: number;
  avg_confidence: number | null;
  median_latency_ms: number | null;
  /** null: no call has a known cost */
  cost_usd: number | null;
}
export interface DiagMix { runs: number; buy: number; sell: number; hold: number; hold_share: number | null }
export interface DiagPair {
  agents: string[];
  runs_both_answered: number;
  both_directional: number;
  same_side: number;
  agreement_rate: number | null;
}
export type DecisionPeriod = "day" | "week" | "month" | "all";
/** 95 % interval in which one session is one observation; null limits = too few sessions. */
export interface DecisionInterval { estimate: number | null; ci_low: number | null; ci_high: number | null; n: number; sessions: number }
export interface DecisionFigures {
  asked: number; answers: number; sessions: number; buy: number; sell: number; hold: number;
  valid_share: DecisionInterval; call_share: DecisionInterval;
  /** ``paper_r``: of the fused decision only. One trade has one result, whoever voted for it */
  paper_trades: number; paper_r: DecisionInterval | null;
  avg_confidence: number | null; cost_usd: number | null;
  /** of the calls themselves; null for the fused decision. ``left_out`` and the availability are not known for one version of an agent */
  failed: number | null; left_out: number | null; availability_rate: number | null; validity_rate: number | null;
  latency_p50_ms: number | null; latency_p95_ms: number | null;
}
/** model, prompt and request of an agent, or fusion, epoch and request of the fused decision */
export interface DecisionVersion extends DecisionFigures { first: string; last: string; model?: string; prompt?: string; request?: string; fusion?: string; epoch?: string }
export interface DecisionSubject extends DecisionFigures { subject: string; versions_seen: number; versions: DecisionVersion[] }
export interface DecisionHistoryRow { from: string; subjects: Array<{ subject: string; answers: number; calls: number; trades: number; total_r: number | null }> }
export interface DecisionStatisticsView {
  schema: string; instrument: string; as_of: string; session: string; runs: number; changes_anything: boolean;
  price_after_a_call: { available: boolean; code: string };
  periods: Record<DecisionPeriod, { from: string; subjects: DecisionSubject[] }>;
  history: Record<Exclude<DecisionPeriod, "all">, DecisionHistoryRow[]>;
}
// The recorded OD-07 measurement (GET /ai-diagnostics/scorecard): the file the scheduled host run wrote. The page shows these figures and computes none.
export type ScorecardAgent = "claude" | "deepseek" | "gemini" | "gpt" | "nvidia";
export type ScorecardSubject = ScorecardAgent | "fusion";
export type ScorecardPeriodName = "day" | "week" | "month";
/** An interval of the scorecard counts sessions, not cases. Not ``available``: too little to say anything, its numbers may be absent. Under 20 sessions there is no range. */
export interface ScorecardInterval { available: boolean; estimate?: number | null; ci_low?: number | null; ci_high?: number | null; sessions?: number; reason?: string }
/** One version as the runs recorded it. ``context``: the request epoch; ``fusion`` / ``epoch`` only for the fused decision. */
export interface ScorecardVersion {
  version: string; first: string; last: string; answers: number; came_back: number; changed: string[];
  model?: string | null; prompt?: string | null; context?: string | null; context_fields?: string | null; fusion?: string | null; epoch?: string | null;
}
export interface ScorecardSkill {
  verdict: string; since?: string | null; sessions?: number; /** 1 or -1: at the boundary of a conclusion */ strength?: number | null;
  answers?: number; with_probability?: number; measured?: number; /** [on the side of the stated probability, all calls] */ calls_on_the_stated_side?: [number, number];
  distinct_values?: number; rose?: number; brier?: number; brier_of_the_base_probability?: number; brier_of_one_half?: number; brier_skill?: number | null;
  better_than_the_base_by?: ScorecardInterval; calibration_gap?: number; calibration?: ScorecardBin[];
}
/** ``stated`` and ``rose`` are absent under 10 answers */
export interface ScorecardBin { from: number; to: number; answers: number; stated?: number; rose?: number }
export interface ScorecardFigures {
  calls: { verdict: string; since?: string | null; sessions?: number; strength?: number | null; calls?: number; edge_net_atr?: number | null };
  direction_60: { votes: number; sessions?: number; hit_rate?: ScorecardInterval; hit_rate_to_pay_costs?: number | null };
  /** null: the fused decision states no probability. A key that is absent is not known yet, never 0 */
  skill: ScorecardSkill | null;
  versions: Array<{ version: string; first: string; last: string; answers: number; votes: number; sessions: number; hit_rate?: ScorecardInterval }>;
}
/** ``hit_rate`` is absent under 10 calls */
export interface ScorecardPeriodFigures { calls: number; sessions: number; hit_rate?: number | null }
export interface ScorecardPeriod { from: string; subjects: Partial<Record<ScorecardSubject, ScorecardPeriodFigures>> }
export interface ScorecardView {
  schema: string; available: boolean; reason: null | "not_written" | "unreadable"; overdue: boolean; written_at: string | null; min_sessions: number; authorization: string | null;
  run: null | { at: string; recorded: string[]; failed: Array<{ session: string; error: string }> };
  status: null | {
    registered: boolean; from: string | null; protocol_sha256: string; protocol_unchanged: boolean; sessions_recorded: number; last_session: string | null;
    sessions_waiting: string[]; waiting_beyond_the_quote_history: string[]; retention_is_enough: boolean; last_decision_at: string | null;
    last_7_days: {
      decisions: number; unreadable_runs: Record<string, number | null>; runs_left_out: Record<string, number>;
      probability: Partial<Record<ScorecardAgent, { answers: number; given: number; distinct: number }>>; versions: Partial<Record<ScorecardSubject, ScorecardVersion[]>>;
    };
  };
  report: null | {
    decisions: number; sessions: number; sessions_recorded: string[]; scheduled_runs: number; runs_without_result: number; warming_up: number;
    without_outcome: Record<string, number>; sessions_with_pruned_quotes: string[]; runs_left_out: Record<string, number>; unreadable_runs: Record<string, number | null>;
    subjects: Partial<Record<ScorecardSubject, ScorecardFigures>>; views: Record<ScorecardPeriodName, ScorecardPeriod[]>; versions_seen: Partial<Record<ScorecardSubject, ScorecardVersion[]>>;
  };
}
/** Answers that could not be read (GET /ai-diagnostics/malformed): their shape, never their text. */
export interface MalformedAnswers {
  max_entries: number; max_age_days: number;
  entries: Array<{ at: string; provider: string; model: string | null; error_type: string; parser_error: string; response_chars: number; finish_reason: string | null; tokens_out: number | null;
    json_error?: { message: string; position: number } }>;
}
/** One item of the market context: read its values only when ``status`` is ok. */
export interface ContextItem {
  status: string; reason?: string; as_of?: string; state?: string; change_24_bars_pct?: number | null; correlation_120_bars?: number | null;
}
export interface MarketEvent { kind: string; name: string; at: string; in_minutes?: number; minutes_ago?: number; tentative?: boolean }
export interface MarketContextView {
  schema: string; as_of: string; sent_to_agents: boolean;
  sessions: ContextItem & {
    active: Record<string, { minutes_since_open: number; minutes_to_close: number }>; market: string; closed_for?: string;
    next?: { session: string; opens_in_minutes: number }; market_closes?: { in_minutes: number; for: string } | null;
  };
  events: ContextItem & { collected_at?: string; covers_until?: string; upcoming?: MarketEvent[]; recent?: MarketEvent[]; warning?: string };
  latest_analysis: null | {
    run_id: string; started_at: string; with_context: boolean; trend: Record<string, ContextItem> | null; dollar: ContextItem | null; silver: ContextItem | null;
  };
  comex: { available: boolean; dataset: string; real_data: string; confirmed_uses: string[]; open_uses: string[] };
}
export interface AiDiagnostics {
  schema: string;
  generated_at: string;
  engine: string;
  since: string | null;
  window: { trades: number; limit: number; min_sample: number; result_unknown: number; first_opened_at: string | null; last_closed_at: string | null };
  summary: DiagOutcome;
  agents: DiagAgent[];
  activity: DiagActivity[];
  costs: {
    providers: Array<{ agent_id: string; model: string; calls: number; avg_input_tokens: number | null; avg_output_tokens: number | null;
      avg_reasoning_tokens: number | null; reasoning_reported: number; avg_cached_tokens: number | null; cached_reported: number;
      cost_usd: number | null; cost_per_call: number | null }>;
    analyses: number;
    total_cost_usd: number | null; // null: no call has a known cost
    cost_per_analysis: number | null;
    actionable_signals: number;
    cost_per_actionable_signal: number | null;
    paper_trades: number;
    cost_per_paper_trade: number | null;
  };
  snapshots: { runs: number; with_snapshot: number; coverage: number | null; protected_window: number; learning_eligible: number; prompt_versions: Record<string, number> };
  frequency: {
    fused: DiagMix;
    hold_reasons: Record<string, number>;
    directional_decisions: number;
    opened_paper: number;
    conversion_rate: number | null;
    agents: Array<{ agent_id: string; outputs: number; buy: number; sell: number; hold: number; failed: number; hold_share: number | null;
      left_out: number; availability_rate: number | null; validity_rate: number | null; hold_reasons: Record<string, number> }>;
    /** a decision to trade that opened no position, by the entry's own code */
    refused_entries: Record<string, number>;
    by_epoch: Array<DiagMix & { epoch: string }>;
    runs_considered: number;
  };
  pairwise: DiagPair[];
  consensus: {
    by_aligned_agents: Array<DiagOutcome & { aligned_agents: number }>;
    by_agreement_ratio: Array<DiagOutcome & { bucket: string }>;
    contested: DiagOutcome;
    uncontested: DiagOutcome;
  };
  calibration: Array<DiagOutcome & { bucket: string; low: number; high: number }>;
  plan: {
    exits: Array<DiagOutcome & { reason: string; share: number | null; avg_held_fraction: number | null }>;
    stop: { hits: number; avg_r: number | null; early_hits: number; early_share: number | null; structure_stop_share: number | null };
    target: { hits: number; avg_r: number | null; avg_planned_reward_risk: number | null };
    expiry: { expired: number; share: number | null; in_profit: number; avg_r: number | null; median_planned_minutes: number | null };
    entry: { median_spread_to_stop: number | null; avg_exit_slippage: number | null };
  };
  epochs: Array<DiagOutcome & { epoch: string; first_opened_at: string; last_opened_at: string }>;
  policy: {
    holdout_boundary: string;
    holdout_decision: string;
    trades_in_protected_window: number;
    learning_eligible_trades: number;
    learning_note: string | null;
    holdout_status: string;
    evaluation_policy: string;
    isolation: string;
    live_effect: string;
  };
}

// A7 recorded shadow experiments (services/a7_experiments.py; metrics only)
export interface ExpHorizon {
  trades: number | null;
  win_rate: number | null;
  avg_net_r: number | null;
  median_mfe_r: number | null;
  median_mae_r: number | null;
  direction_rate: number | null;
  missed: number | null;
  holds_measurable: number | null;
  brier: number | null;
}
export interface ExpArm {
  decisions: Record<string, number>;
  trade_rate: number | null;
  hold_reasons: Record<string, number>;
  by_horizon: Record<string, ExpHorizon>;
  avoided_losses: Record<string, number | null>;
}
export interface ExpAgent {
  decisions: Record<string, number>;
  hold_rate: number | null;
  invalid: number | null;
  errors: number | null;
  by_horizon: Record<string, ExpHorizon>;
}
export interface A7Experiment {
  kind: string;
  key: string;
  version: number;
  sha256: string;
  created_at: string | null;
  created_by: string | null;
  content: {
    schema: string;
    authorization_ref: string | null;
    calls: number | null;
    spent_usd: number | null;
    caveats: string[] | null;
    restrictions: Record<string, boolean>;
    arms: Record<string, ExpArm>;
    agents: Record<string, ExpAgent>;
  };
}
export interface A7ExperimentsView {
  experiments: A7Experiment[];
}

export interface RecordedReplay {
  schema: string;
  ai_calls: number;
  runs_with_snapshot: number;
  integrity: { v1_live_reproduces_recorded: number | null; compared: number };
  variants: Record<string, { decisions: Record<string, number>; same_as_recorded: number; changed_vs_recorded: number; outside_live_bounds: boolean }>;
  compatibility: Record<string, string>;
  outcomes: string;
}
export interface CostOptimization {
  runs: number;
  note?: string;
  input_reduction?: number;
  analysis_cost_now?: number;
  analysis_cost_compact_cached?: number;
  saving_per_analysis?: number;
  saving_share?: number;
  live_requests_changed?: boolean;
}

// A7 AI cost & usage (services/ai_usage.py) and snapshot status
export interface UsageDay {
  day: string;
  calls: number;
  analyses: number;
  input_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  reasoning_reported: number;
  cached_tokens: number;
  cached_reported: number;
  usd: number;
}
export type BudgetLevel = "unset" | "ok" | "warn" | "over";
export interface AiUsage {
  currency: string;
  basis: string;
  generated_at: string;
  today: { usd: number; calls: number };
  month: {
    start: string; usd: number; analyses: number; projected_usd: number; projected_usd_7d_rate: number;
    cost_per_analysis: number | null; actionable_signals: number; cost_per_actionable_signal: number | null;
    paper_trades: number; cost_per_paper_trade: number | null;
  };
  by_day: UsageDay[];
  by_provider: Array<UsageDay & { agent_id: string; model: string }>;
  budget: {
    daily_usd: number | null; monthly_usd: number | null; warn_at: number; limit_mode: string;
    daily: { used: number; level: BudgetLevel };
    monthly: { used: number; level: BudgetLevel; projected_level: BudgetLevel };
    enforcement: { active: boolean; scheduler_affected: boolean; note: string };
  };
}
export interface SnapshotStatus {
  coverage: { runs: number; with_snapshot: number; coverage: number | null; protected_window: number; learning_eligible: number; prompt_versions: Record<string, number> };
  integrity: Record<string, number>;
  request_formats: Record<string, number>;
  retention: { policy: string; recorded: number; body_bytes: number; avg_body_bytes: number | null; oldest: string | null; newest: string | null; growth_bytes_per_day: number | null };
  replay: { runs_with_snapshot: number; integrity: { v1_live_reproduces_recorded: number | null; compared: number }; compatibility: Record<string, string>; outcomes: string };
}
export interface LearningGate {
  schema: string;
  records_in: number;
  accepted: number;
  excluded: Record<string, number>;
  rules: string[];
}

// A4 research evidence (read-only; GET /research/*). A record, never a promotion, PAPER or DEMO permission.
export type ResearchSource = "docker_engine" | "mt5_native_tester";
export type FinancialVerdict = "positive" | "negative" | "flat" | "no_trades";
export type EvidenceEligibility = "research_trial" | "native_reference" | "not_eligible";

export interface ResearchEvidenceSummary {
  evidence_id: string;
  source: ResearchSource;
  strategy_version: string;
  package_id: string | null;
  instrument: string;
  timeframe: string;
  window_start: string;
  window_end: string;
  data_authorization: "synthetic" | "authorized_dev";
  trades: number;
  net: number;
  engineering_verdict: "PASS";
  financial_verdict: FinancialVerdict;
  eligibility_status: EvidenceEligibility;
  learning_eligible: boolean;
  promotion_eligible: false;
  imported_at: string;
}

export interface ResearchEvidenceList {
  notice: string;
  evidence: ResearchEvidenceSummary[];
}

export interface ResearchEvidenceDetail extends ResearchEvidenceSummary {
  notice: string;
  format: string;
  duplicate_key: string;
  nonce: string | null;
  job_spec_sha256: string | null;
  cost_model_sha256: string | null;
  config_sha256: string;
  engine: {
    kind: string;
    ex5_sha256: string | null;
    terminal_build: number | null;
    tester_model: string | null;
    image: string | null;
    engine_sha256: string | null;
  };
  dataset_sha256: string;
  holdout_boundary: string;
  metrics: Record<string, unknown>;
  eligibility: { status: EvidenceEligibility; reasons: string[]; limitations: string[] };
  files: Record<string, { sha256: string; bytes: number }>;
  raw: { bundle_sha256: string; bundle_bytes: number; storage_ref: string };
  generated_at: string;
  imported_by: string | null;
}

export interface ResearchTrades {
  notice: string;
  evidence_id: string;
  columns: string[];
  trades: Array<Record<string, string | number>>;
}

export interface ResearchLegacyArchive {
  id: string;
  label: string;
  strategy_id: string | null;
  original_name: string;
  classification: "LEGACY_UNVERIFIED";
  learning_eligible: false;
  promotion_eligible: false;
  archive_bytes: number;
  storage_ref: string;
  entries: Array<{ name: string; sha256: string; bytes: number }>;
  summary: Record<string, unknown>;
  note: string;
  registered_at: string;
}

export interface ResearchLegacyList {
  notice: string;
  legacy: ResearchLegacyArchive[];
}

export interface ResearchResults {
  notice: string;
  strategies: Array<{
    strategy_version: string;
    evidence: number;
    by_source: Partial<Record<ResearchSource, number>>;
    financial: Partial<Record<FinancialVerdict, number>>;
    learning_eligible: number;
    native_references: Array<{ evidence_id: string; package_id: string | null; trades: number; net: number }>;
    latest_imported_at: string | null;
  }>;
  legacy_by_strategy: Record<string, number>;
  sources_never_equivalent: true;
}

// UI-4 research dashboard (GET/POST /research/*)
export interface ResearchStatuses {
  engineering: "PASS";
  financial: FinancialVerdict;
  qualification: "not_qualified";
  eligibility: EvidenceEligibility;
  learning_eligible: boolean;
  promotion_eligible: false;
}

export interface ResearchDashboardOverview {
  notice: string;
  jobs: Record<"queued" | "leased" | "succeeded" | "failed", number>;
  evidence: { total: number; by_source: Partial<Record<ResearchSource, number>>; financial: Partial<Record<FinancialVerdict, number>>; learning_eligible: number };
  legacy: number;
  packages: number;
  latest: Array<{ evidence_id: string; source: ResearchSource; trades: number; net: number; statuses: ResearchStatuses; imported_at: string }>;
  capabilities: { evidence_store: boolean; input_store: boolean; native_allowlist: boolean; promotion_enabled: boolean };
  reauth_expires_at: string | null;
}

export interface ResearchInputStrategy {
  sha256: string;
  strategy_id: string | null;
  label: string | null;
  version?: string | null;
  timeframe?: string | null;
  status?: string | null;
  warmup_bars?: number | null;
  /** v03.9.4-rc3: organisation read from existing records (never a state change) */
  category?: "template" | "generated" | "variant" | "hypothesis" | "archived" | "unregistered";
  failed?: boolean;
  generator_ready?: boolean;
  parent?: string | null;
}

export interface ResearchInputDataset {
  sha256: string;
  symbol: string | null;
  timeframe: string | null;
  source: string | null;
  partition: string | null;
  first_bar: string | null;
  last_bar: string | null;
  clock_rule: string | null;
  span_class: string | null;
}

export interface ResearchInputCost {
  sha256: string;
  profile: string | null;
  profile_version: number | null;
  name: string | null;
  scenario: string | null;
  commission_per_lot_round_turn: number | null;
  commission_status: string | null;
  commission_zero_reason: string | null;
  format: string | null;
}

export interface ResearchInputs {
  configured: boolean;
  strategies: ResearchInputStrategy[];
  datasets: string[];
  cost_models: string[];
  dataset_details?: ResearchInputDataset[];
  cost_details?: ResearchInputCost[];
  boundaries?: {
    holdout_from: string;
    spans: Array<{ id: string; span_class: string; status: string; start: string; end: string | null }>;
    validation_exclusions: Array<{ start: string; end: string; reason: string }>;
    rule: string;
  };
}

export interface ResearchJob {
  id: string;
  kind: "backtest" | "ea_build";
  state: "queued" | "leased" | "succeeded" | "failed";
  spec: Record<string, unknown>;
  spec_sha256: string;
  attempts: number;
  lease_owner: string | null;
  result_sha256: string | null;
  error: string | null;
  created_at: string;
  finished_at: string | null;
  evidence: string[];
  result?: Record<string, unknown> | null;
}

export interface ResearchBacktestSpec {
  format: "techi-research-job/1";
  kind: "backtest";
  strategy_version: string;
  dataset: string;
  cost_model: string;
  window: { start: string; end: string };
  seed: number;
}

export interface ResearchEquity {
  evidence_id: string;
  basis: string;
  points: Array<{ seq: number; t: string | null; equity: number; drawdown: number }>;
  net: number;
  max_drawdown: number;
  metrics_max_drawdown: number | null;
}

export interface ResearchComparison {
  notice: string;
  metrics: string[];
  items: Array<{
    evidence_id: string;
    source: ResearchSource;
    strategy_version: string;
    instrument: string;
    timeframe: string;
    window_start: string;
    window_end: string;
    statuses: ResearchStatuses;
    values: Record<string, number | null>;
  }>;
}

export interface ResearchPackage {
  package_id: string;
  revision: number;
  package_sha256: string;
  ex5_sha256: string;
  created_at: string;
  registered_at: string;
  spec: Record<string, unknown>;
  files: string[];
  evidence_id: string | null;
  state: "awaiting_collection" | "evidence_imported";
}

export interface ResearchPackages {
  packages: ResearchPackage[];
  steps: string[];
  reauth_expires_at: string | null;
}

export interface ResearchWriteResult {
  status: "imported" | "unchanged" | "registered";
  evidence_id?: string;
  package_id?: string;
  [key: string]: unknown;
}

// Multi-terminal view (GET /terminals; read only)
export interface TerminalView {
  terminal_id: string;
  role: "ai_quant" | "ea_scalping";
  label: string;
  installed: boolean;
  environment?: string;
  registered?: boolean;
  broker_name?: string | null;
  broker_server?: string | null;
  monitor?: TerminalMonitor;
  gateway?: { terminal_id: string; source: string; url_transport: string; heartbeat_max_age_seconds: number; kill_switch_configured: boolean; restrictions: string[] } | null;
  permissions?: TerminalPermissions;
  binding: { terminal_id: string; account_id: string; server: string; login_masked: string | null; account_kind: string | null } | null;
  identity: { status: "verified" | "mismatch" | "unobserved" | "unbound" | "not_installed" | "rejected"; detail: string };
  health: { connection: string | null; checked_at: string | null; last_ok_at: string | null; latency_ms: number | null };
  exposure: { positions: number; magics: number[]; by_symbol: Record<string, { long: number; short: number; floating: number }> } | null;
}

export interface TerminalsView {
  terminals: TerminalView[];
  configured_gateways?: string[];
  legacy_active_account?: { account_id: string; server: string; login_masked: string | null; account_kind: string | null } | null;
  central_exposure: { complete: boolean; by_symbol: Record<string, { long: number; short: number; floating: number }> };
  routing: { installed: string[]; implicit_route: string | null; implicit_refusal: string | null; rules: string[] };
  execution: string;
}

export interface TerminalDetail extends TerminalView {
  binding_history: Array<{ account_id: string; bound_at: string; unbound_at: string | null; reason: string; recorded_by: string | null }>;
  assignments: {
    strategy_router: Array<{ strategy_version_id: string; mode: string; created_at: string }>;
    ea: Array<{ portfolio_id: string; strategy_version_id: string; magic: number | null; status: string; created_at: string }>;
  };
  positions: { available: false; reason: string } | { available: true; observed_at: string; stale: boolean; positions: Array<{ position_id: string; symbol: string; side: string; volume: number; magic: number; profit: number }>; balance: number | null; equity: number | null };
  deals: Array<{ ticket: number; symbol: string; side: string; entry: string; volume: number; price: number; profit: number; magic: number | null; strategy_version_id: string | null; time_utc: string }>;
  performance: { available: false; reason: string } | { available: true; basis: string; by_strategy: Record<string, { deals: number; net: number }> };
  risk: {
    declared_limits: Array<{ scope: string; max_risk_per_trade: number; max_open_risk: number; max_account_drawdown: number; max_exposure_lots: number; max_positions: number; enforced: boolean; effective_from: string }>;
    declared_note: string;
    current_settings: Record<string, { source: string; default_risk_per_trade: number; max_risk_per_trade?: number; note: string }>;
  };
  reconciliation?: TerminalReconciliation;
  account_management?: { mode: "activation" | "binding"; admin_route: boolean | null; gateway_configured?: boolean; note: string | null;
    last_login?: { state: string; detail: string; at: string; account_id: string } | null; retry_after?: string | null } | null;
  lifecycle?: { available: boolean; reason?: string; pending?: boolean; pending_action?: "restart" | "bootstrap" | null;
    pending_since?: string | null;
    last_result?: { nonce?: string; status?: string; detail?: string; at?: string; action?: string } | null } | null;
  /** v03.7.3: one distinct connection phase, from the api's own observations; "connected" only when verified. */
  connection?: TerminalConnection;
  /** v03.7.3, primary only: the active account (activation) compared with the identity its monitor observes. */
  activation?: { status: "verified" | "mismatch" | "stale" | "unobserved"; detail: string };
  execution: string;
}

export type TerminalConnectionPhase = "starting_terminal" | "authenticating" | "broker_authorized" | "ipc_initializing"
  | "gateway_connecting" | "waiting_for_heartbeat" | "connected" | "failed" | "not_connected";

export interface TerminalConnection {
  phase: TerminalConnectionPhase;
  detail: string | null;
  in_progress: boolean;
  since: string | null;
}

export interface TerminalMonitor {
  configured: boolean;
  source: string;
  state: string;
  detail: string | null;
  checked_at: string | null;
  last_heartbeat_at: string | null;
  heartbeat_age_seconds: number | null;
  heartbeat_max_age_seconds: number;
  gateway_reachable: boolean | null;
  gateway_version: string | null;
  gateway_execution: string | null;
  latency_ms: number | null;
  consecutive_failures: number;
  next_retry_at: string | null;
  identity: { server: string | null; login_masked: string | null; company: string | null; account_kind: string | null } | null;
  identity_observed_at: string | null;
  identity_changes: number;
  account: { currency: string; balance: number; equity: number; margin: number } | null;
  positions_count: number | null;
  positions_error: string | null;
  closed_count: number | null;
  closed_error: string | null;
}

export interface TerminalPermissions {
  global: Record<string, boolean>;
  terminal: { kill_switch_halted: boolean; kill_switch: string; restrictions: string[] };
  effective: Record<string, boolean>;
  rule: string;
}

type Unavail = { available: false; reason: string };
export interface TerminalReconciliation {
  identity: string;
  deals: Unavail | { available: true; window_since: string | null; read_at: string | null; broker_deals: number; matched: number; missing: number; conflict: number; imported: number; ledger_only: number; refused: Array<{ ticket: number; code: string }>; recorded: boolean };
  positions: Unavail | { available: true; count: number; attributed: number; unattributed: number; items: Array<{ position_id: string; symbol: string; side: string; volume: number; magic: number; attribution: { execution_source: string; portfolio_id: string; strategy_version_id: string } | null; unattributed_reason: string | null }> };
  closed: Unavail | { available: true; window_days: number; gateway_closed: number; in_ledger: number; not_in_ledger: number };
  snapshot: { recorded: boolean; reason: string | null };
}

// ------------------------------------------------------------------------------------------ A5 research learning
export interface DiagnosticsGroup { trades: number; net: number; win_rate: number; expectancy: number; mean_r: number | null }
export interface FailureReason { code: string; metric: string; value: number | string; threshold: number; detail: string }
export interface StrategyDiagnostics {
  format: "techi-strategy-diagnostics/1";
  diagnostics_id: string;
  evidence_id: string;
  source: string;
  strategy_version: string;
  data_authorization: string;
  acceptance: { engineering: string; financial_result: string; learning_eligible: boolean; qualification: "not_qualified"; promotion_eligible: false };
  summary: { trades: number; net: number; gross: number; expectancy: number | null; win_rate: number | null; payoff_ratio: number | null;
    profit_factor: number | null; max_drawdown: number; drawdown_basis: string; longest_losing_run: number;
    holding_hours: { mean: number | null; median: number | null } | null };
  r: { basis: string; trades_with_r: number; trades_without_r: number; mean: number | null; sd: number | null; sum: number | null;
    mean_win_r: number | null; mean_loss_r: number | null };
  excursions: { granularity: string; trades: number; mfe_r: { mean: number | null }; mae_r: { mean: number | null };
    immediate_reversal_share: number | null; shallow_share: number | null; losers_that_reached_1r: number } | null;
  exits: Record<string, DiagnosticsGroup>;
  entries: Record<string, DiagnosticsGroup>;
  sessions: Record<string, DiagnosticsGroup>;
  sides: Record<string, DiagnosticsGroup>;
  weekdays: Record<string, DiagnosticsGroup>;
  months: Record<string, DiagnosticsGroup>;
  costs: { commission: number | null; swap: number | null; spread_cost: number | null; slippage_cost: number | null; in_fill_prices: boolean;
    cost_share_of_gross_profit: number | null };
  failure_reasons: FailureReason[];
  profile?: string;
  span?: { span_class: string; label: string; spans: string[] };
  profiles?: Record<"RESEARCH" | "DEPLOYMENT_PARITY", { trades_taken: number; trades_not_taken: number; net_taken: number; max_drawdown_fraction: number;
    latch: { fired: boolean; at?: string }; breaches: Array<{ code: string; limit: number; value: number; at: string }> }>;
  unavailable: Record<string, string>;
  limitations: string[];
  notice: string;
}
export interface ComparisonRow {
  evidence_id: string; data_authorization: string; window: { start: string; end: string }; trades: number; net: number;
  expectancy: number | null; win_rate: number | null; payoff_ratio: number | null; profit_factor: number | null; max_drawdown: number;
  mean_r: number | null; failure_reasons: string[]; learning_eligible: boolean;
}
export type StudyReason = "no_edge_before_costs" | "after_costs" | "overfitting" | "no_power" | "blocked" | "not_measured" | "void" | "not_stated" | "go";
/** One recorded study, decision or defect of the reviewed register (OD-64). */
export interface RecordedStudy {
  id: string; title: string; class: string; status: string; date: string; family: string; reason_class?: StudyReason; status_text: string;
  instrument: string | null; timeframes: string[];
}
export interface EndedFamily { key: string; title: string; state: "closed" | "parked"; decision: string; reopens_with: string; records: string[] }
export interface RecordedStudies { format: "techi-knowledge-page/1"; records: RecordedStudy[]; families: EndedFamily[] }

export type HypothesisStatus = "proposed" | "under_test" | "supported" | "rejected" | "retired";
export interface HypothesisContent {
  format: "techi-hypothesis/1"; title: string; family?: string; mechanism: string;
  prediction: { metric: string; direction: string; size: number }; falsification: string; applies_to: string[];
  source: string; status: HypothesisStatus; status_reason?: string; evidence_refs: string[]; qualification: string;
  /** how it will be judged, written before the test */
  study?: { information?: string; baseline?: string; dataset?: string; criteria?: string; trial_budget?: number; stop_rule?: string };
}
export interface HypothesisView { key: string; version: number; versions?: number; created_at: string | null; created_by: string | null; note: string | null; content: HypothesisContent }
export interface Lesson {
  lesson_id: string; evidence_refs: string[]; strategy_version: string; source: string; profile: string; span_class: string;
  tier: "G" | "X"; generator_visible: boolean; not_generator_visible_because: string[]; reproduction: string;
  pattern: { kind: "failure" | "success"; code: string; description: string };
  metrics: Record<string, unknown>;
  uncertainty: { sample_size: number; mean: number | null; standard_error: number | null; ci95: [number, number] | null; sufficient: boolean };
  limitations: string[];
  proposed_hypothesis: { title: string; mechanism: string; prediction: { metric: string; direction: string; size: number }; falsification: string };
  validation_requirements: string[];
}
export interface ExperimentView {
  key: string; version: number; versions?: number; created_at: string | null;
  content: { title: string; purpose: string; profile: string; hypotheses: string[]; trials: Array<{ evidence_id: string; kind: string; parent?: string }>; note?: string };
}
export interface SelectionUnit { kind: string; ref: string; strategy_version?: string | null; sharpe: number | null; representative?: string; runs?: number; calendar: string }
export interface TrialAccounting {
  binding: "N_sel" | "N_raw"; n_raw: number; format?: string; superseded?: string;
  n_sel?: number;
  selection?: { factory_trials: number; research_units: number; holdout_looks: number | null; stress_scenarios_not_counted: number;
    technical_reruns_not_counted: number; representative: Record<string, string>; calendars: Record<string, string>; annualization: string; units: SelectionUnit[] };
  components: { factory_runs: number; research_trials: number; technical_reruns_not_counted: number; holdout_looks: number | null };
  reported: { factory_by_family: Record<string, number>; research_by_strategy: Record<string, number>;
    research_n_eff: { n: number; mean_correlation: number | null; n_eff: number | null; unavailable?: string } };
  g4_min_dsr: number; limitations: string[];
}
export interface ValidationSummary { verdict: string; purpose: string; validation_id: string; finished_at: string; image: string; versions: number }
export interface SpanRegister { format: string; sha256: string; validation_spans: string[];
  spans: Array<{ id: string; span_class: string; label: string; start: string; end: string | null; status: string; source: string }> }
export interface AgentGates { released: boolean; server_ceiling: boolean; panel_switch: boolean; max_run_usd: number; default_run_usd: number }
export interface DevelopmentLearning {
  policy: Record<string, unknown>; policy_sha256: string; tiers: Record<"D" | "G" | "X", string>;
  records: Array<{ evidence_id: string; strategy_version: string; eligible: boolean; reasons: string[];
    lessons: Array<{ kind: string; observation: string; hypothesis: string | null }>;
    /** P1-04: modeled execution costs derived on read from the recorded fills (absent on older servers) */
    timeframe?: string; costs?: CostBreakdownSummary; market?: MarketAdjusted }>;
  rounds: Array<{ campaign: string; id: string | null; kind: string; status: string; source: string | null; lessons: number;
    versions: string[]; refused_proposals: number; cost_usd: number | null; error: string | null }>;
  /** the newest evidence records the monitor reads; a cut is reported, never silent */
  limits?: { max_records: number; records_total: number; truncated: boolean };
  /** P1-03 (derived on read, informational, never a gate): lesson -> request -> candidate -> outcome */
  attribution?: LessonAttribution;
  /** P1-03: recurring weaknesses per timeframe (informational, never a gate, filter or blacklist) */
  weaknesses?: LearningWeaknesses;
  /** the results without the market's own move (techi-market-adjusted/1, operator only, never a gate) */
  market_adjusted?: MarketAdjustedSummary;
  /** P1-03: the generator-safe cross-timeframe mechanism preview, firewall-checked, never sent */
  cross_timeframe?: { preview: Record<string, unknown>; firewall: Record<string, unknown>; sent: false; notice: string };
}
/** techi-cost-breakdown/1 totals: positive = paid (account currency); gross_before_execution = gross + spread + slippage */
export interface CostTotals {
  trades: number; gross_before_execution: number; spread_cost: number; slippage_cost: number; gross: number;
  commission: number | null; swap: number | null; execution_cost_per_trade: number | null; execution_cost_share: number | null;
}
export interface CostBreakdownSummary {
  status: "consistent" | "unchecked" | "inconsistent" | "unavailable" | "not_applicable";
  totals?: CostTotals | null; unavailable?: string;
  fill_check?: { checked: number; mismatched: number; tolerance: number; rule: string };
  /** trades valued from their own price move vs INFERRED from the record's median value per lot (no move) */
  value_per_lot?: { from_trade_move: number; inferred_record_median: number; rule: string };
}
export interface StageFacts {
  status: string | null; gating_evidence: string | null;
  technical: { runs: number; with_evidence: number; evidence_complete: boolean; failures: number };
  financial: { trades: number | null; gross: number | null; net: number | null; expectancy: number | null;
    win_rate: number | null; commission: number | null; stress_net: number | null; random_median_net: number | null;
    failing_gates: string[] };
}
export interface VersionOutcome { campaigns: string[]; development: StageFacts | null; robustness: StageFacts | null }
export interface PredictionCheck {
  result: "held" | "failed" | "not_evaluated"; metric?: string; direction?: string; size?: number;
  parent?: number | null; child?: number; reason?: string; note?: string;
}
export interface AttributionSummary {
  candidates: number;
  technical: { evaluated_with_evidence: number; not_evaluated: number };
  financial: { positive_gross: number; positive_net: number; positive_stress_net: number; development_pass: number;
    robustness_pass: number; robustness_fail: number };
  predictions: { held: number; failed: number; not_evaluated: number };
}
export interface LessonAttribution {
  format: string; notice: string; links: string; lessons_total: number;
  requests: Array<{ campaign: string; request: string | null; kind: string; source: string | null; lessons: number;
    reproduced: number | null; lesson_kinds: Record<string, number>; cited_kinds: string[];
    duplicates: { lessons: number; unique_ids: number; after_dedupe: number; near_duplicates: number; rule: string } | null;
    candidates: Array<{ version: string; parent: string | null; hypothesis: string | null; lineage: string | null;
      outcome: VersionOutcome | null; prediction: PredictionCheck | null }>;
    summary: AttributionSummary }>;
  lessons: Array<{ lesson_id: string; kind: string | null; strategy_version: string | null; requests: Array<string | null>;
    campaigns: string[]; cited: boolean; reproduced: boolean | null; candidates: string[]; outcomes: AttributionSummary }>;
  totals: AttributionSummary & { requests: number; lessons: number; reproduced: number | null };
}
export interface MarketPart {
  trades: number; sufficient: boolean; gross: number; net: number; market_part: number; strategy_part: number;
  net_without_market: number; net_without_market_per_trade: number | null; market_share_of_gross: number | null;
}
export interface MarketAdjusted {
  format: string; status: "available" | "unavailable"; reason?: string; sufficient?: boolean; market_move?: number; verdict?: string;
  whole?: MarketPart; by_side?: Record<"buy" | "sell", MarketPart>; sides_carried_by_market?: string[];
  benchmark?: { available: boolean; format?: string; statistic?: string; matched?: string[]; median_net?: number; net_above_benchmark?: number };
}
export interface MarketAdjustedSummary {
  format: string; gating: boolean; generator_visible: boolean; limitations: string[];
  timeframes: Record<string, { versions: number; unavailable: number; small_sample: number; net_positive: number;
    net_positive_without_market: number; compared: number; above_benchmark: number; net_positive_and_both: number }>;
}
export interface LearningWeaknesses {
  format: string; notice: string; recurring_share: number; g5_sample: number; codes: Record<string, string>;
  timeframes: Record<string, {
    versions: number; evaluated_with_evidence: number; technical_incomplete: number; development_pass: number;
    robustness: { evaluated: number; pass: number; fail: number };
    medians: { trades: number | null; gross: number | null; net: number | null; stress_net: number | null };
    codes: Record<string, { count: number; share: number | null }>; recurring: string[];
    failing_gates: Record<string, number>;
    execution_costs: { versions: number; trades: number; gross_before_execution: number; spread_cost: number;
      slippage_cost: number; commission: number; cost_per_trade: number | null;
      share_of_gross_before_execution: number | null } | null;
  }>;
  cross_timeframe: Record<string, string[]>;
  mechanisms: Record<string, Record<string, { versions: number; positive_gross: number; positive_net: number;
    positive_stress_net: number }>>;
}
export interface ResearchLearning {
  development?: DevelopmentLearning;
  lessons: Lesson[];
  experiments: ExperimentView[];
  validations: Record<string, ValidationSummary>;
  trial_accounting: TrialAccounting;
  spans: SpanRegister;
  profiles: { limits: Record<string, number>; notice: string };
  agents: { roles: string[]; gates: AgentGates };
  trial_kinds: string[];
  comparison: { columns: string[]; strategies: Array<{ strategy_version: string; by_source: Record<string, ComparisonRow[]> }>;
    sources_never_pooled: true; ranking: null; notice: string };
  refused: Array<{ evidence_id: string; code: string }>;
  hypotheses: HypothesisView[];
  taxonomy: { format: string; thresholds: Record<string, number> };
  hypothesis_statuses: HypothesisStatus[];
  hypothesis_edges: Record<HypothesisStatus, HypothesisStatus[]>;
  blocked: Record<string, string>;
  notice: string;
  qualification?: { format: string; stages: string[]; policy: Record<string, Record<string, string>>; versions: QualificationView[] };
}
export interface QualificationView {
  strategy_version: string; strategy_id: string | null; version_label: string | null; stage: string | null; reached: string[];
  next_blocked_by: string | null; lifecycle_state: string | null; executions: number; selection_trials: number; qualification: string;
  exploratory_paper: { eligible: boolean; label: string; needs: string };
  g4: { role: string; dsr: Record<string, unknown> | null; threshold: number };
  screens: Record<string, Record<string, unknown>>; real_eligible: false;
}
export interface HypothesisInput {
  title: string; family?: string; mechanism: string; prediction: { metric: string; direction: string; size: number };
  falsification: string; applies_to: string[]; source: string; evidence_refs?: string[]; study?: HypothesisContent["study"];
}

export interface AgentEstimate {
  role: string; model: string; request_sha256: string; called: false; generator_visible_output: boolean;
  firewall: Record<string, unknown>;
  estimate: { tokens_in: number; tokens_out_max: number; usd_max: number | null; budget_usd: number; within_budget: boolean; basis: string };
  gates: { checks: Record<string, boolean>; paid_run_allowed: boolean; refused_by: string[] };
}
export interface StrategyDossier {
  strategy_version: string; lifecycle_state: string | null; promotion: string;
  lessons: Lesson[]; experiments: ExperimentView[]; hypotheses: HypothesisView[]; validations: Record<string, ValidationSummary>;
  dsr: Record<string, { available: boolean; reason?: string; dsr_n_sel?: number; n_sel?: number; dsr_n_raw?: number | null; n_raw?: number; dsr_n_eff?: number | null; g4_status?: string }>;
  qualification?: QualificationView | null;
  generator_context: { preview: Record<string, unknown>; firewall: Record<string, unknown>; sent: false };
  comparison: ResearchLearning["comparison"];
  /** read-only lifecycle trace (techi-lifecycle-trace/1); null or absent: not shown */
  lifecycle_trace?: LifecycleTrace | null;
}
export interface NativeSummary {
  format: string; version_id: string;
  capability: { status: string; gaps: Array<{ element: string; code: string; detail: string }>; reasons: string[]; mql5_parity_verified: boolean; native_package: unknown };
  plan?: unknown; comparison?: unknown; stages?: unknown; qualification: string; native_execution_claimed: boolean;
}
export interface LifecycleTrace {
  format: string; strategy_version: string; current_step: string | null;
  steps: Array<{ id: string; status: "done" | "failed" | "pending" | "unavailable"; detail: Record<string, unknown> | null;
    /** Workstream 3 */ automation?: "automatic" | "gate"; gate?: string | null }>;
  by_step: Record<string, string>; lifecycle_state: string | null; next_required_action: string | null; blocked_by: string[];
  native: NativeSummary | null; read_only: boolean; promotes: boolean;
  /** Workstream 3 (techi-lifecycle-policy/1): opt-in of the version's campaigns and who takes the next step */
  automation?: { policy: string; automatic: boolean; next: LifecycleNext; campaigns: Array<{ key: string; status: string; automatic: boolean }>;
    linked: Array<{ id: string; automation: "automatic" | "gate"; gate: string | null }> } | null;
}

// ------------------------------------------------------------------------------------------ A6 historical data
export interface DatasetSummary {
  key: string; version: number; sha256: string; symbol: string | null; timeframe: string | null; source: string | null;
  broker: { company?: string | null; server?: string | null } | null; rows: number | null;
  interval_server: { first_bar_server?: string; last_bar_server?: string } | null;
  time: { status: string; first_utc: string | null; last_utc: string | null } | null;
  quality: { ok: boolean; duplicates: number; non_increasing: number; bad_ohlc: number; gaps_under_24h: number } | null;
  years: string[] | null;
  classification: { proposed_class: string; reason: string; operator_decision_required: boolean } | null;
}
export interface ResearchDatasets { datasets: DatasetSummary[]; years_covered: string[]; historical_2018_2023: string[];
  validation_spans: string[]; blocked: Record<string, string | null>; notice: string }
export interface AcquisitionSource { name: string; status: "available" | "blocked"; evaluated_at: string; coverage: string;
  bid_ask: string; timestamps: string; price_scale: string; licence: string; access: string; blocked_reason: string | null }
export interface AcquisitionPartition {
  source: string; symbol: string; partition: string; state: string; attempts: number; last_error: string | null;
  duplicate_of: string | null;
  original: { filename: string; sha256: string; bytes: number; fetched_at: string } | null;
  derived: { filename: string; sha256: string; bytes: number; rows: number; format: string } | null;
  quality: { ticks: number | null; ticks_in_partition: number | null; first_utc: string | null; last_utc: string | null;
    exact_duplicates: number | null; same_timestamp: number | null; non_increasing: number | null;
    ask_below_bid: number | null; outside_partition: number | null; weekday_gaps_over_5min: number | null;
    m1_bars: number | null; ok: boolean | null;
    spread: { median: number | null; p10: number | null; p90: number | null; varies: boolean; meaning: string } | null };
  import: { status: "registered" | "not_registered" | "no_derived_file"; dataset: string | null };
}
export interface AcquisitionEstimate { months: number; basis: string; basis_kind: string; assumption: string;
  originals_gib: { low: number; high: number }; derived_m1_gib: { low: number; high: number };
  uncompressed_ticks_gib_never_stored: { low: number; high: number }; note: string }
export interface ResearchAcquisition { configured: boolean; partitions: AcquisitionPartition[];
  sources: Record<string, AcquisitionSource>; estimate_2018_2023: AcquisitionEstimate; used_bytes: number; notice: string }
export interface CostComponent { value: number | null; unit?: string; basis: "observed" | "modeled" | "unavailable"; source?: string; assumption?: string; period?: string }
export interface CostProfileView { key: string; version: number; content: { name: string; account: { broker?: string; server: string; type: string };
  spread_by_session: Record<string, CostComponent>; components: Record<string, CostComponent>; scenarios: Record<string, Record<string, number>> } }
export interface ResearchCostProfiles { profiles: CostProfileView[]; scenarios: Record<string, Record<string, number>>; components: string[]; notice: string }
export interface ResearchProtocols { drafts: Array<{ key: string; version: number; content: { title: string; status: string; blockers: string[] } }>;
  skeleton: Record<string, unknown>; skeleton_blockers: string[]; gates: Record<string, string>; power_floor: number; notice: string }


// ------------------------------------------------------------------------------------------ automated campaigns
export type CampaignActionName = "start" | "pause" | "resume" | "cancel";
export interface CampaignLimits { max_generated: number; max_iterations: number; max_backtests: number; max_duration_hours: number; max_ai_usd: number;
  /** v03.9.6: the initial generation never uses the improvement reserve (max_generated - initial_generated) */
  initial_generated?: number; max_variants_per_round?: number;
  /** v03.9.9 (H4): Python exploration, subordinate to max_generated / max_backtests */
  optimization_variants_per_parent?: number; max_optimization_variants?: number }
/** v03.9.6 */
export interface CampaignMerit { status: string; stress_net: number | null; base_net: number | null; random_median_excess: number | null;
  max_drawdown: number | null; trades_min: number }
export interface CampaignLineage { version: string; parent: string | null; generation: number; mechanism: string | null; lineage: string | null;
  execution: string | null; parent_merit: CampaignMerit | null; child_merit: CampaignMerit | null; improved: boolean | null;
  /** v03.9.7 (D3): read from the rules: root / new_mechanism / filter_variant / parameter_variant */
  variation?: string; context?: string[]; sides?: string }
/** v03.9.7 (D1-D4): the evolution policy techi-evolution/1 */
export interface CampaignParentCandidate { version: string; parent: string | null; kind: string; reason: string; selectable: boolean;
  elite: boolean; attempts: number; technical_attempts?: number; trades_min: number; pareto_front?: boolean; pareto_rank?: number | null; random_median_excess: number | null; stress_net: number | null;
  max_drawdown: number | null; rank: number;
  /** P1-01 (techi-allocation-policy/1 campaigns only): promise for exploration; ranks first inside a class */
  promise?: { promising: boolean; reason: string } }
export interface CampaignEvolution { policy: string; parent_sample: number;
  elite: { version: string; merit: CampaignMerit | null; replaced: Array<{ from: string; to: string }> } | null;
  candidates: CampaignParentCandidate[];
  /** v03.9.9 (H3): the Pareto front (research-parent eligibility only, never a qualification) */
  pareto?: { front: Array<{ version: string; rank: number; stress_net: number | null; random_median_excess: number | null;
    stress_expectancy_r: number | null; max_drawdown: number | null; trades_min: number | null }>; limit: number; rounds_used: number };
  last_selection: (Partial<CampaignParentCandidate> & { policy?: string; elite_version?: string | null }) | null;
  trade_series: Array<{ version: string; trades_min: number | null }>;
  improvement: { rounds: number; rounds_without_improvement: number; stagnation_limit: number; technical_attempts?: number };
  evidence: { inherited: number; new: number } }
/** v03.9.9 (H4) */
export interface CampaignOptimizationCycle { at: string; parent: string; space_root: string; seed: string; requested?: number;
  points: Array<Record<string, number>>; versions: string[]; skipped?: Array<{ point: Record<string, number>; reason: string }>; improved: boolean | null;
  /** v03.9.9 (H6) */ pareto?: string[] | null; progress?: boolean | null;
  /** variants whose runs failed technically */ technical?: string[] }
export interface CampaignOptimization { mode: "hybrid" | "ai_only"; policy: Record<string, string>;
  limits: { optimization_variants_per_parent: number; max_optimization_variants: number; stagnation_cycles: number };
  used: number; stagnation: number; cycles: CampaignOptimizationCycle[]; versions: { ai: number; python: number };
  next: { parent?: string; k?: number; points?: Array<Record<string, number>>; none?: string;
    /** P1-01: Python parents refused for lack of evidence (techi-allocation-policy/1 campaigns only) */
    excluded?: CampaignExplorationExclusion[] } | null;
  capacity?: { versions_left: number; ai_reserve: number | null; backtests_left: number; optimization_left: number };
  escalations: Array<{ at: string; reason: string; request: string; parent: string; /** P1-01 */ excluded?: CampaignExplorationExclusion[] }>;
  /** P1-01 / P1-02: the recorded allocation policy's rules (absent on campaigns recorded before it) */
  allocation?: Record<string, string> }
/** P1-01: one Python parent refused by techi-allocation-policy/1 (rule python_parent or mechanism_exhaustion) */
export interface CampaignExplorationExclusion { version: string; rule: string; reason: string }
/** P1-01: why Python exploration stopped, recorded in the outcome of a techi-allocation-policy/1 hybrid campaign */
export interface CampaignExploration { policy: string; python: string | null; excluded: CampaignExplorationExclusion[];
  exhausted_mechanisms: Record<string, { mechanism: string; cycles_without_progress: number; parents: string[];
    since?: string | null; reason: string }> }
/** v03.9.7 (D5): techi-random-benchmark/2, a NON-GATING diagnostic (G2 reads benchmark v1) */
export interface BenchmarkV2Part { median: number | null; p95: number | null; strategy_above_p95: boolean | null }
export interface DevelopmentDiagnosticsView { format: string | null; gating: false; scope: string | null;
  fold_nets: Array<number | null>; fold_trades: Array<number | null>; positive_folds: number;
  fold_counts?: Record<string, number> | null; empirical_rank: number | null; top1_day_share: number | null;
  net_without_best_day: number | null; long_short?: Record<string, unknown>; n_eff: number | null; mde_r: number | null }
export interface BenchmarkV2View { method: string | null; gating: false; eligible_entry_bars: number | null; skipped_trades: number | null;
  risk_matched: BenchmarkV2Part | null; independent_side_hold: BenchmarkV2Part | null; bracketed: BenchmarkV2Part | null }
export interface CampaignContinuationInput { parent: string | null; model: string; effort: string | null; max_ai_usd: number;
  max_generated: number; max_iterations: number; max_variants_per_round: number; retry_on_truncation: boolean;
  /** v03.9.9 (H6): sent only for a hybrid continuation */
  hybrid?: boolean; optimization_variants_per_parent?: number; max_optimization_variants?: number;
  /** research style id; absent = none */ style?: string }
/** a verified research model (factory/research_models.yaml: the single pricing source of research generation) */
export interface CampaignModel { id: string; display_name: string; input_per_mtok: number; output_per_mtok: number; default: boolean;
  effort_levels: string[]; default_effort: string | null; max_output_tokens: number;
  /** v03.9.5-rc2: the output-token budget per effort (registry policy, thinking included) */
  output_tokens_by_effort?: Record<string, number> }
/** a generator-ready factory template (genuine evidence + techi-market-research/2 snapshot) */
export interface CampaignTemplate { template: string; strategy_id: string; timeframe: string; instrument?: string; server: string; snapshot: string }
/** v03.9.4-rc3: the evaluation inputs of an AI-generation campaign resolved by the server (OD-42 policy); problems = fail closed */
export interface CampaignDefaults {
  development: { dataset: string | null; cost_profile: string; gating_scenario: string; stress_scenarios: string[] };
  robustness: { enabled: boolean; dataset: string | null };
  limits: { max_iterations: number; max_duration_hours: number; backtests_per_version: number };
  problems: string[];
}
export interface CampaignGeneration { /** SF2: absent for local algorithmic research (no AI request) */ model?: string; effort?: string | null; objective?: string | null; templates: string[];
  retry_on_truncation?: boolean; /** v03.9.9 (H4) */ hybrid?: boolean; /** research style id (scalping/intraday/swing); absent = none */ style?: string;
  /** SF2: absent = AI research (the earlier body, byte for byte); local / hybrid_evolution evolve exactly one template */
  research_mode?: ResearchMode; /** SF2: only the fields the operator set (the server fills its defaults) */ evolution?: EvolutionBody }
/** SF2 (Strategy Factory 2.0): the three research modes (evolution.controller.RESEARCH_MODES) */
export type ResearchMode = "ai" | "local" | "hybrid_evolution";
/** SF2: the evolution settings of a local / hybrid evolution campaign (evolution.controller.DEFAULTS / BOUNDS) */
export interface EvolutionSettings {
  population: number; generations: number; max_evaluations: number; max_hours: number; finalists: number;
  mutation_rate: number; crossover_rate: number; immigrants: number; niche_cap: number; batch_size: number; min_trades: number; patience: number;
}
export type PopulationPhase = "waiting" | "screening" | "finalists" | "selection" | "complete" | "stopped";
/** SF2-10: the research director settings (evolution.director.DEFAULTS / BOUNDS; AI rounds only in hybrid evolution) */
export interface DirectorSettings { every: number; ai_rounds: number; candidates: number }
/** SF2: the evolution block of a campaign body: the numeric settings plus the optional director and learning */
export type EvolutionBody = Partial<EvolutionSettings> & { director?: DirectorSettings; learning?: boolean | "search_window";
  /** SF2.1: absent = techi-sf2-fitness/1 */
  fitness?: "techi-sf2-fitness/2";
  /** SF2.2: opts a NEW campaign into the structured research schema (needs fitness /2) and its mechanism controls */
  research_schema?: "techi-sf22-research/1"; mechanisms?: MechanismSettings;
  /** MI: the market information level (absent = price_only, the earlier body) */
  information?: InformationLevel;
  /** MI-02: common eligibility floor in bars (absent = none) */
  eligibility_floor?: number;
  /** v03.19.3 (techi-pairing/1): every random stream derives from this seed and the common configuration (absent =
   * the campaign-key streams) and the frozen research protocol the server enforces (absent = none) */
  pairing_seed?: number; protocol?: string };
/** v03.19.3: the effective randomness of an evolution campaign (read only) */
export interface PopulationRandomness { semantics: "paired" | "campaign_key"; format: string | null; pairing_seed: number | null;
  protocol: string | null; stream_seed: string | null; eligibility_floor: number | null }
/** MI (`techi-market-intelligence/1`): the information levels of SF2.2 evolution research */
export type InformationLevel = "price_only" | "price_regimes" | "price_regimes_external";
/** MI: `GET /research/campaigns/config` `market_intelligence` (features.registry.market_intelligence_view; absent on older servers) */
export interface MarketIntelligenceView {
  format: string;
  options: Array<{ id: InformationLevel; available: boolean; reason: string | null; feature_sets: string[] }>;
  feature_sets: Array<{ id: string; status: string; description?: string | null; provenance?: unknown; coverage?: unknown; warnings?: string[] | null }>;
}
/** SF2.2 (evolution.controller.MECHANISM_FAMILIES / DIRECTIONS): a hard allow-list of families, soft preference weights
 * (0.1..10, selected families only), a direction policy and the London / New York opening-range switch */
export type MechanismFamily = "trend_following" | "momentum" | "mean_reversion" | "pullback" | "breakout" | "volatility_filtered";
export type MechanismDirection = "any" | "two_sided" | "long_only" | "short_only";
export interface MechanismSettings { families: MechanismFamily[]; preferences?: Partial<Record<MechanismFamily, number>>;
  direction?: MechanismDirection; session_ranges?: boolean }
/** SF2.2 (``population.sf22``): the recorded rules of a Strategy Factory 2.2 campaign (every field optional) */
export interface PopulationSf22 { schema?: string; classifier?: string; operators?: string; entry_conflict?: string; crowding?: string;
  archive_per_signature?: number; benchmark_financing?: string }
/** SF2.2: what one generation's draws did (``history[].draws``): operators incl. reproduction, refused draws by reason */
export interface PopulationDraws { operators?: Record<string, number>; refused?: Record<string, number>; families?: Record<string, number> }
/** SF2.1: the campaign's frozen seed bank, progressive screening settings and telemetry (fitness /2 only) */
export interface PopulationEdge { format: string; bank: number; l2_seeds: number; l3_seeds: number; l3_threshold: number; quarter_min_trades: number;
  telemetry?: { jobs: number; level1_only: number; level2: number; level3: number; benchmark_simulations: number; benchmark_seconds: number } }
export interface PopulationDirectorRound { round: number; after_generation: number; ai: string | null; request?: string; seeded?: number;
  diagnosis?: { stagnation: boolean; low_diversity: boolean; dominant_family: string | null; dominant_share: number };
  directions?: Array<{ family: string; reason: string; members: number }> }
/** SF2 closure: is an independent validation span released (``research.spans``)? */
export interface ValidationAvailability { available: boolean; validation_spans: string[]; reserved_spans: string[]; notice: string }
/** SF2: the trial ledger counters (techi-sf2 accounting; the server nests them under ``counters``) */
export type PopulationLedgerCounter = "generated" | "invalid" | "duplicate" | "screened" | "screen_errors" | "selection_evaluated" | "finalists"
  | "formally_evaluated" | "formally_qualified" | "ai_generated" | "mutations" | "crossovers" | "immigrants" | "parameter_variants";
export type PopulationLedger = { format: string; counters?: Partial<Record<PopulationLedgerCounter, number>> } & Partial<Record<PopulationLedgerCounter, number>>;
export interface PopulationStress { trades: number | null; net: number | null; expectancy_r: number | null; profit_factor: number | null; max_drawdown: number | null }
export interface PopulationFinalist { id: string; version_id: string; niche: string; origin: string; front: number | null; objectives: Record<string, number | null> | null }
export interface PopulationLook { id: string; version_id?: string; status?: string; selected?: boolean; stress?: PopulationStress | null; registration_error?: string;
  /** SF2.1: the confirmation-bank edge of the look (rule /2) and a registration refused for lack of version capacity */
  edge?: { worst_edge_z: number | null; period_edge_z: number | null; level: number | null; status: string | null }; capacity_refused?: boolean }
/** SF2.1: the behavioural-duplicate grouping of the population (absent on earlier campaigns) */
export interface PopulationBehaviour { format: string; duplicates: number; groups: number; no_trade: number; representative: string;
  /** SF2.2: structurally different alternatives archived per behaviour signature */ archived?: number }
export interface PopulationWindow { start: string; end: string }
/** SF2: the evolution controller state of a local / hybrid evolution campaign (``population`` of the summary; absent for AI
 * research). A campaign that has not started its first generation reports only format, mode and phase "waiting". */
export interface CampaignPopulation {
  format: string; mode: ResearchMode; phase: PopulationPhase | null; generation?: number | null; config?: EvolutionSettings | null;
  partition?: { dataset: string; search: PopulationWindow; selection: PopulationWindow; rule: string } | null;
  pending_jobs?: number; members?: number; feasible?: number; niches?: Record<string, number>; niche_count?: number;
  history?: Array<{ generation: number; best_stress_net: number | null; best_expectancy_r: number | null; front_size: number; draws?: PopulationDraws; [k: string]: unknown }> | null;
  ledger?: PopulationLedger | null; burden?: number | null;
  finalists?: { frozen_sha256: string; members: PopulationFinalist[]; at: string } | null;
  selection?: { looks: PopulationLook[]; selected: number; registered: string[]; floor: number; at: string; job: string } | null;
  stop?: { reason: string; detail?: string; at: string; generation?: number } | null;
  /** ``result`` may also be "no_eligible_finalist" (with ``ineligible``: the candidates the finalist rule refused) */
  outcome?: { result: string; detail?: string; ineligible?: number; [k: string]: unknown } | null;
  selection_rule?: string | null;
  /** SF2.1: the finalist eligibility rule (e.g. techi-sf21-finalist-rule/1: ...) and the behavioural duplicates; both absent on earlier campaigns */
  finalist_rule?: string | null; behaviour?: PopulationBehaviour | null;
  /** SF2-10: the research director rounds and the frozen learning priors (absent when not configured) */
  director?: { format: string; rounds: PopulationDirectorRound[]; weights: Record<string, number> | null } | null;
  learning?: { format: string; status: string; memory_id?: string; family_weights?: Record<string, number> | null; note?: string;
    /** SF2.1 search-window learning (format techi-sf21-search-learning/1) */
    source?: string; campaigns?: string[]; provenance?: string; signals?: Record<string, Record<string, number>> } | null;
  /** SF2.1: the fitness format (techi-sf2-fitness/1 | /2), its ranked objectives and the edge settings / telemetry */
  fitness?: string; objective_keys?: string[]; edge?: PopulationEdge | null;
  /** SF2.2 (absent on earlier campaigns): the recorded rules, the mechanism settings and the families classified from the rules */
  sf22?: PopulationSf22 | null; mechanisms?: MechanismSettings | null; classified_families?: Record<string, number> | null;
  /** v03.19.3 (absent on an older server) */ randomness?: PopulationRandomness | null; eligibility_floor?: number | null;
}
export interface PopulationMember { id: string; version_id: string; generation: number; origin: string; parents: string[] | null; niche: string;
  status: string; feasible: boolean; objectives: Record<string, number | null> | null; diagnostics: Record<string, unknown> | null }
/** SF2: ``GET /research/campaigns/{key}/population[?generation=N]`` (read only; at most 200 members) */
export type CampaignPopulationView = Omit<CampaignPopulation, "members"> & { members: PopulationMember[] };
export interface CampaignAiRequest { id: string; kind: "generate" | "improve"; template: string; source: string | null; candidates: number;
  status: string; child?: string; cost_usd?: number; versions?: string[];
  /** candidates the registry refused at registration (the recorded count; generator refusals are in ``refusals``) */
  refused_candidates?: number; error?: string;
  /** P1-02 (techi-allocation-policy/1 campaigns only): every refusal by reason, and the structural-diversity ones */
  refusals?: { registration: number; structural_diversity: number; other_validation: number; /** techi-generator/9 */ feasibility?: number };
  diversity_refusals?: Array<{ candidate: number; position: number; mechanism: string | null; variant: string | null; reason: string }>;
  /** v03.9.8: the bounded recovery of a cut-off answer */
  retry_of?: string; effort?: string; retry?: { queued: boolean; request?: string; mode?: string; reason?: string };
  recovery?: { format: string; of: string; reason: string; effort: [string, string]; candidates: [number, number]; max_output_tokens: number };
  /** v03.9.9 (H5): provider-reported tokens of the call and the context compaction of the request */
  usage?: CampaignAiUsage; context?: { format: string; lessons: [number, number]; lesson_bytes: [number, number] };
  /** techi-generator/9: the objective before the call, every accepted idea before its backtest, and the slots left open */
  objective_check?: { refusals: IdeaNote[]; warnings: IdeaNote[] };
  screen?: { status: string; reason?: string; candidates: Array<{ candidate: number; strategy_id: string; signals?: number; refused: IdeaNote[]; warnings: IdeaNote[] }> };
  open_slots?: { asked: number; proposed: number; unexplained: number; open: Array<{ mechanism: string; reason: string; detail: string }> } }
export interface IdeaNote { code: string; text: string; text_msg?: MessageRef; version?: string }
export interface CampaignAiUsage { input_tokens: number | null; output_tokens: number | null; thinking_tokens: number | null;
  cache_creation_input_tokens: number | null; cache_creation_5m_input_tokens: number | null; cache_creation_1h_input_tokens: number | null;
  cache_read_input_tokens: number | null; cost_usd: number | null; prompt_layout: string | null; prompt_cache: boolean }
/** v03.9.8: AI requests apart from the backtests */
export interface CampaignGenerationSummary { requests: number; failed: number; recovered: number; failed_cost_usd: number;
  status: "complete" | "incomplete"; improvement_rounds: number; technical_attempts: number;
  /** v03.9.9 (H5) */ cost_usd?: number; cached_requests?: number; tokens?: Record<string, number>;
  /** v03.14.1: cost_usd by basis (reserved estimates without provider usage = billing unconfirmed) */
  confirmed_cost_usd?: number; unconfirmed_cost_usd?: number; unconfirmed_requests?: number }
export interface CampaignInput {
  name: string; mode: "existing" | "generate"; strategies: string[]; roles: Record<string, { kind: string; parent?: string }>;
  generation: CampaignGeneration | null;
  development: { dataset: string; cost_profile: string; gating_scenario: string; stress_scenarios: string[] };
  robustness: { enabled: boolean; dataset: string | null; /** H9 */ substitution?: RobustnessSubstitution;
    /** the operator accepts that robustness cannot run for strategies that read the bar spread (never set silently) */ acknowledge_unavailable?: boolean }; limits: CampaignLimits;
  exploratory_paper: { auto_enroll: boolean; max_strategies: number }; seed: number; note: string | null;
  /** Workstream 3 (techi-lifecycle-policy/1): the automatic lifecycle opt-in; absent on campaigns recorded before it */
  lifecycle?: { automatic: boolean; policy?: string; inherited_from?: string } | null;
}
/** Workstream 3: one lifecycle step of the policy (automatic, or waiting for a named gate) */
export interface LifecyclePolicyStep { id: string; automation: "automatic" | "gate"; gate: string | null; blocked_gate?: string;
  performed_by?: string; automatic_part?: string }
export interface LifecyclePolicy { format: string; default_automatic: boolean; actor: string; max_automatic_recoveries: number;
  steps: LifecyclePolicyStep[]; gates: Record<string, string>; never_automatic: string[] }
/** who takes the next step: the research orchestrator, an operator button (automation off) or a gate */
export interface LifecycleNext { kind: "automatic" | "gate" | "operator" | "none"; step: string | null; gate: string | null; detail?: string | null }
/** F25: a campaign linked under this one (recovery / continuation / robustness resumption), its stage and cost ceilings */
export interface LifecycleChild { key: string; relation: "recovery" | "continuation" | "robustness"; name: string | null; status: string;
  /** created by the lifecycle automation (a recorded lifecycle_automatic event), not by the operator */ automatic: boolean;
  zero_ai: boolean; max_ai_usd: number | null; max_backtests: number | null; result: string | null }
export interface CampaignLifecycleView { format: string; automatic: boolean; recorded: boolean; inherited_from: string | null;
  steps: LifecyclePolicyStep[]; events: Array<Record<string, unknown> & { at: string; event: string }>; next: LifecycleNext;
  /** F25 (additive, absent on an older server) */ max_automatic_recoveries?: number; children?: LifecycleChild[] }
export type CampaignEvaluationState = "complete" | "completed_with_technical_errors" | "incomplete";
export interface CampaignRow { key: string; version: number; name: string; mode: string; status: string; strategies: number; outcome: string | null;
  evaluation: CampaignEvaluationState | null; recovery_of: string | null; created_at: string; /** Workstream 3 */ lifecycle_automatic?: boolean;
  /** v03.19.3 (absent on an older server): local / hybrid_evolution / null and the evidence stage of the outcome */
  research_mode?: string | null; qualification_stage?: QualificationStage | null }
export type QualificationStage = "no_qualified_candidate" | "development_passed_robustness_pending" | "development_passed_robustness_failed"
  | "robustness_passed_validation_pending" | "qualified";
export interface CampaignsView {
  campaigns: CampaignRow[]; preset: CampaignInput | null; defaults?: CampaignDefaults;
  generation: { available: boolean; reason: string; models?: CampaignModel[]; templates?: CampaignTemplate[] };
  limits_max: CampaignLimits; trial_accounting: { n_raw: number; n_sel: number; binding: string; format: string };
  /** SF2 closure: independent validation availability (absent on an older server) */
  validation?: ValidationAvailability;
  exploratory_label: string; statuses: string[]; actions: CampaignActionName[];
  styles?: StyleAvailability | null;
  /** Workstream 3: the automatic lifecycle policy (the creation toggle defaults to default_automatic) */
  lifecycle_policy?: LifecyclePolicy;
}
export interface StyleReason { code: string; capability?: string; detail: string }
/** H7: a stated limitation of a cost profile the style relies on (e.g. swap from one current broker specification) */
export interface StyleLimitation { code: string; cost_profile: string; detail: string; historical_rates?: string | null; spec?: unknown }
export interface StyleProfile { id: string; label: string; description: string; timeframes: string[]; holding: { min_minutes: number; max_minutes: number };
  time_exit?: unknown; requires?: unknown; diagnostics?: unknown; day_exit?: unknown; status: "available" | "unavailable"; reasons: StyleReason[]; cost_profiles?: string[]; limitations?: StyleLimitation[];
  timeframe_status?: Record<string, { available: boolean; reasons: StyleReason[]; datasets?: unknown; templates?: unknown; exit_bounds?: { max_bars: [number, number] } }> }
export interface StyleAvailability { format: string; engine?: string; rule?: string; profiles: StyleProfile[] }
export interface CapabilityView {
  datasets: Array<{ stage: string; dataset: string; registered: boolean; source: string | null; source_kind: string | null; timeframe: string | null;
    capabilities: string[]; strategy_timeframes: string[]; acknowledged_unavailable: "operator" | "inherited" | null }>;
  cost_model: { profile: string; registered: boolean; account_type: string | null; spread_model: string | null; spread_bases?: string[]; swap_modelled: boolean;
    swap_basis: string | null; commission_basis: string | null; scenarios?: string[]; staged_scenarios?: string[]; latency_simulated: boolean } | null;
  strategies: Array<{ version: string; role: string; strategy_id: string; timeframe: string; reads_bar_spread: boolean;
    stages: Record<string, "ok" | "disabled" | { code: string; detail: string; capability?: string }> }>;
  refused_at_creation?: unknown;
}
export interface CampaignStyleView { format: string; id: string; label: string; holding: { min_minutes: number; max_minutes: number }; timeframes: string[];
  requires?: unknown; diagnostics?: unknown; unmet?: string[]; versions?: Record<string, { style: string | null; problems: string[] }> }
export interface CampaignRun { role: string; scenario: string; job_state: string; error: string | null; evidence: string | null;
  trades?: number; net?: number; profit_factor?: number | null; expectancy_r?: number | null; max_drawdown?: number | null;
  benchmark_p95?: number | null; benchmark_median?: number | null; g2_pass?: boolean | null; gates?: Record<string, string>;
  benchmark_v2?: BenchmarkV2View; /** H9 */ unavailable?: CampaignUnavailable;
  /** Market Intelligence P0: development folds / diagnostics (non-gating; absent for earlier evidence) */
  development_diagnostics?: DevelopmentDiagnosticsView;
  /** P1-01: execution-adjusted gross (techi-allocation-policy/1 campaigns only; null = diagnostics unavailable) */
  gross?: number | null }
/** H9: a stage the dataset cannot run (a missing capability; never submitted, never a technical failure). */
export interface CampaignUnavailable { code: string; capability: string; source_kind: string; features: string[]; detail: string;
  stage?: string; dataset?: string; strategy_version?: string }
/** H9: the recorded dataset substitution of a robustness resumption. */
export interface RobustnessSubstitution { of: string; from: string; to: string; reason: string[]; versions: string[];
  dataset: { key: string; source: string; source_kind: string; timeframe: string; server: string | null; first_utc: string; last_utc: string };
  experiment: string | null; note: string }
export interface RobustnessDataset { key: string; sha256: string; source: string; source_kind: string; timeframe: string;
  server: string | null; first_utc: string; last_utc: string }
/** WA-1 design R (AQ #29): the gap policy of an evaluation (absent = legacy techi-aggregate/1) and the optional
 * `gap_policy` of the recovery / robustness creation routes (an explicit operator methodology change of a legacy parent). */
export type GapPolicy = "source_minutes/1";
export interface CampaignMethodologyChange { of: string; gap_policy: { from: GapPolicy | null; to: GapPolicy }; reason: string; note: string }
/** v03.9.3-rc2: a failed run in readable form (technical: no evidence exists; never a financial reason or a lesson). */
export interface CampaignTechnicalFailure { scenario: string; code: string; reason: string; detail: string; kind: "technical"; strategy_version?: string; stage?: string }
export interface CampaignStage { status: string; runs: CampaignRun[]; cost_sensitivity: number | null; reasons: string[]; technical?: CampaignTechnicalFailure[];
  /** H9 */ unavailable?: CampaignUnavailable }
export interface CampaignEvaluation { strategy_version: string; stages: Record<string, CampaignStage> }
/** P0-06: the derived (read-time) verdict of a development candidate; "qualified" only with a formal qualification record. */
export type CampaignVerdict = "qualified" | "robust_candidate" | "development_candidate_robustness_pending"
  | "development_candidate_robustness_incomplete" | "robustness_failed";
export interface CampaignOutcome {
  result: string; reason?: string; rule?: string;
  candidates: Array<{ strategy_version: string; robustness: string | null; worst_expectancy_r: number | null; worst_profit_factor: number | null; cost_sensitivity: number | null }>;
  rejected: Array<{ strategy_version: string; reasons: string[] }>;
  incomplete: Array<{ strategy_version: string; status: string; reasons: string[]; technical?: CampaignTechnicalFailure[] }>;
  evaluation?: CampaignEvaluationState; technical_failures?: CampaignTechnicalFailure[];
  exploratory_paper?: Array<{ strategy_version: string; eligible: boolean; label: string; auto_enroll: boolean; reason: string }>;
  executions?: number;
  /** P1-01 (techi-allocation-policy/1 hybrid campaigns only) */
  exploration?: CampaignExploration;
}
export interface CampaignSummary extends Omit<CampaignInput, "limits"> {
  key: string; version: number; status: string; limits: CampaignLimits;
  /** P1-01 / P1-02: present only on campaigns recorded with the allocation policy (techi-allocation-policy/1) */
  allocation_policy?: string;
  events: Array<{ at: string; event: string; [k: string]: unknown }>;
  generated: Array<{ version: string; parent: string | null; hypothesis: string | null; cost_usd: number;
    /** v03.9.9 (H4) */ origin?: string; optimization?: { space_root: string; seed: string; point: Record<string, number>;
      changes: Array<{ path: string; from: number; to: number }> }; parameter_space?: { format: string; parameters: Array<{ path: string; values: number[] }> } }>;
  iterations: Array<{ at: string; source: string; hypothesis?: string; version?: string; result?: string; cost_usd: number }>;
  experiment: string | null; names: Record<string, { strategy_id: string; version: string }>;
  progress: { planned: number; by_state: Record<string, number>; problems: Array<Record<string, string>>; /** H9 */ unavailable?: number };
  evaluations: Record<string, CampaignEvaluation>; outcome: CampaignOutcome | null;
  /** P0-06: version -> verdict of every development candidate (derived on read, never stored) */
  verdicts?: Record<string, CampaignVerdict>;
  /** the outcome as shown: a recorded outcome is never rewritten; one recorded before rc2 is re-read (derived_at_read) */
  outcome_view: { result: string; recorded_result: string; evaluation: CampaignEvaluationState; derived_at_read: boolean;
    technical_failures: CampaignTechnicalFailure[]; runs: number; runs_with_evidence: number; summary: string;
    backtests?: { runs: number; with_evidence: number; technical_failures: number }; ai_requests?: { failed: number; failed_cost_usd: number; /** v03.14.1 */ unconfirmed_cost_usd?: number };
    /** H9 */ unavailable?: CampaignUnavailable[] } | null;
  generation_summary?: CampaignGenerationSummary;
  recoverable: number; recovered_by?: string | null;
  ai?: CampaignAiRequest[] | null;
  recovery?: { of: string; attempt: number; failed: string[]; experiment: string | null; note: string; /** 2026-12-08: failed robustness jobs are re-planned too */ scope?: "all_stages" } | null;
  /** WA-1 design R: absent / null = legacy gap semantics (campaigns recorded before) */
  evaluation?: { gap_policy: GapPolicy } | null;
  methodology_change?: CampaignMethodologyChange | null;
  /** v03.9.6 */
  continuation?: { of: string; parent: string | null; selection: "merit" | "manual"; improved_before: string[]; depths: Record<string, number>;
    experiment: string | null; note: string } | null;
  allocation?: { total: number; initial: number; reserved_for_improvement: number; rounds: number; per_round: number;
    /** v03.9.9 (H2); SF2.1: ``rounds_guaranteed`` = the rounds the reserved capacity covers (never a promise that they run) */
    rounds_guaranteed?: number; rounds_possible?: number;
    /** SF2.1: evolution campaigns created with version_allocation only (absent before and for AI research) */
    finalists?: number; finalists_requested?: number; unallocated?: number };
  /** WS-A D-2: the backend-authoritative capacity (null: unreadable); absent on older servers */
  effective_allocation?: EffectiveAllocation | null;
  /** WS-A D-1: the style-aware evaluation resolution recorded at creation (new style campaigns only) */
  style_resolution?: CampaignStyleResolution;
  /** WS-A D-5: a hybrid continuation's continued parameter spaces (absent: none recorded) */
  inherited_spaces?: Record<string, { parameters: Array<{ path: string; values: number[] }>; space_root: string;
    origin?: string | null; parent?: string | null; campaign?: string | null }>;
  budget?: { max_ai_usd: number; spent_usd: number; remaining_usd: number; ceiling_usd: number; /** v03.14.1 */ unconfirmed_usd?: number;
    /** MI-W1: false for Local research (no AI budget: 0 usable); absent = applicable. ``recorded_max_ai_usd`` = the stored limit */
    applicable?: false; recorded_max_ai_usd?: number;
    next_call: { model: string; effort: string; output_tokens: number; output_usd: number | null; last_reserved_usd: number | null } | null };
  lineage?: CampaignLineage[];
  evolution?: CampaignEvolution;
  /** v03.9.9 (H4): hybrid parameter exploration (full dashboard integration in H6) */
  optimization?: CampaignOptimization;
  stop?: { reason: string; detail: string } | null;
  continued_by?: string | null;
  /** H9: development candidates without robustness, the missing capability and the compatible registered datasets */
  capability_view?: CapabilityView | null;
  dataset_capabilities?: { unavailable?: Array<{ stage: string; version: string; role: string; strategy_id: string; acknowledged: boolean; code: string;
    capability?: string; features?: string[]; detail: string }> } | null;
  style?: CampaignStyleView | null;
  robustness_resumption?: { versions: string[]; missing_capabilities: string[]; datasets: RobustnessDataset[]; open: string | null } | null;
  /** Workstream 3: the automation state (opt-in, linked steps, automatic events, the next automatic action or gate) */
  lifecycle_view?: CampaignLifecycleView | null;
  /** F5: at most one recommended operator action (null: the orchestrator acts or nothing further); absent on older servers */
  next_action?: CampaignNextAction | null;
  /** SF2: the evolution controller state (local / hybrid evolution campaigns only; absent for AI research) */
  population?: CampaignPopulation | null;
  /** F5: the root campaign's name and the recorded chain (root first) of a linked campaign; null for an original campaign */
  root_name?: string | null;
  campaign_lineage?: Array<{ key: string; relation: "recovery" | "continuation" | "robustness" | null; name: string }> | null;
}
/** F5: one recommended operator action of a campaign (campaigns.next_action) */
export interface CampaignNextAction {
  action: "start" | "resume" | "recovery" | "robustness" | "continuation" | "dataset_admission";
  step: string | null; gate: string | null; kind: "gate" | "operator"; detail: string | null; reauth: boolean;
  method: "POST" | null; path: string | null; performed_by: "operator" | "host_command"; blocked: string | null;
  params: { action?: string; jobs?: number; dataset?: string; versions?: number };
}
export interface ExploratoryPaperView { released: boolean; label: string; broker_orders: string;
  enrollments: Array<{ key: string; strategy_version: string; status: string; reason: string; label: string; state: Record<string, unknown> | null }> }

/** F4 (wave 4): the operator actions inbox `GET /operator/actions` (`techi-operator-actions/1`). Read only: the
 * endpoint never performs an action (`executable` is always false); the page linked by `link` does, with a fresh
 * re-authentication where `reauth_required`. `gate` is a key of the lifecycle policy's gates or `ea_control`. */
/** `info` = optional (an optional continuation, the review of a legacy campaign): listed, never in `count`. */
export type OperatorActionSeverity = "critical" | "warning" | "action" | "info" | "blocked";
export interface OperatorAction {
  id: string;
  gate: string;
  kind: string;
  severity: OperatorActionSeverity;
  title: string;
  title_msg: MessageRef;
  /** stored text recorded by the orchestrator (shown as written) */
  detail: string | null;
  target: { type: "campaign" | "approval_request" | "strategy_version" | "ea_portfolio" | string; id: string; label: string | null };
  link: string;
  reauth_required: boolean;
  performed_by: "dashboard" | "host_command";
  executable: false;
  blocked: string | null;
  blocked_msg: MessageRef | null;
  since: string | null;
}
export interface OperatorActionsView {
  format: string;
  generated_at: string;
  /** only the actions that block progress (the navigation badge): never blocked or optional (info) ones */
  count: number;
  blocked_count: number;
  optional_count: number;
  actions: OperatorAction[];
  gates: Array<{ id: string; description: string; count: number; optional: number }>;
  sources: Record<string, "ok" | "unavailable" | "error">;
  truncated: boolean;
  /** every capped source that was cut (campaigns, campaign_details, approvals, paper_versions, native_versions, ea_portfolios) */
  truncated_sources: string[];
  notice: string;
  notice_msg: MessageRef;
}

// F10 (wave 4): the unified PAPER / DEMO read model GET /paper-demo/ledger (techi-paper-demo-ledger/1). Missing values are
// null (never estimated); totals are per mode only, so simulated PAPER and broker-executed DEMO amounts never add up.
export type LedgerMode = "exploratory_paper" | "ea_experimental_paper" | "ea_qualified_paper" | "ai_signal_paper" | "demo";
export type LedgerBasis = "simulated" | "broker";
export interface LedgerRow {
  id: string;
  /** the table it was read from: config_versions:exploratory_paper | ea_trades | signal_paper_trades | execution_deals */
  source: string;
  mode: LedgerMode;
  basis: LedgerBasis;
  strategy_version: string | null;
  terminal: string | null;
  /** EA portfolio, exploratory enrollment key or the EA portfolio of a DEMO deal */
  portfolio: string | null;
  symbol: string | null;
  side: string | null;
  volume: number | null;
  opened_at: string | null;
  closed_at: string | null;
  /** open | closed (trades) or deal (execution_deals) */
  status: "open" | "closed" | "deal";
  /** in | out | inout ... for a DEMO deal, else null */
  deal_entry: string | null;
  net: number | null;
  gross: number | null;
  currency: string | null;
}
export interface LedgerAmount { currency: string | null; net: number | null; gross: number | null }
export interface LedgerTotal {
  mode: LedgerMode;
  basis: LedgerBasis;
  rows: number;
  open: number;
  closed: number;
  /** closed rows whose result is not recorded (never counted in a net) */
  unknown: number;
  /** one entry per recorded currency (null = not recorded); closed rows only */
  amounts: LedgerAmount[];
}
export interface LedgerExcludedSource { source: string; decision: string | null; label: string; label_msg: MessageRef }
export interface PaperDemoLedgerView {
  format: string;
  filters: { mode: LedgerMode | null; strategy_version: string | null; terminal: string | null };
  limit: number;
  modes: LedgerMode[];
  rows: LedgerRow[];
  next_cursor: string | null;
  totals: Partial<Record<LedgerMode, LedgerTotal>>;
  excluded_sources: LedgerExcludedSource[];
  notice: string;
  notice_msg: MessageRef;
}

/** P2-02: the creation form's configuration (GET /research/campaigns/config when the server offers it; otherwise the
 * same keys of the campaign list). */
export type CampaignConfigView = Pick<CampaignsView, "preset" | "defaults" | "generation" | "limits_max" | "styles" | "statuses" | "actions" | "lifecycle_policy">
  & { /** MI: the config route only (absent on older servers and in the campaign list) */ market_intelligence?: MarketIntelligenceView | null };
/** P2-02: a registered robustness dataset that can run the campaign's templates (an MT5 export ranked first). */
export interface CampaignRobustnessOption { key: string; sha256: string; source: string | null; source_kind: string; timeframe: string | null;
  server: string | null; first_utc: string; last_utc: string }
/** P2-02: `POST /research/campaigns/validate` (`techi-campaign-validation/1`): what create would report; never records. */
export interface CampaignValidation {
  format: string;
  /** null with `busy`: the server could not check now (a real write held the lock); never "invalid" */
  valid: boolean | null;
  busy?: boolean;
  /** exactly what POST /research/campaigns reports for the same body (the first refusal), or a request-model problem */
  problems: Array<{ error: string; field: string | null; message: string }>;
  /** further independent checks of the same rules (round capacity, protected span, dataset capability, style) */
  checks: Array<{ check: string; field: string; message: string; message_msg?: MessageRef }>;
  capacity: { total: number; initial: number; reserved_for_improvement: number; rounds: number; per_round: number;
    rounds_guaranteed: number; rounds_possible: number; python_exploration?: number;
    /** SF2.1: evolution bodies only */ finalists?: number; finalists_requested?: number; unallocated?: number } | null;
  records: false;
  suggestions: {
    robustness: { dataset: CampaignRobustnessOption | null; options: CampaignRobustnessOption[]; current_compatible: boolean | null } | null;
    allocation: { limits: Partial<CampaignLimits>; python_exploration: number | null; valid: boolean; notes: string[];
      /** SF2.1: evolution bodies only */ finalists?: number } | null;
  };
  /** WS-A D-1: the style-aware evaluation resolution of the body's style (null: no generation block); absent on older servers */
  evaluation?: EvaluationResolution | null;
  /** WS-A D-2: the backend-authoritative capacity of the body (null: the body cannot be read); absent on older servers */
  effective_allocation?: EffectiveAllocation | null;
}

/** WS-A D-2 (`techi-effective-allocation/1`): the campaign's effective allocation, computed by the backend from its
 * limits AND its evaluation (never a fixed backtests-per-version). */
export interface EffectiveAllocation {
  format: string;
  /** F21: follows generation.research_mode (local / hybrid_evolution), else Python exploration (hybrid) or AI only */
  mode: "hybrid" | "ai_only" | "local" | "hybrid_evolution";
  /** F21 (additive, absent on an older server): the research mode, whether Python exploration runs, whether any AI request is made */
  research_mode?: ResearchMode;
  python_exploration?: boolean;
  uses_ai?: boolean;
  /** F21: the external AI budget the campaign may spend (0: local research makes no AI request; null: unknown) */
  max_ai_usd?: number | null;
  backtests_per_version: number;
  development_backtests_per_version: number;
  robustness_enabled: boolean;
  initial_versions: number;
  /** SF2.1: the evolution finalists' versions (evolution campaigns created with version_allocation only) */
  finalist_versions?: number;
  ai_rounds: number;
  ai_versions_per_round: number;
  /** the AI reserve: versions kept for the configured AI rounds */
  ai_improvement_versions: number;
  python_variants_first_opportunity: number;
  /** what limits the Python room at the first opportunity (null: AI only) */
  python_room_limited_by: "optimization_cap" | "versions" | "backtests" | null;
  existing_backtests: number;
  first_opportunity_planned_backtests: number;
  first_opportunity: { left_campaign: number; left_versions: number; left_backtests: number; room: number } | null;
  development_backtests: number;
  /** an upper bound: robustness runs only for versions that pass */
  robustness_backtests: number;
  reserved_backtests: number;
  max_backtests: number | null;
  /** the smallest max_backtests with which the first opportunity holds the AI reserve and (hybrid) one Python variant */
  min_max_backtests: number;
  /** every version's full plan, capped by the hard limit: the dashboard's default max_backtests */
  default_max_backtests: number;
  rule: string;
}

/** WS-A D-1 (`techi-evaluation-resolution/1`): the development evaluation a campaign of a style uses, resolved by the
 * backend from the registered cost profiles; never substituted into a body by the server. */
export interface EvaluationResolution {
  format: string;
  style: string | null;
  rule: string;
  default_profile: string;
  status: "resolved" | "refused";
  /** style_unsatisfiable | invalid_style when refused */
  code: string | null;
  development: { cost_profile: string; gating_scenario: string; stress_scenarios: string[] } | null;
  requires: { cost: string[]; stress_scenarios: string[]; engine: string[] } | null;
  reason: string;
  candidates: Array<{ profile: string; name: string | null; relation: "default" | "financing_derivative" | "other"; satisfies: boolean; missing: string[] }>;
  development_backtests_per_version?: number;
  financing: { swap_modelled?: boolean | null; swap_basis?: string | null; swap_application?: string | null;
    swap_historical_rates?: string | null; swap_spec?: Record<string, unknown> | null; swap_stress_scenarios?: string[] | null } | null;
  limitations: StyleLimitation[];
  /** scenario -> staged in the research input store (null: not checked) */
  staged: Record<string, boolean> | null;
  problems: string[];
}

/** WS-A D-1: the style-aware resolution recorded at creation of a new style campaign (absent before). */
export interface CampaignStyleResolution {
  format: string; style: string; reason: string; matches: boolean; limitations: StyleLimitation[];
  resolved: { cost_profile: string; gating_scenario: string; stress_scenarios: string[] };
  chosen: { cost_profile: string; gating_scenario: string; stress_scenarios: string[] };
}

/** WS-A D-3 (`techi-continuation-parents/1`, GET /research/campaigns/{key}/continuation-parents): which evaluated
 * version may start a continuation (manual) and whether a continuation by merit could select a parent. Read only. */
export interface ContinuationParents {
  format: string;
  key: string;
  parent_sample: number;
  policy: string;
  continuable: boolean;
  refusal: { code: string; message: string } | null;
  versions: Array<{ version: string; eligible: boolean; kind: string | null; reason: string | null; trades_min: number | null;
    elite: boolean; pareto_front: boolean; merit_kind: string | null; merit_selectable: boolean }>;
  merit: { eligible: boolean; code: string | null; would_select: { version: string; kind: string; reason: string } | null; reason: string } | null;
  /** WS-G: an AI-only (non-hybrid) continuation is refused with this (e.g. development_candidate); hybrid is not */
  ai_only_refusal?: { code: string; message: string } | null;
}

// AD-05 / AD-06: market factor studies (techi-factor-study/1, FS-1 catalog techi-fs1/1). Exploratory development-data
// screening: never evidence, a gate, a qualification, a strategy or a generator input.
export type FactorClass = "PROMISING_EXPLORATORY" | "WEAK" | "REJECTED" | "INCONCLUSIVE";
export interface FactorRow {
  factor: string; h: number; n_events: number; n_days: number; n_eff: number; rho1: number;
  gross: number | null; net_base: number | null; net_combined_stress: number | null;
  cost_base: number | null; cost_combined_stress: number | null;
  edge: number | null; edge_ci_low: number | null; edge_ci_high: number | null;
  p: number; p_bootstrap?: number; p_cluster?: number; blocks?: number; effect_size: number | null; mde: number | null;
  folds: Array<{ n: number; edge: number | null }>; folds_positive: number;
  long: { n: number; net_combined_stress: number | null }; short: { n: number; net_combined_stress: number | null };
  regime: { high_vol: number | null; low_vol: number | null };
  sessions: Record<string, number | null>; concentration_top5pct_days: number | null; bh_discovery?: boolean;
}
export interface FactorSpan {
  span_id: string; dataset: string; window: { start: string; end: string }; costs: { base: string; combined_stress: string };
}
export interface FactorStudy {
  key: string; format: string; catalog: string; catalog_sha256: string; protocol: Record<string, unknown>;
  protocol_sha256: string; name: string; status: "draft" | "running" | "finished" | "cancelled"; looks: number;
  spans: FactorSpan[]; jobs: Array<{ span_id: string; job: string; job_id: string }>;
  created_at?: string; started_at?: string; notice: string;
  results: null | {
    spans: Array<{ span_id: string; state: string; h1_bars: number | null; first_bar: string | null; last_bar: string | null }>;
    rows: Record<string, FactorRow[]>; complete: boolean; recorded_at: string;
    classification: { rows_tested: number; bh_q?: number; factors: Record<string, { class: FactorClass; rows: number; bh_discoveries: number }> };
  };
  budget?: FactorBudget;
}
export interface FactorBudget { catalog: string; cap: number; used: number; left: number; unit: string }
export interface FactorStudiesView {
  catalog: { catalog: string; catalog_sha256: string; factors: string[]; mechanisms: Record<string, string>; horizons: number[];
    protocol: Record<string, unknown>; cap: number; notice: string };
  budget: FactorBudget;
  studies: Array<{ key: string | null; name: string; status: string; looks: number; protocol_sha256: string; spans: string[];
    classes: Record<string, FactorClass>; created_at?: string }>;
  datasets: Array<{ key: string; sha256: string | null; source: string | null; broker: string | null; timeframe: string | null;
    first_utc: string | null; last_utc: string | null; rows: number | null; span_class: string | null; spans: string[] | null }>;
  notice: string;
}
export interface FactorStudyInput { name: string; spans: Array<{ dataset: string; costs: { base: string; combined_stress: string }; window: { start: string; end: string } }> }

// G4-C confirmatory governance (techi-g4c/1): ledger, claims, the operator's activation
export interface ConfirmatoryClaim {
  key: string; format: string; status: string; hypothesis: string; family: string; mechanism?: string;
  strategy_version: string; parameters_sha256: string; cost_model_sha256: string;
  primary_endpoint: { statistic: string; direction: string; min_t: number };
  windows: Array<{ start: string; end: string }>; null_controls: Array<Record<string, unknown>>;
  data: { source: string; dataset_id: string }; preregistration_sha256?: string;
  approved_at?: string; look_claimed_at?: string; result?: ConfirmatoryResult | null;
  /** v03.21.2: the one-time execution (authorization, launch, recording) and its outcome. */
  execution?: { format: string; phase: "authorized" | "launched" | "recorded"; authorized_at: string; authorized_by?: string;
    protocol_sha256: string; engine_sha256: string; dataset_id: string; cost_model_sha256: string; execution_id: string;
    launched_at?: string; launch_name?: string; recorded_at?: string;
    launcher?: { returncode?: number | null; refused?: string | null; started?: string; finished?: string; stderr?: string;
      telemetry?: ExecutionTelemetry | null } } | null;
  verdict?: "pass" | "fail" | "inconclusive" | "failed_technical" | "advisory" | null;
  failure?: string | null; finished_at?: string | null;
  evidence?: { file: string; sha256: string; bytes: number; digest?: string | null } | null;
}
export interface ConfirmatoryResult {
  decision: string; reason?: string; t?: number; min_t?: number; alpha?: number; family_alpha?: number; n_conf?: number;
  dsr?: number; sharpe?: number; t_eff?: number; hac_t?: number; hac_p?: number; binding?: boolean; status?: string;
  checks?: Record<string, boolean>;
}
export interface ConfirmatoryProtocolSummary {
  protocol_sha256: string; claim: string; engine_sha256: string; cost_model_sha256: string; cost_recomputed: string;
  dataset_id: string; source: string; symbol: string; partitions: number; first_partition: string; last_partition: string;
  rows: number; primary_events: number; control_events: number; primary_by_kind: Record<string, number>;
  read_window: { pre_s: number; post_s: number }; read_span: [string, string]; parameters: Record<string, number>;
  cost_scenarios: Record<string, Record<string, unknown>>; endpoint_scenario: string;
  endpoint?: Record<string, unknown>; statistics?: Record<string, unknown>;
}
export interface ConfirmatoryFrozen {
  claim_body: Record<string, unknown>; claim_body_sha256: string; protocol: ConfirmatoryProtocolSummary | null;
}
export interface ConfirmatoryExecution {
  format: string; claim: string; status: string; ready: boolean;
  checks: Array<{ id: string; ok: boolean; detail: string }>;
  protocol: ConfirmatoryProtocolSummary | null;
  confirm: { claim: string; protocol_sha256: string; engine_sha256: string; dataset_id: string; cost_model_sha256: string };
  warning: string;
  host_register: { reported_at: string; entries: Array<Record<string, unknown>>; error?: string | null } | null;
}
export interface ConfirmatoryView {
  ledger: { n_conf: number; claims_counted: number; alpha_spent: number; lifetime_alpha: number; binding_active: boolean;
    families: Array<{ family: string; index: number; alpha: number; units: number; members: string[] }>;
    burned_windows: Array<{ start: string; end: string; claim: string }>; rule: string };
  claims: ConfirmatoryClaim[];
  binding_active: boolean;
  activation: { status: string; activated_at?: string; activated_by?: string; acceptance_sha256?: string; deactivated_at?: string } | null;
  acceptance: { evidence: string; sha256: string; rule: string; hac_method: string; dsr_threshold: number; lifetime_alpha: number };
  notice: string;
}

// v03.22.0 (U1): the unified execution monitor (techi-execution-monitor/1). Missing values are null = "Not available".
export type ExecutionState = "draft" | "awaiting_approval" | "queued" | "preparing" | "running" | "waiting" | "finalizing"
  | "completed" | "failed" | "interrupted" | "cancelled" | "inconclusive" | "stale";
export interface ExecutionTelemetry {
  name?: string | null; kind?: string | null; started?: string | null; sampled_at?: string | null;
  memory_current_bytes?: number | null; memory_peak_bytes?: number | null; cpu_usec?: number | null;
  memory_limit_bytes?: number | null; cpus?: number | null; wall_seconds?: number | null; container?: string | null;
  finished?: string | null; returncode?: number | null; refused?: string | null; duration_s?: number | null;
  live?: boolean; stale?: boolean;
}
export interface ExecutionItem {
  id: string; type: string; ref: string | null; title: string | null; state: ExecutionState; backend_state: string | null;
  phase: string | null; started_at: string | null; finished_at: string | null; elapsed_s: number | null;
  heartbeat_at: string | null; worker: string | null; progress: { done: number | null; total: number | null } | null;
  telemetry: ExecutionTelemetry | null; queue_position: number | null; wait_reason: string | null; last_event: string | null;
  technical_outcome: string | null; financial_verdict: string | null; verdict_basis: string | null; link: string | null;
  irreversible: boolean | null;
}
export interface ExecutionMonitor {
  format: string; at: string; states: ExecutionState[]; counts: Record<ExecutionState, number>; active: number;
  items: ExecutionItem[];
  worker: { last_seen: string | null; stale: boolean; sandbox: ExecutionTelemetry | null;
    leases: { active?: number; expired?: number; stuck?: boolean; oldest_queued_age_seconds?: number | null } & Record<string, unknown> };
  ai_schedule: { enabled: boolean; interval_minutes: number | null; max_runs_per_day: number | null; runs_today: number; instruments: string[] | null };
  recent_sandboxes: ExecutionTelemetry[]; notice: string;
}
export interface ExecutionsActive {
  format: string; at: string; active: number; jobs_queued: number; jobs_running: number; analysis: number;
  confirmatory_looks: string[]; campaigns_running: number; studies_running: number;
}
export interface ProgramSummary {
  format: string; at: string;
  campaigns: { total: number; by_status: Record<string, number>; by_mode: Record<string, number>; by_outcome: Record<string, number>; qualification_stages: Record<string, number> };
  strategy_versions: number;
  ledger: { status: string | null; n_sel: number | null; n_raw: number | null; components: Record<string, number | null> };
  confirmatory: { n_conf: number; alpha_spent: number; lifetime_alpha: number; alpha_left: number; binding_active: boolean;
    claims: Array<{ key: string; status: string; verdict: string | null; family: string }> };
  factor_studies: { total: number; by_status: Record<string, number>; budget: { cap: number; used: number; left: number } };
  jobs: Record<string, number>; qualified_strategies: number;
  failed_hypotheses: { confirmatory: number; campaigns_without_candidate: number };
  budgets: { campaign_ai_ceiling_usd: number; fs1_looks_left: number; confirmatory_alpha_left: number };
  stages: Array<{ id: string; meaning: string }>; notice: string;
}
export interface DataGovernanceSpan {
  id: string; class: string; label: string; start: string; end: string | null; status: string; provider: string;
  permitted_use: string | null; exposure: string; source: string | null;
}
export interface DataGovernance {
  format: string; spans: DataGovernanceSpan[]; validation_exclusions: Array<{ start: string; end: string; reason: string }>;
  span_register_sha256: string; confirm_register_sha256: string; remaining_confirmatory: string; notice: string;
}
export interface ResultStats { n: number; mean_r: number; median_r: number; sd_r: number; win_rate: number; profit_factor: number | null; sum_r: number }
export interface ConfirmatoryResultSummary {
  format: string; claim: string; verdict: string | null; technical_outcome: string; decision: ConfirmatoryResult | null;
  evidence: { file: string; sha256: string; bytes: number; digest?: string | null } | null;
  protocol_sha256: string; engine_sha256: string; endpoint_scenario: string; primary_events: number; evaluated: number;
  controls_evaluated: number; refused: Record<string, number>;
  scenarios: Record<"primary" | "control", Record<string, ResultStats | null>>;
  by_kind: Record<string, ResultStats | null>; by_year: Record<string, ResultStats | null>;
  fills: Record<string, Record<string, number>>; counters: Record<string, Record<string, number>>;
  duration_s: number | null; telemetry: ExecutionTelemetry | null; notice: string;
}

/** P1 (2026-12-21): GET /research/scalp-study, the preregistered scalping study (``techi-scalp-study-view/1``; not a campaign, never a decision). */
export interface ScalpStudyRow {
  job_id: string; variant: string; hypothesis: string; strategy_version: string; scenario: string | null; cost_model: string; stage: string | null;
  state: string; backend_state: string; attempts: number; worker: string | null; error: string | null;
  created_at: string | null; started_at: string | null; finished_at: string | null; run_seconds: number | null; peak_memory_bytes: number | null;
  evidence_id: string | null; trades: number | null; net: number | null; financial_verdict: string | null; engineering_verdict: string | null;
}
export interface ScalpStudyStage {
  stage: string; window: { start: string; end: string }; status: string; planned: number | null; planned_basis: string; submitted: number;
  counts: { queued: number; leased: number; succeeded: number; failed: number; stale: number }; finished: number; running: number;
  progress_pct: number | null; remaining: number;
}
export interface ScalpStudyView {
  format: string; at: string;
  study: {
    format: string; prereg_path: string; prereg_sha256: string; instrument: string; timeframe: string; is_campaign: boolean;
    variants: { id: string; hypothesis: string; strategy_version: string }[]; scenarios: string[]; blocked: Record<string, unknown>;
  };
  status: string; current_stage: string; progress_pct: number | null; stages: ScalpStudyStage[];
  totals: { queued: number; leased: number; succeeded: number; failed: number; stale: number; submitted: number };
  parallel: { study_running: number; all_running: number; stale_leases: number };
  /** A projection of the observed completion rate, never a commitment; null below three finished jobs. */
  eta_projection: { kind: string; remaining: number; finished_used: number; rate_per_hour: number; seconds_remaining: number; projected_finish_at: string; basis: string } | null;
  datasets: { sha256: string; stages: string[]; detail: { symbol?: string | null; partition?: string | null; first_bar?: string | null; last_bar?: string | null } | null }[];
  cost_models: { sha256: string; scenario: string | null; detail: Record<string, unknown> | null }[];
  cost_profiles: { profile: string; version: number | null }[];
  rows: ScalpStudyRow[];
  resources: { job_id: string; variant: string; scenario: string | null; memory_current_bytes: number | null; memory_peak_bytes: number | null; memory_limit_bytes: number | null; cpu_usec: number | null; cpus: number | null; sampled_at: string | null; live: boolean; stale: boolean }[] | null;
  resources_note: string; decision: { status: string; note: string }; notice: string;
}

// ------------------------------------------------------------------------------------------ the global AI Assistant (/assistant)
export type AssistantBlock = "server_off" | "connection_not_released" | "connection_not_verified" | "disabled" | "usage_limit";
export interface AssistantConnection {
  method: string; status: "not_configured" | "not_connected" | "connected" | "limited" | "error"; released: boolean; reason: string | null;
  runtime_version: string | null; model: string | null; account: "not_verified" | "verified"; plan: string | null; login_ends_at: string | null; last_test_at: string | null; limit_resets_at: string | null;
}
export type AssistantTurnStatus = "queued" | "running" | "complete" | "cancelled" | "failed" | "limited" | "timeout";
/** GET /assistant/state. ``ready`` is the server's word that a message can be sent now; ``blocked_by`` says why not. */
export interface AssistantState {
  schema: string; available: boolean; enabled: boolean; ready: boolean; blocked_by: AssistantBlock | null; connection: AssistantConnection;
  permissions: Record<string, string>; limits: { max_message_chars: number; turns_per_hour: number; turn_timeout_seconds: number };
  context_scope: string; language: string;
  active_turn: { id: string; conversation_id: string; status: AssistantTurnStatus; started_at: string | null } | null;
  open_tasks: number;
  /** only tasks that can really be approved with password and code */
  waiting_approval: number;
  open_recommendations: number; quotas: AssistantQuotas; profile: AssistantProfile;
  /** the separate session that writes a draft; while it runs an answer in the chat is refused */
  background: { task_id: string; kind: "research_brief"; status: "queued" | "running"; started_at: string | null } | null;
}
export interface AssistantQuota { used: number; limit: number; window: "24h" | "7d" }
export interface AssistantQuotas { drafts: AssistantQuota; tests: AssistantQuota }
export type AssistantProfile = "observer" | "research" | "operator" | "custom";
export interface AssistantSettings {
  enabled: boolean; connection_method: string; model: string | null; reasoning: string; language: string; context_scope: string; api_fallback: boolean;
  permissions: Record<string, string>; max_concurrent_jobs: number; job_timeout_minutes: number | null; retention_days: number;
  drafts_per_day: number; tests_per_week: number;
  /** tool calls of one answer; ``kept_calls`` of them only store a recommendation or a review */
  calls_per_answer: number; kept_calls: number;
}
export interface AssistantCheck { name: string; ok: boolean; code: string }
/** GET and PUT /assistant/settings: the document, what may be chosen, and what is locked and why. */
export interface AssistantSettingsView {
  schema: string; version: number; settings: AssistantSettings;
  /** computed from the permissions; a profile only fills in their values */
  profile: AssistantProfile; quotas: AssistantQuotas;
  options: {
    profiles: Record<string, Record<string, string>>; drafts_per_day: { min: number; max: number }; tests_per_week: { min: number; max: number };
    calls_per_answer: { min: number; max: number }; kept_calls: { min: number; max: number };
    connection_method: string[]; connection_method_locked: Record<string, string>; model: string[]; reasoning: string[]; language: string[];
    context_scope: string[]; permissions: Record<string, string[]>; max_concurrent_jobs: number[]; job_timeout_minutes: Array<number | null>; retention_days: number[];
  };
  locked: Record<string, string>; connection: AssistantConnection;
  diagnostics: { tools: number; last_test_at: string | null; paid_api_usage: string; session_storage: string; conversations: number; checks: AssistantCheck[] };
  reauth_expires_at: string | null; reauth_window_seconds: number;
}
export interface AssistantTest { connection: AssistantConnection; checks: AssistantCheck[] }
export interface AssistantTool { name: string; title: string; description: string; level: string; scope: string; /** the key of its permission */ module: string }
export interface AssistantAuditEntry { at: string; action: string; actor: string; summary: string }
export type AssistantKind = "general" | "research";
export interface AssistantConversation { id: string; title: string | null; kind: AssistantKind; created_at: string; updated_at: string; messages: number }
export interface AssistantMessage {
  id: string; seq: number; role: "operator" | "assistant" | "notice"; text: string; at: string;
  status: "complete" | "cancelled" | "failed" | "limited" | "streaming"; tools: string[]; tasks: string[];
  /** tools the server refused (absent: an answer stored before they were kept) */
  refused?: string[];
  /** a limit cut this answer short: the next message can go on from there */
  limit?: { kind: "calls" | "time" | "studies"; calls: number; read: string[]; unread: string[] } | null;
}
export type AssistantConversationDetail = Omit<AssistantConversation, "messages"> & { messages: AssistantMessage[] };
export type AssistantIntent = "session_review" | "recommendations" | "continue";
/** POST /assistant/conversations/{id}/messages. ``about``: the task or recommendation that is discussed; ``focus``: the campaign open on the page. */
export interface AssistantSend { text: string; page?: string | null; intent?: AssistantIntent; session?: string; about?: string; focus?: string }

export type AssistantTaskKind = "research_brief" | "register_and_test" | "backtest" | "strategy_registration" | "campaign_action" | "job_cancel" | "paper_candidate"
  | "configuration_change" | "recommendation" | "session_review";
export type AssistantTaskState = "proposal" | "draft" | "awaiting_approval" | "approved" | "running" | "completed" | "failed" | "cancelled" | "blocked" | "expired" | "rejected"
  | "accepted" | "archived";
export type AssistantTaskOutcome = "candidate_found" | "no_candidate" | "inconclusive" | "limit_reached" | "registered" | "done";
export type AssistantTaskAction = "approve" | "confirm" | "reject" | "withdraw" | "stop" | "archive" | "record_outcome";
/** Prepared work that waits for the operator. A decision is made on this record, never by a chat message. */
export interface AssistantTask {
  id: string; kind: AssistantTaskKind; title: string; summary: string | null; conversation_id: string | null;
  created_at: string; expires_at: string | null; decided_at: string | null; params: Record<string, unknown>; params_sha256: string;
  result: Record<string, unknown> | null; state: AssistantTaskState;
  /** what "completed" really means */
  outcome: AssistantTaskOutcome | null;
  /** why it failed or is blocked */
  reason: string | null;
  progress: { done: number; total: number; failed: number; paused: boolean } | null;
  actions: AssistantTaskAction[]; link: string | null;
  /** the fields the model wrote */
  ai_text: string[];
  card: AssistantCard | null; recommendation: AssistantRecommendation | null; review: AssistantReview | null;
  /** what the audit found and what was changed; null: this recommendation was not examined */
  examined?: AssistantExamined | null;
  related: { recommendation_id: string | null; task_ids: string[] };
}
export interface AssistantTaskPage { tasks: AssistantTask[]; more: boolean }
interface AssistantTemplate { strategy_id: string; version: string }
/** ``tested: false``: only planned, never measured. That is no failure. */
export interface AssistantStudy { id: string; title: string; status: string; date: string | null; tested: boolean; same_instrument: boolean | null; same_timeframe: boolean | null }
interface AssistantTrials { n_raw: number; n_sel: number }
export interface AssistantCard {
  brief?: { instrument?: string; timeframe?: string; style?: string; mechanism?: string; mechanism_means?: string; template?: AssistantTemplate; source?: string };
  strategy?: { strategy_id?: string; version?: string; instrument?: string; timeframe?: string; mechanism?: string; hypothesis?: string; template?: AssistantTemplate };
  rules?: { indicators?: unknown; entries?: unknown; exits?: unknown; filters?: unknown };
  risk?: Record<string, unknown>;
  plan?: { runs?: number; trials?: number; scenarios?: string[]; cost_profile?: string; ai_usd?: number; max_duration_hours?: number };
  trials?: { before: AssistantTrials | null; after: AssistantTrials | null };
  diversity?: { level: "new" | "known_mechanism" | "tested_variant" | "not_checked"; same_mechanism?: number | null; records?: AssistantStudy[] };
  /** OD-62: read before anything is written or tested; the first three are the server's, the last the model's */
  evidence?: { standing: string; baseline: string; closed_family?: string; near_family?: string; new_information?: string | null; reason?: string };
  feasibility?: { possible: boolean; stages?: Record<string, { can_run: boolean; reason: string | null }> };
  action?: { campaign: string; action: "pause" | "resume" | "cancel" | "recovery" };
  base?: { release: string | null; settings_version: number | null };
}
export type AssistantOutcome = "worked" | "did_not_work" | "undetermined" | "not_tested";
export interface AssistantRecommendation {
  category: "system" | "trading" | "strategy" | "research"; priority: "high" | "medium" | "low"; problem: string; evidence: string;
  /** checked by the server */
  sources: Array<{ kind: "tool" | "knowledge" | "campaign" | "strategy" | "task"; ref: string; title: string; status?: string | null }>;
  cause: { text: string; certainty: "confirmed" | "suspected" | "unknown" }; improvement: string;
  /** a hypothesis, never a proven result */
  expected_effect: string;
  uncertainty: "low" | "medium" | "high" | "insufficient_evidence"; technical_risk: string; effort: "small" | "medium" | "large"; cost: string; test_method: string; operator_action: string;
  mechanism: string | null; difference: string | null; related_studies: AssistantStudy[];
  result: { outcome: AssistantOutcome; source: "operator" | "campaign"; campaign: string | null; note: string | null; at: string | null } | null;
}
type AssistantVerdict = "confirmed" | "partly_confirmed" | "not_confirmed";
export interface AssistantExamined {
  recommendation_id: string; issue: string; reviewed: string; verdict: AssistantVerdict; findings: Array<{ claim: string; verdict: AssistantVerdict; found: string }>;
  changes: string[]; not_done: string[]; waits_for_operator: string | null; commits: string[]; tests: string[]; release: string | null; installed_since: string | null;
  measurement: { key: string; question: string; baseline: string; needs: number } | null;
  /** only of a single entry, and only once its release runs */
  measured?: { cases: number; enough: boolean; by_cause?: Array<{ code: string; cause: string; n: number }>; failures?: Array<{ agent: string; kind: string; n: number }>;
    experiments?: Array<{ key: string; pairs_started: number; pairs_needed: number }>; [figure: string]: unknown };
  /** never "worked": that is the operator's word (recommendation.result) */
  stage: "reviewed" | "waiting_for_operator" | "implemented" | "measuring" | "measured";
}
export interface AssistantReview {
  session: string; facts: Array<{ text: string; source: string }>; hypotheses: Array<{ text: string; basis: string }>; defects: Array<{ text: string; source: string }>;
  insufficient: Array<{ text: string; n?: number | null }>; learned: string[];
  improvements: Array<{ priority: "high" | "medium" | "low"; text: string; recommendation_id?: string | null }>; next_step: string | null;
}
/** One event of GET /assistant/turns/{id}/events. ``n`` counts up; a reconnect asks for what comes after it. */
export interface AssistantTurnEvent {
  n: number; type: "status" | "delta" | "tool" | "task" | "error"; status?: AssistantTurnStatus; text?: string; name?: string;
  state?: "started" | "finished" | "refused"; task_id?: string; code?: string;
}

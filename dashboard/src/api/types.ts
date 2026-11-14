// Mirrors packages/maq-api/src/maq_api/schemas.py. Change both together.
// Timestamps are ISO-8601 UTC strings; `null` always means "not known", never zero.

export type ConnectionState = "connected" | "disconnected" | "stale" | "error" | "not_configured";
export type ServiceState = "ok" | "degraded" | "down" | "not_configured";
export type DataOrigin = "demo" | "real" | "contest" | "paper" | "fixture" | "unknown" | "unavailable";
export type AgentState = "ok" | "error" | "timeout" | "unavailable" | "disabled" | "never_run";
export type Action = "BUY" | "SELL" | "HOLD";
export type RiskOutcome = "approved" | "rejected" | "not_applicable";
export type Freshness = "fresh" | "stale" | "unavailable";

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

export interface ComponentHealth {
  name: string;
  state: string;
  detail: string | null;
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
  success_rate: number | null;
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
}

export interface RunDetail {
  run: RunSummary;
  outputs: AgentOutputView[];
  fusion: FusionView | null;
  signal: SignalView | null;
  risk: RiskEvaluationView | null;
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
}

export interface QuoteView {
  instrument: string;
  bid: number | null;
  ask: number | null;
  spread: number | null;
  quote_time: string | null;
  observed_at: string | null;
  age_seconds: number | null;
  freshness: Freshness;
  origin: DataOrigin;
  error: string | null;
}

export interface MarketView {
  broker_state: ConnectionState;
  stale_after_seconds: number;
  instruments: QuoteView[];
}

export interface SnapshotView {
  instrument: string;
  bid: number;
  ask: number;
  quote_time: string;
  observed_at: string;
  source: string;
  data_origin: DataOrigin;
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
  };
  latest_fusion: FusionView | null;
  latest_signal: SignalView | null;
  signals_today: { total: number; buy: number; sell: number; hold: number; risk_rejected: number };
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
  last_successful_analysis_at: string | null;
  last_ingest_at: string | null;
  recent_errors: EventView[];
}

export interface Preferences {
  theme: "dark" | "light";
  price_colors: "green_up" | "red_up" | "colorblind";
  refresh_seconds: number;
  instruments: string[];
  timezone: "utc" | "local";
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
  agent?: string;
  outcome?: Action | "";
  risk?: RiskOutcome | "";
  date_from?: string;
  date_to?: string;
  limit?: number;
  offset?: number;
}

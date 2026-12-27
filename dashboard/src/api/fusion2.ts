// AI Fusion 2.0 (v03.23.0): the read model of GET /fusion2/overview and /fusion2/agents.
import type { PaperExecution } from "./types";

export interface FusionProvider { agent: string; model: string | null; status: string; action: string | null; score: number | null; latency_ms: number | null; cost_usd: number | null }
export interface EntrySemantics { engine: string; proposed_type: string; executed_as: string; matches_proposal: boolean | null }
export interface FusionLatest {
  run_id: string; status: string; timeframe: string | null; completed_at: string | null; duration_ms: number | null;
  providers: FusionProvider[];
  fusion: { action: string; score: number | null; regime: string | null; regime_ok: boolean | null; counts: Record<string, number> | null; thresholds: Record<string, number> | null; agreement: number | null } | null;
  risk_outcome: string | null; cost_usd: number | null;
  management: { requested: boolean; reason?: string; action?: string | null; code?: string; usable?: number; estimated_added_usd?: number } | null;
  outcome: { stage: string; code: string; detail: string | null }; paper_execution: PaperExecution | null;
  plan_source: (EntrySemantics & { agent: string | null; model: string | null; action: string | null }) | null;
  timing: {
    recorded: boolean; providers_mode?: string; providers_wall_ms?: number; fusion_ms?: number; risk_ms?: number; paper_entry_ms?: number;
    quote_age_at_snapshot_s?: number | null; context_publication_ms: number | null;
  };
  context: { state: string; expires_at: string; expired: boolean } | null;
}
export interface FusionBudget {
  schedule_enabled: boolean; mode: string; dry_run: boolean; used_today: number; max_per_day: number; left_today: number;
  started_last_hour: number | null; max_per_hour: number | null; cooldown_until: string | null; next_periodic_due: string | null;
  analysis_timeframe: string; context_timeframes: string[]; resets: string;
  /** The hard limit of each AI account: every analysis counts, scheduled or manual. */
  provider_calls: Array<{ agent: string; used_today: number; limit: number }>;
  last_decision: { at: string; code: string; detail?: string } | null;
}
export interface FunnelCohort {
  analysis_cycles: number; provider_answers: number; valid_provider_answers: number; fusion_decisions: number; directional_candidates: number;
  regime_and_quorum_approved: number; risk_approved: number; paper_entries: number;
}
export interface FusionCapability { name: string; label: string; scope: string; requires: string[]; note: string; wired: boolean; server_allowed: boolean; switched_on: boolean; active: boolean }
export interface FusionPlan {
  id: string; ledger: string; experiment: string; run_id: string; side: string; profile: string; entry_type: string; entry_price: number | null;
  state: string; state_version: number; reason: string | null; stop_loss_pips: number | null; take_profit_pips: number | null; max_risk_fraction: number | null;
  valid_until: string; remaining_seconds: number | null; distance_to_entry: number | null; activation: string; invalidation_price: number | null;
  invalidation_notes: string[] | null; max_gap_seconds: number | null; events: Array<{ event: string; at: string; reason: string | null }>;
}
export interface ManagementAnswer { status: string; action?: string; score?: number; reason?: string; protection?: { kind: string; distance?: number; price?: number } | null }
export interface ManagementRound { at: string; run_id: string; ledger: string; action: string | null; code: string; counts: Record<string, number>; answers: Record<string, ManagementAnswer> }
export interface PositionManagement {
  active: boolean; rounds: ManagementRound[];
  copies: Array<{ arm: string; experiment: string; status: string; close_reason: string | null; stop: number; stop_moved: boolean; state_version: number }>;
}
export interface PositionContext {
  management?: PositionManagement;
  contract: string; as_of: string; position_id: string; instrument: string; side: string; volume: number; entry_price: number; exit_quote: number | null;
  initial_stop: number; current_stop: number; take_profit: number | null; initial_risk: number | null; unrealized_gross: number | null; unrealized_net: number | null;
  current_r: number | null; opened_at: string; expires_at: string; age_minutes: number; remaining_minutes: number;
  observed_mfe_r: number | null; observed_mae_r: number | null; unavailable: string[]; excursion_basis: string;
  thesis: { run_id: string; plan_agent: string | null; plan_model: string | null; setup: string | null; invalidation: string[]; votes: Array<{ agent: string; action: string | null; score: number | null; status: string }> } | null;
  protections: Record<string, string>; entry_semantics: EntrySemantics;
  timeline: Array<{ run_id: string; at: string; entry_decision: string | null; effect: string | null }>;
  latest_entry_decision: { at: string; entry_decision: string | null; effect: string | null } | null;
}
export interface ShadowExperimentView {
  key: string; kind: string; question: string; arms: Record<string, string>; primary_endpoint: string; protocol_sha256: string; status: string;
  requires: string[]; capabilities_active: boolean; observation_start: string | null; stopped_at: string | null; stop_reason: string | null;
  startable: boolean; blocked_by: string | null;
  evidence: {
    technical: Record<string, number | boolean | null | Record<string, number>>;
    comparison: { evaluable_pairs: number; pairs_needed_to_show: number; sd_difference_r: number | null; mean_difference_r: number | null; interval_95: [number, number] | null; status: string } | null;
    /** Pairs whose entry was decided by five agents: never pooled with the four-agent ones. */
    five_agent_epoch?: { pairs: number; comparison: { evaluable_pairs: number; pairs_needed_to_show: number; mean_difference_r: number | null } } | null;
    /** Entries of the request that states the live entry rules: compared apart from the earlier ones, by four and five agents. */
    entry_rules_epoch?: { pairs: number; comparison: { evaluable_pairs: number; pairs_needed_to_show: number; mean_difference_r: number | null } } | null;
    entry_rules_five_agent_epoch?: { pairs: number; comparison: { evaluable_pairs: number; pairs_needed_to_show: number; mean_difference_r: number | null } } | null;
    excursions: { trades: number; mfe_r_median?: number; mae_r_median?: number; given_back_r_median?: number } | null;
    arms: Record<string, { closed: number; net: number; expectancy_r: number | null; profit_factor: number | null; win_rate: number | null }> | null;
  } | null;
  counts: { positions: Array<{ arm: string; status: string; n: number }>; plans: Record<string, number>; pairs_reproduced: number; pairs_evaluable: number; pairs_not_evaluable: number; pairs_mismatched: number; excluded: number } | null;
}
export interface FusionOverviewView {
  activation: { status: string; server_ready: boolean }; running_agents: Record<string, string>;
  schema: string; now: string; instrument: string; kill_switch: string | null; reauth_expires_at: string | null;
  market: { session: string; freshness: string; detail: string; quote_age_seconds: number | null };
  operating: {
    active: string; scalping: { direct_ai_scalping: string; s0: string; s1: string };
    profiles: Array<{ name: string; instrument: string; analysis_timeframes: string[]; entry_validity_minutes: number; max_position_minutes: number; status: string; availability: string; requirements: string[] }>;
  };
  latest: FusionLatest | null; budget: FusionBudget;
  funnel: { population: string; since: string | null; all: FunnelCohort; current_configuration: (FunnelCohort & { fusion_config_sha256: string }) | null; note: string };
  position: PositionContext | null;
  plans: { capability_active: boolean; items: FusionPlan[] };
  performance: {
    trades: number; net: number; gross: number; profit_factor_money: number | null; profit_factor_r: number | null; expectancy_r: number | null;
    max_realized_drawdown: number | null; exits: Record<string, number>; holding_minutes_median: number | null; sample_ok: boolean; conclusion: string;
    costs: { trades: number; recorded: Record<string, number>; stop_overrun_causes: Record<string, number>; stop_overrun_money: number; note: string; basis: Record<string, Record<string, number>>; decision_to_entry: { trades: number; money: number } };
    ai_cost: { per_analysis_usd: number | null; per_paper_trade_usd: number | null; total_usd: number | null; basis: string };
  };
  capabilities: FusionCapability[]; shadow: ShadowExperimentView[]; measurement: { s0_active: boolean; s0_hours: number };
}
export interface AgentOperations {
  runs: number; /** the most analyses the server reads; absent while there is none */ limit?: number; notes?: string[]; management: { enabled: boolean; rounds: number; distribution: Record<string, number> | null; reason: string | null };
  predictive?: { available: boolean; reason: string }; financial?: { available: boolean; reason: string };
  agents: Array<{
    agent: string; models: Record<string, number>;
    operational: { answers: number; valid: number; valid_rate: number; invalid: Record<string, number>; latency_ms_p50: number | null; latency_ms_p95: number | null; tokens_in: number; tokens_out: number; cost_usd_estimate: number; cost_known: number; cost_coverage: number };
    stance: { buy: number; sell: number; hold: number };
    agreement: { with_fusion: number; compared: number; only_directional_voice: number };
    contribution: { supported_decisions: number; supported_and_risk_approved: number; supported_and_opened: number; plan_source: number; plan_source_known_runs: number; position_management: { asked: number; usable: number; actions: Record<string, number> } | null };
  }>;
}

// v03.24.0: GET /fusion2/activation
export interface CycleSummary {
  cycles: number; valid_rate: number | null; timeout_rate: number | null; partial_cycles: number; cycle_ms_median: number | null; providers_ms_median: number | null;
  cost_usd_mean: number | null; tokens_in_mean: number | null; tokens_out_mean: number | null;
}
export interface ActivationStage { key: string; title: string; does: string; gate: string; rollback?: string; state: string; code: string; since: string | null; evidence: Record<string, unknown> | null }
export interface ActivationView {
  status: string; plan_sha256: string; approved_at: string | null; checked_at: string | null; server_ready: boolean; reauth_expires_at: string | null;
  authorization: { version: number; sha256: string; observation_start: string } | null;
  plan: { data_use: { source: string; from: string; purposes: string[]; excluded: string[]; retention: Record<string, string | number> }; management_request: { max_added_usd_per_day: number }; never: string[] };
  stages: ActivationStage[]; s1_gates: Array<{ key: string; label: string; ok: boolean; note: string }>;
  checkpoints: Array<{ name: string; at: string; report: { parallel: CycleSummary; sequential: CycleSummary; ai_cost_usd: number; paper_trades: Record<string, number>; management_rounds: Record<string, number>; plans: Record<string, number> } }>;
  resources: { disk_free_gb: number | null; pause_below_gb: number; collection_paused: boolean; api_memory_mb: number | null };
}

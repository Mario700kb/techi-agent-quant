// Typed client for the TECHI Agent Quant API (/api/v1).
//
// Read-only towards brokers. The only writes are display/analysis preferences, a local-file
// ingest, free agent probes and operator-confirmed AI analysis requests -- none of which can
// reach a broker. There is intentionally no function here that could place, close or modify
// an order.

import type { ActivationView, AgentOperations, FusionCapability, FusionOverviewView } from "./fusion2";
import type { TradeChartView, ChartPortfolio, IntradayHalt } from "./charts";
import type { ScalpActivation, ScalpingView } from "./scalping";
import type { RecordedStudies, ConfirmatoryClaim, ConfirmatoryView, ConfirmatoryFrozen, ConfirmatoryExecution, ConfirmatoryResultSummary, ExecutionMonitor, ExecutionsActive, ProgramSummary, DataGovernance, FactorStudiesView, FactorStudy, FactorStudyInput, CampaignConfigView, CampaignValidation, ContinuationParents, PaperDemoLedgerView, LedgerMode, OperatorActionsView, GapPolicy, StyleAvailability, CampaignActionName, CampaignContinuationInput, CampaignInput, CampaignsView, CampaignSummary, CampaignPopulationView, ExploratoryPaperView, AiCostSummary, ResearchAcquisition, ResearchDatasets, ResearchCostProfiles, ResearchProtocols, StrategyDossier, ExperimentView, AgentEstimate, StrategyDiagnostics, ResearchLearning, HypothesisView, HypothesisInput, CostModelsView, LabCreated, LabForm, LabOptions, LabPreview, BarsView, LiveTicksView, FactoryCostProfile, FactoryStoredProfile, FactoryStrategies, FactoryVersionDetail, ResearchOverview, CompareVersion, DraftDetail, DraftRow, LifecycleAction, LifecycleView, ApprovalAction, ApprovalList, ApprovalRequest, PromotionChain, ManagerFilters, ManagerList, ManagerVersionDetail, HoldAnalytics, SchedulerChanges, SchedulerView,
  AgentDetail,
  ControlState,
  BackupView, TerminalsView, TerminalDetail, ResearchDashboardOverview, ScalpStudyView, DecisionStatisticsView, ScorecardView, MalformedAnswers, MarketContextView, ResearchInputs, ResearchJob, ResearchBacktestSpec, ResearchEquity, ResearchComparison, ResearchPackages, ResearchWriteResult, ResearchEvidenceList, ResearchEvidenceDetail, ResearchTrades, ResearchLegacyList, ResearchResults, HostHealthView, AiDiagnostics, A7ExperimentsView, RecordedReplay, CostOptimization, AiUsage, SnapshotStatus, LearningGate,
  AiAccountSettings,
  AiAccountsView,
  AiAccountView,
  AiProvidersView,
  AnalysisScheduleConfig,
  AnalysisScheduleView,
  Mt5AccountsView,
  Mt5AccountView,
  Reauth,
  RouterAssignmentOutcome,
  EaAction,
  EaAssignment,
  EaControlOutcome,
  EaEquity,
  EaKind,
  EaOverview,
  EaPortfolioDetail,
  EaRisk,
  EaTrade,
  EaTradingMode,
  RouterStatus,
  SignalPaperView,
  SymbolDiagnosticsView,
  AnalysisConfigView,
  AnalysisPreferences,
  AnalysisRequestCreated,
  AnalysisRequestView,
  GatewayDiagnostics,
  ProbeResult,
  SymbolSpecView,
  AgentView,
  BrokerView,
  DealsView,
  EngineEvents,
  EventView,
  FusionView,
  Health,
  IngestResult,
  MarketView,
  Overview,
  Page,
  PaperView,
  PositionsView,
  Preferences,
  RiskOverview,
  RunDetail,
  RunFilters,
  RunSummary,
  RuntimeView,
  SettingsView,
  SignalFilters,
  SignalView,
  SnapshotView,
  CryptoHealth,
  CryptoInstrumentView,
  CryptoStrategyView,
  AiModelEntry,
  AiModelsView,
  AiModelTestResult,
  AiProfileContent,
  AiProfilesView,
  AiResearchExport,
  ConfigDiffView,
  ConfigHistoryView,
  ConfigKindsView,
  ConfigVersionView,
  AssistantState,
  AssistantSettings,
  AssistantSettingsView,
  AssistantTest,
  AssistantTool,
  AssistantAuditEntry,
  AssistantKind,
  AssistantConversation,
  AssistantConversationDetail,
  AssistantTask,
  AssistantTaskPage,
  AssistantSend,
  AssistantOutcome,
} from "./types";
import type { CreationOptionsJson, CredentialJson, RequestOptionsJson } from "../lib/webauthn";

export const API_BASE = "/api/v1";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly path: string,
    readonly detail: unknown,
  ) {
    super(`API ${status} on ${path}`);
    this.name = "ApiError";
  }
}

type Params = Record<string, string | number | boolean | undefined | null>;

// Phase 3.2a / M5: the CSRF token is kept in memory only (never localStorage) and sent on every
// non-GET. The session itself is an HttpOnly cookie the SPA cannot read (ADR-0015 §3).
let csrfToken: string | null = null;
let onUnauthorized: (() => void) | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

export function setUnauthorizedHandler(handler: (() => void) | null): void {
  onUnauthorized = handler;
}

export function buildQuery(params: Params = {}): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

async function request<T>(method: "GET" | "PUT" | "POST", path: string, params?: Params, body?: unknown, extra?: Record<string, string>, signal?: AbortSignal): Promise<T> {
  const url = `${API_BASE}${path}${buildQuery(params)}`;
  const response = await fetch(url, {
    method,
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(method !== "GET" && csrfToken ? { "X-CSRF-Token": csrfToken } : {}),
      ...(extra ?? {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    ...(signal ? { signal } : {}),
  });
  if (!response.ok) {
    let detail: unknown = null;
    try {
      detail = await response.json();
    } catch {
      detail = await response.text().catch(() => null);
    }
    // A wrong password/code in a reauth (ADR-0018) is a 401 too, but the session is intact:
    // only a missing or ended session signs the operator out.
    const reauthFailed = (detail as { error?: unknown } | null)?.error === "invalid_credentials";
    if (response.status === 401 && !path.startsWith("/auth/") && !reauthFailed && onUnauthorized) onUnauthorized();
    throw new ApiError(response.status, path, detail);
  }
  return (await response.json()) as T;
}

// AQ #16 (incident 2026-11-30 17:00): a full reload fired ~70 parallel reads at the API and starved its
// database pool. Reads now go through a small gate: at most MAX_PARALLEL_READS in flight (the rest
// queue, in order), and an identical read already in flight is shared instead of sent twice.
// Writes never wait behind reads.
export const MAX_PARALLEL_READS = 6;
let readsInFlight = 0;
const readQueue: Array<() => void> = [];
const sharedReads = new Map<string, Promise<unknown>>();

async function readSlot<T>(run: () => Promise<T>): Promise<T> {
  if (readsInFlight >= MAX_PARALLEL_READS) await new Promise<void>((resolve) => readQueue.push(resolve));
  readsInFlight += 1;
  try {
    return await run();
  } finally {
    readsInFlight -= 1;
    readQueue.shift()?.();
  }
}

export function readGateState(): { inFlight: number; queued: number; shared: number } {
  return { inFlight: readsInFlight, queued: readQueue.length, shared: sharedReads.size };
}

const get = <T>(path: string, params?: Params): Promise<T> => {
  const key = `${path}${buildQuery(params)}`;
  const pending = sharedReads.get(key);
  if (pending) return pending as Promise<T>;
  const promise = readSlot(() => request<T>("GET", path, params)).finally(() => { if (sharedReads.get(key) === promise) sharedReads.delete(key); });
  sharedReads.set(key, promise);
  return promise;
};

/** A read that began before a change must not answer for the state after it: the next identical read is sent anew. */
const changed = <T>(path: string, write: Promise<T>): Promise<T> => write.then((answer) => { sharedReads.delete(path); return answer; });

export interface AuthStatus { auth_configured: boolean; stage: "none" | "enrolment" | "full"; passkey_origin?: string | null }
export interface OperatorInfo { username: string; role: string; totp_enrolled: boolean }
export interface SessionInfo {
  stage: "enrolment" | "full";
  operator: OperatorInfo;
  csrf_token: string;
  expires_at: string | null;
  absolute_expires_at: string | null;
  credential_store: { available: boolean; reason: string | null };
  recovery_codes_remaining: number;
  enrolment_expires_at: string | null;
}
export interface LoginResult { stage: "totp" | "enrolment"; pre_auth_token?: string; csrf_token?: string }
export interface SignedIn { stage: "full"; csrf_token: string; operator: OperatorInfo; recovery_codes_remaining?: number; recovery_codes?: string[] }
export interface Enrolment { otpauth_uri: string; secret: string }
export interface PasskeyView {
  id: string;
  label: string;
  created_at: string | null;
  last_used_at: string | null;
  synced: boolean;
  backup_eligible: boolean;
  transports: string[];
}
export interface PasskeyList { passkeys: PasskeyView[]; limit: number; rp_id: string | null; origin: string | null }

export const auth = {
  status: () => request<AuthStatus>("GET", "/auth/status"),
  session: () => request<SessionInfo>("GET", "/auth/session"),
  login: (username: string, password: string) => request<LoginResult>("POST", "/auth/login", undefined, { username, password }),
  secondFactor: (preAuthToken: string, factor: { code?: string; recovery_code?: string }) =>
    request<SignedIn>("POST", "/auth/totp", undefined, { pre_auth_token: preAuthToken, ...factor }),
  enrol: () => request<Enrolment>("POST", "/auth/totp/enrol"),
  confirmEnrolment: (code: string) => request<SignedIn>("POST", "/auth/totp/enrol/confirm", undefined, { code }),
  logout: () => request<{ stage: string }>("POST", "/auth/logout"),
  // OD-36 A: passkeys. Sign-in is public; register / revoke need a fresh password + TOTP.
  passkeyOptions: () => request<{ publicKey: RequestOptionsJson }>("POST", "/auth/passkey/options"),
  passkeyVerify: (credential: CredentialJson) => request<SignedIn>("POST", "/auth/passkey/verify", undefined, { credential }),
  passkeys: () => request<PasskeyList>("GET", "/auth/passkeys"),
  passkeyRegisterOptions: (reauth: Reauth) =>
    request<{ handle: string; publicKey: CreationOptionsJson }>("POST", "/auth/passkeys/register/options", undefined, reauth),
  passkeyRegister: (handle: string, label: string, credential: CredentialJson) =>
    request<PasskeyView>("POST", "/auth/passkeys/register", undefined, { handle, label, credential }),
  passkeyRename: (id: string, label: string) => request<PasskeyView>("PUT", `/auth/passkeys/${encodeURIComponent(id)}`, undefined, { label }),
  passkeyRevoke: (id: string, reauth: Reauth) =>
    request<{ revoked: string }>("POST", `/auth/passkeys/${encodeURIComponent(id)}/revoke`, undefined, reauth),
};

export const api = {
  overview: () => get<Overview>("/overview"),
  health: () => get<Health>("/health"),
  backupStatus: () => get<BackupView>("/backup-status"),
  // A4 research evidence (read-only)
  researchEvidence: (params: { source?: string; strategy_version?: string; limit?: number } = {}) =>
    get<ResearchEvidenceList>("/research/evidence", params),
  researchEvidenceDetail: (id: string) => get<ResearchEvidenceDetail>(`/research/evidence/${encodeURIComponent(id)}`),
  researchTrades: (id: string) => get<ResearchTrades>(`/research/evidence/${encodeURIComponent(id)}/trades`),
  researchLegacy: () => get<ResearchLegacyList>("/research/legacy"),
  researchResults: () => get<ResearchResults>("/research/results"),
  researchOverview: () => get<ResearchDashboardOverview>("/research/overview"),
  /** P1: the preregistered scalping study (read only; per-run records, never a decision). */
  researchScalpStudy: () => get<ScalpStudyView>("/research/scalp-study"),
  researchInputs: () => get<ResearchInputs>("/research/inputs"),
  researchJobs: () => get<{ jobs: ResearchJob[] }>("/research/jobs"),
  researchStyles: () => get<StyleAvailability>("/research/styles"),
  researchCampaigns: () => get<CampaignsView>("/research/campaigns"),
  /** P2-02: the creation form's configuration; an older server without the route answers with the list's same keys. */
  researchCampaignConfig: () => get<CampaignConfigView>("/research/campaigns/config")
    .catch((e: unknown) => (e instanceof ApiError && e.status === 404 ? get<CampaignsView>("/research/campaigns") : Promise.reject(e))),
  /** F4: every pending operator gate (read only; derived on the server, never the full campaign list). */
  operatorActions: () => get<OperatorActionsView>("/operator/actions"),
  /** F10: every PAPER / DEMO row in one bounded, paginated read (totals per mode only; read only). */
  paperDemoLedger: (params: { mode?: LedgerMode; strategy_version?: string; terminal?: string; limit?: number; cursor?: string } = {}) =>
    get<PaperDemoLedgerView>("/paper-demo/ledger", params),
  researchCampaign: (key: string) => get<CampaignSummary>(`/research/campaigns/${encodeURIComponent(key)}`),
  /** SF2: the population of a local / hybrid evolution campaign (read only; members of one generation, at most 200). */
  campaignPopulation: (key: string, generation?: number) =>
    get<CampaignPopulationView>(`/research/campaigns/${encodeURIComponent(key)}/population`, generation == null ? undefined : { generation }),
  /** WS-A D-3: which evaluated version may start a continuation, and whether "by merit" can select one (read only). */
  researchContinuationParents: (key: string) =>
    get<ContinuationParents>(`/research/campaigns/${encodeURIComponent(key)}/continuation-parents`),
  exploratoryPaper: () => get<ExploratoryPaperView>("/research/exploratory-paper"),
  researchEquity: (id: string) => get<ResearchEquity>(`/research/evidence/${encodeURIComponent(id)}/equity`),
  researchCompare: (ids: string[]) => get<ResearchComparison>("/research/compare", { ids: ids.join(",") }),
  researchPackages: () => get<ResearchPackages>("/research/packages"),
  // A5 research learning (diagnostics on read; hypotheses)
  researchDiagnostics: (id: string) => get<StrategyDiagnostics>(`/research/evidence/${encodeURIComponent(id)}/diagnostics`),
  researchLearning: () => get<ResearchLearning>("/research/learning"),
  recordedStudies: () => get<RecordedStudies>("/research/knowledge"),
  researchDatasets: () => get<ResearchDatasets>("/research/datasets"),
  factorStudies: () => get<FactorStudiesView>("/research/factor-studies"),
  factorStudy: (key: string) => get<FactorStudy>(`/research/factor-studies/${encodeURIComponent(key)}`),
  confirmatory: () => get<ConfirmatoryView>("/research/confirmatory"),
  confirmatoryFrozen: () => get<ConfirmatoryFrozen>("/research/confirmatory/frozen"),
  confirmatoryExecution: (key: string) => get<ConfirmatoryExecution>(`/research/confirmatory/${encodeURIComponent(key)}/look-preflight`),
  confirmatoryReport: (key: string) => get<Record<string, unknown>>(`/research/confirmatory/${encodeURIComponent(key)}/report`),
  confirmatoryResultSummary: (key: string) => get<ConfirmatoryResultSummary>(`/research/confirmatory/${encodeURIComponent(key)}/result-summary`),
  executions: () => get<ExecutionMonitor>("/monitor"),
  executionsActive: () => get<ExecutionsActive>("/monitor/active"),
  programSummary: () => get<ProgramSummary>("/research/program-summary"),
  dataGovernance: () => get<DataGovernance>("/research/data-governance"),
  researchAcquisition: () => get<ResearchAcquisition>("/research/acquisition"),
  researchCostProfiles: () => get<ResearchCostProfiles>("/research/cost-profiles"),
  researchProtocols: () => get<ResearchProtocols>("/research/protocols"),
  researchDossier: (version: string) => get<StrategyDossier>(`/research/strategies/${encodeURIComponent(version)}`),
  terminals: () => get<TerminalsView>("/terminals"),
  terminal: (id: string) => get<TerminalDetail>(`/terminals/${encodeURIComponent(id)}`),
  hostHealth: () => get<HostHealthView>("/host-health"),
  controlState: () => get<ControlState>("/control-state"),
  agents: () => get<AgentView[]>("/agents"),
  agent: (id: string) => get<AgentDetail>(`/agents/${encodeURIComponent(id)}`),
  runs: (params: RunFilters = {}) => get<Page<RunSummary>>("/analysis-runs", { ...params }),
  run: (id: string) => get<RunDetail>(`/analysis-runs/${encodeURIComponent(id)}`),
  fusion: (params: { instrument?: string; limit?: number } = {}) => get<FusionView[]>("/fusion-decisions", params),
  signals: (filters: SignalFilters = {}) => get<Page<SignalView>>("/signals", { ...filters }),
  signal: (id: string) => get<SignalView>(`/signals/${encodeURIComponent(id)}`),
  analysedInstruments: () => get<string[]>("/instruments/analysed"),
  risk: () => get<RiskOverview>("/risk"),
  broker: () => get<BrokerView>("/broker"),
  market: () => get<MarketView>("/market"),
  marketHistory: (instrument: string, limit = 300) =>
    get<SnapshotView[]>(`/market/${encodeURIComponent(instrument)}/history`, { limit }),
  // OD-47: a chart names the terminal it wants ("primary" when none is named); another terminal is never shown instead
  bars: (instrument: string, timeframe = "M15", count = 200, terminal?: string) =>
    get<BarsView>(`/market/${encodeURIComponent(instrument)}/bars`, { timeframe, count, terminal }),
  ticks: (terminal?: string) => get<LiveTicksView>("/market/ticks", { terminal }),
  tradeChart: (portfolio: ChartPortfolio) => get<TradeChartView>(`/charts/${portfolio}`),
  // Phase 3.4: Binance Spot public market data (read-only; no key, no account, no order)
  cryptoInstruments: () => get<CryptoInstrumentView[]>("/crypto/instruments"),
  cryptoBars: (symbol: string, timeframe = "M15", count = 200) =>
    get<BarsView>(`/crypto/${encodeURIComponent(symbol)}/bars`, { timeframe, count }),
  cryptoTicks: () => get<LiveTicksView>("/crypto/ticks"),
  cryptoHealth: () => get<CryptoHealth>("/crypto/health"),
  aiCosts: () => get<AiCostSummary>("/ai-costs"),
  aiExperiments: () => get<A7ExperimentsView>("/ai-diagnostics/experiments"),
  decisionStatistics: () => get<DecisionStatisticsView>("/ai-diagnostics/decision-statistics"),
  scorecard: () => get<ScorecardView>("/ai-diagnostics/scorecard"),
  aiMalformed: () => get<MalformedAnswers>("/ai-diagnostics/malformed"),
  marketContext: () => get<MarketContextView>("/market-context"),
  aiReplay: () => get<RecordedReplay>("/ai-diagnostics/replay"),
  aiUsage: () => get<AiUsage>("/ai-usage"),
  aiSnapshots: () => get<SnapshotStatus>("/ai-diagnostics/snapshots"),
  aiLearningGate: () => get<LearningGate>("/ai-diagnostics/learning-evidence"),
  aiCostOptimization: () => get<CostOptimization>("/ai-diagnostics/cost-optimization"),
  fusionOverview: () => get<FusionOverviewView>("/fusion2/overview"),
  fusionAgents: () => get<AgentOperations>("/fusion2/agents"),
  fusionFlags: (reauth: Reauth, flags: Record<string, boolean>) => request<{ capabilities: FusionCapability[] }>("PUT", "/fusion2/flags", undefined, { flags, ...reauth }),
  fusionActivation: () => get<ActivationView>("/fusion2/activation"),
  fusionActivationStart: (reauth: Reauth, plan_sha256: string) => request<ActivationView>("POST", "/fusion2/activation/start", undefined, { plan_sha256, data_use_confirmed: true, ...reauth }),
  fusionActivationPause: (reason: string) => request<{ status: string }>("POST", "/fusion2/activation/pause", undefined, { reason }),
  fusionActivationResume: (reauth: Reauth) => request<{ status: string }>("POST", "/fusion2/activation/resume", undefined, { ...reauth }),
  fusionExperimentPause: (key: string, reason: string) => request<unknown>("POST", `/fusion2/experiments/${key}/pause`, undefined, { reason }),
  fusionExperimentResume: (reauth: Reauth, key: string) => request<unknown>("POST", `/fusion2/experiments/${key}/resume`, undefined, { ...reauth }),
  fusionExperimentStop: (key: string, reason: string) => request<unknown>("POST", `/fusion2/experiments/${key}/stop`, undefined, { reason }),
  fusionEmergencyStop: (reason: string) => request<{ stopped: string[] }>("POST", "/fusion2/emergency-stop", undefined, { reason }),
  // Scalping Experimental PAPER (v03.26.0): virtual only; no function here can reach a broker or the Intraday PAPER engine.
  scalping: () => get<ScalpingView>("/scalping"),
  scalpingConfig: (reauth: Reauth, values: Record<string, number>, base_version: number) => request<{ version: number; sha256: string }>("PUT", "/scalping/config", undefined, { values, base_version, ...reauth }),
  scalpingActivate: (body: ScalpActivation) => request<{ status: string; experiment_id: string }>("POST", "/scalping/activate", undefined, body),
  scalpingStop: (reason: string) => request<{ status: string }>("POST", "/scalping/stop", undefined, { reason }),
  scalpingEmergencyStop: (reason: string) => request<{ status: string }>("POST", "/scalping/emergency-stop", undefined, { reason }),
  aiDiagnostics: (since?: string) => get<AiDiagnostics>(`/ai-diagnostics${since ? `?since=${encodeURIComponent(since)}` : ""}`),
  factoryStrategies: () => get<FactoryStrategies>("/factory/strategies"),
  factoryResearch: () => get<ResearchOverview>("/factory/research"),
  factoryLab: () => get<LabOptions>("/factory/lab"),
  factoryCostModels: () => get<CostModelsView>("/factory/cost-models"),
  factoryVersion: (id: string) => get<FactoryVersionDetail>(`/factory/versions/${encodeURIComponent(id)}`),
  factoryCostProfile: (instrument: string) => get<FactoryCostProfile>("/factory/cost-profile", { instrument }),
  factoryCostProfiles: (instrument: string) => get<FactoryStoredProfile[]>("/factory/cost-profiles", { instrument }),
  cryptoStrategy: () => get<CryptoStrategyView>("/crypto/strategy"),
  positions: () => get<PositionsView>("/trading/positions"),
  deals: () => get<DealsView>("/trading/deals"),
  paper: () => get<PaperView>("/paper"),
  signalPaper: (engine?: "binance_spot" | "binance_rule" | "binance_veto") => get<SignalPaperView>("/paper/signals", engine ? { engine } : undefined),
  events: (params: { category?: string; severity?: string; limit?: number } = {}) => get<EventView[]>("/events", params),
  engineEvents: (params: { kind?: string; limit?: number } = {}) => get<EngineEvents>("/events/engine", params),
  settings: () => get<SettingsView>("/settings"),
  updatePreferences: (update: Partial<Preferences>) => request<Preferences>("PUT", "/settings/preferences", undefined, update),
  ingest: () => request<IngestResult>("POST", "/ingest"),
  analysedTimeframes: () => get<string[]>("/timeframes/analysed"),
  specs: () => get<SymbolSpecView[]>("/market/specs"),
  /** Read-only: MT5's tick-value fields and its own order_calc_profit; no order is sent. */
  symbolDiagnostics: (instrument: string) => get<SymbolDiagnosticsView>(`/market/specs/${encodeURIComponent(instrument)}/diagnostics`),
  gatewayDiagnostics: () => request<GatewayDiagnostics>("POST", "/gateway/diagnostics"),
  runtime: () => get<RuntimeView>("/runtime"),
  // Operator actions (none of them can reach a broker):
  probeAgents: () => request<ProbeResult[]>("POST", "/agents/probe"),
  analysisConfig: () => get<AnalysisConfigView>("/analysis/config"),
  analysisRequests: (limit = 25) => get<AnalysisRequestView[]>("/analysis/requests", { limit }),
  analysisRequest: (id: string) => get<AnalysisRequestView>(`/analysis/requests/${encodeURIComponent(id)}`),
  /** `idempotencyKey` is stable per submission: a double click or a retry returns the same request. */
  createAnalysis: (body: { instrument: string; timeframe: string; mode: string; agents: string[] }, idempotencyKey?: string) =>
    request<AnalysisRequestCreated>("POST", "/analysis/requests", undefined, body, idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined),
  confirmAnalysis: (id: string, confirmation_code: string, acknowledge_costs: boolean) =>
    request<AnalysisRequestView>("POST", `/analysis/requests/${encodeURIComponent(id)}/confirm`, undefined, {
      confirmation_code,
      acknowledge_costs,
    }),
  discardAnalysis: (id: string) => request<AnalysisRequestView>("POST", `/analysis/requests/${encodeURIComponent(id)}/discard`),
  updateAnalysisPreferences: (body: AnalysisPreferences) => request<AnalysisPreferences>("PUT", "/settings/analysis", undefined, body),
};

const account = (id: string) => `/config/ai-accounts/${encodeURIComponent(id)}`;

/**
 * Settings → AI Providers (ADR-0018). Every write carries the password and a fresh
 * authenticator code. An API key is sent once and never comes back: callers must not keep it
 * (no query cache, no mutation state, no storage).
 */
export const aiConfig = {
  providers: () => get<AiProvidersView>("/config/ai-providers"),
  accounts: () => get<AiAccountsView>("/config/ai-accounts"),
  schedule: (profile?: "binance_spot") => get<AnalysisScheduleView>("/config/analysis-schedule", profile ? { profile } : undefined),
  setSchedule: (reauth: Reauth, changes: Partial<AnalysisScheduleConfig>, profile?: "binance_spot") =>
    request<AnalysisScheduleView>("PUT", "/config/analysis-schedule", profile ? { profile } : undefined, { ...changes, ...reauth }),
  /** Crypto plan phase 0: stop (no reauth) or resume (reauth) the Binance crypto engine only. */
  registerStrategy: (file: string) =>
    request<FactoryVersionDetail & { created: boolean }>("POST", "/factory/versions", undefined, { file }),
  /** LEGACY (F6a): the factory campaign routes answer with deprecation headers; use Strategy Research. */
  createCampaign: (reauth: Reauth, preregistration: Record<string, unknown>) =>
    request<{ campaign: string; id: number; preregistration_sha256: string; prior_runs_at_creation: number }>(
      "POST", "/factory/campaigns", undefined, { ...reauth, preregistration }),
  /** v03.5: compose and preview (rolled back on the server: nothing recorded, reserved or sent). */
  labPreview: (form: LabForm) => request<LabPreview>("POST", "/factory/lab/preview", undefined, { form }),
  /** v03.5: create the previewed campaign (reauth + the exact budget approval). It never starts a generation. */
  labCreate: (reauth: Reauth, form: LabForm, approve_budget_usd: number, preregistration_sha256: string, request_sha256: string) =>
    request<LabCreated>("POST", "/factory/lab/campaigns", undefined, { ...reauth, form, approve_budget_usd, preregistration_sha256, request_sha256 }),
  registerCandidates: (reauth: Reauth, campaign: string) =>
    request<{ campaign: string; candidates: Array<Record<string, unknown>> }>("POST", `/factory/campaigns/${encodeURIComponent(campaign)}/register`, undefined, { ...reauth }),
  freezeCampaign: (reauth: Reauth, campaign: string) =>
    request<{ campaign: string; frozen: unknown[] }>("POST", `/factory/campaigns/${encodeURIComponent(campaign)}/freeze`, undefined, { ...reauth }),
  storeCostProfile: (instrument: string) =>
    request<{ id: string; samples: number; representative: boolean }>("POST", "/factory/cost-profiles", undefined, { instrument }),
  setAiPrices: (prices: Record<string, { input_per_mtok: number; output_per_mtok: number }>) =>
    request<AiCostSummary>("PUT", "/settings/ai-prices", undefined, { prices }),
  updateAiBudget: (budget: { daily_usd: number | null; monthly_usd: number | null; warn_at: number }) =>
    request<AiUsage>("PUT", "/settings/ai-budget", undefined, { ...budget, limit_mode: "warn_only" }),
  setCryptoHalt: (reauth: Reauth, halted: boolean, mode: "halt_new" | "flatten" = "halt_new", reason = "") =>
    request<CryptoHealth>("PUT", "/config/crypto-halt", undefined, { halted, mode, reason, ...reauth }),
  setIntradayHalt: (reauth: Reauth, halted: boolean, mode: "halt_new" | "flatten" = "halt_new", reason = "") =>
    changed("/charts/intraday", request<IntradayHalt>("PUT", "/config/intraday-halt", undefined, { halted, mode, reason, ...reauth })),
  setPaidAnalysis: (reauth: Reauth, enabled: boolean) =>
    request<Pick<AiProvidersView, "paid_analysis_allowed" | "paid_analysis_switch" | "paid_analysis_enabled">>(
      "PUT", "/config/paid-analysis", undefined, { enabled, ...reauth }),
  create: (reauth: Reauth, body: { provider: string; name: string; api_key?: string } & AiAccountSettings) =>
    request<AiAccountView>("POST", "/config/ai-accounts", undefined, { ...body, ...reauth }),
  update: (id: string, version: number, reauth: Reauth, changes: AiAccountSettings) =>
    request<AiAccountView>("PUT", account(id), undefined, { ...changes, version, ...reauth }),
  setKey: (id: string, reauth: Reauth, apiKey: string) =>
    request<AiAccountView>("PUT", `${account(id)}/key`, undefined, { api_key: apiKey, ...reauth }),
  test: (id: string, reauth: Reauth) => request<AiAccountView>("POST", `${account(id)}/test`, undefined, reauth),
  deleteKey: (id: string, reauth: Reauth) => request<AiAccountView>("POST", `${account(id)}/key/delete`, undefined, reauth),
  remove: (id: string, reauth: Reauth) => request<{ deleted: string }>("POST", `${account(id)}/delete`, undefined, reauth),
};

export type Api = typeof api;

const mt5Account = (id: string) => `/config/mt5-accounts/${encodeURIComponent(id)}`;

/**
 * Settings → MT5 accounts (ADR-0018 §5). DEMO only; activating logs the terminal in through the
 * gateway admin route. The account password is sent once and never comes back.
 */
export const mt5Config = {
  accounts: () => get<Mt5AccountsView>("/config/mt5-accounts"),
  create: (reauth: Reauth, body: { label: string; server: string; login: string; account_password: string; investor?: boolean }) =>
    request<Mt5AccountView>("POST", "/config/mt5-accounts", undefined, { ...body, ...reauth }),
  update: (id: string, version: number, reauth: Reauth, changes: { label?: string; server?: string; login?: string; account_type?: "standard" | "raw_spread" | null }) =>
    request<Mt5AccountView>("PUT", mt5Account(id), undefined, { ...changes, version, ...reauth }),
  setPassword: (id: string, reauth: Reauth, accountPassword: string, investor = false) =>
    request<Mt5AccountView>("PUT", `${mt5Account(id)}/password`, undefined, { account_password: accountPassword, investor, ...reauth }),
  activate: (id: string, reauth: Reauth) => request<Mt5AccountView>("POST", `${mt5Account(id)}/activate`, undefined, reauth),
  /** v03.7.2: ONE connect; the chosen terminal decides the gateway (primary = activation). Never trading. */
  connect: (id: string, terminalId: string, reauth: Reauth) =>
    request<{ step?: string; state?: string; detail?: string }>("POST", `${mt5Account(id)}/connect`, undefined, { terminal_id: terminalId, ...reauth }),
  deactivate: (id: string, reauth: Reauth) => request<Mt5AccountView>("POST", `${mt5Account(id)}/deactivate`, undefined, reauth),
  remove: (id: string, reauth: Reauth) => request<{ deleted: string }>("POST", `${mt5Account(id)}/delete`, undefined, reauth),
};

/**
 * Strategy Router (P4): the assignment record of the single MT5 gateway. The only write records a
 * DISABLED assignment. There is intentionally no function that requests another mode: while the
 * execution locks hold the server refuses it anyway, and the dashboard never offers it.
 */
/** v03.5.0 Strategy Manager: GETs read; every POST needs reauth (records only, never a broker). */
export const managerApi = {
  list: (filters: ManagerFilters) => get<ManagerList>("/factory/manager", { ...filters }),
  version: (id: string) => get<ManagerVersionDetail>(`/factory/manager/versions/${encodeURIComponent(id)}`),
  compare: (ids: string[]) => get<{ versions: CompareVersion[] }>("/factory/manager/compare", { ids: ids.join(",") }),
  lifecycle: (id: string) => get<LifecycleView>(`/factory/lifecycle/${encodeURIComponent(id)}`),
  draft: (id: string) => get<DraftDetail>(`/factory/drafts/${encodeURIComponent(id)}`),
  transition: (id: string, action: LifecycleAction, reason: string, reauth: Reauth) =>
    request<{ event: number; from: string; to: string; lifecycle: LifecycleView }>("POST", `/factory/lifecycle/${encodeURIComponent(id)}`, undefined, { action, reason, ...reauth }),
  bulk: (ids: string[], action: "archive" | "restore" | "disable", reason: string, reauth: Reauth) =>
    request<{ done: Array<{ version_id: string; to: string; event: number }> }>("POST", "/factory/manager/bulk", undefined, { ids, action, reason, ...reauth }),
  clone: (sourceId: string, version: string, note: string, reauth: Reauth) =>
    request<DraftDetail>("POST", "/factory/drafts", undefined, { source_id: sourceId, version, note, ...reauth }),
  deleteDraft: (id: string, reauth: Reauth) =>
    request<{ deleted: DraftRow }>("POST", `/factory/drafts/${encodeURIComponent(id)}/delete`, undefined, { ...reauth }),
  // v03.5.1 promotion: the gating chain (read only) and the two steps of an operator approval
  promotion: (id: string) => get<PromotionChain>(`/factory/promotion/${encodeURIComponent(id)}`),
  approvals: (status: "pending" | "decided" | "all") => get<ApprovalList>("/factory/approvals", { status }),
  requestApproval: (versionId: string, action: ApprovalAction, reason: string, reauth: Reauth) =>
    request<ApprovalRequest>("POST", "/factory/approvals", undefined, { version_id: versionId, action, reason, ...reauth }),
  /** A decision always needs a fresh password + code (the reauth window never covers it). */
  decideApproval: (id: number, decision: "approved" | "rejected", reason: string, evidenceSha256: string, reauth: Reauth) =>
    request<ApprovalRequest & { lifecycle: LifecycleView }>("POST", `/factory/approvals/${id}/decision`, undefined,
      { decision, reason, evidence_sha256: evidenceSha256, ...reauth }),
};

export const schedulerApi = {
  view: () => get<SchedulerView>("/scheduler"),
  holdAnalytics: (days: number) => get<HoldAnalytics>(`/scheduler/hold-analytics?days=${days}`),
  update: (reauth: Reauth, changes: SchedulerChanges) => request<SchedulerView>("PUT", "/scheduler/settings", undefined, { ...changes, ...reauth }),
};

export const routerApi = {
  status: () => get<RouterStatus>("/router"),
  recordDisabled: (reauth: Reauth, versionId: string, reason: string) =>
    request<RouterAssignmentOutcome>("POST", "/router/assignments", undefined, { version_id: versionId, mode: "disabled", reason, ...reauth }),
};

/**
 * Trading Control Center (v03.5.0): TECHI EA PAPER portfolios. Control actions write manifest/command
 * files for the EA's VIRTUAL ledger through the gateway; there is no broker order route.
 */
const eaPortfolio = (id: string) => `/ea/portfolios/${encodeURIComponent(id)}`;
export const eaApi = {
  overview: () => get<EaOverview>("/ea"),
  portfolio: (id: string) => get<EaPortfolioDetail>(eaPortfolio(id)),
  trades: (id: string) => get<{ portfolio_id: string; currency: string; virtual: true; trades: EaTrade[] }>(`${eaPortfolio(id)}/ledger`),
  equity: (id: string) => get<EaEquity>(`${eaPortfolio(id)}/equity`),
  create: (reauth: Reauth, body: { portfolio_id: string; name: string; kind: EaKind; initial_capital: number; currency: string; reason: string }) =>
    request<{ portfolio_id: string }>("POST", "/ea/portfolios", undefined, { ...body, ...reauth }),
  archive: (reauth: Reauth, id: string, reason: string) =>
    request<{ portfolio_id: string }>("POST", `${eaPortfolio(id)}/archive`, undefined, { reason, ...reauth }),
  assign: (reauth: Reauth, id: string, body: { version_id: string; trading_mode: EaTradingMode; risk?: Partial<EaRisk>; manifest_hours?: number; confirm_risk_increase?: boolean; reason: string }) =>
    request<{ assignment: EaAssignment; created: boolean }>("POST", `${eaPortfolio(id)}/assignments`, undefined, { ...body, ...reauth }),
  withdraw: (reauth: Reauth, id: string, reason: string) =>
    request<{ assignment: EaAssignment }>("POST", `${eaPortfolio(id)}/assignments/withdraw`, undefined, { reason, ...reauth }),
  control: (reauth: Reauth, id: string, action: EaAction, reason: string) =>
    request<EaControlOutcome>("POST", `${eaPortfolio(id)}/control`, undefined, { action, reason, ...reauth }),
};

const seg = (value: string | number) => encodeURIComponent(String(value));

/**
 * v03.5.0 Settings → AI Models / AI Profiles / Configuration history. Every write is a new
 * version on the server (audited, reversible by a rollback) and carries the reauth. No key ever
 * passes here. The connection test is the free one only (paid: false); the dashboard never
 * offers the billed test.
 */
export const aiRegistry = {
  models: () => get<AiModelsView>("/config/ai-models"),
  createModel: (reauth: Reauth, entry: AiModelEntry, note?: string) =>
    request<ConfigVersionView>("POST", "/config/ai-models", undefined, { entry, apply: true, note, ...reauth }),
  updateModel: (key: string, baseVersion: number | null, reauth: Reauth, entry: AiModelEntry, note?: string) =>
    request<ConfigVersionView>("PUT", `/config/ai-models/${seg(key)}`, undefined, { entry, base_version: baseVersion, apply: true, note, ...reauth }),
  testModel: (key: string, reauth: Reauth) =>
    request<AiModelTestResult & { key: string }>("POST", `/config/ai-models/${seg(key)}/test`, undefined, { paid: false, ...reauth }),
  researchEntry: (key: string) => get<AiResearchExport>(`/config/ai-models/${seg(key)}/research-entry`),
  profiles: () => get<AiProfilesView>("/config/ai-profiles"),
  saveProfile: (key: string, baseVersion: number | null, reauth: Reauth, profile: AiProfileContent, note?: string) =>
    request<ConfigVersionView>("POST", `/config/ai-profiles/${seg(key)}`, undefined, { profile, base_version: baseVersion, note, ...reauth }),
  activateProfile: (key: string, version: number, reauth: Reauth) =>
    request<ConfigVersionView>("POST", `/config/ai-profiles/${seg(key)}/activate`, undefined, { version, confirm: true, ...reauth }),
  savePrompt: (key: string, baseVersion: number | null, reauth: Reauth, text: string, note?: string) =>
    request<ConfigVersionView>("POST", `/config/ai-prompts/${seg(key)}`, undefined, { text, base_version: baseVersion, note, ...reauth }),
  kinds: () => get<ConfigKindsView>("/config/versions"),
  history: (kind: string, key: string) => get<ConfigHistoryView>(`/config/versions/${seg(kind)}/${seg(key)}`),
  version: (kind: string, key: string, version: number) => get<ConfigVersionView>(`/config/versions/${seg(kind)}/${seg(key)}/${seg(version)}`),
  diff: (kind: string, key: string, a: number, b: number) => get<ConfigDiffView>(`/config/versions/${seg(kind)}/${seg(key)}/diff`, { a, b }),
  activateVersion: (kind: string, key: string, version: number, reauth: Reauth) =>
    request<ConfigVersionView>("POST", `/config/versions/${seg(kind)}/${seg(key)}/${seg(version)}/activate`, undefined, { confirm: true, ...reauth }),
  discardVersion: (kind: string, key: string, version: number, reauth: Reauth) =>
    request<ConfigVersionView>("POST", `/config/versions/${seg(kind)}/${seg(key)}/${seg(version)}/discard`, undefined, { ...reauth }),
  rollback: (kind: string, key: string, toVersion: number, reauth: Reauth) =>
    request<ConfigVersionView>("POST", `/config/versions/${seg(kind)}/${seg(key)}/rollback`, undefined, { to_version: toVersion, confirm: true, ...reauth }),
};

/** UI-4 research writes: a job only queues work for the Docker research engine; imports are records (reauth). */
export const researchApi = {
  submitJob: (spec: ResearchBacktestSpec) => request<ResearchJob>("POST", "/research/jobs", undefined, { spec }),
  /** Automated campaigns: configuration and start / resume need a reauth; pause / cancel only reduce work. */
  createCampaign: (reauth: Reauth, body: CampaignInput) => request<{ key: string }>("POST", "/research/campaigns", undefined, { ...body, ...reauth }),
  /** P2-02: would create accept this body? No reauth and never recorded (the server rolls it back). */
  validateCampaign: (body: CampaignInput, opts: { signal?: AbortSignal; suggest?: boolean } = {}) =>
    request<CampaignValidation>("POST", "/research/campaigns/validate", opts.suggest === false ? { suggest: "false" } : undefined, body, undefined, opts.signal),
  campaignAction: (key: string, action: CampaignActionName, reauth?: Reauth) =>
    request<{ key: string }>("POST", `/research/campaigns/${encodeURIComponent(key)}/actions`, undefined, { action, ...(reauth ?? {}) }),
  /** v03.9.3-rc2: prepare (draft, reauth) the linked recovery campaign of a finished campaign's technically failed jobs. */
  /** WA-1 design R: `gapPolicy` = the operator's explicit methodology change of a legacy parent (absent: unchanged). */
  campaignRecovery: (key: string, reauth: Reauth, gapPolicy?: GapPolicy) =>
    request<{ key: string }>("POST", `/research/campaigns/${encodeURIComponent(key)}/recovery`, undefined,
      { ...(gapPolicy ? { gap_policy: gapPolicy } : {}), ...reauth }),
  /** H9: a linked campaign (draft) that runs only the missing robustness stage on a compatible dataset */
  campaignRobustness: (key: string, dataset: string, reauth: Reauth) =>
    request<{ key: string }>("POST", `/research/campaigns/${encodeURIComponent(key)}/robustness`, undefined, { dataset, ...reauth }),
  /** v03.9.6: a linked continuation (draft) of a finished campaign */
  campaignContinuation: (key: string, body: CampaignContinuationInput, reauth: Reauth) =>
    request<{ key: string }>("POST", `/research/campaigns/${encodeURIComponent(key)}/continuation`, undefined, { ...body, ...reauth }),
  importEvidence: (reauth: Reauth, filename: string, content_b64: string) =>
    request<ResearchWriteResult>("POST", "/research/evidence/import", undefined, { filename, content_b64, ...reauth }),
  registerPackage: (reauth: Reauth, filename: string, content_b64: string) =>
    request<ResearchWriteResult>("POST", "/research/packages", undefined, { filename, content_b64, ...reauth }),
  sealCollection: (reauth: Reauth, packageId: string, filename: string, content_b64: string) =>
    request<ResearchWriteResult>("POST", `/research/packages/${encodeURIComponent(packageId)}/seal`, undefined, { filename, content_b64, ...reauth }),
  /** A5: hypotheses are new immutable versions; supported / rejected need learning-eligible evidence. */
  proposeHypothesis: (reauth: Reauth, body: HypothesisInput) =>
    request<HypothesisView>("POST", "/research/hypotheses", undefined, { ...body, ...reauth }),
  registerExperiment: (reauth: Reauth, body: { title: string; purpose: string; profile: string; hypotheses: string[]; trials: Array<{ evidence_id: string; kind: string; parent?: string | null }> }) =>
    request<ExperimentView>("POST", "/research/experiments", undefined, { ...body, ...reauth }),
  /** A cost estimate only: the API makes no AI call (paid research agents are not released). */
  estimateAgent: (body: { role: string; evidence_ids: string[]; model: string; budget_usd: number }) =>
    request<AgentEstimate>("POST", "/research/agents/estimate", undefined, body),
  hypothesisStatus: (reauth: Reauth, key: string, body: { status: string; reason: string; evidence_refs: string[]; applies_to?: string[]; base_version: number }) =>
    request<HypothesisView>("POST", `/research/hypotheses/${encodeURIComponent(key)}/status`, undefined, { ...body, ...reauth }),
  /** AD-06: a DRAFT factor study (no job, no N); start counts every look in N_sel; nothing becomes a strategy. */
  createFactorStudy: (reauth: Reauth, body: FactorStudyInput) =>
    request<FactorStudy>("POST", "/research/factor-studies", undefined, { ...body, ...reauth }),
  factorStudyAction: (reauth: Reauth, key: string, action: "start" | "cancel") =>
    request<FactorStudy>("POST", `/research/factor-studies/${encodeURIComponent(key)}/actions`, undefined, { action, ...reauth }),
  /** G4-C: a DRAFT confirmatory claim; register seals it; approve (fresh password + code) counts it in N_conf. */
  createConfirmatoryClaim: (reauth: Reauth, body: Record<string, unknown>) =>
    request<ConfirmatoryClaim>("POST", "/research/confirmatory", undefined, { ...body, ...reauth }),
  confirmatoryAction: (reauth: Reauth, key: string, action: "register" | "approve" | "cancel") =>
    request<ConfirmatoryClaim>("POST", `/research/confirmatory/${encodeURIComponent(key)}/actions`, undefined, { action, ...reauth }),
  /** The operator's G4-C activation (fresh password + code) or deactivation; never an agent or a setting. */
  confirmatoryActivation: (reauth: Reauth, action: "activate" | "deactivate", note: string) =>
    request<Record<string, unknown>>("POST", "/research/confirmatory/activation", undefined, { action, note, ...reauth }),
  /** v03.21.2: the ONE-TIME confirmatory look (fresh password + code, the exact identities echoed): irreversible. */
  confirmatoryExecute: (reauth: Reauth, key: string, confirm: ConfirmatoryExecution["confirm"]) =>
    request<ConfirmatoryClaim>("POST", `/research/confirmatory/${encodeURIComponent(key)}/look`, undefined,
      { ...confirm, acknowledge_irreversible: true, ...reauth }),
};

const talk = (id: string) => `/assistant/conversations/${encodeURIComponent(id)}`;
const assistantTask = (id: string, action: "approve" | "confirm" | "reject" | "withdraw" | "archive" | "outcome", body: unknown) =>
  changed("/assistant/tasks", request<AssistantTask>("POST", `/assistant/tasks/${encodeURIComponent(id)}/${action}`, undefined, body));
/** The global AI Assistant. A message is the only call that can reach a model; an approval always carries a new password and code. */
export const assistantApi = {
  state: () => get<AssistantState>("/assistant/state"),
  settings: () => get<AssistantSettingsView>("/assistant/settings"),
  saveSettings: (reauth: Reauth, settings: AssistantSettings, baseVersion: number) =>
    changed("/assistant/settings", request<AssistantSettingsView>("PUT", "/assistant/settings", undefined, { settings, base_version: baseVersion, ...reauth })),
  /** Free: it sends no prompt. */
  testConnection: () => changed("/assistant/settings", request<AssistantTest>("POST", "/assistant/connection/test", undefined, {})),
  tools: () => get<{ tools: AssistantTool[] }>("/assistant/tools"),
  audit: () => get<{ entries: AssistantAuditEntry[] }>("/assistant/audit", { limit: 50 }),
  conversations: () => get<{ conversations: AssistantConversation[] }>("/assistant/conversations"),
  conversation: (id: string) => get<AssistantConversationDetail>(talk(id)),
  createConversation: (kind: AssistantKind) =>
    changed("/assistant/conversations", request<AssistantConversation>("POST", "/assistant/conversations", undefined, { kind, title: null })),
  deleteConversation: (id: string) =>
    changed("/assistant/conversations", request<{ deleted: boolean }>("POST", `${talk(id)}/delete`, undefined, {})),
  send: (id: string, message: AssistantSend) =>
    changed(talk(id), request<{ turn_id: string; message_id: string }>("POST", `${talk(id)}/messages`, undefined, message)),
  /** The address of a turn's event stream, from the event after ``after``. */
  eventsUrl: (turnId: string, after: number) => `${API_BASE}/assistant/turns/${encodeURIComponent(turnId)}/events?after=${after}`,
  stopTurn: (turnId: string) => request<{ status: string }>("POST", `/assistant/turns/${encodeURIComponent(turnId)}/stop`, undefined, {}),
  /** ``before``: the created_at of the last task already shown. */
  tasks: (group: "work" | "recommendations", before?: string) => get<AssistantTaskPage>("/assistant/tasks", { group, limit: 50, ...(before ? { before } : {}) }),
  task: (id: string) => get<AssistantTask>(`/assistant/tasks/${encodeURIComponent(id)}`),
  approveTask: (id: string, paramsSha256: string, reauth: Reauth) => assistantTask(id, "approve", { params_sha256: paramsSha256, ...reauth }),
  /** Without a password: a brief writes one draft, a recommendation is accepted. Nothing is registered, tested or changed. */
  confirmTask: (id: string, paramsSha256: string) => assistantTask(id, "confirm", { params_sha256: paramsSha256 }),
  rejectTask: (id: string, reason: string | null) => assistantTask(id, "reject", { reason }),
  /** ``confirm``: the operator was told that a stopped campaign cannot be resumed. */
  withdrawTask: (id: string, confirm: boolean) => assistantTask(id, "withdraw", confirm ? { confirm: true } : {}),
  archiveTask: (id: string) => assistantTask(id, "archive", {}),
  recordOutcome: (id: string, outcome: AssistantOutcome, note: string | null) => assistantTask(id, "outcome", { outcome, note }),
};

const terminalPath = (id: string) => `/terminals/${encodeURIComponent(id)}`;

/** Multi-terminal account management: the same accounts and credentials, bound per terminal. Never trading. */
export const terminalAccounts = {
  assign: (terminalId: string, reauth: Reauth, accountId: string, reason: string) =>
    request<{ terminal_id: string; account_id: string }>("POST", `${terminalPath(terminalId)}/account`, undefined, { account_id: accountId, reason, ...reauth }),
  connect: (terminalId: string, reauth: Reauth) =>
    request<{ state: string; detail: string; account_kind: string | null }>("POST", `${terminalPath(terminalId)}/connect`, undefined, reauth),
  bootstrap: (terminalId: string, reauth: Reauth) =>
    request<{ nonce: string; status: string }>("POST", `${terminalPath(terminalId)}/bootstrap`, undefined, reauth),
  restart: (terminalId: string, reauth: Reauth) =>
    request<{ nonce: string; status: string }>("POST", `${terminalPath(terminalId)}/restart`, undefined, reauth),
  disconnect: (terminalId: string, reason: string) =>
    request<{ terminal_id: string; unbound: string | null }>("POST", `${terminalPath(terminalId)}/disconnect`, undefined, { reason }),
};

// AI Fusion 2.0 (v03.23.0): what the AI is doing, why a trade was or was not opened, the active plan, the open position,
// and what is baseline, experimental or off. Controls: the function switches, and pause or stop of an experiment.
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import { oneByOne, useRefresh } from "../api/hooks";
import type { FunnelCohort, FusionOverviewView, FusionPlan, ManagementAnswer, PositionContext, PositionManagement, ShadowExperimentView } from "../api/fusion2";
import { DASH, formatDuration, formatLatency, formatMoney, formatNumber, formatPercent, formatPrice, formatSigned, titleCase } from "../lib/format";
import { T, useT } from "../lib/i18n";
import type { Action } from "../api/types";
import type { Tone } from "../lib/status";
import { ControlCard } from "./controlSections";
import { Icon } from "./icons";
import { KpiRow, KpiTile, TechDetails } from "./kit";
import { PaperPath, RISK_STEP } from "./paperExecution";
import { useReauth, useWindowOpen } from "./reauth";
import { ActionBadge, Badge, Button, Card, DataTable, EmptyState, Grid, KeyValue, Notice, QueryView, Stat, StatusPill, Timestamp } from "./ui";

const MIN_REFRESH = 30_000; // the live price has its own cards; this view changes with analyses and plans
export const useFusionOverview = () => {
  const refresh = useRefresh();
  return useQuery({ queryKey: ["fusion2-overview"], queryFn: api.fusionOverview, refetchInterval: refresh ? Math.max(refresh, MIN_REFRESH) : false });
};

const OUTCOME: Record<string, string> = {
  opened: "A PAPER position was opened",
  no_fusion_decision: "No agent gave a usable answer",
  all_agents_hold: "All agents said HOLD",
  below_threshold: "Score below the threshold",
  quorum_not_met: "Quorum not met",
  regime_disagreement: "Regime disagreement",
  risk_rejected: "The Risk Engine rejected the decision",
  entry_refused: "Pre-approved, but refused at the final entry check",
  not_executed: "Pre-approved, but nothing was opened",
  entry_pending: "Pre-approved; the final entry check is not finished",
  entry_not_recorded: "Pre-approved; no entry result was recorded",
};
const STAGE: Record<string, string> = { providers: "AI providers", fusion: "Fusion", risk: "Risk Engine", execution: "PAPER entry" };
const EXITS: Record<string, string> = { take_profit: "Take profit", stop_loss: "Stop loss", expired: "Time limit", opposite_signal: "Opposite signal", kill_switch: "Kill switch" };
const AGENT_STATE: Record<string, string> = { pending: "waiting", running: "answering", done: "answered", failed: "failed", timeout: "timeout" };
const ADVICE: Record<string, string> = { KEEP: "Keep", CLOSE: "Close", PROTECT: "Tighten the stop", INVALIDATE: "Thesis no longer valid" };
const ADVICE_CODE: Record<string, string> = {
  exit_without_consensus: "Some want to close, not enough", protect_without_consensus: "Some want a tighter stop, not enough", conflicting_protection: "Different stop proposals",
  too_few_responses: "Too few answers", no_usable_response: "No usable answer", position_not_open: "The position had already closed", validity_disjoint: "Answers from different times",
};
const SKIPPED: Record<string, string> = { added_cost_limit: "Not asked: the daily extra cost limit is reached", price_unknown: "Not asked: a model has no price", context_too_large: "Not asked: the position data are too long", transport_unsupported: "Not asked: one agent cannot answer it", not_built: "Not asked: the question could not be built" };
const ANSWER_STATUS: Record<string, string> = { missing_response: "no answer", invalid_response: "wrong structure", not_a_management_answer: "wrong structure", wrong_position: "wrong position", stale_state_version: "the position had changed", recommendation_expired: "expired" };
const num = (v: unknown) => (typeof v === "number" ? v : DASH);
const r = (v: number | null | undefined) => (v === null || v === undefined ? DASH : `${formatSigned(v, 2)} R`);

function StateTag({ tone, label }: { tone: Tone; label: string }) {
  const t = useT();
  return <Badge tone={tone}>{t(label)}</Badge>;
}

// ------------------------------------------------------------------ J1 + J2 (Signals page)
export function FusionOverviewSection() {
  const query = useFusionOverview();
  return <QueryView query={query}>{(view) => <><FusionStatus view={view} /><DecisionFunnel view={view} /></>}</QueryView>;
}

function FusionStatus({ view }: { view: FusionOverviewView }) {
  const t = useT();
  const { latest, budget, market } = view;
  const next = budget.cooldown_until ?? budget.next_periodic_due;
  return (
    <section aria-label={t("AI Fusion overview")} className="space-y-4">
      {view.kill_switch && <Notice tone="bad" title="Kill switch engaged">{view.kill_switch}</Notice>}
      {view.activation.status === "not_approved" && view.activation.server_ready && (
        <Notice tone="info" title="AI Fusion 2.1 waits for your approval"><Link className="font-medium text-ink underline decoration-field underline-offset-2 hover:decoration-ink" to="/diagnostics"><T>Review and approve the activation plan →</T></Link></Notice>
      )}
      {Object.keys(view.running_agents).length > 0 && (
        <Notice tone="info" title="An analysis is running">{Object.entries(view.running_agents).map(([agent, state]) => `${agent}: ${t(AGENT_STATE[state] ?? state)}`).join(" · ")}</Notice>
      )}
      <KpiRow>
        <KpiTile label="Operating profile" value={view.operating.active} hint={t("{tf} analysis · context {ctx}", { tf: budget.analysis_timeframe, ctx: budget.context_timeframes.join(" + ") || DASH })} />
        <KpiTile label="Market" value={market.freshness === "fresh" ? "Open" : titleCase(market.freshness)} hint={market.quote_age_seconds !== null ? t("quote age {age}", { age: formatDuration(market.quote_age_seconds) }) : undefined} />
        <KpiTile label="Scheduled analyses left today" value={`${budget.left_today} / ${budget.max_per_day}`} hint={t("{n} used · resets 00:00 UTC", { n: budget.used_today })} />
        <KpiTile label="Next eligible analysis" value={!budget.schedule_enabled ? "Off" : next ? <Timestamp iso={next} /> : "On trigger"}
          hint={budget.started_last_hour !== null && budget.max_per_hour !== null ? t("{n} of {m} started in the last hour", { n: budget.started_last_hour, m: budget.max_per_hour }) : undefined} />
      </KpiRow>
      <TechDetails summary="Daily limits: the schedule and each AI account">
        <p className="mb-2 text-xs text-ink-2">{t("The schedule starts at most {n} analyses a day. Separately, each AI account has a hard limit of calls that counts every analysis, scheduled or manual. A manual analysis may only use calls the schedule does not still need today. A refused or failed call is never repeated.", { n: budget.max_per_day })}</p>
        <KeyValue items={[
          [t("Scheduled analyses"), <span key="s" className="num">{budget.used_today} / {budget.max_per_day}</span>],
          ...budget.provider_calls.map((c): [ReactNode, ReactNode] => [t("Calls of {agent}", { agent: c.agent }), <span key={c.agent} className="num">{c.used_today} / {c.limit}</span>]),
        ]} />
      </TechDetails>
      <Card title="Latest AI decision" subtitle={latest?.completed_at ? <>{view.instrument} {latest.timeframe} · <Timestamp iso={latest.completed_at} /></> : undefined}
        actions={<StateTag tone="info" label="Baseline PAPER" />}>
        {!latest ? <EmptyState title="No real AI analysis yet" compact /> : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2" data-testid="fusion-outcome">
              <span className="rounded-md border border-line px-2 py-1 text-base"><ActionBadge action={latest.fusion?.action} /></span>
              <div className="min-w-0">
                <div className="text-sm font-semibold text-ink">{t(OUTCOME[latest.outcome.code] ?? latest.outcome.code)}</div>
                <div className="text-xs text-ink-3">{t("Decided at: {stage}", { stage: t(STAGE[latest.outcome.stage] ?? latest.outcome.stage) })}{latest.outcome.detail && <> · <span className="[overflow-wrap:anywhere]">{latest.outcome.detail}</span></>}</div>
              </div>
            </div>
            {latest.paper_execution && latest.fusion && <PaperPath paper={latest.paper_execution} signal={{ research_action: latest.fusion.action as Action }} />}
            <Grid className="lg:grid-cols-2">
              <DataTable
                rows={latest.providers} rowKey={(p) => p.agent} dense
                columns={[
                  { key: "agent", header: "Agent", cell: (p) => <span className="font-medium text-ink">{p.agent}<span className="block text-[11px] font-normal text-ink-3">{p.model ?? DASH}</span></span> },
                  { key: "vote", header: "Vote", cell: (p) => (p.action ? <ActionBadge action={p.action} /> : <StatusPill state={p.status} />) },
                  { key: "score", header: "Own score", align: "right", cell: (p) => formatNumber(p.score, 2) },
                  { key: "latency", header: "Latency", align: "right", cell: (p) => formatLatency(p.latency_ms) },
                  { key: "cost", header: "Cost", align: "right", cell: (p) => (p.cost_usd === null ? DASH : `$${formatNumber(p.cost_usd, 4)}`) },
                ]}
              />
              <div className="space-y-3">
                <KeyValue items={[
                  ["Fusion score", formatSigned(latest.fusion?.score, 2)],
                  ["Market regime", latest.fusion ? t(titleCase(latest.fusion.regime)) : DASH],
                  ["Risk (preliminary)", <StatusPill key="risk" state={latest.risk_outcome} label={RISK_STEP[latest.risk_outcome ?? ""]} />],
                  ["AI market context", latest.context ? `${latest.context.state}${latest.context.expired ? ` · ${t("expired")}` : ""}` : DASH],
                  ["Whole cycle", `${formatLatency(latest.duration_ms)}${latest.cost_usd === null ? "" : ` · $${formatNumber(latest.cost_usd, 3)}`}`],
                  ...(latest.management ? [["Position question", latest.management.requested
                    ? `${t(ADVICE[latest.management.action ?? ""] ?? ADVICE_CODE[latest.management.code ?? ""] ?? "No agreement")} · ${t("{n} usable answers", { n: latest.management.usable ?? 0 })}`
                    : t(SKIPPED[latest.management.reason ?? ""] ?? "Not asked")] as [ReactNode, ReactNode]] : []),
                ]} />
                {latest.plan_source?.matches_proposal === false && latest.fusion?.action !== "HOLD" && (
                  <Notice tone="warn" title="Proposed entry: LIMIT, executed as MARKET">{t("The baseline PAPER engine always enters at the current quote. A LIMIT plan is only possible in the separate Shadow ledger.")}</Notice>
                )}
              </div>
            </Grid>
            <TechDetails summary="Where the time went">
              {latest.timing.recorded ? (
                <KeyValue items={[
                  ["Provider calls", latest.timing.providers_mode === "parallel" ? "at the same time" : "one after another"],
                  ["All providers", formatLatency(latest.timing.providers_wall_ms)],
                  ["Fusion", `${formatNumber(latest.timing.fusion_ms, 2)} ms`],
                  ["Risk checks", `${formatNumber(latest.timing.risk_ms, 1)} ms`],
                  ["PAPER entry", `${formatNumber(latest.timing.paper_entry_ms, 1)} ms`],
                  ["Quote age when the analysis started", `${formatNumber(latest.timing.quote_age_at_snapshot_s, 1)} s`],
                  ["Context published after", formatLatency(latest.timing.context_publication_ms)],
                ]} />
              ) : <p className="text-ink-3"><T>Not recorded: this analysis ran before v03.23.0.</T></p>}
            </TechDetails>
          </div>
        )}
      </Card>
    </section>
  );
}

const STEPS: Array<[keyof FunnelCohort, string]> = [
  ["analysis_cycles", "Analysis cycles"],
  ["fusion_decisions", "Fusion decisions"],
  ["directional_candidates", "Directional score reached"],
  ["regime_and_quorum_approved", "Regime and quorum passed"],
  ["risk_approved", "Pre-approved by the Risk Engine"],
  ["paper_entries", "PAPER positions opened"],
];

function DecisionFunnel({ view }: { view: FusionOverviewView }) {
  const t = useT();
  const { all, current_configuration: current } = view.funnel;
  const share = (n: number, of: number) => (of ? formatPercent(n / of, 1) : DASH);
  return (
    <section aria-label={t("Decision funnel")}>
      <Card title="Decision funnel" subtitle="Real XAUUSD analyses. Each percentage is of the analysis cycles in the same column." padded={false}>
        <DataTable
          rows={STEPS.map(([key, label]) => ({ key, label }))} rowKey={(s) => s.key}
          columns={[
            { key: "step", header: "Step", cell: (s) => <span className="text-ink">{t(s.label)}</span> },
            { key: "current", header: "Current configuration", align: "right", cell: (s) => (current ? `${current[s.key]} · ${share(current[s.key], current.analysis_cycles)}` : DASH) },
            { key: "all", header: "All recorded", align: "right", cell: (s) => `${all[s.key]} · ${share(all[s.key], all.analysis_cycles)}` },
          ]}
        />
        <p className="border-t border-line px-3 py-2 text-xs text-ink-3 sm:px-4">
          {t("Agent answers: {valid} valid of {n}. AI market contexts are a different population and are not counted here. More trades do not mean better performance.", { valid: all.valid_provider_answers, n: all.provider_answers })}
        </p>
      </Card>
    </section>
  );
}

// ------------------------------------------------------------------ J3 + J4 (Trading page)
export function TradeIntelligence() {
  const query = useFusionOverview();
  return <QueryView query={query}>{(view) => <div className="space-y-4"><PositionCard position={view.position} /><PlansCard view={view} /></div>}</QueryView>;
}

const PROTECTION: Record<string, string> = { active: "Active", none: "None", "not in the baseline": "Not in the baseline" };
const PROTECTION_LABEL: Record<string, string> = { stop_loss: "Stop loss", take_profit: "Take profit", time_limit: "Time limit", breakeven: "Breakeven", trailing: "Trailing stop" };

function PositionCard({ position: p }: { position: PositionContext | null }) {
  const t = useT();
  return (
    <section aria-label={t("Position intelligence")}>
      <Card title="Position intelligence" subtitle="The open baseline PAPER position: why it was opened, where it stands and what protects it" actions={<StateTag tone="info" label="Baseline PAPER" />}>
        {!p ? <EmptyState title="No open PAPER position on XAUUSD" compact /> : (
          <div className="space-y-4">
            <Grid className="grid-cols-2 sm:grid-cols-3 lg:grid-cols-6">
              <Stat label="Side · lots" value={<><ActionBadge action={p.side} /> {p.volume.toFixed(2)}</>} />
              <Stat label="Result now (net)" value={formatMoney(p.unrealized_net)} hint={p.exit_quote === null ? "no current quote" : undefined} />
              <Stat label="Result in R" value={r(p.current_r)} />
              <Stat label="Risk at the start" value={formatMoney(p.initial_risk)} />
              <Stat label="Time left" value={p.remaining_minutes > 0 ? formatDuration(p.remaining_minutes * 60) : t("Time limit passed")} hint={p.remaining_minutes > 0 ? undefined : "closes on the next current quote"} />
              <Stat label="Best / worst seen" value={p.observed_mfe_r === null ? t("not recorded") : `${r(p.observed_mfe_r)} / ${r(p.observed_mae_r)}`} hint="observed polls only" />
            </Grid>
            <Grid className="lg:grid-cols-2">
              <div>
                <h3 className="mb-2 text-sm font-semibold text-ink-2"><T>Entry thesis</T></h3>
                {p.thesis ? (
                  <div className="space-y-2 text-sm text-ink-2">
                    <p className="[overflow-wrap:anywhere]">{p.thesis.setup ?? DASH}</p>
                    {p.thesis.invalidation.length > 0 && <p className="text-xs text-ink-3">{t("Invalidated when")}: {p.thesis.invalidation.join(" · ")}</p>}
                    <div className="flex flex-wrap gap-2 text-xs">{p.thesis.votes.map((v) => <span key={v.agent} className="rounded-md border border-line px-1.5 py-0.5">{v.agent} <ActionBadge action={v.action} /></span>)}</div>
                    <Link className="text-xs font-medium text-ink underline decoration-field underline-offset-2 hover:decoration-ink" to={`/runs/${p.thesis.run_id}`}><T>Open the analysis →</T></Link>
                  </div>
                ) : <p className="text-sm text-ink-3"><T>Not recorded for this position.</T></p>}
              </div>
              <div>
                <h3 className="mb-2 text-sm font-semibold text-ink-2"><T>Protections</T></h3>
                <KeyValue items={[
                  ["Entry", formatPrice(p.entry_price, p.instrument)],
                  ["Stop loss now / at the start", `${formatPrice(p.current_stop, p.instrument)} / ${formatPrice(p.initial_stop, p.instrument)}`],
                  ...Object.entries(p.protections).map(([key, state]): [ReactNode, ReactNode] => [PROTECTION_LABEL[key] ?? key, <Badge key={key} tone={state === "active" ? "ok" : "neutral"}>{t(PROTECTION[state] ?? state)}</Badge>]),
                  ["Proposed / executed entry", `${p.entry_semantics.matches_proposal === null ? t("not recorded") : p.entry_semantics.proposed_type.toUpperCase().replaceAll("_", " ")} / ${p.entry_semantics.executed_as.toUpperCase()}`],
                ]} />
              </div>
            </Grid>
            {p.management && <ManagementAdvice management={p.management} instrument={p.instrument} />}
            <div>
              <h3 className="mb-2 text-sm font-semibold text-ink-2"><T>Analyses since the entry</T></h3>
              <p className="mb-2 text-xs text-ink-3"><T>These are entry decisions, not management advice: HOLD does not mean keep, and an opposite vote does not mean close.</T></p>
              <DataTable rows={p.timeline} rowKey={(x) => x.run_id} dense empty={<p className="p-3 text-sm text-ink-3"><T>No completed analysis since the entry.</T></p>}
                columns={[
                  { key: "at", header: "Time", cell: (x) => <Timestamp iso={x.at} /> },
                  { key: "d", header: "Entry decision", cell: (x) => <ActionBadge action={x.entry_decision} /> },
                  { key: "e", header: "Effect on the position", wrap: true, cell: (x) => (x.entry_decision === "HOLD" ? t("None: the plan did not change") : x.effect ?? DASH) },
                ]} />
            </div>
          </div>
        )}
      </Card>
    </section>
  );
}

const COPY_REASON: Record<string, string> = { ...EXITS, ai_close: "Closed on AI advice", thesis_invalidated: "Thesis no longer valid", unobserved: "Quotes were missing" };
const proposal = (a: ManagementAnswer, instrument: string, t: ReturnType<typeof useT>) =>
  !a.protection ? "" : a.protection.kind === "breakeven" ? ` (${t("breakeven")})` : a.protection.kind === "trail" ? ` (${t("trailing")} ${formatNumber(a.protection.distance, 2)})` : ` (${formatPrice(a.protection.price, instrument)})`;

function ManagementAdvice({ management, instrument }: { management: PositionManagement; instrument: string }) {
  const t = useT();
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-2"><h3 className="text-sm font-semibold text-ink-2"><T>AI advice about this position</T></h3><StateTag tone={management.active ? "warn" : "neutral"} label={management.active ? "Advice only" : "Off"} /></div>
      <p className="mb-2 text-xs text-ink-3"><T>The PAPER position never follows this advice. Only a virtual copy does.</T></p>
      <DataTable rows={management.rounds} rowKey={(x) => `${x.run_id}${x.at}`} dense
        empty={<p className="p-3 text-sm text-ink-3"><T>{management.active ? "The next scheduled analysis will ask." : "No AI is asked to manage the position."}</T></p>}
        columns={[
          { key: "at", header: "Time", cell: (x) => <Timestamp iso={x.at} /> },
          { key: "action", header: "Together", cell: (x) => <span className="font-medium text-ink">{t(ADVICE[x.action ?? ""] ?? ADVICE_CODE[x.code] ?? "No agreement")}</span> },
          { key: "agents", header: "Each agent", wrap: true, cell: (x) => (
            <ul className="space-y-0.5 text-xs">{Object.entries(x.answers).map(([agent, a]) => (
              <li key={agent}><span className="font-medium text-ink">{agent}</span>: {a.status === "ok" ? `${t(ADVICE[a.action ?? ""] ?? a.action ?? "")}${proposal(a, instrument, t)}` : t(ANSWER_STATUS[a.status] ?? a.status)}{a.status === "ok" && a.reason && <span className="text-ink-3"> · {a.reason}</span>}</li>))}</ul>) },
        ]} />
      {management.copies.length > 0 && (
        <div className="mt-3"><KeyValue items={management.copies.map((c): [ReactNode, ReactNode] => [`${t("Virtual copy")} ${c.arm}`,
          c.status === "closed" ? `${t("closed")}: ${t(COPY_REASON[c.close_reason ?? ""] ?? c.close_reason ?? "")}` : `${t("open")} · ${t("stop")} ${formatPrice(c.stop, instrument)}${c.stop_moved ? ` (${t("moved")})` : ""}`])} /></div>
      )}
    </div>
  );
}

const PLAN_TONE: Record<string, Tone> = { ARMED: "info", VALIDATED: "info", CREATED: "neutral", TRIGGERED: "info", EXECUTED: "ok", REJECTED: "bad", EXPIRED: "neutral", INVALIDATED: "warn", CANCELLED: "neutral" };
const PLAN_REASON: Record<string, string> = {
  plan_expired: "Expired", plan_expired_incomplete_coverage: "Expired; quotes were missing, so a touch cannot be ruled out", replaced: "Replaced by a newer plan",
  limit_already_marketable: "The price had already passed the limit", invalidation_price_reached: "The invalidation price was reached", kill_switch: "Kill switch",
  shadow_position_open: "A virtual position was already open", experiment_stopped: "The experiment was stopped", experiment_paused: "The experiment was paused",
};
const BASIS: Record<string, string> = { observed: "observed", configured: "configured", modelled: "modelled", unknown: "unknown", not_applicable: "not applicable" };

function PlansCard({ view }: { view: FusionOverviewView }) {
  const t = useT();
  const { items, capability_active: active } = view.plans;
  return (
    <section aria-label={t("Local plans")}>
      <Card title="Local plans" subtitle="Conditional entries waiting for their price. Virtual ledger only, never the PAPER account" actions={<StateTag tone={active ? "warn" : "neutral"} label={active ? "Experimental" : "Disabled"} />} padded={false}>
        <DataTable<FusionPlan> rows={items} rowKey={(p) => p.id}
          empty={<EmptyState title={active ? "No plan yet" : "Local plans are switched off"} compact><T>The baseline PAPER engine decides at once and keeps no waiting plan.</T></EmptyState>}
          columns={[
            { key: "state", header: "Status", cell: (p) => <Badge tone={PLAN_TONE[p.state] ?? "neutral"}>{p.state}</Badge> },
            { key: "entry", header: "Entry", cell: (p) => <><ActionBadge action={p.side} /> {p.entry_type} {p.entry_price !== null && formatPrice(p.entry_price, view.instrument)}</> },
            { key: "distance", header: "Distance", align: "right", cell: (p) => (p.distance_to_entry === null ? DASH : formatNumber(p.distance_to_entry, 2)) },
            { key: "left", header: "Valid for", align: "right", cell: (p) => (p.remaining_seconds === null ? DASH : formatDuration(p.remaining_seconds)) },
            { key: "sltp", header: "SL / TP (pips)", align: "right", cell: (p) => `${formatNumber(p.stop_loss_pips, 0)} / ${formatNumber(p.take_profit_pips, 0)}` },
            { key: "rule", header: "Activates when", wrap: true, cell: (p) => t(p.entry_type === "LIMIT" ? "The price reaches the limit" : "The first current quote after arming") },
            { key: "invalid", header: "Invalidated when", wrap: true, cell: (p) => (p.invalidation_price !== null ? formatPrice(p.invalidation_price, view.instrument) : p.invalidation_notes?.join(" · ") || DASH) },
            { key: "reason", header: "Reason", wrap: true, cell: (p) => (p.reason ? t(PLAN_REASON[p.reason] ?? p.reason) : DASH) },
          ]} />
      </Card>
    </section>
  );
}

// ------------------------------------------------------------------ J5 + J6 (Diagnostics page)
const COST_PART: Record<string, string> = { tick_value: "Contract value", spread_at_entry: "Spread at entry", exit_slippage: "Exit slippage", commission: "Commission", entry_slippage: "Entry slippage", swap: "Swap", profit: "Result" };
const OVERRUN: Record<string, string> = {
  none: "Closed at the stop", gap_or_move_between_polls: "Price gap or movement between two reads", old_quote: "Old quote", quote_source_changed: "Quote source changed",
  unknown_no_exit_evidence: "Unknown: no exit evidence recorded", unknown_no_quote_time: "Unknown: no quote time recorded",
};

export function PerformanceAndCost() {
  const query = useFusionOverview();
  return <QueryView query={query}>{(view) => <PerformanceCard view={view} />}</QueryView>;
}

function PerformanceCard({ view }: { view: FusionOverviewView }) {
  const t = useT();
  const p = view.performance;
  const n = p.costs.trades;
  return (
    <section aria-label={t("Performance and cost evidence")}>
      <Card title="Performance and cost evidence" subtitle="Closed baseline PAPER trades on XAUUSD" actions={<>{!p.sample_ok && <StateTag tone="warn" label="Small sample" />}<StateTag tone="info" label="Baseline PAPER" /></>}>
        {n === 0 ? <EmptyState title="No closed PAPER trade yet" compact /> : (
          <div className="space-y-4">
            <Grid className="grid-cols-2 sm:grid-cols-4 lg:grid-cols-7">
              <Stat label="Trades" value={p.trades} />
              <Stat label="Net / gross" value={`${formatMoney(p.net)} / ${formatMoney(p.gross)}`} />
              <Stat label="Profit factor (money)" value={formatNumber(p.profit_factor_money, 2)} />
              <Stat label="Profit factor (R)" value={formatNumber(p.profit_factor_r, 2)} />
              <Stat label="Average per trade" value={r(p.expectancy_r)} />
              <Stat label="Largest realized drawdown" value={formatPercent(p.max_realized_drawdown, 1)} />
              <Stat label="Median holding time" value={p.holding_minutes_median === null ? DASH : formatDuration(p.holding_minutes_median * 60)} />
            </Grid>
            <Notice tone="info" title="No profitability conclusion"><T>The sample is small and the trades are not independent.</T></Notice>
            <Grid className="lg:grid-cols-3">
              <div><h3 className="mb-2 text-sm font-semibold text-ink-2"><T>How trades ended</T></h3>
                <KeyValue items={Object.entries(p.exits).map(([k, v]) => [EXITS[k] ?? k, `${v} · ${formatPercent(v / n, 0)}`])} /></div>
              <div><h3 className="mb-2 text-sm font-semibold text-ink-2"><T>Trades with recorded cost evidence</T></h3>
                <KeyValue items={Object.entries(p.costs.recorded).map(([k, v]) => [COST_PART[k] ?? k, v === 0 ? <Badge key={k} tone="warn">{t("not recorded")}</Badge> : t("{n} of {m}", { n: v, m: n })])} />
                <h3 className="mb-2 mt-4 text-sm font-semibold text-ink-2"><T>What each cost rests on</T></h3>
                <KeyValue items={Object.entries(p.costs.basis).map(([k, v]) => [COST_PART[k === "spread" ? "spread_at_entry" : k] ?? k, Object.entries(v).map(([b, c]) => `${t(BASIS[b] ?? b)} ${c}`).join(" · ")])} /></div>
              <div><h3 className="mb-2 text-sm font-semibold text-ink-2"><T>Losses beyond the planned stop</T></h3>
                <KeyValue items={[["Total beyond the plan", formatMoney(p.costs.stop_overrun_money)], ...Object.entries(p.costs.stop_overrun_causes).map(([k, v]): [ReactNode, ReactNode] => [OVERRUN[k] ?? k, v])]} />
                <p className="mt-2 text-xs text-ink-3"><T>A stop loss is an exit rule, not a guaranteed maximum loss.</T></p></div>
            </Grid>
            <KeyValue items={[["AI cost per analysis (estimate)", formatMoney(p.ai_cost.per_analysis_usd)], ["AI cost per PAPER trade (estimate)", formatMoney(p.ai_cost.per_paper_trade_usd)]]} />
          </div>
        )}
      </Card>
    </section>
  );
}

/** What the statistics of the agents do not hold: the kinds of unusable answers and the part in the decisions. */
export function AgentOperationsSection() {
  const t = useT();
  const query = useQuery({ queryKey: ["fusion2-agents"], queryFn: ({ signal }) => oneByOne(api.fusionAgents, signal), refetchInterval: 300_000 });
  const count = (o: Record<string, number>) => Object.entries(o).map(([k, v]) => `${t(INVALID[k] ?? k)} ${v}`).join(", ") || DASH;
  return (
    <section aria-label={t("Agent operations")}>
      <Card title="Agent operations" subtitle={query.data?.limit ? t("The latest {limit} analyses at most. Agreement with Fusion is not accuracy.", { limit: query.data.limit }) : t("Agreement with Fusion is not accuracy.")} padded={false}>
        <QueryView query={query}>{(view) => (
          <>
            <DataTable rows={view.agents} rowKey={(a) => a.agent} empty={<EmptyState title="No real AI analysis yet" compact />}
              columns={[
                { key: "agent", header: "Agent", cell: (a) => <span className="font-medium text-ink">{a.agent}<span className="block text-[11px] font-normal text-ink-3">{Object.keys(a.models).join(", ")}</span></span> },
                { key: "invalid", header: "Unusable answers", wrap: true, cell: (a) => count(a.operational.invalid) },
                { key: "agree", header: "Same side as Fusion", align: "right", cell: (a) => `${a.agreement.with_fusion} / ${a.agreement.compared}` },
                { key: "advice", header: "Position advice: usable / asked", align: "right", cell: (a) => (a.contribution.position_management ? `${a.contribution.position_management.usable} / ${a.contribution.position_management.asked}` : DASH) },
                { key: "part", header: "Supported: decided / pre-approved / opened", align: "right", cell: (a) => `${a.contribution.supported_decisions} / ${a.contribution.supported_and_risk_approved} / ${a.contribution.supported_and_opened}` },
                { key: "plan", header: "Its plan was used / plan recorded", align: "right", cell: (a) => (a.contribution.plan_source_known_runs ? `${a.contribution.plan_source} / ${a.contribution.plan_source_known_runs}` : DASH) },
              ]} />
            <p className="border-t border-line px-4 py-3 text-xs text-ink-3"><T>An executed trade was chosen by Fusion itself, so no financial result is shown for one agent. An agent score is not a probability.</T></p>
          </>
        )}</QueryView>
      </Card>
    </section>
  );
}
const INVALID: Record<string, string> = { timeout: "timeout", cut_off: "cut off", schema: "wrong structure", content: "unreadable", rate_limit: "rate limit", transport: "connection", other: "other" };

const PROFILE_REQUIREMENT_NONE = "Running baseline";
/** The state and the one stop of everything experimental stay in sight; the switches and the profiles are behind "Function settings".
 * The stop never touches Intraday, Scalping or Crypto. */
export function ExperimentalFunctions() {
  const t = useT();
  const query = useFusionOverview();
  const [stopping, setStopping] = useState(false);
  const [failed, setFailed] = useState(false);
  const stop = async () => {
    setStopping(true); setFailed(false);
    try { await api.fusionEmergencyStop("operator stop from the dashboard"); await query.refetch(); } catch { setFailed(true); } finally { setStopping(false); }
  };
  const view = query.data;
  const on = view?.capabilities.filter((c) => c.switched_on).length ?? 0; // the stop clears every switch, also one that has no effect now
  const works = view?.capabilities.filter((c) => c.active).length ?? 0;
  const locked = view?.capabilities.filter((c) => c.switched_on && !c.active && !c.server_allowed).length ?? 0;
  const idle = on - locked - (view?.capabilities.filter((c) => c.switched_on && c.active).length ?? 0);
  const running = view?.shadow.filter((e) => e.status === "running").length ?? 0;
  const paused = view?.shadow.filter((e) => e.status === "paused").length ?? 0;
  const active = view?.operating.profiles.find((p) => p.availability === "active");
  return (
    <ControlCard title="Experimental AI functions" description="Experimental function switches and operating profiles · separate from live trading permission." settings="Function settings"
      state={<QueryView query={query}>{(v) => <>
        {works + running > 0 ? <>
          <StateTag tone={works ? "warn" : "neutral"} label={t("{n} of {m} functions on", { n: works, m: v.capabilities.length })} />
          <StateTag tone={running ? "warn" : "neutral"} label={t("{n} experiments running", { n: running })} /></> : <StateTag tone="neutral" label="Nothing is running" />}
        {locked > 0 && <StateTag tone="warn" label={t("Switched on but locked by the server: {n}", { n: locked })} />}
        {idle > 0 && <StateTag tone="warn" label={t("Switched on, but something they need is off: {n}", { n: idle })} />}
        {paused > 0 && <StateTag tone="warn" label={t("Experiments paused, waiting for you: {n}", { n: paused })} />}
        {active && <StateTag tone="neutral" label={t("Profile: {name}", { name: active.name })} />}
      </>}</QueryView>}
      actions={<>
        {on + running > 0 && <span data-keep="stop" className="inline-flex"><Button disabled={stopping} onClick={() => void stop()}><span className="text-rose-400"><Icon name="stop" size={16} /></span><T>Stop all experimental functions</T></Button></span>}
        <span className="text-xs text-ink-3"><T>These functions never touch Intraday, Scalping or Crypto.</T></span>
        {failed && <span role="alert" className="text-xs text-bad"><T>The request failed. Check the connection to the API.</T></span>}
      </>}>
      <FunctionsAndProfiles />
    </ControlCard>
  );
}

function FunctionsAndProfiles() {
  const t = useT();
  const query = useFusionOverview();
  const windowOpen = useWindowOpen(query.data?.reauth_expires_at ?? null);
  const reauth = useReauth(windowOpen, [["fusion2-overview"]]);
  const [stopping, setStopping] = useState(false);
  // switching off only reduces what is active: no password or code
  const switchOff = async (name: string) => {
    setStopping(true);
    try { await api.fusionFlags({}, { [name]: false }); await query.refetch(); } finally { setStopping(false); }
  };
  return (
    <section aria-label={t("Functions and operating profiles")}>
      <QueryView query={query}>{(view) => (
        <div className="space-y-4">
          <Card title="Functions" subtitle="A function runs only when the server configuration allows it and the operator switches it on" padded={false}>
            <DataTable rows={view.capabilities} rowKey={(c) => c.name}
              columns={[
                { key: "name", header: "Function", wrap: true, cell: (c) => <span className="font-medium text-ink">{t(c.label)}<span className="block text-xs font-normal text-ink-3">{t(c.note)}</span></span> },
                { key: "state", header: "Status", cell: (c) => <StateTag tone={c.active ? "warn" : "neutral"} label={c.active ? "Experimental, on" : !c.wired ? "Not connected" : c.server_allowed ? "Off" : "Off, locked by the server"} /> },
                { key: "act", header: "", align: "right", cell: (c) => (c.wired && c.server_allowed ? (
                  <Button tone={c.switched_on ? "neutral" : "danger"} disabled={stopping} onClick={() => (c.switched_on ? void switchOff(c.name) : reauth.ask({
                    title: "Switch this experimental function on?", detail: t(c.label), danger: true,
                    confirmLabel: "Switch on", run: (credentials) => api.fusionFlags(credentials, { [c.name]: true }) }))}>
                    {t(c.switched_on ? "Switch off" : "Switch on")}
                  </Button>) : null) },
              ]} />
          </Card>
          <Card title="Operating profiles" subtitle="All profiles trade XAUUSD only" padded={false}>
            <DataTable rows={view.operating.profiles} rowKey={(p) => p.name}
              columns={[
                { key: "name", header: "Profile", cell: (p) => <span className="font-medium text-ink">{p.name}</span> },
                { key: "status", header: "Status", cell: (p) => <StateTag tone={(AVAILABILITY[p.availability] ?? ["neutral", ""])[0]} label={(AVAILABILITY[p.availability] ?? ["neutral", p.availability])[1]} /> },
                { key: "tf", header: "Analysis", cell: (p) => p.analysis_timeframes.join(" + ") },
                { key: "req", header: "Needed before activation", wrap: true, cell: (p) => (p.requirements.length ? <ul className="list-disc space-y-0.5 pl-4 text-xs">{p.requirements.map((x) => <li key={x}>{t(x)}</li>)}</ul> : t(PROFILE_REQUIREMENT_NONE)) },
              ]} />
            <div className="grid gap-4 border-t border-line p-3 sm:grid-cols-3 sm:p-4">
              <Stat label="Direct AI scalping" value={<StateTag tone="bad" label="NO-GO" />} />
              <Stat label="S0 quote measurement" value={<StateTag tone={view.measurement.s0_active ? "warn" : "neutral"} label={view.measurement.s0_active ? "Measuring" : "Ready, not started"} />} hint={t("{n} hours recorded", { n: view.measurement.s0_hours })} />
              <Stat label="S1 virtual scalping" value={<StateTag tone="bad" label={view.operating.scalping.s1 === "off_no_go" ? "Off, NO-GO" : "Released"} />} />
            </div>
          </Card>
        </div>
      )}</QueryView>
      {reauth.dialog}
    </section>
  );
}

/** The experiments of the virtual ledger, each with its evidence, pause, resume and stop. */
export function LedgerExperiments() {
  const t = useT();
  const query = useFusionOverview();
  const reauth = useReauth(useWindowOpen(query.data?.reauth_expires_at ?? null), [["fusion2-overview"]]);
  return (
    <section aria-label={t("Virtual ledger experiments")}>
      <QueryView query={query}>{(view) => (
        <Card title="Shadow experiments (virtual ledger)" subtitle="Prospective only. Separate from the PAPER account; a result never changes a live rule by itself.">
          <Grid className="2xl:grid-cols-2">
            {view.shadow.map((e) => <Experiment key={e.key} e={e} onAct={async (act) => { await act(); await query.refetch(); }} onResume={() => reauth.ask({
              title: "Resume this experiment?", detail: e.key, confirmLabel: "Resume", run: (credentials) => api.fusionExperimentResume(credentials, e.key) })} />)}
          </Grid>
        </Card>
      )}</QueryView>
      {reauth.dialog}
    </section>
  );
}
const EXPERIMENT: Record<string, string> = { not_started: "Ready, not started", running: "Running", paused: "Paused", stopped: "Stopped" };
const BLOCKED: Record<string, string> = { "S1 gates are not met": "S1 conditions are not met", "replaced by SQ-XAU-ENTRY-01": "Replaced by SQ-XAU-ENTRY-01" };
const AVAILABILITY: Record<string, [Tone, string]> = { active: ["ok", "Active baseline"], blocked: ["bad", "Blocked"], available: ["neutral", "Available, not active"] };

function Experiment({ e, onAct, onResume }: { e: ShadowExperimentView; onAct: (act: () => Promise<unknown>) => Promise<void>; onResume: () => void }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const act = (run: () => Promise<unknown>) => { setBusy(true); setFailed(false); void onAct(run).catch(() => setFailed(true)).finally(() => setBusy(false)); };
  const technical = e.evidence?.technical ?? {};
  const comparison = e.evidence?.comparison;
  const excursions = e.evidence?.excursions;
  const rate = technical.fill_rate;
  const items: Array<[ReactNode, ReactNode]> = [
    ["Arms", Object.keys(e.arms).join(" · ")],
    ["Protocol", <span key="sha" className="font-mono text-xs">{e.protocol_sha256.slice(0, 12)}</span>],
    ["Observation start", e.observation_start ? <Timestamp iso={e.observation_start} /> : e.blocked_by ? t(BLOCKED[e.blocked_by] ?? e.blocked_by) : t("After the activation plan is approved")],
  ];
  if (e.counts && e.kind === "exit_pair") items.push(["Pairs: comparable / not comparable / excluded", `${e.counts.pairs_evaluable} / ${e.counts.pairs_not_evaluable} / ${e.counts.excluded}`]);
  if (e.counts && e.kind === "entry_plan") items.push(["Plans: total / executed", `${Object.values(e.counts.plans).reduce((a, b) => a + b, 0)} / ${e.counts.plans.EXECUTED ?? 0}`], ["Executed share", typeof rate === "number" ? formatPercent(rate, 0) : DASH], ["Not comparable: quotes were missing", num(technical.not_comparable)]);
  if (excursions && excursions.trades > 0) items.push(["Median best / worst / given back", `${r(excursions.mfe_r_median)} / ${r(excursions.mae_r_median)} / ${excursions.given_back_r_median === undefined ? t("hidden") : r(excursions.given_back_r_median)}`]);
  if (comparison) items.push(["Comparison with the baseline", comparison.mean_difference_r === null
    ? t("hidden until {m} pairs ({n} so far)", { m: comparison.pairs_needed_to_show, n: comparison.evaluable_pairs })
    : `${r(comparison.mean_difference_r)}${comparison.interval_95 ? ` [${r(comparison.interval_95[0])}, ${r(comparison.interval_95[1])}]` : ""} · ${t("not a conclusion")}`]);
  for (const [label, later] of [
    ["Five-agent entries (separate epoch)", e.evidence?.five_agent_epoch],
    ["Entries with stated entry rules, four agents (separate epoch)", e.evidence?.entry_rules_epoch],
    ["Entries with stated entry rules, five agents (separate epoch)", e.evidence?.entry_rules_five_agent_epoch],
  ] as const) if (later) items.push([label, later.comparison.mean_difference_r === null
    ? t("hidden until {m} pairs ({n} so far)", { m: later.comparison.pairs_needed_to_show, n: later.comparison.evaluable_pairs })
    : `${r(later.comparison.mean_difference_r)} · ${t("not a conclusion")}`]);
  if (e.stop_reason) items.push(["Stop reason", e.stop_reason]);
  return (
    <div className="min-w-0 space-y-2 rounded-lg border border-line p-3" data-testid={`experiment-${e.key}`}>
      <div className="flex flex-wrap items-center justify-between gap-2"><span className="font-mono text-sm font-semibold text-ink">{e.key}</span><StateTag tone={e.status === "running" ? "warn" : "neutral"} label={e.status === "not_started" && !e.startable ? "Cannot start" : EXPERIMENT[e.status] ?? e.status} /></div>
      <p className="text-sm text-ink-2">{t(e.question)}</p>
      <KeyValue items={items} />
      {(e.status === "running" || e.status === "paused") && (
        <div className="flex flex-wrap items-center gap-2 pt-1">
          {e.status === "running" ? <Button disabled={busy} onClick={() => act(() => api.fusionExperimentPause(e.key, "operator pause from the dashboard"))}><T>Pause</T></Button> : <Button disabled={busy} onClick={onResume}><T>Resume</T></Button>}
          <Button tone="danger" disabled={busy} onClick={() => { if (window.confirm(t("Stop {key} for good? It cannot be started again.", { key: e.key }))) act(() => api.fusionExperimentStop(e.key, "operator stop from the dashboard")); }}><T>Stop for good</T></Button>
          {failed && <span role="alert" className="text-xs text-bad"><T>The request failed. Check the connection to the API.</T></span>}
        </div>
      )}
    </div>
  );
}

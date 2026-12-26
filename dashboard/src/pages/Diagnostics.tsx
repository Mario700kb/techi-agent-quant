import { AGENT_HOLD_REASONS } from "../lib/holdReasons";
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { type ReactNode, useState } from "react";
import { api } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { AiDiagnostics, DiagOutcome } from "../api/types";
import { Badge, Card, DataTable, Grid, KeyValue, Notice, PageHeader, QueryView, Stat, Timestamp } from "../components/ui";
import { DASH, formatLatency, formatMoney, formatNumber, formatPercent, formatSigned } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { ShadowExperiments } from "../components/ShadowExperiments";
import { DecisionStatistics } from "../components/DecisionStatistics";
import { CostAndReplay } from "../components/CostAndReplay";
import { TechDetails } from "../components/kit";
import { AgentOperationsSection, ExperimentalFunctions, ShadowAndProfiles } from "../components/fusion2";
import { ActivationSection } from "../components/fusionActivation";

// A7: read-only diagnostics of the AI agents, their consensus and the PAPER trade plans, computed by the API from
// recorded outcomes only (no replay, no live change).
const WINDOWS: Array<{ label: string; days: number | null }> = [
  { label: "All recorded", days: null },
  { label: "Last 90 days", days: 90 },
  { label: "Last 30 days", days: 30 },
  { label: "Last 7 days", days: 7 },
];
const REASONS: Record<string, string> = {
  take_profit: "Take profit",
  stop_loss: "Stop loss",
  expired: "Time limit",
  opposite_signal: "Opposite signal",
  kill_switch: "Kill switch",
  signal: "Signal",
};

const HOLD_REASONS: Record<string, string> = {
  all_agents_hold: "All agents said HOLD",
  quorum_not_met: "Quorum not met",
  regime_disagreement: "Regime disagreement",
  below_threshold: "Score below the threshold",
};

/** Why the entry opened nothing after a decision to trade; an unknown code is shown as it is. */
const REFUSED: Record<string, string> = {
  final_hold: "Stopped by the risk rules",
  reward_risk_below_minimum: "Reward/risk below the minimum",
  stop_too_far: "Stop too far",
  structure_stop_too_far: "Stop behind the swing too far",
  stop_too_tight: "Stop too tight",
  position_already_open: "Position already open",
  kill_switch: "Intraday was stopped",
  not_recorded: "Not recorded",
};

const r = (value: number | null | undefined) => (value === null || value === undefined ? DASH : `${formatSigned(value, 2)} R`);
const pct = (value: number | null | undefined) => formatPercent(value, 1);

function since(days: number | null): string | undefined {
  if (days === null) return undefined;
  return new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
}

function SampleBadge({ ok }: { ok: boolean }) {
  const t = useT();
  return ok ? null : <Badge tone="warn" title={t("Fewer than 30 decided trades: the rate is not yet meaningful.")}>{t("Small sample")}</Badge>;
}

function outcomeColumns<T extends DiagOutcome>(first: { key: string; header: string; cell: (row: T) => ReactNode }) {
  return [
    first,
    { key: "trades", header: "Trades", align: "right" as const, cell: (row: T) => row.trades },
    { key: "win_rate", header: "Win rate", align: "right" as const, cell: (row: T) => pct(row.win_rate) },
    { key: "avg_r", header: "Average R", align: "right" as const, cell: (row: T) => r(row.avg_r) },
    { key: "total_r", header: "Total R", align: "right" as const, cell: (row: T) => r(row.total_r) },
  ];
}

/** Controls (Figma V3.1): what the operator can switch in the AI, then the evidence it is judged by. */
export function DiagnosticsPage() {
  return (
    <>
      <PageHeader title="Controls" description="How each AI agent, the consensus and the PAPER trade plans performed, measured in R on recorded AI-signal PAPER outcomes." />
      <div className="space-y-4">
        <div className="grid items-start gap-4 xl:grid-cols-2"><ActivationSection /><ExperimentalFunctions /></div>
        <TechDetails lazy summary="Decision statistics by day, week and month: agents, models, prompts and fusion versions"><DecisionStatistics /></TechDetails>
        <TechDetails lazy summary="Shadow experiments, functions and operating profiles"><div className="space-y-4"><ShadowAndProfiles /><ShadowExperiments /></div></TechDetails>
        <TechDetails lazy summary="AI diagnostics: outcomes, agents, consensus and trade plans"><Performance /></TechDetails>
      </div>
    </>
  );
}

/** How the agents, the consensus and the PAPER trade plans performed, in R on recorded outcomes. */
function Performance() {
  const t = useT();
  const refresh = useRefresh();
  const [period, setPeriod] = useState<number | null>(null);
  const query = useQuery({
    queryKey: ["ai-diagnostics", period],
    queryFn: () => api.aiDiagnostics(since(period)),
    refetchInterval: refresh,
  });
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-end gap-2">
            <label className="text-xs text-ink-3">
              <span className="sr-only">{t("Period")}</span>
              <select
                aria-label={t("Period")}
                className="rounded-md border border-line bg-surface px-2 py-1.5 text-sm text-ink"
                value={period ?? ""}
                onChange={(event) => setPeriod(event.target.value ? Number(event.target.value) : null)}
              >
                {WINDOWS.map((w) => <option key={w.label} value={w.days ?? ""}>{t(w.label)}</option>)}
              </select>
            </label>
            <a
              className="inline-flex items-center gap-1.5 rounded-md border border-line px-2.5 py-1.5 text-sm text-ink-2 hover:bg-surface-2"
              href="/api/v1/ai-diagnostics/evidence"
              download="techi-ai-evidence.json"
            >
              <Download size={14} aria-hidden /> {t("Evidence (JSON)")}
            </a>
      </div>
      <QueryView query={query}>{(view) => <DiagnosticsBody view={view} />}</QueryView>
    </>
  );
}

function DiagnosticsBody({ view }: { view: AiDiagnostics }) {
  const t = useT();
  const s = view.summary;
  const plan = view.plan;
  return (
    <div className="space-y-4">
      <Notice tone="info" title="Read only: nothing here changes a decision, a parameter or a lock">
        {t("Computed from recorded AI-signal PAPER trades and the real analysis runs that opened them. Shadow, EA and factory records are excluded.")}
        {view.policy.trades_in_protected_window > 0 && (
          <> {t("{n} of these trades lie in the protected hold-out window: shown for monitoring, never used for learning or tuning until OD-07 is decided.", { n: view.policy.trades_in_protected_window })}</>
        )}
      </Notice>

      <section aria-label={t("Outcome summary")}>
        <Card title="Outcome summary" subtitle={view.window.last_closed_at ? <>{t("Latest close")} <Timestamp iso={view.window.last_closed_at} /></> : undefined} actions={<SampleBadge ok={s.sample_ok} />}>
          {s.trades === 0 ? (
            <p className="text-sm text-ink-3">{t("No closed AI-signal PAPER trade in this period.")}</p>
          ) : (
            <Grid className="grid-cols-2 sm:grid-cols-3 lg:grid-cols-6">
              <Stat label="Closed trades" value={s.trades} />
              <Stat label="Win rate" value={pct(s.win_rate)} />
              <Stat label="Average R" value={r(s.avg_r)} tone={s.avg_r !== null && s.avg_r < 0 ? "bad" : "ok"} />
              <Stat label="Total R" value={r(s.total_r)} />
              <Stat label="Profit factor" value={formatNumber(s.profit_factor, 2)} />
              <Stat label="P&L" value={formatMoney(s.profit)} />
            </Grid>
          )}
        </Card>
      </section>

      <section aria-label={t("Signal frequency")}>
        <Card title="Signal frequency" subtitle="Every real analysis run in the period, with or without a PAPER trade." padded={false}>
          <div className="grid gap-4 border-b border-line p-3 sm:grid-cols-4 sm:p-4">
            <Stat label="Ensemble BUY / SELL / HOLD" value={`${view.frequency.fused.buy} / ${view.frequency.fused.sell} / ${view.frequency.fused.hold}`} />
            <Stat label="HOLD share" value={pct(view.frequency.fused.hold_share)} />
            <Stat label="Directional decisions opened in PAPER" value={pct(view.frequency.conversion_rate)} hint={t("{n} of {m}", { n: view.frequency.opened_paper, m: view.frequency.directional_decisions })} />
            <div className="space-y-3">
              <div><p className="text-xs text-ink-3"><T>Why the ensemble held</T></p>
                <KeyValue items={Object.entries(view.frequency.hold_reasons).map(([reason, n]) => [t(HOLD_REASONS[reason] ?? reason), n])} /></div>
              {Object.keys(view.frequency.refused_entries ?? {}).length > 0 && <div><p className="text-xs text-ink-3"><T>Decisions to trade refused at entry</T></p>
                <KeyValue items={Object.entries(view.frequency.refused_entries).map(([reason, n]) => [t(REFUSED[reason] ?? reason), n])} /></div>}
            </div>
          </div>
          <DataTable
            rows={view.frequency.agents}
            rowKey={(a) => a.agent_id}
            empty={<div className="p-4 text-sm text-ink-3">{t("No real analysis run in this period.")}</div>}
            columns={[
              { key: "agent", header: "Agent", cell: (a) => <span className="font-medium text-ink">{a.agent_id}</span> },
              { key: "mix", header: "BUY / SELL / HOLD", align: "right", cell: (a) => `${a.buy} / ${a.sell} / ${a.hold}` },
              { key: "hold", header: "HOLD share", align: "right", cell: (a) => pct(a.hold_share) },
              { key: "why", header: "Agent's reasons for HOLD", wrap: true, cell: (a) => Object.entries(a.hold_reasons ?? {}).map(([reason, n]) => `${t(AGENT_HOLD_REASONS[reason] ?? reason)} ${n}`).join(" · ") || DASH },
              { key: "failed", header: "Failed", align: "right", cell: (a) => a.failed },
              { key: "answered", header: "Answered", align: "right", cell: (a) => <span title={t("Runs the provider answered, of all runs that wanted this agent ({n} made without it)", { n: a.left_out ?? 0 })}>{pct(a.availability_rate)}</span> },
              { key: "valid", header: "Usable answers", align: "right", cell: (a) => <span title={t("Of the answers received, how many passed the checks")}>{pct(a.validity_rate)}</span> },
            ]}
          />
        </Card>
      </section>

      <section aria-label={t("Agent performance")}>
        <Card title="Agent performance" subtitle="On the trades each agent's run opened. Right = voted with a winning trade or against a losing one; HOLD and failures abstain." padded={false}>
          <DataTable
            rows={view.agents}
            rowKey={(a) => a.agent_id}
            empty={<div className="p-4 text-sm text-ink-3">{t("No closed AI-signal PAPER trade in this period.")}</div>}
            columns={[
              { key: "agent", header: "Agent", cell: (a) => <span className="font-medium text-ink">{a.agent_id}</span> },
              { key: "aligned", header: "With / against / abstained", align: "right", cell: (a) => `${a.aligned} / ${a.opposed} / ${a.hold + a.failed}` },
              { key: "hit", header: "Directional hit rate", align: "right", cell: (a) => <>{pct(a.directional_hit_rate)} <SampleBadge ok={a.sample_ok} /></> },
              { key: "aligned_win", header: "Win rate when with", align: "right", cell: (a) => pct(a.aligned_win_rate) },
              { key: "aligned_r", header: "R when with", align: "right", cell: (a) => r(a.aligned_total_r) },
              { key: "conf", header: "Confidence on wins / losses", align: "right", cell: (a) => `${formatNumber(a.confidence_on_wins, 2)} / ${formatNumber(a.confidence_on_losses, 2)}` },
              { key: "models", header: "Models", wrap: true, cell: (a) => <span className="text-xs text-ink-3">{a.models.join(", ") || DASH}</span> },
            ]}
          />
        </Card>
      </section>

      <section aria-label={t("Agent reliability")}>
        <Card title="Agent reliability" subtitle="All real analysis runs in the period, traded or not." padded={false}>
          <DataTable
            rows={view.activity}
            rowKey={(a) => a.agent_id}
            empty={<div className="p-4 text-sm text-ink-3">{t("No real analysis run in this period.")}</div>}
            columns={[
              { key: "agent", header: "Agent", cell: (a) => <span className="font-medium text-ink">{a.agent_id}</span> },
              { key: "outputs", header: "Answers", align: "right", cell: (a) => a.outputs },
              { key: "ok", header: "Valid", align: "right", cell: (a) => pct(a.ok_rate) },
              { key: "mix", header: "BUY / SELL / HOLD", align: "right", cell: (a) => `${a.buy} / ${a.sell} / ${a.hold}` },
              { key: "conf", header: "Average confidence", align: "right", cell: (a) => formatNumber(a.avg_confidence, 2) },
              { key: "lat", header: "Median latency", align: "right", cell: (a) => formatLatency(a.median_latency_ms) },
              { key: "cost", header: "Estimated cost", align: "right", cell: (a) => formatMoney(a.cost_usd) },
            ]}
          />
        </Card>
      </section>

      <section aria-label={t("Consensus and disagreement")}>
        <Grid className="lg:grid-cols-2">
          <Card title="Consensus and disagreement" padded={false}>
            <DataTable
              rows={[
                { key: "uncontested", label: "No agent against", ...view.consensus.uncontested },
                { key: "contested", label: "At least one agent against", ...view.consensus.contested },
                ...view.consensus.by_aligned_agents.map((row) => ({ key: `n${row.aligned_agents}`, label: t("{n} agents with the trade", { n: row.aligned_agents }), ...row })),
              ]}
              rowKey={(row) => row.key}
              columns={outcomeColumns<DiagOutcome & { label: string }>({ key: "label", header: "Group", cell: (row) => t(row.label) })}
            />
          </Card>
          <Card title="Agent pairs" subtitle="How often two agents chose the same side when both voted BUY or SELL." padded={false}>
            <DataTable
              rows={view.pairwise}
              rowKey={(p) => p.agents.join("+")}
              empty={<div className="p-4 text-sm text-ink-3">{t("No real analysis run in this period.")}</div>}
              columns={[
                { key: "pair", header: "Pair", cell: (p) => p.agents.join(" + ") },
                { key: "both", header: "Both directional", align: "right", cell: (p) => p.both_directional },
                { key: "same", header: "Same side", align: "right", cell: (p) => pct(p.agreement_rate) },
              ]}
            />
          </Card>
        </Grid>
      </section>

      <section aria-label={t("Confidence calibration")}>
        <Grid className="lg:grid-cols-2">
          <Card title="Confidence calibration" subtitle="Does a higher signal confidence win more often?" padded={false}>
            <DataTable rows={view.calibration} rowKey={(b) => b.bucket} columns={outcomeColumns<DiagOutcome & { bucket: string }>({ key: "bucket", header: "Confidence", cell: (b) => b.bucket })} />
          </Card>
          <Card title="Agreement ratio" padded={false}>
            <DataTable rows={view.consensus.by_agreement_ratio} rowKey={(b) => b.bucket} columns={outcomeColumns<DiagOutcome & { bucket: string }>({ key: "bucket", header: "Agreement", cell: (b) => b.bucket })} />
          </Card>
        </Grid>
      </section>

      <section aria-label={t("Trade plan effectiveness")}>
        <Card title="Trade plan effectiveness" subtitle="Entry, stop loss, take profit and time limit, from the recorded exits." padded={false}>
          <DataTable
            rows={plan.exits}
            rowKey={(e) => e.reason}
            empty={<div className="p-4 text-sm text-ink-3">{t("No closed AI-signal PAPER trade in this period.")}</div>}
            columns={[
              ...outcomeColumns<AiDiagnostics["plan"]["exits"][number]>({ key: "reason", header: "Exit", cell: (e) => t(REASONS[e.reason] ?? e.reason) }),
              { key: "share", header: "Share", align: "right", cell: (e) => pct(e.share) },
              { key: "held", header: "Held / planned time", align: "right", cell: (e) => pct(e.avg_held_fraction) },
            ]}
          />
          <div className="grid gap-4 border-t border-line p-3 sm:grid-cols-2 sm:p-4 lg:grid-cols-4">
            <KeyValue items={[
              [t("Stops hit"), plan.stop.hits],
              [t("Average R at the stop"), r(plan.stop.avg_r)],
              [t("Stopped in the first quarter"), pct(plan.stop.early_share)],
              [t("Structure stop used"), pct(plan.stop.structure_stop_share)],
            ]} />
            <KeyValue items={[
              [t("Targets hit"), plan.target.hits],
              [t("Average R at the target"), r(plan.target.avg_r)],
              [t("Planned reward/risk"), formatNumber(plan.target.avg_planned_reward_risk, 2)],
            ]} />
            <KeyValue items={[
              [t("Time limit reached"), `${plan.expiry.expired} (${pct(plan.expiry.share)})`],
              [t("In profit at the time limit"), plan.expiry.in_profit],
              [t("Average R at the time limit"), r(plan.expiry.avg_r)],
              [t("Median planned holding"), plan.expiry.median_planned_minutes === null ? DASH : `${formatNumber(plan.expiry.median_planned_minutes, 0)} min`],
            ]} />
            <KeyValue items={[
              [t("Median spread / stop distance"), pct(plan.entry.median_spread_to_stop)],
              [t("Average exit slippage"), formatNumber(plan.entry.avg_exit_slippage, 4)],
            ]} />
          </div>
        </Card>
      </section>

      <AgentOperationsSection />

      <CostAndReplay view={view} />

      <section aria-label={t("Evaluation epochs")}>
        <Card title="Evaluation epochs" subtitle="Release, fusion configuration and AI profile of the runs (OD-23). Compare epochs, not the mixed total." padded={false}>
          <DataTable
            rows={view.epochs}
            rowKey={(e) => e.epoch}
            empty={<div className="p-4 text-sm text-ink-3">{t("No closed AI-signal PAPER trade in this period.")}</div>}
            columns={[
              ...outcomeColumns<AiDiagnostics["epochs"][number]>({ key: "epoch", header: "Epoch", cell: (e) => <span className="font-mono text-xs">{e.epoch}</span> }),
              { key: "from", header: "From", cell: (e) => <Timestamp iso={e.first_opened_at} relative={false} /> },
              { key: "to", header: "To", cell: (e) => <Timestamp iso={e.last_opened_at} relative={false} /> },
            ]}
          />
        </Card>
      </section>

      <p className="text-xs text-ink-3">{view.policy.holdout_status}</p>
    </div>
  );
}

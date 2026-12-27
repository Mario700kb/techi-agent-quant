// Controls, section D: how the fused decision did in PAPER, in R on recorded AI-signal outcomes. A result belongs to the decision, never to one agent.
import { Link } from "react-router";
import { useAiDiagnostics } from "../api/hooks";
import type { AiDiagnostics, DiagOutcome } from "../api/types";
import { DASH, formatMoney, formatNumber } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { inR, Nothing, outcomeColumns, pct, PeriodPick, SampleBadge, since, type PeriodChoice } from "./diagnosticsShared";
import { Card, DataTable, Grid, KeyValue, Notice, QueryView, Stat, Timestamp } from "./ui";

const EXITS: Record<string, string> = {
  take_profit: "Take profit", stop_loss: "Stop loss", expired: "Time limit", opposite_signal: "Opposite signal", kill_switch: "Kill switch", signal: "Signal",
};
const HOLD_REASONS: Record<string, string> = {
  all_agents_hold: "All agents said HOLD", quorum_not_met: "Quorum not met", regime_disagreement: "Regime disagreement", below_threshold: "Score below the threshold",
};
/** Why the entry opened nothing after a decision to trade; an unknown code is shown as it is. */
const REFUSED: Record<string, string> = {
  final_hold: "Stopped by the risk rules", reward_risk_below_minimum: "Reward/risk below the minimum", stop_too_far: "Stop too far",
  structure_stop_too_far: "Stop behind the swing too far", stop_too_tight: "Stop too tight", position_already_open: "Position already open",
  kill_switch: "Intraday was stopped", not_recorded: "Not recorded",
};
const NO_TRADE = "No closed AI-signal PAPER trade in this period.";

export function FusionPerformance(period: PeriodChoice) {
  const query = useAiDiagnostics(since(period.days));
  return (
    <div className="space-y-4">
      <PeriodPick {...period} />
      <QueryView query={query}>{(view) => <Body view={view} />}</QueryView>
    </div>
  );
}

function Body({ view }: { view: AiDiagnostics }) {
  const t = useT();
  const s = view.summary, plan = view.plan, f = view.frequency;
  const refused = Object.entries(f.refused_entries ?? {}), held = Object.entries(f.hold_reasons);
  return (
    <>
      <Notice tone="info" title="Read only: nothing here changes a decision, a parameter or a lock">
        {t("Computed from recorded AI-signal PAPER trades and the real analysis runs that opened them. Shadow, EA and factory records are excluded.")}
        {view.policy.trades_in_protected_window > 0 && <> {t("{n} of these trades lie in the protected hold-out window: shown for monitoring, never used for learning or tuning.", { n: view.policy.trades_in_protected_window })}</>}
        {view.window.result_unknown > 0 && <> {t("{n} closed trades have no known result and are not counted.", { n: view.window.result_unknown })}</>}
      </Notice>

      <section aria-label={t("Outcome summary")} className="min-w-0">
        <Card title="Outcome summary" subtitle={view.window.last_closed_at ? <>{t("Latest close")} <Timestamp iso={view.window.last_closed_at} /></> : undefined} actions={<SampleBadge ok={s.sample_ok} />}>
          {s.trades === 0 ? <p className="text-sm text-ink-3">{t("No closed AI-signal PAPER trade in this period.")}</p> : (
            <Grid className="grid-cols-2 sm:grid-cols-3 lg:grid-cols-6">
              <Stat label="Closed trades" value={s.trades} />
              <Stat label="Win rate" value={pct(s.win_rate)} />
              <Stat label="Expectancy (average R)" value={inR(s.avg_r)} />
              <Stat label="Total R" value={inR(s.total_r)} />
              <Stat label="Profit factor" value={formatNumber(s.profit_factor, 2)} />
              <Stat label="P&L" value={formatMoney(s.profit)} />
            </Grid>
          )}
        </Card>
      </section>

      <section aria-label={t("Signal frequency")} className="min-w-0">
        <Card title="Signal frequency" subtitle="Every real analysis run in the period, with or without a PAPER trade.">
          <Grid className="sm:grid-cols-3">
            <Stat label="Ensemble BUY / SELL / HOLD" value={`${f.fused.buy} / ${f.fused.sell} / ${f.fused.hold}`} />
            <Stat label="HOLD share" value={pct(f.fused.hold_share)} />
            <Stat label="Directional decisions opened in PAPER" value={pct(f.conversion_rate)} hint={t("{n} of {m}", { n: f.opened_paper, m: f.directional_decisions })} />
          </Grid>
          <Grid className="mt-4 border-t border-line pt-4 sm:grid-cols-2 sm:gap-8">
            <div><p className="mb-1 text-xs text-ink-3"><T>Why the ensemble held</T></p>
              {held.length ? <KeyValue items={held.map(([reason, n]) => [t(HOLD_REASONS[reason] ?? reason), n])} /> : DASH}</div>
            <div><p className="mb-1 text-xs text-ink-3"><T>Decisions to trade refused at entry</T></p>
              {refused.length ? <KeyValue items={refused.map(([reason, n]) => [t(REFUSED[reason] ?? reason), n])} /> : DASH}</div>
          </Grid>
        </Card>
      </section>

      <Grid className="items-start 2xl:grid-cols-2">
        <section aria-label={t("Consensus and disagreement")} className="min-w-0">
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
        </section>
        <section aria-label={t("Agreement ratio")} className="min-w-0">
          <Card title="Agreement ratio" padded={false}>
            <DataTable rows={view.consensus.by_agreement_ratio} rowKey={(b) => b.bucket} columns={outcomeColumns<DiagOutcome & { bucket: string }>({ key: "bucket", header: "Agreement", cell: (b) => b.bucket })} />
          </Card>
        </section>
      </Grid>

      <section aria-label={t("Trade plan effectiveness")} className="min-w-0">
        <Card title="Trade plan effectiveness" subtitle="Entry, stop loss, take profit and time limit, from the recorded exits." padded={false}>
          <DataTable
            rows={plan.exits}
            rowKey={(e) => e.reason}
            empty={<Nothing text={NO_TRADE} />}
            columns={[
              ...outcomeColumns<AiDiagnostics["plan"]["exits"][number]>({ key: "reason", header: "Exit", cell: (e) => t(EXITS[e.reason] ?? e.reason) }),
              { key: "share", header: "Share", align: "right", cell: (e) => pct(e.share) },
              { key: "held", header: "Held / planned time", align: "right", cell: (e) => pct(e.avg_held_fraction) },
            ]}
          />
          <div className="grid gap-4 border-t border-line p-4 sm:grid-cols-2 lg:grid-cols-4">
            <KeyValue items={[["Stops hit", plan.stop.hits], ["Average R at the stop", inR(plan.stop.avg_r)], ["Stopped in the first quarter", pct(plan.stop.early_share)], ["Structure stop used", pct(plan.stop.structure_stop_share)]]} />
            <KeyValue items={[["Targets hit", plan.target.hits], ["Average R at the target", inR(plan.target.avg_r)], ["Planned reward/risk", formatNumber(plan.target.avg_planned_reward_risk, 2)]]} />
            <KeyValue items={[["Time limit reached", `${plan.expiry.expired} (${pct(plan.expiry.share)})`], ["In profit at the time limit", plan.expiry.in_profit], ["Average R at the time limit", inR(plan.expiry.avg_r)],
              ["Median planned holding", plan.expiry.median_planned_minutes === null ? DASH : `${formatNumber(plan.expiry.median_planned_minutes, 0)} min`]]} />
            <KeyValue items={[["Median spread / stop distance", pct(plan.entry.median_spread_to_stop)], ["Average exit slippage", formatNumber(plan.entry.avg_exit_slippage, 4)]]} />
          </div>
          <p className="border-t border-line px-4 py-3 text-xs text-ink-3"><T>Reserve plans: when the leading plan is refused, the plan of the next agreeing agent may be used. Each analysis names the plan it used and the plans refused before it.</T>{" "}
            <Link to="/signals?view=history" className="text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>Signal history</T></Link></p>
        </Card>
      </section>

      <section aria-label={t("Agents and the PAPER trades")} className="min-w-0">
        <Card title="Agents and the PAPER trades" subtitle="How each agent voted on the trades the fused decision opened. A trade has one shared result, so no win rate is shown for one agent." padded={false}>
          <DataTable
            rows={view.agents}
            rowKey={(a) => a.agent_id}
            empty={<Nothing text={NO_TRADE} />}
            columns={[
              { key: "agent", header: "Agent", cell: (a) => <span className="font-medium text-ink">{a.agent_id}</span> },
              { key: "aligned", header: "With / against / abstained", align: "right", cell: (a) => `${a.aligned} / ${a.opposed} / ${a.hold + a.failed}` },
              { key: "models", header: "Models", wrap: true, cell: (a) => <span className="text-xs text-ink-3">{a.models.join(", ") || DASH}</span> },
            ]}
          />
        </Card>
      </section>
    </>
  );
}

import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { AiDiagnostics } from "../api/types";
import { useT } from "../lib/i18n";
import { DASH, formatMoney, formatNumber, formatPercent } from "../lib/format";
import { Badge, Card, DataTable, Grid, Stat } from "./ui";

// A7: AI cost per provider and per decision, recorded decision snapshots, zero-call replay of recorded answers and
// the estimated saving of a compact, cacheable context. Live AI requests are never changed from here.
export function CostAndReplay({ view }: { view: AiDiagnostics }) {
  const t = useT();
  const replay = useQuery({ queryKey: ["ai-replay"], queryFn: api.aiReplay });
  const savings = useQuery({ queryKey: ["ai-cost-optimization"], queryFn: api.aiCostOptimization });
  const c = view.costs;
  const s = view.snapshots;
  const integrity = replay.data?.integrity.v1_live_reproduces_recorded;
  return (
    <>
      <section aria-label={t("AI cost")}>
        <Card title="AI cost" subtitle="Recorded estimates of real calls in the period: tokens as each provider reported them." padded={false}>
          <div className="grid gap-4 border-b border-line p-3 sm:grid-cols-4 sm:p-4">
            <Stat label="Cost per analysis" value={formatMoney(c.cost_per_analysis)} hint={t("{n} analyses", { n: c.analyses })} />
            <Stat label="Cost per actionable signal" value={formatMoney(c.cost_per_actionable_signal)} hint={t("{n} BUY/SELL decisions", { n: c.actionable_signals })} />
            <Stat label="Cost per PAPER trade" value={formatMoney(c.cost_per_paper_trade)} hint={t("{n} trades", { n: c.paper_trades })} />
            <Stat label="Total" value={formatMoney(c.total_cost_usd)} />
          </div>
          <DataTable
            rows={c.providers}
            rowKey={(p) => `${p.agent_id}:${p.model}`}
            empty={<div className="p-4 text-sm text-ink-3">{t("No real analysis run in this period.")}</div>}
            columns={[
              { key: "agent", header: "Agent", cell: (p) => <span className="font-medium text-ink">{p.agent_id}</span> },
              { key: "model", header: "Model", cell: (p) => <span className="font-mono text-xs">{p.model}</span> },
              { key: "calls", header: "Calls", align: "right", cell: (p) => p.calls },
              { key: "in", header: "Input tokens", align: "right", cell: (p) => formatNumber(p.avg_input_tokens, 0) },
              { key: "out", header: "Output tokens", align: "right", cell: (p) => formatNumber(p.avg_output_tokens, 0) },
              { key: "reason", header: "Reasoning tokens", align: "right", cell: (p) => (p.reasoning_reported ? formatNumber(p.avg_reasoning_tokens, 0) : t("not reported")) },
              { key: "cached", header: "Cached input", align: "right", cell: (p) => (p.cached_reported ? formatNumber(p.avg_cached_tokens, 0) : t("not reported")) },
              { key: "cpc", header: "Cost per call", align: "right", cell: (p) => (p.cost_per_call === null ? DASH : `$${p.cost_per_call.toFixed(4)}`) },
            ]}
          />
        </Card>
      </section>

      <section aria-label={t("Decision snapshots and replay")}>
        <Grid className="lg:grid-cols-2">
          <Card title="Decision snapshots and replay" subtitle="Recorded inputs of live analyses, re-fused with fusion variants without any AI call.">
            <Grid className="grid-cols-2 sm:grid-cols-3">
              <Stat label="Runs with snapshot" value={`${s.with_snapshot} / ${s.runs}`} hint={formatPercent(s.coverage, 0)} />
              <Stat label="Learning eligible" value={s.learning_eligible} hint={t("protected window: {n}", { n: s.protected_window })} />
              <Stat label="Replay reproduces the record" value={integrity === null || integrity === undefined ? DASH : formatPercent(integrity, 0)} />
            </Grid>
            {replay.data && (
              <DataTable
                rows={Object.entries(replay.data.variants).map(([name, v]) => ({ name, ...v }))}
                rowKey={(v) => v.name}
                dense
                columns={[
                  { key: "name", header: "Fusion variant", cell: (v) => <>{v.name} {v.outside_live_bounds && <Badge tone="warn">{t("diagnostic only")}</Badge>}</> },
                  { key: "mix", header: "BUY / SELL / HOLD", align: "right", cell: (v) => `${v.decisions.BUY ?? 0} / ${v.decisions.SELL ?? 0} / ${v.decisions.HOLD ?? 0}` },
                  { key: "changed", header: "Changed vs recorded", align: "right", cell: (v) => v.changed_vs_recorded },
                ]}
              />
            )}
          </Card>
          <Card title="Estimated saving" subtitle="Compact market context and a cacheable prompt prefix, estimated from recorded usage. Live requests are unchanged.">
            {savings.data && savings.data.runs > 0 ? (
              <Grid className="grid-cols-2">
                <Stat label="Input reduction" value={formatPercent(savings.data.input_reduction, 0)} />
                <Stat label="Saving per analysis" value={formatPercent(savings.data.saving_share, 0)} hint={`${formatMoney(savings.data.analysis_cost_now)} → ${formatMoney(savings.data.analysis_cost_compact_cached)}`} />
              </Grid>
            ) : (
              <p className="text-sm text-ink-3">{t("No recorded decision snapshot with token usage yet.")}</p>
            )}
          </Card>
        </Grid>
      </section>
    </>
  );
}

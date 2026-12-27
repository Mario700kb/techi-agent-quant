// Controls, section F: technical evidence that is seldom needed. Replay of recorded answers (no AI call), agent pairs, epochs, unreadable answers.
import { useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import { Link } from "react-router";
import { api } from "../api/client";
import { oneByOne, useAiDiagnostics } from "../api/hooks";
import type { AiDiagnostics, DiagOutcome } from "../api/types";
import { DASH, formatMoney, formatNumber, formatPercent } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { Nothing, outcomeColumns, pct, PeriodPick, since, type PeriodChoice } from "./diagnosticsShared";
import { Badge, Card, DataTable, Grid, QueryView, Stat, Timestamp } from "./ui";

const NO_RUN = "No real analysis run in this period.";

export function AdvancedDiagnostics(period: PeriodChoice) {
  const t = useT();
  const query = useAiDiagnostics(since(period.days));
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <PeriodPick {...period} />
        <a className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line px-3 text-[13px] text-ink-2 hover:bg-surface-2 max-sm:h-11" href="/api/v1/ai-diagnostics/evidence" download="techi-ai-evidence.json">
          <Download size={14} aria-hidden /> {t("Evidence (JSON)")}
        </a>
      </div>
      <QueryView query={query}>{(view) => <Body view={view} />}</QueryView>
      <Malformed />
    </div>
  );
}

function Body({ view }: { view: AiDiagnostics }) {
  const t = useT();
  return (
    <>
      <Replay view={view} />

      <Grid className="items-start 2xl:grid-cols-2">
        <section aria-label={t("Agent pairs")} className="min-w-0">
          <Card title="Agent pairs" subtitle="How often two agents chose the same side when both voted BUY or SELL." padded={false}>
            <DataTable rows={view.pairwise} rowKey={(p) => p.agents.join("+")} empty={<Nothing text={NO_RUN} />}
              columns={[
                { key: "pair", header: "Pair", cell: (p) => p.agents.join(" + ") },
                { key: "both", header: "Both directional", align: "right", cell: (p) => p.both_directional },
                { key: "same", header: "Same side", align: "right", cell: (p) => pct(p.agreement_rate) },
              ]} />
          </Card>
        </section>
        <section aria-label={t("Confidence and PAPER wins")} className="min-w-0">
          <Card title="Confidence and PAPER wins" subtitle="Does a higher signal confidence win more often? Not the 60-minute calibration of Decision Intelligence." padded={false}>
            <DataTable rows={view.calibration} rowKey={(b) => b.bucket} columns={outcomeColumns<DiagOutcome & { bucket: string }>({ key: "bucket", header: "Confidence", cell: (b) => b.bucket })} />
          </Card>
        </section>
      </Grid>

      <section aria-label={t("Evaluation epochs")} className="min-w-0">
        <Card title="Evaluation epochs" subtitle="Release, fusion configuration and AI profile of the runs (OD-23). Compare epochs, not the mixed total." padded={false}>
          <DataTable rows={view.epochs} rowKey={(e) => e.epoch} empty={<Nothing text="No closed AI-signal PAPER trade in this period." />}
            columns={[
              ...outcomeColumns<AiDiagnostics["epochs"][number]>({ key: "epoch", header: "Epoch", cell: (e) => <span className="font-mono text-xs">{e.epoch}</span> }),
              { key: "from", header: "From", cell: (e) => <Timestamp iso={e.first_opened_at} relative={false} /> },
              { key: "to", header: "To", cell: (e) => <Timestamp iso={e.last_opened_at} relative={false} /> },
            ]} />
        </Card>
      </section>

      <section aria-label={t("Tokens per call")} className="min-w-0">
        <Card title="Tokens per call" subtitle="Averages as each provider reported them." padded={false}
          actions={<Link to="/signals?view=usage" className="text-[13px] text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>Costs are in Usage and cost</T></Link>}>
          <DataTable rows={view.costs.providers} rowKey={(p) => `${p.agent_id}:${p.model}`} empty={<Nothing text={NO_RUN} />}
            columns={[
              { key: "agent", header: "Agent", cell: (p) => <span className="font-medium text-ink">{p.agent_id}</span> },
              { key: "model", header: "Model", cell: (p) => <span className="font-mono text-xs">{p.model}</span> },
              { key: "calls", header: "Calls", align: "right", cell: (p) => p.calls },
              { key: "in", header: "Input tokens", align: "right", cell: (p) => formatNumber(p.avg_input_tokens, 0) },
              { key: "out", header: "Output tokens", align: "right", cell: (p) => formatNumber(p.avg_output_tokens, 0) },
              { key: "reason", header: "Reasoning tokens", align: "right", cell: (p) => (p.reasoning_reported ? formatNumber(p.avg_reasoning_tokens, 0) : t("not reported")) },
              { key: "cached", header: "Cached input", align: "right", cell: (p) => (p.cached_reported ? formatNumber(p.avg_cached_tokens, 0) : t("not reported")) },
            ]} />
        </Card>
      </section>

      <p className="text-xs text-ink-3">{view.policy.holdout_status}</p>
    </>
  );
}

/** Recorded answers fused again with other rules, and the estimated saving of a shorter request. Live AI requests are never changed from here. */
function Replay({ view }: { view: AiDiagnostics }) {
  const t = useT();
  const replay = useQuery({ queryKey: ["ai-replay"], queryFn: ({ signal }) => oneByOne(api.aiReplay, signal) });
  const savings = useQuery({ queryKey: ["ai-cost-optimization"], queryFn: ({ signal }) => oneByOne(api.aiCostOptimization, signal) });
  const s = view.snapshots;
  const integrity = replay.data?.integrity.v1_live_reproduces_recorded;
  return (
    <section aria-label={t("Decision snapshots and replay")} className="min-w-0">
      <Grid className="items-start 2xl:grid-cols-2">
        <Card title="Decision snapshots and replay" subtitle="Recorded inputs of live analyses, re-fused with fusion variants without any AI call.">
          <Grid className="mb-4 grid-cols-2 sm:grid-cols-3">
            <Stat label="Runs with snapshot" value={`${s.with_snapshot} / ${s.runs}`} hint={formatPercent(s.coverage, 0)} />
            <Stat label="Learning eligible" value={s.learning_eligible} hint={t("protected window: {n}", { n: s.protected_window })} />
            <Stat label="Replay reproduces the record" value={integrity === null || integrity === undefined ? DASH : formatPercent(integrity, 0)} />
          </Grid>
          <QueryView query={replay}>{(data) => (
            <DataTable
              rows={Object.entries(data.variants).map(([name, v]) => ({ name, ...v }))}
              rowKey={(v) => v.name}
              dense
              columns={[
                { key: "name", header: "Fusion variant", cell: (v) => <>{v.name} {v.outside_live_bounds && <Badge tone="warn">{t("diagnostic only")}</Badge>}</> },
                { key: "mix", header: "BUY / SELL / HOLD", align: "right", cell: (v) => `${v.decisions.BUY ?? 0} / ${v.decisions.SELL ?? 0} / ${v.decisions.HOLD ?? 0}` },
                { key: "changed", header: "Changed vs recorded", align: "right", cell: (v) => v.changed_vs_recorded },
              ]}
            />
          )}</QueryView>
        </Card>
        <Card title="Estimated saving" subtitle="Compact market context and a cacheable prompt prefix, estimated from recorded usage. Live requests are unchanged.">
          <QueryView query={savings}>{(data) => (data.runs > 0 ? (
            <Grid className="grid-cols-2">
              <Stat label="Input reduction" value={formatPercent(data.input_reduction, 0)} />
              <Stat label="Saving per analysis" value={formatPercent(data.saving_share, 0)} hint={`${formatMoney(data.analysis_cost_now)} → ${formatMoney(data.analysis_cost_compact_cached)}`} />
            </Grid>
          ) : <p className="text-sm text-ink-3">{t("No recorded decision snapshot with token usage yet.")}</p>)}</QueryView>
        </Card>
      </Grid>
    </section>
  );
}

/** Answers that arrived but could not be read. The server keeps their shape only, with every digit masked. */
function Malformed() {
  const t = useT();
  const query = useQuery({ queryKey: ["ai-malformed"], queryFn: ({ signal }) => oneByOne(api.aiMalformed, signal) });
  return (
    <section aria-label={t("Answers that could not be read")} className="min-w-0">
      <Card title="Answers that could not be read" padded={false}
        subtitle={query.data ? t("At most the latest {n}, for {d} days. Only the shape of an answer is kept, never its text.", { n: query.data.max_entries, d: query.data.max_age_days }) : undefined}>
        <QueryView query={query}>{(data) => (
          <DataTable sticky dense rows={data.entries} rowKey={(e) => `${e.at}:${e.provider}:${e.response_chars}`} empty={<Nothing text="None recorded: every answer could be read." />}
            columns={[
              { key: "at", header: "When", cell: (e) => <Timestamp iso={e.at} relative={false} /> },
              { key: "agent", header: "Agent", cell: (e) => <span className="font-medium text-ink">{e.provider}<span className="block text-[11px] font-normal text-ink-3">{e.model ?? DASH}</span></span> },
              { key: "why", header: "Problem", wrap: true, cell: (e) => <span className="text-xs">{e.json_error ? `${e.json_error.message} (${e.json_error.position})` : e.parser_error}</span> },
              { key: "finish", header: "Ended with", cell: (e) => <span className="font-mono text-xs">{e.finish_reason ?? DASH}</span> },
              { key: "chars", header: "Characters", align: "right", cell: (e) => formatNumber(e.response_chars, 0) },
              { key: "tokens", header: "Output tokens", align: "right", cell: (e) => formatNumber(e.tokens_out, 0) },
            ]} />
        )}</QueryView>
      </Card>
    </section>
  );
}

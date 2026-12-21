// P1 (2026-12-21): the preregistered scalping study in Strategy Research. Its jobs are ordinary research jobs, not a campaign, so the campaign list
// never shows them. Only what GET /research/scalp-study recorded: per-run results are not a decision, an unknown value is a dash, and the finish
// time is a projection of the observed rate.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { ScalpStudyRow, ScalpStudyView } from "../api/types";
import { DASH, formatNumber, formatSigned, formatTimestamp } from "../lib/format";
import { useT } from "../lib/i18n";
import type { Tone } from "../lib/status";
import { KpiRow, KpiTile } from "./kit";
import { Badge, Card, DataTable, KeyValue, Notice, QueryView } from "./ui";

const STATUS: Record<string, { tone: Tone; label: string }> = {
  running: { tone: "info", label: "Running" }, queued: { tone: "neutral", label: "Queued" }, finished: { tone: "ok", label: "All jobs finished" },
  incomplete: { tone: "warn", label: "Incomplete" }, stale: { tone: "warn", label: "Worker lease expired" }, not_submitted: { tone: "neutral", label: "Not submitted" },
};
const STAGE: Record<string, string> = { development: "Development", robustness: "Robustness" };
const SCENARIO: Record<string, string> = {
  base: "Base costs", spread_x1_5: "Spread ×1.5", spread_x2: "Spread ×2", slippage_x2: "Slippage ×2", combined_stress: "Combined stress",
};
const MIB = 1024 * 1024;

/** One run of a variant under one cost scenario: its recorded trades and net, or where the job stands. */
function Cell({ row }: { row: ScalpStudyRow | undefined }) {
  const t = useT();
  if (!row) return <>{DASH}</>;
  if (row.backend_state === "failed") return <Badge tone="bad" title={row.error ?? undefined}>{t("Failed")}</Badge>;
  if (row.backend_state === "queued") return <span className="text-ink-3">{t("Queued")}</span>;
  if (row.backend_state === "leased") return <Badge tone={row.state === "running" ? "info" : "warn"}>{t(row.state === "running" ? "Running" : "Worker lease expired")}</Badge>;
  if (!row.evidence_id) return <span className="text-ink-3">{t("result not imported yet")}</span>;
  return (
    <Link className="underline decoration-dotted" to={`/advanced?tab=evidence&evidence=${encodeURIComponent(row.evidence_id)}`}>
      {`${formatSigned(row.net, 2)} · ${formatNumber(row.trades, 0)}`}
    </Link>
  );
}

function StudyBody({ v }: { v: ScalpStudyView }) {
  const t = useT();
  const [chosen, setChosen] = useState<string | null>(null);
  const stage = v.stages.find((s) => s.stage === (chosen ?? v.current_stage)) ?? v.stages[0];
  if (!stage) return null;
  const rows = v.rows.filter((r) => r.stage === stage.stage);
  const submitted = new Set(rows.map((r) => r.variant));
  const variants = v.study.variants.filter((x) => submitted.has(x.id));
  const find = (variant: string, scenario: string) => rows.filter((r) => r.variant === variant && r.scenario === scenario).at(-1);
  const failed = rows.filter((r) => r.backend_state === "failed");
  const pct = stage.progress_pct ?? 0;
  const dataset = v.datasets.find((d) => d.stages.includes(stage.stage));
  const eta = v.eta_projection;
  return (
    <div className="space-y-3">
      <Notice tone="warn" title={t("Incomplete research: per-run records, not a decision")}>
        {v.current_stage === "development"
          ? t("The frozen evaluation (gates, bootstrap, multiple-testing correction) runs only after every development job. Until then no variant is better or worse.")
          : t("The development evaluation chose which variants are tested on the second period. That test is not judged yet, and nothing is promoted by it.")}
      </Notice>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {v.stages.map((s) => (
          <button key={s.stage} type="button" disabled={!s.submitted} aria-pressed={s.stage === stage.stage} onClick={() => setChosen(s.stage)}>
            <Badge tone={s.stage === stage.stage ? "info" : "neutral"}>
              {`${t(STAGE[s.stage] ?? s.stage)}: ${s.submitted ? `${s.finished} / ${s.planned ?? DASH}` : t("Not submitted")}`}
            </Badge>
          </button>
        ))}
      </div>
      <div>
        <div className="h-2 w-full overflow-hidden rounded bg-surface-2" role="progressbar" aria-label={t("Study progress")} aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
          <div className="h-full bg-[var(--accent)]" style={{ width: `${Math.min(100, pct)}%` }} />
        </div>
        <p className="mt-1 text-xs text-ink-3">{`${formatNumber(stage.progress_pct, 1)} % · ${stage.finished} / ${stage.planned ?? DASH} ${t("jobs finished")}`}</p>
      </div>
      <KpiRow>
        <KpiTile label="Completed" value={stage.counts.succeeded} />
        <KpiTile label="Running" value={stage.running} hint={`${t("jobs in parallel")}: ${v.parallel.all_running}`} />
        <KpiTile label="Queued" value={stage.counts.queued} />
        <KpiTile label="Failed" value={stage.counts.failed} />
        <KpiTile label="Expected finish (projection)" value={eta ? formatTimestamp(eta.projected_finish_at, "local") : DASH}
          hint={eta ? `${formatNumber(eta.rate_per_hour, 1)} ${t("jobs per hour, from the latest finished jobs")}` : t("shown while jobs run, after 3 finished jobs")} />
      </KpiRow>
      <KeyValue items={[
        [t("Dataset"), dataset?.detail ? `${dataset.detail.partition ?? dataset.detail.symbol ?? DASH} · ${(dataset.detail.first_bar ?? "").slice(0, 10)} – ${(dataset.detail.last_bar ?? "").slice(0, 10)}` : dataset ? dataset.sha256.slice(0, 12) : DASH],
        [t("Cost profile"), v.cost_profiles.map((p) => p.profile).join(", ") || DASH],
        [t("Preregistration"), v.study.prereg_sha256.slice(0, 12)],
        [t("Sandbox resources"), v.resources?.length ? v.resources.map((r) => `${r.variant}: ${r.memory_current_bytes != null ? formatNumber(r.memory_current_bytes / MIB, 0) : DASH} MB (${t("peak")} ${r.memory_peak_bytes != null ? formatNumber(r.memory_peak_bytes / MIB, 0) : DASH} MB)`).join(" · ") : DASH],
      ]} />
      <DataTable dense rows={variants} rowKey={(x) => x.id} columns={[
        { key: "variant", header: "Variant", cell: (x) => <span className="font-medium text-ink">{x.id}</span> },
        ...v.study.scenarios.map((s) => ({ key: s, header: SCENARIO[s] ?? s, align: "right" as const, cell: (x: { id: string }) => <Cell row={find(x.id, s)} /> })),
      ]} />
      <p className="text-xs text-ink-3">{t("Each cell: net result in USD on a virtual 10,000 USD account · number of trades.")}</p>
      {(v.resources?.length ?? 0) > 0 && v.parallel.study_running > (v.resources?.length ?? 0) && <p className="text-xs text-ink-3">{t("Only one running sandbox reports its memory at a time.")}</p>}
      {failed.length > 0 && (
        <Notice tone="bad" title={t("Failed jobs")}>
          <ul className="list-disc pl-4">{failed.map((r) => <li key={r.job_id}>{`${r.variant} · ${r.scenario ?? DASH}: ${r.error ?? DASH}`}</li>)}</ul>
        </Notice>
      )}
    </div>
  );
}

/** Nothing is shown before the study was submitted (the page then has only its campaigns). */
export function ScalpStudyCard() {
  const t = useT();
  const query = useQuery({ queryKey: ["research-scalp-study"], queryFn: api.researchScalpStudy, refetchInterval: useRefresh() });
  if (query.data?.status === "not_submitted") return null;
  const status = query.data ? STATUS[query.data.status] : undefined;
  return (
    <div className="mb-4">
      <Card title="Preregistered scalping study" subtitle="Research only, not a campaign: 17 variants against the current rules, under five cost scenarios. It never changes a trading protocol."
        actions={status && <Badge tone={status.tone}>{t(status.label)}</Badge>}>
        <QueryView query={query}>{(v) => <StudyBody v={v} />}</QueryView>
      </Card>
    </div>
  );
}

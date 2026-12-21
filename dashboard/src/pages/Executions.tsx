// v03.22.0 (U1): the Execution Monitor. One read-only view of every execution (research jobs, campaigns, factor
// studies, confirmatory looks, AI PAPER analyses, the research worker). The technical outcome and the verdict are
// always separate badges; values the system does not record read "Not available" (nothing is estimated). A running
// confirmatory look shows its phase and resources only, never an intermediate result.
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import type { ExecutionItem, ExecutionState, ExecutionTelemetry } from "../api/types";
import { KpiRow, KpiTile } from "../components/kit";
import { Badge, Card, DataTable, KeyValue, Notice, PageHeader, QueryView, Timestamp } from "../components/ui";
import { T, useT } from "../lib/i18n";
import type { Tone } from "../lib/status";

const ACTIVE: ExecutionState[] = ["queued", "preparing", "running", "waiting", "finalizing"];
export const STATE_TONE: Record<ExecutionState, Tone> = {
  draft: "neutral", awaiting_approval: "warn", queued: "neutral", preparing: "info", running: "info", waiting: "warn",
  finalizing: "info", completed: "neutral", failed: "bad", interrupted: "bad", cancelled: "neutral",
  inconclusive: "warn", stale: "warn",
};
export const STATE_LABEL: Record<ExecutionState, string> = {
  draft: "Draft", awaiting_approval: "Awaiting approval", queued: "Queued", preparing: "Preparing", running: "Running",
  waiting: "Waiting for resources", finalizing: "Finalizing", completed: "Completed", failed: "Failed",
  interrupted: "Interrupted", cancelled: "Cancelled", inconclusive: "Inconclusive", stale: "Unknown / stale",
};
const TYPE_LABEL: Record<string, string> = {
  confirmatory: "Confirmatory G4-C", backtest_job: "Backtest job", screen_job: "Screening job", ea_build_job: "EA build",
  robustness_job: "Robustness job", factor_study: "Factor study", ai_paper_analysis: "AI PAPER analysis",
  campaign_ai: "AI campaign", campaign_local: "Local generator campaign", campaign_hybrid: "Hybrid campaign", campaign: "Campaign",
};
const FILTERS = [
  { id: "all", label: "All", match: () => true },
  { id: "research", label: "Research jobs", match: (i: ExecutionItem) => i.type.endsWith("_job") },
  { id: "campaigns", label: "Campaigns", match: (i: ExecutionItem) => i.type.startsWith("campaign") },
  { id: "factor", label: "Factor studies", match: (i: ExecutionItem) => i.type === "factor_study" },
  { id: "confirmatory", label: "Confirmatory", match: (i: ExecutionItem) => i.type === "confirmatory" },
  { id: "ai", label: "AI PAPER", match: (i: ExecutionItem) => i.type === "ai_paper_analysis" },
] as const;

export function verdictTone(verdict: string | null | undefined): Tone {
  if (!verdict) return "neutral";
  if (verdict === "pass") return "ok";
  if (verdict === "fail" || verdict === "no_qualified_candidate") return "bad";
  if (verdict === "inconclusive") return "warn";
  return "info";
}

export function bytes(value: number | null | undefined): string | null {
  if (value == null) return null;
  return value >= 1024 ** 3 ? `${(value / 1024 ** 3).toFixed(2)} GiB` : `${Math.round(value / 1024 ** 2)} MiB`;
}

export function duration(seconds: number | null | undefined): string | null {
  if (seconds == null) return null;
  const s = Math.max(0, Math.round(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  return h ? `${h} h ${m} min` : m ? `${m} min ${r} s` : `${r} s`;
}

function NA() {
  return <span className="text-ink-3"><T>Not available</T></span>;
}

function Resources({ tel }: { tel: ExecutionTelemetry | null }) {
  const t = useT();
  if (!tel) return <NA />;
  const now = bytes(tel.memory_current_bytes), peak = bytes(tel.memory_peak_bytes), limit = bytes(tel.memory_limit_bytes);
  return (
    <span className="text-xs">
      {tel.live ? `${now ?? "?"} / ` : ""}{t("peak")} {peak ?? "?"}{limit ? ` · ${t("limit")} ${limit}` : ""}
      {tel.stale && <Badge tone="warn" className="ml-1">{t("stale sample")}</Badge>}
    </span>
  );
}

export function StateBadge({ state }: { state: ExecutionState }) {
  const t = useT();
  return <Badge tone={STATE_TONE[state]}>{t(STATE_LABEL[state])}</Badge>;
}

export function ExecutionsPage() {
  const t = useT();
  const q = useQuery({ queryKey: ["executions"], queryFn: api.executions,
    refetchInterval: (query) => ((query.state.data?.active ?? 0) > 0 ? 10_000 : 60_000) });
  const [filter, setFilter] = useState<(typeof FILTERS)[number]["id"]>("all");
  const [open, setOpen] = useState<string | null>(null);
  return (
    <>
      <PageHeader title="Execution Monitor" description="What is running, queued, waiting or finished across research, confirmatory looks and AI PAPER. Read only: nothing here starts, stops or approves an execution." />
      <QueryView query={q}>{(m) => {
        const f = FILTERS.find((x) => x.id === filter) ?? FILTERS[0];
        const items = m.items.filter(f.match);
        const active = items.filter((i) => ACTIVE.includes(i.state) || i.state === "stale" || i.state === "awaiting_approval");
        const finished = items.filter((i) => !active.includes(i));
        const selected = m.items.find((i) => i.id === open) ?? null;
        return (
          <div className="space-y-4">
            <Notice tone="info" title="Technical outcome and verdict are separate"><T>{m.notice}</T></Notice>
            <KpiRow>
              <KpiTile label="Active" value={m.active} hint={t("{n} queued", { n: m.counts.queued })} />
              <KpiTile label="Running" value={m.counts.running + m.counts.preparing + m.counts.finalizing} hint={t("{n} waiting", { n: m.counts.waiting })} />
              <KpiTile label="Unknown / stale" value={m.counts.stale} hint={t("{n} interrupted", { n: m.counts.interrupted })} />
              <KpiTile label="Research worker" value={m.worker.stale ? t("stale") : t("alive")} hint={<Timestamp iso={m.worker.last_seen} />} />
            </KpiRow>
            <div className="flex flex-wrap gap-2" role="tablist" aria-label={t("Filter")}>
              {FILTERS.map((x) => (
                <button key={x.id} type="button" role="tab" aria-selected={filter === x.id} onClick={() => setFilter(x.id)}
                  className={`rounded-md px-3 py-1 text-xs ${filter === x.id ? "bg-surface-2 font-medium text-ink" : "text-ink-2 hover:bg-surface-2"}`}>{t(x.label)}</button>
              ))}
            </div>
            <Card title={t("Active and awaiting ({n})", { n: active.length })}>
              <ExecTable rows={active} onOpen={setOpen} open={open} empty={t("Nothing is running.")} />
            </Card>
            {selected && <ExecutionDetail item={selected} />}
            <Card title={t("Finished and recent ({n})", { n: finished.length })}>
              <ExecTable rows={finished} onOpen={setOpen} open={open} empty={t("No finished execution.")} />
            </Card>
            <Card title="Research worker and AI PAPER scheduler">
              <KeyValue items={[
                [t("Worker last seen"), <Timestamp key="w" iso={m.worker.last_seen} />],
                [t("Leases (active / expired)"), `${String(m.worker.leases.active ?? "?")} / ${String(m.worker.leases.expired ?? "?")}${m.worker.leases.stuck ? ` · ${t("stuck")}` : ""}`],
                [t("Sandbox now"), m.worker.sandbox ? <Resources key="s" tel={m.worker.sandbox} /> : t("none")],
                [t("AI PAPER schedule"), m.ai_schedule.enabled ? t("on · every {m} min · {done} of {max} runs today (UTC)", { m: m.ai_schedule.interval_minutes ?? "?", done: m.ai_schedule.runs_today, max: m.ai_schedule.max_runs_per_day ?? "?" }) : t("off")],
              ]} />
            </Card>
          </div>
        );
      }}</QueryView>
    </>
  );
}

function ExecTable({ rows, onOpen, open, empty }: { rows: ExecutionItem[]; onOpen: (id: string) => void; open: string | null; empty: string }) {
  const t = useT();
  return (
    <DataTable rows={rows} rowKey={(r) => r.id} dense onRowClick={(r) => onOpen(r.id)} selected={open} empty={<p className="text-xs text-ink-3">{empty}</p>} columns={[
      { key: "type", header: "Type", cell: (r) => t(TYPE_LABEL[r.type] ?? r.type) },
      { key: "title", header: "Execution", cell: (r) => r.link ? <Link className="text-ink underline decoration-field underline-offset-2 hover:decoration-ink" to={r.link}>{r.title ?? r.ref}</Link> : (r.title ?? r.ref), wrap: true },
      { key: "state", header: "State", cell: (r) => <StateBadge state={r.state} /> },
      { key: "phase", header: "Phase", cell: (r) => r.phase ?? "" },
      { key: "started", header: "Started", cell: (r) => <Timestamp iso={r.started_at} /> },
      { key: "elapsed", header: "Elapsed", cell: (r) => duration(r.elapsed_s) ?? "", align: "right" },
      { key: "res", header: "Memory", cell: (r) => r.telemetry ? <Resources tel={r.telemetry} /> : "" },
      { key: "tech", header: "Technical", cell: (r) => r.technical_outcome ? <Badge tone={r.technical_outcome === "completed" ? "ok" : r.technical_outcome === "failed" || r.technical_outcome === "interrupted" ? "bad" : "neutral"}>{t(r.technical_outcome)}</Badge> : "" },
      { key: "verdict", header: "Verdict", cell: (r) => r.financial_verdict ? <Badge tone={verdictTone(r.financial_verdict)}>{r.financial_verdict}</Badge> : "" },
    ]} />
  );
}

function ExecutionDetail({ item }: { item: ExecutionItem }) {
  const t = useT();
  const na = <NA key="na" />;
  const tel = item.telemetry;
  return (
    <Card title={item.title ?? item.id} subtitle={t(TYPE_LABEL[item.type] ?? item.type)}>
      <KeyValue items={[
        [t("Execution id"), <code key="i">{item.id}</code>],
        [t("State"), <StateBadge key="s" state={item.state} />],
        [t("Backend state / phase"), `${item.backend_state ?? "?"}${item.phase ? ` · ${item.phase}` : ""}`],
        [t("Started"), item.started_at ? <Timestamp key="st" iso={item.started_at} /> : na],
        [t("Elapsed"), duration(item.elapsed_s) ?? na],
        [t("Last heartbeat"), item.heartbeat_at ? <Timestamp key="h" iso={item.heartbeat_at} /> : na],
        [t("Worker"), item.worker ?? na],
        [t("Progress"), item.progress && item.progress.done != null && item.progress.total ? `${item.progress.done} / ${item.progress.total}` : na],
        [t("Memory now / peak"), tel ? `${bytes(tel.memory_current_bytes) ?? "–"} / ${bytes(tel.memory_peak_bytes) ?? "–"}` : na],
        [t("CPU allocation / time"), tel && tel.cpus != null ? `${tel.cpus} · ${tel.cpu_usec != null ? duration(tel.cpu_usec / 1e6) : "–"}` : na],
        [t("Timeout"), tel?.wall_seconds != null ? duration(tel.wall_seconds) : na],
        [t("Queue position"), item.queue_position ?? na],
        [t("Wait reason"), item.wait_reason ?? na],
        [t("Last event"), item.last_event ?? na],
        [t("Finished"), item.finished_at ? <Timestamp key="f" iso={item.finished_at} /> : na],
        [t("Technical outcome"), item.technical_outcome ?? na],
        [t("Verdict"), item.financial_verdict ? `${item.financial_verdict}${item.verdict_basis ? ` · ${item.verdict_basis}` : ""}` : na],
      ]} />
      {item.irreversible && <p className="mt-2 text-xs text-ink-3"><T>A confirmatory look runs once; while it runs only its phase and resources are shown.</T></p>}
    </Card>
  );
}

import { T, TN, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { usd } from "../components/aiCosts";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { PlugZap } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api } from "../api/client";
import { useAgent, useAgents, useRuns } from "../api/hooks";
import type { AgentOutputView, AgentView, ReadinessKey, RunFilters } from "../api/types";
import { AnalysisHistory, AnalysisPanel } from "../components/Analysis";
import { Drawer, KpiRow, KpiTile, SectionTitle, StackBar, TechDetails } from "../components/kit";
import { ConfiguredAgents, LatencyChart } from "../components/aiViews";
import { agentColor } from "../components/market";
import {
  ActionBadge,
  Badge,
  Button,
  Card,
  ConfidenceBar,
  cx,
  DataTable,
  EmptyState,
  KeyValue,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  StatusDot,
  SimulatedBadge,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { AGENT_HOLD_REASONS } from "../lib/holdReasons";
import { DASH, formatLatency, formatPercent, titleCase } from "../lib/format";
import { readinessStyle, statusStyle, type Tone } from "../lib/status";

export function AgentsPage() {
  const t = useT();
  const { agentId } = useParams();
  const agents = useAgents();
  const client = useQueryClient();
  const navigate = useNavigate();
  const probe = useMutation({ mutationFn: api.probeAgents, onSuccess: () => void client.invalidateQueries() });
  const rows = agents.data ?? [];
  const research = rows.filter((a) => a.role === "research");
  const rates = research.map((a) => a.stats.success_rate).filter((v): v is number => v !== null);
  const lat = research.map((a) => a.stats.avg_latency_ms).filter((v): v is number => v !== null);
  return (
    <>
      <PageHeader
        title="Agents"
        description="Research agents, their readiness and results. Run an analysis on demand; results are recorded and nothing is sent to a broker. Opening this page never calls a provider."
      />
      <div className="space-y-4">
        <ConfiguredAgents full actions={
          <Button onClick={() => probe.mutate()} disabled={probe.isPending} title={t("Free checks only: `<cli> --version`, `codex login status`, an unauthenticated GET to each provider's host and the NVIDIA /models listing. No prompt, no tokens.")}>
            <PlugZap className="size-3.5" aria-hidden /> {probe.isPending ? "Checking…" : "Check connectivity (free)"}
          </Button>
        } />
        <LatencyChart />
        <TechDetails summary="Run an analysis, readiness and every run" defaultOpen={Boolean(agentId)}><div className="space-y-4">
        <KpiRow>
          <KpiTile label="Research agents enabled" value={agents.data ? `${research.filter((a) => a.enabled).length} / ${research.length}` : DASH} hint={t("{n} configured", { n: research.filter((a) => a.configured).length })} />
          <KpiTile label="Healthy now" value={agents.data ? String(research.filter((a) => a.enabled && a.activity !== "error").length) : DASH} hint={t("{n} with a failed last run", { n: research.filter((a) => a.activity === "error").length })} />
          <KpiTile label="Success rate (real runs)" value={rates.length ? formatPercent(rates.reduce((x, y) => x + y, 0) / rates.length) : DASH} hint="average over the agents with outputs" />
          <KpiTile label="Average latency" value={lat.length ? formatLatency(lat.reduce((x, y) => x + y, 0) / lat.length) : DASH} hint="per call, real runs only" />
        </KpiRow>
        {probe.isError && <Notice tone="bad" title="Connectivity check failed"><T>The API could not run the check.</T></Notice>}
        <QueryView query={agents}>
          {(list) => (
            <div className="grid gap-2 grid-cols-[repeat(auto-fit,minmax(168px,1fr))]">{/* one row for five agents from a laptop on */}
              {list.map((agent) => <AgentCard key={agent.id} agent={agent} selected={agent.id === agentId} />)}
            </div>
          )}
        </QueryView>
        <TechDetails summary="How readiness is checked">
          <Notice tone="info" title="Readiness is checked one question at a time">
            <TN text="{installed} (the CLI runs), {signedIn}, {reachable} (network path to the provider), {model} (accessible), {enabled} (config), {running} and the {lastSuccess}. A free check cannot prove everything: what it cannot prove is shown as {unverified}, never as yes. {version} does not prove sign-in."
              nodes={{
                installed: <strong><T>Installed</T></strong>,
                signedIn: <strong><T>signed in</T></strong>,
                reachable: <strong><T>reachable</T></strong>,
                model: <strong><T>model</T></strong>,
                enabled: <strong><T>enabled</T></strong>,
                running: <strong><T>running</T></strong>,
                lastSuccess: <strong><T>last real success</T></strong>,
                unverified: <em><T>UNVERIFIED</T></em>,
                version: <code>--version</code>,
              }} />
          </Notice>
        </TechDetails>
        <div className="grid gap-4 2xl:grid-cols-12">
          <div className="min-w-0 2xl:col-span-7"><AnalysisPanel /></div>
          <Card className="2xl:col-span-5" title="Reliability per agent" subtitle="Real outputs recorded: successes and failures, average latency">
            {research.length ? (
              <ul className="space-y-4">
                {research.map((a) => (
                  <li key={a.id}>
                    <div className="mb-1.5 flex items-center justify-between gap-2 text-sm">
                      <span className="inline-flex items-center gap-2 text-ink"><i className="size-2.5 rounded-sm" style={{ background: agentColor(a.id) }} />{a.display_name}</span>
                      <span className="num text-xs text-ink-3">{formatLatency(a.stats.avg_latency_ms)} · {formatPercent(a.stats.success_rate)}</span>
                    </div>
                    <StackBar label={t("{name} outputs", { name: a.display_name })} parts={[
                      { label: "ok", value: a.stats.successes, className: "bg-emerald-500" },
                      { label: "failed", value: a.stats.failures, className: "bg-rose-500" },
                    ]} />
                  </li>
                ))}
              </ul>
            ) : <EmptyState title="No research agents configured" compact />}
          </Card>
        </div>
        <AnalysisHistory />
        <RecentRuns />
        </div></TechDetails>
      </div>
      {agentId && <AgentDetailPanel agentId={agentId} onClose={() => navigate("/agents")} />}
    </>
  );
}

const STATUS_OF = (agent: AgentView): [string, string] =>
  !agent.enabled ? ["disabled", "Disabled"] : agent.paused_until ? ["warning", "Paused"] : !agent.configured ? ["warning", "Not configured"] : agent.activity === "error" ? ["error", "Last run failed"] : agent.activity === "running" ? ["running", "Running"] : ["ok", "Ready"];

const ACTIVITY: Record<AgentView["activity"], [string, Tone]> = {
  running: ["Running", "info"],
  idle: ["Idle", "neutral"],
  error: ["Last run failed", "bad"],
};

const READINESS_ROWS: Array<[ReadinessKey, string]> = [
  ["installed", "Installed"],
  ["authenticated", "Signed in"],
  ["reachable", "Reachable"],
  ["model_accessible", "Model"],
];

/** One answer about an agent: its name when all is well, its name and value when not. The value is always there for a screen reader. */
function Mark({ label, value, tone, title }: { label: string; value: string; tone: Tone; title?: string }) {
  const t = useT();
  return (
    <li className="inline-flex items-center gap-1 whitespace-nowrap" title={title ?? `${t(label)}: ${t(value)}`}>
      <StatusDot tone={tone} />{t(label)}<span className={tone === "ok" ? "sr-only" : tone === "neutral" ? "text-ink-2" : "text-amber-400"}>{t(value)}</span>
    </li>
  );
}

/** One agent in a few lines, so that five stand in one row. */
function AgentCard({ agent, selected }: { agent: AgentView; selected: boolean }) {
  const st = useServerText();
  const t = useT();
  const [activity, activityTone] = ACTIVITY[agent.activity];
  const [state, stateLabel] = STATUS_OF(agent);
  return (
    <Link to={selected ? "/agents" : `/agents/${agent.id}`} className="block min-w-0 focus:outline-none" aria-current={selected ? "true" : undefined}>
      <section className={cx("flex h-full flex-col gap-2 rounded-xl border bg-surface p-3 text-[11px] leading-4 text-ink-3", selected ? "border-field ring-1 ring-field" : "border-line hover:border-field")}>
        <div className="flex items-center gap-2">
          <i className="size-2 shrink-0 rounded-sm" style={{ background: agentColor(agent.id) }} />
          <b className="min-w-0 flex-1 truncate text-[13px] font-semibold text-ink" title={agent.display_name}>{agent.display_name}</b>
          <span className="inline-flex shrink-0 items-center gap-1 text-ink"><StatusDot tone={statusStyle(state).tone} />{t(stateLabel)}</span>
        </div>
        <div className="truncate" title={`${agent.provider} · ${agent.transport.toUpperCase()} · ${agent.model}`}><span className="font-mono text-ink-2">{agent.model}</span> · {agent.provider}</div>
        <dl className="flex flex-wrap gap-x-3">
          {[["Success", formatPercent(agent.stats.success_rate)], ["Answered", formatPercent(agent.stats.availability_rate)], ["Usable answers", formatPercent(agent.stats.validity_rate)], ["Latency", formatLatency(agent.stats.avg_latency_ms ?? agent.last_latency_ms)], ["Outputs", String(agent.stats.outputs)], ["Failed", String(agent.stats.failures)]].map(([k, v]) => (
            <div key={k} className="flex gap-1"><dt>{t(k!)}</dt><dd className="num font-semibold text-ink">{v}</dd></div>
          ))}
        </dl>
        <div className="flex flex-wrap gap-x-2.5 gap-y-0.5">
          <ul className="contents">
          <Mark label="Enabled" value={agent.enabled ? "Yes" : "No"} tone={agent.enabled ? "ok" : "neutral"} />
          <Mark label="Configured" value={agent.configured ? "Yes" : "Missing"} tone={agent.configured ? "ok" : "warn"} title={agent.configuration_detail ?? undefined} />
          <Mark label="Activity" value={activity} tone={activityTone} />
          </ul>
          <ul className="contents" aria-label={t("{name} readiness", { name: agent.display_name })}>
          {READINESS_ROWS.map(([key, label]) => {
            const dim = agent.readiness?.[key], style = readinessStyle(dim?.state ?? "not_checked");
            return <Mark key={key} label={label} value={style.label} tone={style.tone} title={dim?.detail ? `${t(label)}: ${t(style.label)} · ${st(dim.detail)}` : undefined} />;
          })}
          </ul>
        </div>
        <div className="mt-auto flex flex-wrap gap-x-3">
          <span><T>Last real success</T> <Timestamp iso={agent.last_success_at} /></span>
          {agent.last_failure_at && <span><T>Last failure</T> <Timestamp iso={agent.last_failure_at} /></span>}
        </div>
        {(agent.paused_until || agent.role !== "research") && agent.analysis_reason && <p>{st(agent.analysis_reason)}</p>}
      </section>
    </Link>
  );
}

function AgentDetailPanel({ agentId, onClose }: { agentId: string; onClose: () => void }) {
  const t = useT();
  const query = useAgent(agentId);
  const navigate = useNavigate();
  const agent = query.data?.agent;
  return (
    <Drawer label="Agent details" onClose={onClose}
      title={<>{agent ? <><i className="size-2.5 rounded-sm" style={{ background: agentColor(agent.id) }} />{agent.display_name}</> : t("Agent")}</>}
      subtitle={agent?.configuration_detail ?? undefined}>
      <QueryView query={query}>
        {({ agent, recent_outputs }) => (
          <>
            <section>
              <SectionTitle><T>Configuration and readiness</T></SectionTitle>
              <KeyValue
                items={[
                  ["Provider", agent.provider],
                  ["Model", <span key="m" className="font-mono text-xs [overflow-wrap:anywhere]">{agent.model}</span>],
                  ["Connectivity", agent.availability_detail ?? t("not checked yet")],
                  ...READINESS_ROWS.map(([key, label]): [string, ReactNode] => [label, agent.readiness?.[key]?.detail ?? t("not checked")]),
                  ["Checked", <Timestamp key="c" iso={agent.readiness_checked_at ?? agent.availability_checked_at} />],
                ]}
              />
            </section>
            <section>
              <SectionTitle><T>Results (real runs)</T></SectionTitle>
              <KeyValue
                items={[
                  ["Real outputs recorded", agent.stats.outputs],
                  ["Successes / failures", `${agent.stats.successes} / ${agent.stats.failures}`],
                  ["Answered", formatPercent(agent.stats.availability_rate)],
                  ["Usable answers", formatPercent(agent.stats.validity_rate)],
                  ["Runs made without it", agent.stats.left_out],
                  ["Avg latency", formatLatency(agent.stats.avg_latency_ms)],
                  ["Tokens in / out", agent.stats.tokens_in === null ? t("not recorded") : `${agent.stats.tokens_in} / ${agent.stats.tokens_out ?? DASH}`],
                  ["Cost (estimate)", agent.stats.cost_usd === null ? t("not recorded") : usd(agent.stats.cost_usd)],
                  ["Last failure", agent.last_failure ? <span key="e" className="text-rose-500 [overflow-wrap:anywhere]">{agent.last_failure}</span> : DASH],
                ]}
              />
            </section>
            <section>
              <SectionTitle><T>Recent outputs and provider errors</T></SectionTitle>
              <div className="overflow-hidden rounded-lg border border-line">
                <OutputsTable outputs={recent_outputs} onOpen={(o) => navigate(`/runs/${o.run_id}`)} showInstrument />
              </div>
            </section>
          </>
        )}
      </QueryView>
    </Drawer>
  );
}

export function OutputsTable({ outputs, onOpen, showInstrument }: {
  outputs: AgentOutputView[];
  onOpen?: (output: AgentOutputView) => void;
  showInstrument?: boolean;
}) {
  const t = useT();
  return (
    <DataTable
      rows={outputs}
      rowKey={(o) => o.id}
      onRowClick={onOpen}
      empty={<EmptyState title="No outputs recorded for this agent"><T>Outputs appear after an analysis cycle or an operator analysis run.</T></EmptyState>}
      columns={[
        { key: "when", header: "When", cell: (o) => <Timestamp iso={o.created_at} /> },
        ...(showInstrument ? [{ key: "instrument", header: "Instrument", cell: (o: AgentOutputView) => <span className="font-medium text-ink">{o.instrument ?? DASH}</span> }] : []),
        { key: "agent", header: "Agent", cell: (o) => <span className="font-mono text-xs">{o.agent_id}</span> },
        { key: "status", header: "Status", cell: (o) => <span className="inline-flex gap-1"><StatusPill state={o.status} />{o.simulated && <SimulatedBadge />}</span> },
        { key: "action", header: "Action", cell: (o) => <ActionBadge action={o.action} /> },
        { key: "confidence", header: "Confidence", cell: (o) => <ConfidenceBar value={o.confidence} basis={o.confidence_basis} /> },
        { key: "latency", header: "Latency", align: "right", cell: (o) => <span className="num text-xs">{formatLatency(o.latency_ms)}</span> },
        { key: "tokens", header: "Tokens", align: "right", cell: (o) => <span className="num text-xs">{o.tokens_in === null ? DASH : `${o.tokens_in}/${o.tokens_out ?? DASH}`}</span> },
        { key: "cost", header: "Cost", align: "right", cell: (o) => <span className="num text-xs" title={t("Estimate: tokens x list price")}>{usd(o.cost_usd)}</span> },
        { key: "regime", header: "Regime", cell: (o) => t(titleCase(o.regime)) },
        { key: "note", header: "Rationale / error", wrap: true, cell: (o) => <span className={o.error ? "text-rose-500" : ""}>{o.hold_reason ? `HOLD: ${t(AGENT_HOLD_REASONS[o.hold_reason] ?? o.hold_reason)} · ` : ""}{o.error ?? o.rationale ?? DASH}</span> },
      ]}
    />
  );
}

const select = "rounded-md border border-line bg-surface-2 px-2 py-1 text-xs";

function RecentRuns() {
  const t = useT();
  const [filters, setFilters] = useState<RunFilters>({ kind: "", source: "", status: "", timeframe: "" });
  const runs = useRuns({ ...filters, limit: 50 });
  const navigate = useNavigate();
  const set = (patch: Partial<RunFilters>) => setFilters((f) => ({ ...f, ...patch }));
  return (
    <Card
      title="Recent analysis runs"
      subtitle="Engine cycles and operator runs. Select a run for every agent's result."
      padded={false}
      actions={
        <div className="flex flex-wrap gap-1.5">
          <select aria-label={t("Run kind")} className={select} value={filters.kind} onChange={(e) => set({ kind: e.target.value as RunFilters["kind"] })}>
            <option value="">{t("Real and simulated")}</option>
            <option value="real">{t("Real only")}</option>
            <option value="simulated">{t("Simulated only")}</option>
          </select>
          <select aria-label={t("Run source")} className={select} value={filters.source} onChange={(e) => set({ source: e.target.value as RunFilters["source"] })}>
            <option value="">{t("All sources")}</option>
            <option value="operator">{t("Operator")}</option>
            <option value="cycle_file">{t("Engine cycles")}</option>
            <option value="fixture">{t("Fixtures")}</option>
          </select>
          <select aria-label={t("Run status")} className={select} value={filters.status} onChange={(e) => set({ status: e.target.value })}>
            <option value="">{t("Any status")}</option>
            <option value="completed">{t("Completed")}</option>
            <option value="partial">{t("Partial")}</option>
            <option value="failed">{t("Failed")}</option>
          </select>
          <select aria-label={t("Run timeframe")} className={select} value={filters.timeframe} onChange={(e) => set({ timeframe: e.target.value })}>
            <option value="">{t("Any timeframe")}</option>
            {["M5", "M15", "M30", "H1", "H4", "D1"].map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
          <input aria-label={t("Instrument filter")} placeholder={t("Instrument")} className={`${select} w-24 uppercase`} value={filters.instrument ?? ""} onChange={(e) => set({ instrument: e.target.value.trim().toUpperCase() || undefined })} />
        </div>
      }
    >
      <QueryView query={runs}>
        {(page) => (
          <DataTable
            rows={page.items}
            rowKey={(r) => r.id}
            onRowClick={(r) => navigate(`/runs/${r.id}`)}
            empty={<EmptyState title="No analysis runs match"><T>Cycle files in logs/cycles are ingested automatically, or start an analysis above. Clear the filters to see everything.</T></EmptyState>}
            columns={[
              { key: "when", header: "Started", cell: (r) => <Timestamp iso={r.started_at} /> },
              { key: "instrument", header: "Instrument", cell: (r) => <span className="font-medium text-ink">{r.instrument}</span> },
              { key: "tf", header: "TF", cell: (r) => r.timeframe ?? DASH },
              { key: "source", header: "Source", cell: (r) => <Badge tone="neutral">{t(r.source === "operator" ? "OPERATOR" : r.source === "fixture" ? "FIXTURE" : "CYCLE")}</Badge> },
              { key: "kind", header: "Agents", cell: (r) => (r.simulated ? <SimulatedBadge /> : <Badge tone="info"><T>REAL</T></Badge>) },
              { key: "status", header: "Status", cell: (r) => <StatusPill state={r.status} /> },
              { key: "agents", header: "Agents ok / failed", cell: (r) => <span className="num text-xs">{r.agents_ok} / {r.agents_failed}</span> },
              { key: "cost", header: "AI cost", align: "right", cell: (r) => <span className="num text-xs" title={t("Estimate: tokens x list price")}>{usd(r.cost_usd)}</span> },
              { key: "fusion", header: "Fusion", cell: (r) => <ActionBadge action={r.fusion_action} /> },
              { key: "final", header: "After risk", cell: (r) => <ActionBadge action={r.final_action} /> },
              { key: "origin", header: "Origin", cell: (r) => <OriginBadge origin={r.data_origin} /> },
            ]}
          />
        )}
      </QueryView>
    </Card>
  );
}

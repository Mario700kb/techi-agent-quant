import { useMutation, useQueryClient } from "@tanstack/react-query";
import { PlugZap } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api } from "../api/client";
import { useAgent, useAgents, useRuns } from "../api/hooks";
import type { AgentOutputView, AgentView, ReadinessKey, RunFilters } from "../api/types";
import { AnalysisHistory, AnalysisPanel } from "../components/Analysis";
import {
  ActionBadge,
  Badge,
  Button,
  Card,
  ConfidenceBar,
  DataTable,
  Dimension,
  EmptyState,
  Grid,
  KeyValue,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  ReadinessPill,
  SimulatedBadge,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { DASH, formatLatency, formatNumber, formatPercent, titleCase } from "../lib/format";
import type { Tone } from "../lib/status";

export function AgentsPage() {
  const { agentId } = useParams();
  const agents = useAgents();
  const client = useQueryClient();
  const probe = useMutation({ mutationFn: api.probeAgents, onSuccess: () => void client.invalidateQueries() });
  return (
    <>
      <PageHeader
        title="AI Agents"
        description="Configuration, provider connectivity, activity and results of every agent. Opening this page never calls a provider."
        actions={
          <Button onClick={() => probe.mutate()} disabled={probe.isPending} title="Free checks only: `<cli> --version`, `codex login status`, an unauthenticated GET to each provider's host and the NVIDIA /models listing. No prompt, no tokens.">
            <PlugZap className="size-3.5" aria-hidden /> {probe.isPending ? "Checking…" : "Check connectivity (free)"}
          </Button>
        }
      />
      <div className="space-y-4">
        <Notice tone="info" title="Readiness is checked one question at a time">
          <strong>Installed</strong> (the CLI runs), <strong>signed in</strong>, <strong>reachable</strong> (network path to the provider),{" "}
          <strong>model</strong> (accessible), <strong>enabled</strong> (config), <strong>running</strong> and the <strong>last real success</strong>.
          A free check cannot prove everything: what it cannot prove is shown as <em>UNVERIFIED</em>, never as yes. <code>--version</code> does not prove sign-in.
        </Notice>
        {probe.isError && <Notice tone="bad" title="Connectivity check failed">The API could not run the check.</Notice>}
        <QueryView query={agents}>
          {(rows) => (
            <Grid className="sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-5">
              {rows.map((agent) => <AgentCard key={agent.id} agent={agent} selected={agent.id === agentId} />)}
            </Grid>
          )}
        </QueryView>
        {agentId && <AgentDetailPanel agentId={agentId} />}
        <AnalysisPanel />
        <AnalysisHistory />
        {!agentId && <RecentRuns />}
      </div>
    </>
  );
}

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

export function ReadinessList({ agent }: { agent: AgentView }) {
  return (
    <dl className="grid gap-1 text-xs" aria-label={`${agent.display_name} readiness`}>
      {READINESS_ROWS.map(([key, label]) => {
        const dim = agent.readiness?.[key];
        return (
          <div key={key} className="flex items-center justify-between gap-2">
            <dt className="text-ink-3">{label}</dt>
            <dd><ReadinessPill state={dim?.state ?? "not_checked"} title={dim?.detail} /></dd>
          </div>
        );
      })}
    </dl>
  );
}

function AgentCard({ agent, selected }: { agent: AgentView; selected: boolean }) {
  const [activity, activityTone] = ACTIVITY[agent.activity];
  return (
    <Link to={selected ? "/agents" : `/agents/${agent.id}`} className="block min-w-0 focus:outline-none" aria-current={selected ? "true" : undefined}>
      <Card className={selected ? "h-full ring-2 ring-sky-500/50" : "h-full hover:border-sky-500/40"}>
        <div className="min-w-0">
          <div className="text-sm font-semibold leading-snug text-ink">{agent.display_name}</div>
          <div className="text-xs text-ink-3 [overflow-wrap:anywhere]">{agent.provider}</div>
          <div className="mt-1 font-mono text-[11px] text-ink-2 [overflow-wrap:anywhere]" title={agent.model}>{agent.model}</div>
        </div>
        <div className="mt-3 grid gap-1">
          <Dimension label="Enabled" value={agent.enabled ? "Yes" : "No"} tone={agent.enabled ? "ok" : "neutral"} />
          <Dimension label="Configured" value={agent.configured ? "Yes" : "Missing"} tone={agent.configured ? "ok" : "warn"} title={agent.configuration_detail ?? undefined} />
          <Dimension label="Activity" value={activity} tone={activityTone} />
        </div>
        <div className="mt-2 border-t border-line pt-2">
          <ReadinessList agent={agent} />
        </div>
        <dl className="mt-3 space-y-1 text-xs">
          {[
            ["Last real success", <Timestamp key="s" iso={agent.last_success_at} />],
            ["Last failure", <Timestamp key="f" iso={agent.last_failure_at} />],
            ["Latency", <span key="l" className="num">{formatLatency(agent.last_latency_ms)}</span>],
            ["Success rate", <span key="r" className="num">{formatPercent(agent.stats.success_rate)}</span>],
          ].map(([k, v], i) => (
            <div key={i} className="flex justify-between gap-2"><dt className="text-ink-3">{k}</dt><dd className="text-ink-2">{v}</dd></div>
          ))}
        </dl>
        {agent.role !== "research" && <p className="mt-2 text-[11px] text-ink-3">{agent.analysis_reason}</p>}
      </Card>
    </Link>
  );
}

function AgentDetailPanel({ agentId }: { agentId: string }) {
  const query = useAgent(agentId);
  const navigate = useNavigate();
  return (
    <QueryView query={query}>
      {({ agent, recent_outputs }) => (
        <Grid className="lg:grid-cols-3">
          <Card title={agent.display_name} subtitle={agent.configuration_detail ?? undefined}>
            <KeyValue
              items={[
                ["Provider", agent.provider],
                ["Model", <span key="m" className="font-mono text-xs [overflow-wrap:anywhere]">{agent.model}</span>],
                ["Connectivity", agent.availability_detail ?? "not checked yet"],
                ...READINESS_ROWS.map(([key, label]): [string, ReactNode] => [label, agent.readiness?.[key]?.detail ?? "not checked"]),
                ["Checked", <Timestamp key="c" iso={agent.readiness_checked_at ?? agent.availability_checked_at} />],
                ["Real outputs recorded", agent.stats.outputs],
                ["Successes / failures", `${agent.stats.successes} / ${agent.stats.failures}`],
                ["Avg latency", formatLatency(agent.stats.avg_latency_ms)],
                ["Tokens in / out", agent.stats.tokens_in === null ? "not recorded" : `${agent.stats.tokens_in} / ${agent.stats.tokens_out ?? DASH}`],
                ["Cost (estimates)", agent.stats.cost_usd === null ? "not recorded" : `$${formatNumber(agent.stats.cost_usd, 4)}`],
                ["Last failure", agent.last_failure ? <span key="e" className="text-rose-500 [overflow-wrap:anywhere]">{agent.last_failure}</span> : DASH],
              ]}
            />
          </Card>
          <Card title="Recent outputs and provider errors" className="lg:col-span-2" padded={false}>
            <OutputsTable outputs={recent_outputs} onOpen={(o) => navigate(`/runs/${o.run_id}`)} showInstrument />
          </Card>
        </Grid>
      )}
    </QueryView>
  );
}

export function OutputsTable({ outputs, onOpen, showInstrument }: {
  outputs: AgentOutputView[];
  onOpen?: (output: AgentOutputView) => void;
  showInstrument?: boolean;
}) {
  return (
    <DataTable
      rows={outputs}
      rowKey={(o) => o.id}
      onRowClick={onOpen}
      empty={<EmptyState title="No outputs recorded for this agent">Outputs appear after an analysis cycle or an operator analysis run.</EmptyState>}
      columns={[
        { key: "when", header: "When", cell: (o) => <Timestamp iso={o.created_at} /> },
        ...(showInstrument ? [{ key: "instrument", header: "Instrument", cell: (o: AgentOutputView) => <span className="font-medium text-ink">{o.instrument ?? DASH}</span> }] : []),
        { key: "agent", header: "Agent", cell: (o) => <span className="font-mono text-xs">{o.agent_id}</span> },
        { key: "status", header: "Status", cell: (o) => <span className="inline-flex gap-1"><StatusPill state={o.status} />{o.simulated && <SimulatedBadge />}</span> },
        { key: "action", header: "Action", cell: (o) => <ActionBadge action={o.action} /> },
        { key: "confidence", header: "Confidence", cell: (o) => <ConfidenceBar value={o.confidence} basis={o.confidence_basis} /> },
        { key: "latency", header: "Latency", align: "right", cell: (o) => <span className="num text-xs">{formatLatency(o.latency_ms)}</span>, hideBelow: "md" },
        { key: "tokens", header: "Tokens", align: "right", cell: (o) => <span className="num text-xs">{o.tokens_in === null ? DASH : `${o.tokens_in}/${o.tokens_out ?? DASH}`}</span>, hideBelow: "lg" },
        { key: "regime", header: "Regime", cell: (o) => titleCase(o.regime), hideBelow: "lg" },
        { key: "note", header: "Rationale / error", wrap: true, cell: (o) => <span className={o.error ? "text-rose-500" : ""}>{o.error ?? o.rationale ?? DASH}</span> },
      ]}
    />
  );
}

const select = "rounded-md border border-line bg-surface-2 px-2 py-1 text-xs";

function RecentRuns() {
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
          <select aria-label="Run kind" className={select} value={filters.kind} onChange={(e) => set({ kind: e.target.value as RunFilters["kind"] })}>
            <option value="">Real and simulated</option>
            <option value="real">Real only</option>
            <option value="simulated">Simulated only</option>
          </select>
          <select aria-label="Run source" className={select} value={filters.source} onChange={(e) => set({ source: e.target.value as RunFilters["source"] })}>
            <option value="">All sources</option>
            <option value="operator">Operator</option>
            <option value="cycle_file">Engine cycles</option>
            <option value="fixture">Fixtures</option>
          </select>
          <select aria-label="Run status" className={select} value={filters.status} onChange={(e) => set({ status: e.target.value })}>
            <option value="">Any status</option>
            <option value="completed">Completed</option>
            <option value="partial">Partial</option>
            <option value="failed">Failed</option>
          </select>
          <select aria-label="Run timeframe" className={select} value={filters.timeframe} onChange={(e) => set({ timeframe: e.target.value })}>
            <option value="">Any timeframe</option>
            {["M5", "M15", "M30", "H1", "H4", "D1"].map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
          <input aria-label="Instrument filter" placeholder="Instrument" className={`${select} w-24 uppercase`} value={filters.instrument ?? ""} onChange={(e) => set({ instrument: e.target.value.trim().toUpperCase() || undefined })} />
        </div>
      }
    >
      <QueryView query={runs}>
        {(page) => (
          <DataTable
            rows={page.items}
            rowKey={(r) => r.id}
            onRowClick={(r) => navigate(`/runs/${r.id}`)}
            empty={<EmptyState title="No analysis runs match">Cycle files in logs/cycles are ingested automatically, or start an analysis above. Clear the filters to see everything.</EmptyState>}
            columns={[
              { key: "when", header: "Started", cell: (r) => <Timestamp iso={r.started_at} /> },
              { key: "instrument", header: "Instrument", cell: (r) => <span className="font-medium text-ink">{r.instrument}</span> },
              { key: "tf", header: "TF", cell: (r) => r.timeframe ?? DASH, hideBelow: "sm" },
              { key: "source", header: "Source", cell: (r) => <Badge tone="neutral">{r.source === "operator" ? "OPERATOR" : r.source === "fixture" ? "FIXTURE" : "CYCLE"}</Badge>, hideBelow: "md" },
              { key: "kind", header: "Agents", cell: (r) => (r.simulated ? <SimulatedBadge /> : <Badge tone="info">REAL</Badge>) },
              { key: "status", header: "Status", cell: (r) => <StatusPill state={r.status} /> },
              { key: "agents", header: "Agents ok / failed", cell: (r) => <span className="num text-xs">{r.agents_ok} / {r.agents_failed}</span>, hideBelow: "md" },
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

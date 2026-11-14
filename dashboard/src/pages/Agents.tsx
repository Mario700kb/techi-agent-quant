import { useMutation, useQueryClient } from "@tanstack/react-query";
import { PlugZap } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router";
import { api } from "../api/client";
import { useAgent, useAgents, useRuns } from "../api/hooks";
import type { AgentOutputView, AgentView } from "../api/types";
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
          <Button onClick={() => probe.mutate()} disabled={probe.isPending} title="Runs `<cli> --version` and the NVIDIA /models listing. No prompt, no tokens.">
            <PlugZap className="size-3.5" aria-hidden /> {probe.isPending ? "Checking…" : "Check connectivity (free)"}
          </Button>
        }
      />
      <div className="space-y-4">
        <Notice tone="info" title="Four separate questions">
          <strong>Enabled</strong>: switched on in config. <strong>Configured</strong>: CLI found or API-key variable set.{" "}
          <strong>Available</strong>: a connectivity check answered (never assumed). <strong>Activity</strong>: running, idle or last run failed.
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

const AVAILABILITY: Record<AgentView["availability"], [string, Tone]> = {
  available: ["Yes", "ok"],
  unavailable: ["No", "bad"],
  unknown: ["Not checked", "neutral"],
};
const ACTIVITY: Record<AgentView["activity"], [string, Tone]> = {
  running: ["Running", "info"],
  idle: ["Idle", "neutral"],
  error: ["Last run failed", "bad"],
};

function AgentCard({ agent, selected }: { agent: AgentView; selected: boolean }) {
  const [availability, availabilityTone] = AVAILABILITY[agent.availability];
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
          <Dimension label="Available" value={availability} tone={availabilityTone} title={agent.availability_detail ?? "Run a connectivity check"} />
          <Dimension label="Activity" value={activity} tone={activityTone} />
        </div>
        <dl className="mt-3 space-y-1 text-xs">
          {[
            ["Last success", <Timestamp key="s" iso={agent.last_success_at} />],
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
                ["Checked", <Timestamp key="c" iso={agent.availability_checked_at} />],
                ["Outputs recorded", agent.stats.outputs],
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
        { key: "status", header: "Status", cell: (o) => <StatusPill state={o.status} /> },
        { key: "action", header: "Action", cell: (o) => <ActionBadge action={o.action} /> },
        { key: "confidence", header: "Confidence", cell: (o) => <ConfidenceBar value={o.confidence} /> },
        { key: "latency", header: "Latency", align: "right", cell: (o) => <span className="num text-xs">{formatLatency(o.latency_ms)}</span>, hideBelow: "md" },
        { key: "tokens", header: "Tokens", align: "right", cell: (o) => <span className="num text-xs">{o.tokens_in === null ? DASH : `${o.tokens_in}/${o.tokens_out ?? DASH}`}</span>, hideBelow: "lg" },
        { key: "regime", header: "Regime", cell: (o) => titleCase(o.regime), hideBelow: "lg" },
        { key: "note", header: "Rationale / error", wrap: true, cell: (o) => <span className={o.error ? "text-rose-500" : ""}>{o.error ?? o.rationale ?? DASH}</span> },
      ]}
    />
  );
}

function RecentRuns() {
  const runs = useRuns({ limit: 25 });
  const navigate = useNavigate();
  return (
    <Card title="Recent analysis runs" subtitle="Engine cycles and operator runs. Select a run for every agent's result." padded={false}>
      <QueryView query={runs}>
        {(page) => (
          <DataTable
            rows={page.items}
            rowKey={(r) => r.id}
            onRowClick={(r) => navigate(`/runs/${r.id}`)}
            empty={<EmptyState title="No analysis runs recorded yet">Cycle files in logs/cycles are ingested automatically, or start an analysis above.</EmptyState>}
            columns={[
              { key: "when", header: "Started", cell: (r) => <Timestamp iso={r.started_at} /> },
              { key: "instrument", header: "Instrument", cell: (r) => <span className="font-medium text-ink">{r.instrument}</span> },
              { key: "tf", header: "TF", cell: (r) => r.timeframe ?? DASH, hideBelow: "sm" },
              { key: "source", header: "Source", cell: (r) => <Badge tone="neutral">{r.source === "operator" ? "OPERATOR" : r.source === "fixture" ? "FIXTURE" : "CYCLE"}</Badge>, hideBelow: "md" },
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

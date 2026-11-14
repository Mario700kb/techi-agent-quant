import { Link, useNavigate, useParams } from "react-router";
import { useAgent, useAgents, useRuns } from "../api/hooks";
import type { AgentOutputView, AgentView } from "../api/types";
import {
  ActionBadge,
  Badge,
  Card,
  ConfidenceBar,
  DataTable,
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

export function AgentsPage() {
  const { agentId } = useParams();
  const agents = useAgents();
  return (
    <>
      <PageHeader
        title="AI Agents"
        description="Research and trading agents as configured in config/*.yaml. Opening this page never starts an analysis or calls a provider."
      />
      <Notice tone="info" title="Analysis runs are started by the operator, not by the dashboard">
        Cycles come from <code>scripts/run_loop.py</code> / <code>run_cycle.py</code>. Token and cost figures are shown only when an agent recorded them.
      </Notice>
      <div className="mt-4 space-y-4">
        <QueryView query={agents}>
          {(rows) => (
            <Grid className="sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-5">
              {rows.map((agent) => <AgentCard key={agent.id} agent={agent} selected={agent.id === agentId} />)}
            </Grid>
          )}
        </QueryView>
        {agentId ? <AgentDetailPanel agentId={agentId} /> : <RecentRuns />}
      </div>
    </>
  );
}

function AgentCard({ agent, selected }: { agent: AgentView; selected: boolean }) {
  return (
    <Link to={selected ? "/agents" : `/agents/${agent.id}`} className="block focus:outline-none" aria-current={selected ? "true" : undefined}>
      <Card className={selected ? "ring-2 ring-sky-500/50" : "hover:border-sky-500/40"}>
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold text-ink">{agent.display_name}</div>
            <div className="truncate text-xs text-ink-3" title={agent.provider}>{agent.provider}</div>
          </div>
          <StatusPill state={agent.state} />
        </div>
        <div className="mt-3 space-y-1 text-xs text-ink-2">
          <div className="flex justify-between gap-3"><span className="shrink-0 text-ink-3">Model</span><span className="min-w-0 truncate font-mono" title={agent.model}>{agent.model}</span></div>
          <div className="flex justify-between"><span className="text-ink-3">Role</span><span>{titleCase(agent.role)} · {agent.transport.toUpperCase()}</span></div>
          <div className="flex justify-between"><span className="text-ink-3">Last analysis</span><Timestamp iso={agent.last_run_at} /></div>
          <div className="flex justify-between"><span className="text-ink-3">Success rate</span><span className="num">{formatPercent(agent.stats.success_rate)}</span></div>
          <div className="flex justify-between"><span className="text-ink-3">Latency</span><span className="num">{formatLatency(agent.last_latency_ms)}</span></div>
        </div>
        <div className="mt-3 flex flex-wrap gap-1">
          <Badge tone={agent.enabled ? "ok" : "neutral"}>{agent.enabled ? "ENABLED" : "DISABLED"}</Badge>
          <Badge tone={agent.configured ? "ok" : "warn"} title={agent.configuration_detail ?? undefined}>
            {agent.configured ? "PROVIDER READY" : "NOT CONFIGURED"}
          </Badge>
        </div>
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
                ["State", <StatusPill key="s" state={agent.state} />],
                ["Provider", agent.provider],
                ["Model", <span key="m" className="font-mono">{agent.model}</span>],
                ["Outputs recorded", agent.stats.outputs],
                ["Successes / failures", `${agent.stats.successes} / ${agent.stats.failures}`],
                ["Avg latency", formatLatency(agent.stats.avg_latency_ms)],
                ["Tokens in / out", agent.stats.tokens_in === null ? "not recorded" : `${agent.stats.tokens_in} / ${agent.stats.tokens_out ?? DASH}`],
                ["Cost", agent.stats.cost_usd === null ? "not recorded" : `$${formatNumber(agent.stats.cost_usd, 4)}`],
                ["Last error", agent.last_error ? <span key="e" className="text-rose-500">{agent.last_error}</span> : DASH],
              ]}
            />
          </Card>
          <Card title="Recent outputs and errors" className="lg:col-span-2" padded={false}>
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
      empty={<EmptyState title="No outputs recorded for this agent" />}
      columns={[
        { key: "when", header: "When", cell: (o) => <Timestamp iso={o.created_at} /> },
        ...(showInstrument ? [{ key: "instrument", header: "Instrument", cell: (o: AgentOutputView) => <span className="font-medium text-ink">{o.instrument ?? DASH}</span> }] : []),
        { key: "agent", header: "Agent", cell: (o) => <span className="font-mono text-xs">{o.agent_id}</span> },
        { key: "status", header: "Status", cell: (o) => <StatusPill state={o.status} /> },
        { key: "action", header: "Action", cell: (o) => <ActionBadge action={o.action} /> },
        { key: "confidence", header: "Confidence", cell: (o) => <ConfidenceBar value={o.confidence} /> },
        { key: "regime", header: "Regime", cell: (o) => titleCase(o.regime) },
        { key: "sltp", header: "SL / TP (pips)", align: "right", cell: (o) => <span className="num text-xs">{formatNumber(o.stop_loss_pips, 0)} / {formatNumber(o.take_profit_pips, 0)}</span> },
        { key: "note", header: "Rationale / error", cell: (o) => <span className={o.error ? "text-rose-500" : ""} title={o.error ?? o.rationale ?? undefined}><span className="block max-w-[40ch] truncate">{o.error ?? o.rationale ?? DASH}</span></span> },
      ]}
    />
  );
}

function RecentRuns() {
  const runs = useRuns({ limit: 25 });
  const navigate = useNavigate();
  return (
    <Card title="Recent analysis runs" subtitle="One run per instrument and cycle. Select a run for every agent's result." padded={false}>
      <QueryView query={runs}>
        {(page) => (
          <DataTable
            rows={page.items}
            rowKey={(r) => r.id}
            onRowClick={(r) => navigate(`/runs/${r.id}`)}
            empty={<EmptyState title="No analysis runs recorded yet">Cycle files in logs/cycles are ingested automatically.</EmptyState>}
            columns={[
              { key: "when", header: "Started", cell: (r) => <Timestamp iso={r.started_at} /> },
              { key: "instrument", header: "Instrument", cell: (r) => <span className="font-medium text-ink">{r.instrument}</span> },
              { key: "status", header: "Status", cell: (r) => <StatusPill state={r.status} /> },
              { key: "agents", header: "Agents ok / failed", cell: (r) => <span className="num text-xs">{r.agents_ok} / {r.agents_failed}</span> },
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

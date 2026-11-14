import { Lock } from "lucide-react";
import { Link } from "react-router";
import { useOverview } from "../api/hooks";
import type { EventView, Overview } from "../api/types";
import { LineChart } from "../components/LineChart";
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
  Stat,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { formatMoney, formatPercent, formatSigned, titleCase } from "../lib/format";

export function OverviewPage() {
  const query = useOverview();
  return (
    <>
      <PageHeader
        title="Overview"
        description="System status, AI analysis and risk at a glance. Monitoring only: nothing on this dashboard can send an order."
      />
      <QueryView query={query}>{(data) => <OverviewBody data={data} />}</QueryView>
    </>
  );
}

function OverviewBody({ data }: { data: Overview }) {
  const account = data.broker.account;
  return (
    <div className="space-y-4">
      {data.kill_switch.engaged && (
        <Notice tone="bad" title={`Kill switch engaged (${data.kill_switch.mode ?? "?"})`}>
          {data.kill_switch.reason} — by {data.kill_switch.engaged_by}. Release it with <code>uv run maq kill-switch release</code>.
        </Notice>
      )}
      {account && account.kind !== "demo" && (
        <Notice tone="bad" title={`The connected account is ${account.kind.toUpperCase()}`}>
          It is shown read-only. Only DEMO accounts are ever eligible for execution, and execution is disabled in Phase 1.
        </Notice>
      )}

      <Grid className="grid-cols-2 md:grid-cols-3 xl:grid-cols-6">
        <Card>
          <Stat label="System" value={<StatusPill state={data.system_status} />} hint={<>Updated <Timestamp iso={data.generated_at} /></>} />
        </Card>
        <Card><Stat label="Trading execution" value={<Badge tone="bad" title="Broker writes are locked in code"><Lock className="size-3" aria-hidden />DISABLED</Badge>} hint={`${data.execution.phase} · broker writes locked`} /></Card>
        <Card>
          <Stat label="Broker (MT5)" value={<StatusPill state={data.broker.state} />} hint={data.broker.detail ?? data.broker.venue} />
        </Card>
        <Card>
          <Stat
            label="Account type"
            value={account ? <OriginBadge origin={account.origin} /> : <Badge tone="neutral">UNKNOWN</Badge>}
            hint={account ? `${account.server ?? "server ?"} · ${account.login_masked ?? ""}` : "no account data"}
          />
        </Card>
        <Card>
          <Stat
            label="AI agents"
            value={`${data.agents.ok}/${data.agents.enabled} OK`}
            hint={`${data.agents.configured} configured · ${data.agents.failing} failing · ${data.agents.never_run} never run`}
          />
        </Card>
        <Card>
          <Stat label="Risk" value={<StatusPill state={data.risk_status} />} hint={data.kill_switch.engaged ? "kill switch engaged" : "kill switch released"} />
        </Card>
      </Grid>

      <Grid className="lg:grid-cols-3">
        <Card title="Latest fusion signal" subtitle="Ensemble decision of the research agents" actions={data.latest_signal && <OriginBadge origin={data.latest_signal.data_origin} />}>
          {data.latest_fusion && data.latest_signal ? (
            <div className="space-y-3">
              <div className="flex items-baseline justify-between">
                <div className="text-lg font-semibold">{data.latest_fusion.instrument}</div>
                <Timestamp iso={data.latest_fusion.created_at} />
              </div>
              <KeyValue
                items={[
                  ["Fusion", <ActionBadge key="f" action={data.latest_fusion.action} />],
                  ["After risk", <ActionBadge key="r" action={data.latest_signal.final_action} />],
                  ["Risk", <StatusPill key="o" state={data.latest_signal.risk_outcome} />],
                  ["Agreement", formatPercent(data.latest_fusion.agreement_ratio)],
                  ["Confidence", <ConfidenceBar key="c" value={data.latest_fusion.average_confidence} />],
                  ["Regime", titleCase(data.latest_fusion.regime)],
                ]}
              />
              <Link to={`/signals/${data.latest_signal.id}`} className="text-xs font-medium text-accent hover:underline">
                Open signal →
              </Link>
            </div>
          ) : (
            <EmptyState title="No analysis recorded yet">
              Run <code>uv run python scripts/run_loop.py --max-cycles 1</code> (dry run) — its cycle files appear here automatically.
            </EmptyState>
          )}
        </Card>

        <Card title="Signals today" subtitle="UTC day, after the risk layer">
          <Grid className="grid-cols-2 gap-y-5">
            <Stat label="Total" value={data.signals_today.total} />
            <Stat label="Risk rejected" value={data.signals_today.risk_rejected} />
            <Stat label="Buy" value={<ActionBadge action="BUY" />} hint={`${data.signals_today.buy} signal(s)`} />
            <Stat label="Sell" value={<ActionBadge action="SELL" />} hint={`${data.signals_today.sell} signal(s)`} />
            <Stat label="Hold" value={<ActionBadge action="HOLD" />} hint={`${data.signals_today.hold} signal(s)`} />
          </Grid>
        </Card>

        <Card title="Paper trading" subtitle="Simulated locally — never a broker result" actions={<OriginBadge origin="paper" />}>
          {data.paper.available ? (
            <KeyValue
              items={[
                ["Balance", formatMoney(data.paper.balance, null)],
                ["Equity", formatMoney(data.paper.equity, null)],
                ["Realized P&L", formatSigned(data.paper.realized_pnl)],
                ["Closed trades", data.paper.closed_trades],
                ["Open", data.paper.open_orders.length],
                ["Updated", <Timestamp key="u" iso={data.paper.updated_at} />],
              ]}
            />
          ) : (
            <EmptyState title="No paper-trading results yet">{data.paper.note}</EmptyState>
          )}
        </Card>
      </Grid>

      <Grid className="lg:grid-cols-3">
        <Card title="Paper equity curve" subtitle="Recorded paper-trading equity points only" className="lg:col-span-2" actions={<OriginBadge origin="paper" />}>
          {data.paper.equity_curve.length ? (
            <LineChart
              label="Paper equity"
              series={[
                { name: "Equity (paper)", className: "stroke-violet-400", points: data.paper.equity_curve.map((p) => ({ t: Date.parse(p.ts), v: p.equity })) },
                { name: "Balance (paper)", className: "stroke-slate-400", points: data.paper.equity_curve.map((p) => ({ t: Date.parse(p.ts), v: p.balance })) },
              ]}
            />
          ) : (
            <EmptyState title="No equity recorded">The curve appears once the paper trader has recorded at least two points.</EmptyState>
          )}
        </Card>
        <Card title="Service health" actions={<Link to="/health" className="text-xs text-accent hover:underline">Details</Link>}>
          <ul className="space-y-2 text-sm">
            {data.services.map((service) => (
              <li key={service.name} className="flex items-center justify-between gap-2">
                <span className="text-ink-2">{titleCase(service.name)}</span>
                <StatusPill state={service.state} title={service.detail ?? undefined} />
              </li>
            ))}
          </ul>
        </Card>
      </Grid>

      <Card title="Recent activity" subtitle="System events: safety, broker link, ingest, configuration" padded={false}>
        <ActivityTable events={data.recent_activity} />
      </Card>
    </div>
  );
}

export function ActivityTable({ events }: { events: EventView[] }) {
  return (
    <DataTable
      rows={events}
      rowKey={(e) => String(e.id)}
      dense
      empty={<EmptyState title="No events yet" />}
      columns={[
        { key: "ts", header: "When", cell: (e) => <Timestamp iso={e.ts} /> },
        { key: "severity", header: "Severity", cell: (e) => <StatusPill state={e.severity} /> },
        { key: "category", header: "Category", cell: (e) => <Badge tone="neutral">{e.category}</Badge> },
        { key: "message", header: "Message", cell: (e) => <span className="block max-w-[52ch] truncate text-ink" title={e.message}>{e.message}</span> },
        { key: "source", header: "Source", cell: (e) => <span className="font-mono text-xs text-ink-3">{e.source}</span> },
      ]}
    />
  );
}

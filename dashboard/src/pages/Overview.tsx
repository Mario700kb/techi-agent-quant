import { Lock } from "lucide-react";
import { Link } from "react-router";
import { useAnalysisConfig, useAnalysisRequests, useEvents, useMarket, useOverview, useSignalPaper } from "../api/hooks";
import { managementNote } from "../api/types";
import type { EventView, Overview } from "../api/types";
import { isActive } from "../components/Analysis";
import { LineChart } from "../components/LineChart";
import {
  ActionBadge,
  Badge,
  Card,
  ConfidenceBar,
  DataTable,
  EmptyState,
  Freshness,
  Money,
  Grid,
  KeyValue,
  Notice,
  OriginBadge,
  SimulatedBadge,
  PageHeader,
  QueryView,
  Stat,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { formatDuration, formatPercent, formatPrice, titleCase } from "../lib/format";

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
  const signalPaper = useSignalPaper();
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
          <Stat label="Broker (MT5)" value={<StatusPill state={data.broker.state} />}
            hint={managementNote(data.broker) ? `${data.broker.venue} · ${managementNote(data.broker)}` : data.broker.detail ?? data.broker.venue} />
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
        <AccountCard data={data} />
        <PricesCard />
        <AnalysisActivityCard />
      </Grid>

      <Grid className="lg:grid-cols-3">
        <Card title="Latest fusion signal" subtitle="Ensemble decision of the research agents" actions={data.latest_signal && <span className="flex gap-1">{data.latest_signal.simulated && <SimulatedBadge />}<OriginBadge origin={data.latest_signal.data_origin} /></span>}>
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
                  ["Confidence", <ConfidenceBar key="c" value={data.latest_fusion.average_confidence} basis={data.latest_fusion.simulated ? "simulated_heuristic" : undefined} />],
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

        <Card title="Signals today" subtitle="UTC day, after the risk layer · real AI runs only">
          <Grid className="grid-cols-2 gap-y-5">
            <Stat label="Total" value={data.signals_today.total} />
            <Stat label="Risk rejected" value={data.signals_today.risk_rejected} />
            <Stat label="Buy" value={<ActionBadge action="BUY" />} hint={`${data.signals_today.buy} signal(s)`} />
            <Stat label="Sell" value={<ActionBadge action="SELL" />} hint={`${data.signals_today.sell} signal(s)`} />
            <Stat label="Hold" value={<ActionBadge action="HOLD" />} hint={`${data.signals_today.hold} signal(s)`} />
            <Stat label="Simulated runs" value={data.signals_today.simulated ?? 0} hint="not counted above" />
          </Grid>
        </Card>

        <Card title="Paper trading" subtitle="Simulated locally — never a broker result" actions={<OriginBadge origin="paper" />}>
          {signalPaper.data && (signalPaper.data.closed_trades > 0 || signalPaper.data.open.length > 0) ? (
            <KeyValue
              items={[
                ["From AI signals", <span key="s" className="text-xs text-ink-3">approved real signals, live DEMO quotes</span>],
                ["Balance", <Money key="b" value={signalPaper.data.balance} origin="paper" />],
                ["Realized P&L", <Money key="p" value={signalPaper.data.realized_pnl} origin="paper" signed />],
                ["Closed trades", signalPaper.data.closed_trades],
                ["Win rate", signalPaper.data.win_rate === null ? "—" : `${Math.round(signalPaper.data.win_rate * 100)}%`],
                ["Open", signalPaper.data.open.length],
              ]}
            />
          ) : data.paper.available ? (
            <KeyValue
              items={[
                ["Balance", <Money key="b" value={data.paper.balance} origin="paper" />],
                ["Equity", <Money key="e" value={data.paper.equity} origin="paper" />],
                ["Realized P&L", <Money key="p" value={data.paper.realized_pnl} origin="paper" signed />],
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
        <Card title="Paper equity curve"
          subtitle={(signalPaper.data?.equity_curve?.length ?? 0) >= 2 ? "PAPER positions from approved AI signals: balance after each close, equity now" : "Recorded paper-trading equity points only"}
          className="lg:col-span-2" actions={<OriginBadge origin="paper" />}>
          {(signalPaper.data?.equity_curve?.length ?? 0) >= 2 ? (
            <LineChart
              label="Paper equity (AI signals)"
              series={[
                { name: "Equity (paper)", className: "stroke-violet-400", points: signalPaper.data!.equity_curve!.map((p) => ({ t: Date.parse(p.ts), v: p.equity })) },
                { name: "Balance (paper)", className: "stroke-slate-400", points: signalPaper.data!.equity_curve!.map((p) => ({ t: Date.parse(p.ts), v: p.balance })) },
              ]}
            />
          ) : data.paper.equity_curve.length ? (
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
        <RecentErrorsCard />
      </Grid>

      <Grid className="lg:grid-cols-3">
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
        <Card title="Recent activity" subtitle="Safety, broker link, analysis, ingest, configuration" padded={false} className="lg:col-span-2">
          <ActivityTable events={data.recent_activity} />
        </Card>
      </Grid>
    </div>
  );
}

function AccountCard({ data }: { data: Overview }) {
  const account = data.broker.account;
  const staleAfter = 120;
  return (
    <Card title="MT5 Demo account" subtitle="Read from the broker through the gateway (read-only)" actions={<StatusPill state={data.broker.state} />}>
      {account ? (
        <div className="space-y-3">
          <KeyValue
            items={[
              ["Balance", <Money key="b" value={account.balance} currency={account.currency} origin={account.origin} />],
              ["Equity", <Money key="e" value={account.equity} currency={account.currency} origin={account.origin} />],
              ["Free margin", <Money key="f" value={account.margin_free} currency={account.currency} origin={account.origin} />],
              ["Margin level", account.margin_level === null ? "— (no open positions)" : `${account.margin_level.toFixed(0)}%`],
            ]}
          />
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-3">
            <Freshness ageSeconds={account.age_seconds} staleAfter={staleAfter} /> {account.server} · {account.login_masked}
          </div>
        </div>
      ) : (
        <EmptyState compact title={data.broker.state === "rejected" ? "Non-DEMO account rejected" : "No account data"}>
          {data.broker.state === "not_configured"
            ? "No MT5 gateway is configured (MAQ_GATEWAY_URL). The dashboard works without one."
            : data.broker.detail ?? "The gateway is not answering."}
        </EmptyState>
      )}
    </Card>
  );
}

function PricesCard() {
  const market = useMarket();
  return (
    <Card title="Latest prices" actions={<Link to="/trading" className="text-xs text-accent hover:underline">Monitor</Link>} padded={false}>
      <QueryView query={market}>
        {(m) => (
          <ul className="divide-y divide-line text-sm">
            {m.instruments.slice(0, 5).map((q) => (
              <li key={q.instrument} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2">
                <span className="font-medium text-ink">{q.instrument}{q.broker_symbol && q.broker_symbol !== q.instrument && <span className="ml-1 font-mono text-[10px] text-ink-3">{q.broker_symbol}</span>}</span>
                <span className="num text-ink-2">{formatPrice(q.bid, q.instrument)} / {formatPrice(q.ask, q.instrument)}</span>
                {q.freshness === "unavailable" ? <OriginBadge origin="unavailable" /> : <Freshness ageSeconds={q.age_seconds} staleAfter={m.stale_after_seconds} label="quote" />}
              </li>
            ))}
          </ul>
        )}
      </QueryView>
    </Card>
  );
}

function AnalysisActivityCard() {
  const config = useAnalysisConfig();
  const requests = useAnalysisRequests(isActive(config.data?.active_request));
  const active = config.data?.active_request;
  return (
    <Card title="AI analysis activity" actions={<Link to="/agents" className="text-xs text-accent hover:underline">Agents</Link>}>
      {active && (
        <div className="mb-3 flex flex-wrap items-center gap-2 text-xs text-ink-2">
          <StatusPill state={active.state} /> {active.instrument} {active.timeframe} ·{" "}
          {Object.entries(active.progress?.agents ?? {}).map(([a, st]) => `${a}: ${st}`).join(", ")}
        </div>
      )}
      <QueryView query={requests}>
        {(rows) =>
          rows.length ? (
            <ul className="space-y-2 text-sm">
              {rows.slice(0, 4).map((r) => (
                <li key={r.id} className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-ink">{r.instrument} <span className="text-ink-3">{r.timeframe} · {r.mode === "research" ? "research" : "simulation"}</span></span>
                  <span className="flex items-center gap-2 text-xs text-ink-3">
                    {r.duration_ms !== null && formatDuration(r.duration_ms / 1000)} <StatusPill state={r.state} />
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState compact title="No operator analysis yet">Engine cycles still appear under Signals.</EmptyState>
          )
        }
      </QueryView>
    </Card>
  );
}

function RecentErrorsCard() {
  const errors = useEvents({ severity: "error", limit: 5 });
  const critical = useEvents({ severity: "critical", limit: 5 });
  const rows = [...(critical.data ?? []), ...(errors.data ?? [])].sort((a, b) => b.id - a.id).slice(0, 6);
  return (
    <Card title="Recent errors" subtitle="Errors and critical safety events" actions={<Link to="/health" className="text-xs text-accent hover:underline">All events</Link>}>
      {rows.length ? (
        <ul className="space-y-2 text-xs">
          {rows.map((e) => (
            <li key={e.id} className="flex gap-2">
              <StatusPill state={e.severity} />
              <span className="min-w-0 text-ink-2 [overflow-wrap:anywhere]">{e.message} <span className="text-ink-3">· <Timestamp iso={e.ts} /></span></span>
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState compact title="No errors recorded" />
      )}
    </Card>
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
        { key: "category", header: "Category", cell: (e) => <Badge tone="neutral">{e.category}</Badge>, hideBelow: "sm" },
        { key: "message", header: "Message", wrap: true, cell: (e) => <span className="text-ink">{e.message}</span> },
        { key: "source", header: "Source", cell: (e) => <span className="font-mono text-xs text-ink-3">{e.source}</span>, hideBelow: "lg" },
      ]}
    />
  );
}

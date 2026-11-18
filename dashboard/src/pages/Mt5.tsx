import { useBroker, useEvents } from "../api/hooks";
import type { BrokerView, EventView } from "../api/types";
import { Link } from "react-router";
import { Badge, Card, DataTable, EmptyState, Grid, KeyValue, Money, Notice, PageHeader, QueryView, Stat, StatusPill, Timestamp } from "../components/ui";
import { DASH, formatDuration, formatLatency, formatNumber, formatPercent, titleCase } from "../lib/format";
import { GatewayDiagnosticsCard } from "./Health";
import { DealsCard, PositionsCard, SpecsCard } from "./Trading";

/** MT5: the DEMO account behind the TECHI gateway (MT5 under Wine on the server) — read-only. */
export function Mt5Page() {
  const broker = useBroker();
  return (
    <>
      <PageHeader
        title="MT5"
        description="The MetaTrader 5 DEMO account through the TECHI gateway — read-only. Nothing on this page can send anything to the broker."
        actions={
          <span className="flex items-center gap-2">
            <Link to="/settings/mt5-accounts" className="text-xs text-sky-500 hover:underline">Manage DEMO accounts</Link>
            {broker.data && <StatusPill state={broker.data.state} />}
          </span>
        }
      />
      <div className="space-y-4">
        <QueryView query={broker}>
          {(b) => (
            <>
              {!b.configured && (
                <Notice tone="info" title="MT5 is not configured">
                  No gateway is configured for this server. The rest of the dashboard works without one.
                </Notice>
              )}
              <AccountTiles b={b} />
              <Grid className="lg:grid-cols-2">
                <TerminalCard b={b} />
                <GatewayDiagnosticsCard />
              </Grid>
            </>
          )}
        </QueryView>
        <PositionsCard />
        <DealsCard />
        <BrokerActivityCard />
        <SpecsCard />
      </div>
    </>
  );
}

function AccountTiles({ b }: { b: BrokerView }) {
  const a = b.account;
  if (!a) {
    return (
      <Card title="Account">
        <EmptyState compact title={b.state === "rejected" ? `${(b.rejected_account_kind ?? "non-demo").toUpperCase()} account rejected` : "No account data"}>
          {b.state === "rejected" ? "Only DEMO accounts are monitored; nothing from this account is kept or shown." : b.detail ?? "The gateway is not answering."}
        </EmptyState>
      </Card>
    );
  }
  const openPnl = a.equity - a.balance;
  const equityChange = a.balance ? (openPnl / a.balance) * 100 : null;
  const freeShare = a.equity ? a.margin_free / a.equity : null;
  return (
    <Card title="Account" subtitle="Read from the broker; never edited here">
      {a.kind !== "demo" && (
        <div className="mb-3">
          <Notice tone="bad" title={`${a.kind.toUpperCase()} account`}>Shown read-only. Only DEMO accounts are ever eligible for execution.</Notice>
        </div>
      )}
      <Grid className="sm:grid-cols-3 xl:grid-cols-6">
        <Stat label="MT5 account" value={<span className="font-mono">{a.login_masked ?? DASH}</span>} hint={<>{a.server ?? DASH} · <Badge tone={a.kind === "demo" ? "ok" : "bad"}>{a.kind.toUpperCase()}</Badge></>} />
        <Stat label="Balance" value={<Money value={a.balance} currency={a.currency} origin={a.origin} />} />
        <Stat label="Equity" value={<Money value={a.equity} currency={a.currency} origin={a.origin} />} hint={equityChange === null ? undefined : `${equityChange >= 0 ? "+" : ""}${formatNumber(equityChange, 2)}% vs balance`} />
        <Stat label="Open P/L" value={<Money value={openPnl} currency={a.currency} origin={a.origin} signed />} tone={openPnl > 0 ? "ok" : openPnl < 0 ? "bad" : undefined} />
        <Stat label="Free margin" value={<Money value={a.margin_free} currency={a.currency} origin={a.origin} />} hint={freeShare === null ? undefined : `${formatPercent(freeShare, 1)} of equity`} />
        <Stat label="Margin level" value={a.margin_level === null ? DASH : `${formatNumber(a.margin_level, 0)}%`} hint={`leverage 1:${a.leverage}`} />
      </Grid>
      <p className="mt-3 text-[11px] text-ink-3">
        As of <Timestamp iso={a.as_of} /> · broker allows trading: {a.trade_allowed_by_broker ? "yes" : "no"} · this platform: <strong>DISABLED</strong>
      </p>
    </Card>
  );
}

function TerminalCard({ b }: { b: BrokerView }) {
  const terminal = b.terminal_connected === null ? "unknown" : b.terminal_connected ? "connected to the trade server" : "NOT connected to the trade server";
  return (
    <Card title="Terminal & gateway" subtitle="MetaTrader 5 under Wine on the server, behind the TECHI gateway" actions={<Badge tone="info">READ-ONLY</Badge>}>
      <KeyValue
        items={[
          ["MT5 terminal", terminal],
          ["Terminal build", b.terminal_build ?? DASH],
          ["Trade-server ping", formatLatency(b.terminal_ping_ms)],
          ["Terminal by", b.terminal_company ?? DASH],
          ["Gateway", b.gateway_version ? `v${b.gateway_version} · ${b.gateway_platform ?? "OS ?"}` : DASH],
          ["Gateway uptime", formatDuration(b.gateway_uptime_seconds)],
          ["Gateway execution", b.gateway_execution ? titleCase(b.gateway_execution) : DASH],
          ["Link", b.endpoint_transport ? titleCase(b.endpoint_transport) : DASH],
          ["API → gateway latency", formatLatency(b.latency_ms)],
          ["Symbols offered", b.available_symbols ?? DASH],
          ["Last success", <Timestamp key="ok" iso={b.last_ok_at} />],
        ]}
      />
      {b.endpoint_warning && <div className="mt-2"><Notice tone="warn" title="Unencrypted link">{b.endpoint_warning}</Notice></div>}
    </Card>
  );
}

function BrokerActivityCard() {
  const events = useEvents({ category: "broker", limit: 20 });
  return (
    <Card title="Broker activity" subtitle="Connection changes and broker-link events (newest first)" padded={false}>
      <QueryView query={events}>
        {(rows) => (
          <DataTable<EventView>
            rows={rows}
            rowKey={(e) => String(e.id)}
            dense
            empty={<EmptyState compact title="No broker events yet" />}
            columns={[
              { key: "ts", header: "When", cell: (e) => <Timestamp iso={e.ts} /> },
              { key: "severity", header: "Severity", cell: (e) => <Badge tone={e.severity === "info" ? "info" : e.severity === "warning" ? "warn" : "bad"}>{titleCase(e.severity)}</Badge> },
              { key: "message", header: "Message", wrap: true, cell: (e) => <span className="[overflow-wrap:anywhere]">{e.message}</span> },
            ]}
          />
        )}
      </QueryView>
    </Card>
  );
}

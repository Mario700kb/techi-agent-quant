import { T, TN, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { useBroker, useEvents } from "../api/hooks";
import type { BrokerView, EventView } from "../api/types";
import { Navigate, useSearchParams } from "react-router";
import { Lock } from "lucide-react";
import { Ribbon } from "../components/kit";
import { Badge, Card, DataTable, EmptyState, Grid, KeyValue, Money, Notice, QueryView, StatusPill, Timestamp } from "../components/ui";
import { DASH, formatDuration, formatLatency, formatNumber, formatPercent, linkSecurityLabel, titleCase } from "../lib/format";
import { GatewayDiagnosticsCard } from "./Health";
import { DealsCard, PositionsCard, SpecsCard } from "../components/brokerDemo";

/** F8: /mt5 is no longer a page of its own. Its content lives in Accounts and terminals (/terminals): the account card
 * on top, the gateway and broker activity in the "MT5 gateway" tab. Old /mt5 links open that tab (query kept). */
export function Mt5Page() {
  const [params] = useSearchParams();
  const next = new URLSearchParams(params);
  next.set("tab", "mt5");
  return <Navigate to={`/terminals?${next.toString()}`} replace />;
}

/** The DEMO account behind the TECHI gateway (MT5 under Wine on the server), read-only: its link ribbon and balances.
 * Credentials stay in Settings > MT5 Accounts. */
export function Mt5AccountCard() {
  const st = useServerText();
  const broker = useBroker();
  const t = useT();
  return (
    <QueryView query={broker}>
      {(b) => (
        <div className="space-y-4" data-testid="mt5-account-card">
          {!b.configured && (
            <Notice tone="info" title="MT5 is not configured">
              <T>No gateway is configured for this server. The rest of the dashboard works without one.</T>
            </Notice>
          )}
          <Ribbon label="MT5 link" items={[
            { label: "Gateway link", value: <StatusPill state={b.state} />, hint: b.detail ? st(b.detail) : (b.endpoint_transport ? t(linkSecurityLabel(b.endpoint_security, b.endpoint_transport) ?? "") : "not configured") },
            { label: "MT5 terminal", value: <StatusPill state={b.terminal_connected === null ? "unknown" : b.terminal_connected ? "connected" : "disconnected"} label={b.terminal_connected === null ? "Unknown" : b.terminal_connected ? "Trade server connected" : "Not connected"} />, hint: b.terminal_build ? t("build {build} · ping {ping}", { build: b.terminal_build, ping: formatLatency(b.terminal_ping_ms) }) : "terminal status unknown" },
            { label: "Write routes", value: <Badge tone="bad"><Lock className="size-3" aria-hidden /><T>LOCKED</T></Badge>, hint: b.gateway_execution ? t("gateway execution: {mode}", { mode: titleCase(b.gateway_execution) }) : "broker writes are locked in code" },
            { label: "Account", value: b.account ? <Badge tone={b.account.kind === "demo" ? "info" : "bad"}>{b.account.kind.toUpperCase()}</Badge> : <Badge tone="neutral"><T>NONE</T></Badge>, hint: b.account ? `${b.account.server ?? DASH} · ${b.account.login_masked ?? ""}` : "no account data" },
          ]} />
          <AccountTiles b={b} />
        </div>
      )}
    </QueryView>
  );
}

/** The MT5 terminal and gateway, broker positions, deals, broker events and symbol specifications (read-only). */
export function Mt5GatewayPanel() {
  const broker = useBroker();
  return (
    <div className="space-y-4">
      <Grid className="lg:grid-cols-2">
        <QueryView query={broker}>{(b) => <TerminalCard b={b} />}</QueryView>
        <GatewayDiagnosticsCard />
      </Grid>
      <PositionsCard />
      <DealsCard />
      <BrokerActivityCard />
      <SpecsCard />
    </div>
  );
}

function AccountTiles({ b }: { b: BrokerView }) {
  const st = useServerText();
  const t = useT();
  const a = b.account;
  if (!a) {
    return (
      <Card title="Account">
        <EmptyState compact title={b.state === "rejected" ? t("{kind} account rejected", { kind: (b.rejected_account_kind ?? "non-demo").toUpperCase() }) : "No account data"}>
          {b.state === "rejected" ? "Only DEMO accounts are monitored; nothing from this account is kept or shown." : b.detail ? st(b.detail) : "The gateway is not answering."}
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
          <Notice tone="bad" title={t("{kind} account", { kind: a.kind.toUpperCase() })}><T>Shown read-only. Only DEMO accounts are ever eligible for execution.</T></Notice>
        </div>
      )}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
        {([
          ["MT5 account", <span key="a" className="font-mono">{a.login_masked ?? DASH}</span>, <>{a.server ?? DASH} · <Badge tone={a.kind === "demo" ? "ok" : "bad"}>{a.kind.toUpperCase()}</Badge></>],
          ["Balance", <Money key="b" value={a.balance} currency={a.currency} origin={a.origin} />, null],
          ["Equity", <Money key="e" value={a.equity} currency={a.currency} origin={a.origin} />, equityChange === null ? null : t("{change}% vs balance", { change: `${equityChange >= 0 ? "+" : ""}${formatNumber(equityChange, 2)}` })],
          ["Open P/L", <span key="p" className={openPnl > 0 ? "text-emerald-400" : openPnl < 0 ? "text-rose-400" : undefined}><Money value={openPnl} currency={a.currency} origin={a.origin} signed /></span>, null],
          ["Free margin", <Money key="f" value={a.margin_free} currency={a.currency} origin={a.origin} />, freeShare === null ? null : t("{share} of equity", { share: formatPercent(freeShare, 1) })],
          ["Margin level", a.margin_level === null ? DASH : `${formatNumber(a.margin_level, 0)}%`, t("leverage 1:{leverage}", { leverage: a.leverage })],
        ] as Array<[string, React.ReactNode, React.ReactNode]>).map(([label, value, hint]) => (
          <div key={label} className="min-w-0 rounded-lg bg-surface-2 p-2.5 sm:p-3">
            <div className="text-xs text-ink-3">{t(label)}</div>
            <div className="mt-1 text-base font-semibold text-ink [&_.num]:text-base">{value}</div>
            {hint && <div className="mt-0.5 text-[11px] text-ink-3">{hint}</div>}
          </div>
        ))}
      </div>
      <p className="mt-3 text-[11px] text-ink-3">
        <TN text="As of {time} · broker allows trading: {allowed} · this platform: {platform}" nodes={{ time: <Timestamp iso={a.as_of} />, allowed: t(a.trade_allowed_by_broker ? "yes" : "no"), platform: <strong>{t("DISABLED")}</strong> }} />
      </p>
    </Card>
  );
}

function TerminalCard({ b }: { b: BrokerView }) {
  const t = useT();
  const terminal = t(b.terminal_connected === null ? "unknown" : b.terminal_connected ? "connected to the trade server" : "NOT connected to the trade server");
  return (
    <Card title="Terminal & gateway" subtitle="MetaTrader 5 under Wine on the server, behind the TECHI gateway" actions={<Badge tone="info"><T>READ-ONLY</T></Badge>}>
      <KeyValue
        items={[
          ["MT5 terminal", terminal],
          ["Terminal build", b.terminal_build ?? DASH],
          ["Trade-server ping", formatLatency(b.terminal_ping_ms)],
          ["Terminal by", b.terminal_company ?? DASH],
          ["Gateway", b.gateway_version ? `v${b.gateway_version} · ${b.gateway_platform ?? "OS ?"}` : DASH],
          ["Gateway uptime", formatDuration(b.gateway_uptime_seconds)],
          ["Gateway execution", b.gateway_execution ? titleCase(b.gateway_execution) : DASH],
          ["Link", b.endpoint_transport ? t(linkSecurityLabel(b.endpoint_security, b.endpoint_transport) ?? "") : DASH],
          ["API → gateway latency", formatLatency(b.latency_ms)],
          ["Symbols offered", b.available_symbols ?? DASH],
          ["Last success", <Timestamp key="ok" iso={b.last_ok_at} />],
        ]}
      />
      {b.endpoint_warning && <div className="mt-2"><Notice tone="warn" title="Endpoint note">{b.endpoint_warning}</Notice></div>}
    </Card>
  );
}

function BrokerActivityCard() {
  const t = useT();
  const st = useServerText();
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
              { key: "severity", header: "Severity", cell: (e) => <Badge tone={e.severity === "info" ? "info" : e.severity === "warning" ? "warn" : "bad"}>{t(titleCase(e.severity))}</Badge> },
              { key: "message", header: "Message", wrap: true, cell: (e) => <span className="[overflow-wrap:anywhere]">{st(e.message)}</span> },
            ]}
          />
        )}
      </QueryView>
    </Card>
  );
}

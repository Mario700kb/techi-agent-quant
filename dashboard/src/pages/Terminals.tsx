// MT-3: terminals and accounts in one place; F8: with the MT5 DEMO account and gateway of the former /mt5 page. Read
// only: identity, health, binding history, assignments, positions, risk and performance where genuine data exists;
// anything missing is said to be missing, never shown as zero.
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { TerminalDetail } from "../api/types";
import { TerminalsCard } from "../components/Terminals";
import { Link } from "react-router";
import { useBroker } from "../api/hooks";
import { TabBar, TabPanels, useSearchParam, useTab, type TabDef } from "../components/factory/Tabs";
import { Badge, Card, DataTable, EmptyState, Grid, KeyValue, Notice, PageHeader, QueryView, StatusPill, Timestamp } from "../components/ui";
import { DASH, formatNumber, formatPercent } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { Mt5AccountCard, Mt5GatewayPanel } from "./Mt5";

const TABS = [
  { id: "terminals", label: "Terminals" },
  { id: "mt5", label: "MT5 gateway and broker activity" },
] as const satisfies ReadonlyArray<TabDef<string>>;
type TabId = (typeof TABS)[number]["id"];

/** F8: Accounts and terminals, the one place for MT5 under PAPER & DEMO: the DEMO account card (formerly /mt5) on top,
 * then the terminals and their bound accounts, and the gateway with the broker activity. Credentials are managed in
 * Settings > MT5 Accounts only. */
export function TerminalsPage() {
  const [tab, setTab] = useTab(TABS);
  const broker = useBroker();
  return (
    <>
      <PageHeader title="Accounts and terminals" description="The MT5 DEMO account, every MT5 terminal with its bound account and what it holds, and the gateway. Read only: nothing here routes, places or closes an order."
        actions={
          <span className="flex items-center gap-2">
            <Link to="/settings/mt5-accounts" className="text-xs text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>Manage DEMO accounts</T></Link>
            {broker.data && <StatusPill state={broker.data.state} />}
          </span>
        } />
      <div className="space-y-4">
        <Mt5AccountCard />
        <TabBar tabs={TABS} selected={tab} onSelect={(id) => setTab(id)} label="Accounts and terminals sections" idPrefix="terminals" />
        <TabPanels tabs={TABS} selected={tab} idPrefix="terminals" render={(id: TabId) => (id === "mt5" ? <Mt5GatewayPanel /> : <TerminalsSection />)} />
      </div>
    </>
  );
}

function TerminalsSection() {
  const t = useT();
  const [selected, setSelected] = useSearchParam("terminal");
  const list = useQuery({ queryKey: ["terminals"], queryFn: api.terminals });
  return (
    <div className="space-y-4">
      <Notice tone="info" title="Explicit routing, fail closed">
        <T>A terminal is used only with a recorded account binding and a verified live DEMO identity. REAL is never activated.</T>
      </Notice>
      <TerminalsCard />
      <QueryView query={list}>{(data) => (
        <div className="flex flex-wrap gap-2">
          {data.terminals.map((x) => (
            <button key={x.terminal_id} type="button" onClick={() => setSelected(x.terminal_id)} aria-pressed={selected === x.terminal_id}
              className={selected === x.terminal_id ? "rounded-md border border-action px-3 py-1 text-xs" : "rounded-md border border-line px-3 py-1 text-xs"}>
              {x.terminal_id}
            </button>
          ))}
          {!data.terminals.some((x) => x.binding) && data.legacy_active_account && (
            <span className="text-xs text-ink-3">{t("The active DEMO account {server} is not yet recorded as a terminal binding.", { server: data.legacy_active_account.server })}</span>
          )}
        </div>
      )}</QueryView>
      {selected ? <TerminalPanel id={selected} /> : <EmptyState compact title="Select a terminal to see its detail" />}
    </div>
  );
}

function Unavailable({ reason }: { reason: string }) {
  const t = useT();
  return <p className="text-xs text-ink-3">{t("Not available: {reason}", { reason: t(reason) })}</p>;
}

function TerminalPanel({ id }: { id: string }) {
  const t = useT();
  const query = useQuery({ queryKey: ["terminal", id], queryFn: () => api.terminal(id) });
  return (
    <QueryView query={query}>{(d: TerminalDetail) => (
      <div className="space-y-4">
        <Grid className="xl:grid-cols-2">
          <Card title="Identity and health">
            <KeyValue items={[
              [t("Terminal"), `${d.terminal_id} · ${t(d.label)}`],
              [t("Environment"), d.environment ?? DASH],
              [t("Installed"), d.installed ? t("yes") : t("no")],
              [t("Account"), d.binding ? `${d.binding.server} ${d.binding.login_masked ?? ""} (${d.binding.account_kind ?? DASH})` : t("no account bound")],
              [t("Identity"), <Badge key="i" tone={d.identity.status === "verified" ? "ok" : "warn"} title={d.identity.detail}>{d.identity.status}</Badge>],
              [t("Connection"), d.health.connection ?? DASH],
              [t("Last answer"), <Timestamp key="l" iso={d.health.last_ok_at} />],
            ]} />
          </Card>
          <Card title="Risk" subtitle={t(d.risk.declared_note)}>
            <KeyValue items={Object.entries(d.risk.current_settings).map(([scope, s]) => [
              t("Current {scope} risk per trade", { scope }), `${formatPercent(s.default_risk_per_trade, 2)}${s.max_risk_per_trade ? ` (max ${formatPercent(s.max_risk_per_trade, 2)})` : ""}`,
            ])} />
            {d.risk.declared_limits.length === 0 ? <Unavailable reason="no account limits declared" /> : (
              <DataTable rows={d.risk.declared_limits} rowKey={(r) => r.scope + r.effective_from} dense columns={[
                { key: "scope", header: "Scope", cell: (r) => r.scope },
                { key: "trade", header: "Per trade", align: "right", cell: (r) => formatPercent(Number(r.max_risk_per_trade), 2) },
                { key: "open", header: "Open risk", align: "right", cell: (r) => formatPercent(Number(r.max_open_risk), 2) },
                { key: "dd", header: "Drawdown", align: "right", cell: (r) => formatPercent(Number(r.max_account_drawdown), 1) },
                { key: "exp", header: "Exposure lots", align: "right", cell: (r) => formatNumber(Number(r.max_exposure_lots), 2) },
                { key: "enf", header: "Enforced", cell: (r) => (r.enforced ? t("yes") : t("no")) },
              ]} />
            )}
          </Card>
        </Grid>
        {d.account_management?.mode === "binding" && <AccountCard d={d} />}
        <Grid className="xl:grid-cols-2">
          <MonitorCard d={d} />
          <PermissionsCard d={d} />
        </Grid>
        <ReconciliationCard d={d} />
        <Card title="Positions">
          {d.positions.available ? (
            <>
              <p className="mb-2 text-xs text-ink-3">{t("Observed")} <Timestamp iso={d.positions.observed_at} /> {d.positions.stale && <Badge tone="warn">{t("stale")}</Badge>}</p>
              <DataTable rows={d.positions.positions} rowKey={(p) => p.position_id} dense empty={<EmptyState compact title="No open positions" />} columns={[
                { key: "symbol", header: "Symbol", cell: (p) => p.symbol },
                { key: "side", header: "Side", cell: (p) => p.side },
                { key: "volume", header: "Volume", align: "right", cell: (p) => formatNumber(p.volume, 2) },
                { key: "magic", header: "Magic", align: "right", cell: (p) => p.magic },
                { key: "profit", header: "Floating", align: "right", cell: (p) => formatNumber(p.profit, 2) },
              ]} />
            </>
          ) : <Unavailable reason={d.positions.reason} />}
        </Card>
        <Grid className="xl:grid-cols-2">
          <Card title="Strategy assignments">
            {d.assignments.strategy_router.length + d.assignments.ea.length === 0 ? <Unavailable reason="no assignment recorded" /> : (
              <ul className="space-y-1 text-xs">
                {d.assignments.strategy_router.map((a) => <li key={a.strategy_version_id + a.created_at}><code>{a.strategy_version_id.slice(0, 12)}</code> · {a.mode}</li>)}
                {d.assignments.ea.map((a) => <li key={a.portfolio_id + a.created_at}>{a.portfolio_id} · <code>{a.strategy_version_id.slice(0, 12)}</code> · {t("magic")} {a.magic ?? DASH} · {a.status}</li>)}
              </ul>
            )}
          </Card>
          <Card title="Performance">
            {d.performance.available ? (
              <KeyValue items={Object.entries(d.performance.by_strategy).map(([k, v]) => [k.length > 20 ? `${k.slice(0, 12)}…` : k, t("{deals} deals · net {net}", { deals: v.deals, net: formatNumber(v.net, 2) })])} />
            ) : <Unavailable reason={d.performance.reason} />}
          </Card>
        </Grid>
        <Card title="Binding history">
          {d.binding_history.length === 0 ? <Unavailable reason="no binding recorded" /> : (
            <DataTable rows={d.binding_history} rowKey={(b) => b.account_id + b.bound_at} dense columns={[
              { key: "account", header: "Account", cell: (b) => b.account_id },
              { key: "from", header: "Bound", cell: (b) => <Timestamp iso={b.bound_at} relative={false} /> },
              { key: "to", header: "Unbound", cell: (b) => (b.unbound_at ? <Timestamp iso={b.unbound_at} relative={false} /> : t("live")) },
              { key: "reason", header: "Reason", wrap: true, cell: (b) => b.reason },
            ]} />
          )}
        </Card>
      </div>
    )}</QueryView>
  );
}

function MonitorCard({ d }: { d: TerminalDetail }) {
  const t = useT();
  const m = d.monitor;
  if (!m || !m.configured) {
    return <Card title="Heartbeat and gateway"><Unavailable reason="no gateway is configured for this terminal" /></Card>;
  }
  const tone = m.state === "connected" ? "ok" : m.state === "stale" ? "warn" : "bad";
  return (
    <Card title="Heartbeat and gateway" subtitle={t("Each terminal has its own gateway client and monitor.")}>
      <KeyValue items={[
        [t("State"), <Badge key="s" tone={tone} title={m.detail ?? undefined}>{t(m.state)}</Badge>],
        [t("Heartbeat"), m.heartbeat_age_seconds === null ? t("no heartbeat yet") : t("{age} s ago (limit {max} s)", { age: formatNumber(m.heartbeat_age_seconds, 0), max: m.heartbeat_max_age_seconds })],
        [t("Gateway"), m.gateway_reachable === null ? DASH : m.gateway_reachable ? t("reachable") : t("unreachable")],
        [t("Gateway execution"), m.gateway_execution ?? DASH],
        [t("Observed account"), m.identity ? `${m.identity.server ?? DASH} ${m.identity.login_masked ?? ""} (${m.identity.account_kind ?? DASH})` : t("not observed")],
        [t("Account changes seen"), m.identity_changes],
        [t("Failures in a row"), m.consecutive_failures],
        [t("Balance / equity"), m.account ? `${formatNumber(m.account.balance, 2)} / ${formatNumber(m.account.equity, 2)} ${m.account.currency}` : t("not available")],
      ]} />
      {m.detail && <p className="mt-2 text-xs text-ink-3">{m.detail}</p>}
    </Card>
  );
}

function PermissionsCard({ d }: { d: TerminalDetail }) {
  const t = useT();
  const p = d.permissions;
  if (!p) return <Card title="Permissions"><Unavailable reason="not reported" /></Card>;
  const flag = (v: boolean) => <Badge tone={v ? "warn" : "neutral"}>{v ? t("allowed") : t("refused")}</Badge>;
  return (
    <Card title="Permissions" subtitle={t("Global locks decide first; a terminal can only tighten them.")}>
      <KeyValue items={[
        [t("Broker writes locked (global)"), p.global.broker_writes_locked ? t("yes") : t("no")],
        [t("Terminal kill switch"), t(p.terminal.kill_switch)],
        [t("Terminal restrictions"), p.terminal.restrictions.length ? p.terminal.restrictions.join(", ") : t("none")],
        [t("New orders"), flag(p.effective.new_orders === true)],
        [t("Risk-reducing actions"), flag(p.effective.risk_reducing === true)],
        [t("REAL"), flag(false)],
      ]} />
    </Card>
  );
}

function ReconciliationCard({ d }: { d: TerminalDetail }) {
  const t = useT();
  const r = d.reconciliation;
  if (!r) return null;
  return (
    <Card title="Reconciliation and attribution" subtitle={t("Live state against the recorded ledger. A read never records.")}>
      <div className="grid gap-3 md:grid-cols-3 text-xs">
        <div>
          <p className="font-medium">{t("Open positions")}</p>
          {r.positions.available ? <p>{t("{count} open · {attributed} attributed · {unattributed} unattributed", { count: r.positions.count, attributed: r.positions.attributed, unattributed: r.positions.unattributed })}</p> : <Unavailable reason={r.positions.reason} />}
        </div>
        <div>
          <p className="font-medium">{t("Closed positions (7 days)")}</p>
          {r.closed.available ? <p>{t("{closed} at the gateway · {in} in the ledger · {missing} not in the ledger", { closed: r.closed.gateway_closed, in: r.closed.in_ledger, missing: r.closed.not_in_ledger })}</p> : <Unavailable reason={r.closed.reason} />}
        </div>
        <div>
          <p className="font-medium">{t("Broker deals")}</p>
          {r.deals.available ? <p>{t("{deals} at the broker · {matched} matched · {missing} not yet in the ledger · {conflict} conflicting", { deals: r.deals.broker_deals, matched: r.deals.matched, missing: r.deals.missing, conflict: r.deals.conflict })}</p> : <Unavailable reason={r.deals.reason} />}
        </div>
      </div>
      {r.positions.available && r.positions.items.length > 0 && (
        <DataTable rows={r.positions.items} rowKey={(i) => i.position_id} dense columns={[
          { key: "id", header: "Position", cell: (i) => i.position_id },
          { key: "symbol", header: "Symbol", cell: (i) => i.symbol },
          { key: "magic", header: "Magic", align: "right", cell: (i) => i.magic },
          { key: "attr", header: "Attribution", wrap: true, cell: (i) => (i.attribution ? `${i.attribution.portfolio_id} · ${i.attribution.strategy_version_id.slice(0, 12)}` : t(i.unattributed_reason ?? "unattributed")) },
        ]} />
      )}
    </Card>
  );
}

function AccountCard({ d }: { d: TerminalDetail }) {
  const t = useT();
  return (
    <Card title="Terminal account" subtitle={t("Accounts are configured and connected in one place: Settings > MT5 accounts, on this terminal's tab.")}>
      <p className="text-xs">{d.binding ? t("Bound account: {server} {login}", { server: d.binding.server, login: d.binding.login_masked ?? "" }) : t("no account bound")}</p>
      <a className="mt-2 inline-block text-xs text-ink underline" href={`/settings/mt5-accounts?terminal=${encodeURIComponent(d.terminal_id)}`}>{t("Manage the account of {terminal}", { terminal: d.terminal_id })}</a>
    </Card>
  );
}

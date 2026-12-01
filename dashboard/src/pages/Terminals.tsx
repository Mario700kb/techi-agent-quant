// MT-3: terminals and accounts in one place. Read only: identity, health, binding history, assignments, positions,
// risk and performance where genuine data exists; anything missing is said to be missing, never shown as zero.
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { TerminalDetail } from "../api/types";
import { TerminalsCard } from "../components/Terminals";
import { useSearchParam } from "../components/factory/Tabs";
import { Badge, Card, DataTable, EmptyState, Grid, KeyValue, Notice, PageHeader, QueryView, Timestamp } from "../components/ui";
import { DASH, formatNumber, formatPercent } from "../lib/format";
import { T, useT } from "../lib/i18n";

export function TerminalsPage() {
  const t = useT();
  const [selected, setSelected] = useSearchParam("terminal");
  const list = useQuery({ queryKey: ["terminals"], queryFn: api.terminals });
  return (
    <>
      <PageHeader title="Terminals and accounts" description="Every MT5 terminal, its bound account and what it holds. Read only: nothing here routes, places or closes an order." />
      <div className="space-y-4">
        <Notice tone="info" title="Explicit routing, fail closed">
          <T>A terminal is used only with a recorded account binding and a verified live DEMO identity. REAL is never activated.</T>
        </Notice>
        <TerminalsCard />
        <QueryView query={list}>{(data) => (
          <div className="flex flex-wrap gap-2">
            {data.terminals.map((x) => (
              <button key={x.terminal_id} type="button" onClick={() => setSelected(x.terminal_id)}
                className={selected === x.terminal_id ? "rounded-md border border-sky-500 px-3 py-1 text-xs" : "rounded-md border border-line px-3 py-1 text-xs"}>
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
    </>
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

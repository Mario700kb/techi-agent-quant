import { Lock } from "lucide-react";
import { useRisk } from "../api/hooks";
import type { RiskOverview } from "../api/types";
import {
  Badge,
  Card,
  DataTable,
  EmptyState,
  Grid,
  KeyValue,
  LimitGauge,
  Money,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  Stat,
  StatusPill,
  Timeline,
  Timestamp,
} from "../components/ui";
import { DASH, formatNumber, formatPercent, titleCase } from "../lib/format";

export function RiskPage() {
  const query = useRisk();
  return (
    <>
      <PageHeader
        title="Risk Center"
        description="Configured limits, the hard caps in code, live exposure, risk decisions and every safety refusal. Monitoring only: there is no control here that enables trading."
      />
      <QueryView query={query}>{(data) => <RiskBody data={data} />}</QueryView>
    </>
  );
}

function fraction(value: unknown): string {
  return typeof value === "number" ? formatPercent(value, 2) : DASH;
}

function LimitTable({ title, values }: { title: string; values: Record<string, unknown> | undefined }) {
  const entries = Object.entries(values ?? {}).filter(([, v]) => typeof v !== "object" || v === null);
  return (
    <Card title={title}>
      {entries.length ? (
        <KeyValue
          items={entries.map(([key, value]) => [
            titleCase(key),
            <span key={key} className="num">
              {value === null ? "not set" : typeof value === "number" ? (value < 1 && value > 0 ? fraction(value) : formatNumber(value, value % 1 ? 2 : 0)) : String(value)}
            </span>,
          ])}
        />
      ) : (
        <p className="text-sm text-ink-3">Not available.</p>
      )}
    </Card>
  );
}

function RiskStatusCard({ data }: { data: RiskOverview }) {
  const live = data.live_daily;
  const limit = live?.daily_loss_limit ?? (data.limits?.daily_level?.daily_loss_limit as number | undefined) ?? null;
  const loss = live?.pnl_today_fraction !== null && live?.pnl_today_fraction !== undefined ? Math.max(0, -live.pnl_today_fraction) : null;
  const maxDd = (data.limits?.account_level?.max_drawdown as number | undefined) ?? null;
  const dd = typeof data.account_state?.drawdown_from_initial === "number" ? (data.account_state.drawdown_from_initial as number) : null;
  const maxPos = data.exposure.max_concurrent_positions ?? (data.limits?.account_level?.max_concurrent_positions as number | undefined) ?? null;
  const open = data.exposure.available ? data.exposure.open_positions ?? 0 : null;
  return (
    <Card title="Risk status" subtitle="Usage of the configured limits; unknown is shown as unknown">
      <div className="space-y-4">
        <LimitGauge
          label="Daily loss"
          used={loss !== null && limit ? loss / limit : null}
          limitLabel={limit ? `${formatPercent(limit, 1)} limit` : "no limit set"}
          detail={live ? <span className="inline-flex flex-wrap items-center gap-1">P&L today <Money value={live.pnl_today} origin={live.origin} signed /> · {live.trades_today} closed trade(s)</span> : "No DEMO deal history (gateway not connected): the daily-loss check fails closed."}
        />
        <LimitGauge
          label="Drawdown from initial balance"
          used={dd !== null && maxDd ? dd / maxDd : null}
          limitLabel={maxDd ? `${formatPercent(maxDd, 0)} hard stop` : "not set"}
          detail={data.account_state ? `from ${String(data.account_state.source)}` : "No account state recorded yet."}
        />
        <LimitGauge
          label="Open positions"
          used={open !== null && maxPos ? open / maxPos : null}
          limitLabel={maxPos ? `max ${maxPos}` : "no maximum set"}
          detail={open === null ? "Positions unknown (not shown as zero)." : `${open} open (${data.exposure.origin.toUpperCase()})`}
        />
      </div>
    </Card>
  );
}

function ReasonBars({ reasons }: { reasons: Record<string, number> }) {
  const entries = Object.entries(reasons);
  if (!entries.length) return <EmptyState compact title="No risk rejections in the last 7 days" />;
  const max = Math.max(...entries.map(([, n]) => n));
  return (
    <ul className="space-y-2" aria-label="Rejection reasons">
      {entries.map(([reason, count]) => (
        <li key={reason} className="text-xs">
          <div className="flex justify-between gap-2"><span className="text-ink-2 [overflow-wrap:anywhere]">{titleCase(reason)}</span><span className="num text-ink-3">{count}</span></div>
          <div className="mt-1 h-1.5 rounded-full bg-surface-2"><div className="h-full rounded-full bg-rose-500/80" style={{ width: `${(count / max) * 100}%` }} /></div>
        </li>
      ))}
    </ul>
  );
}

function RiskBody({ data }: { data: RiskOverview }) {
  const exec = data.execution;
  const ks = data.kill_switch;
  return (
    <div className="space-y-4">
      {data.config_error && <Notice tone="bad" title="Configuration is invalid">{data.config_error}. Run <code>uv run maq config validate</code>.</Notice>}
      <Grid className="md:grid-cols-2 xl:grid-cols-4">
        <Card title="Execution authorization" actions={<Lock className="size-4 text-rose-500" aria-hidden />}>
          <Stat label="Broker writes" value={<Badge tone="bad">DISABLED</Badge>} hint={`${exec.phase} · mode ${exec.mode}`} />
          <ul className="mt-3 space-y-1 text-xs text-ink-2">
            {exec.rules.map((rule) => <li key={rule}>• {rule}</li>)}
          </ul>
        </Card>
        <Card title="Kill switch">
          <Stat label="State" value={<StatusPill state={ks.engaged ? "halted" : "ok"} label={ks.engaged ? `Engaged (${ks.mode})` : "Released"} />} hint={ks.engaged ? ks.reason : `file ${ks.file}`} />
          {ks.engaged && <div className="mt-2 text-xs text-ink-3">by {ks.engaged_by} · <Timestamp iso={ks.engaged_at} /></div>}
          <p className="mt-3 text-xs text-ink-3">Operated from the command line only: <code>uv run maq kill-switch engage|release|status</code>.</p>
        </Card>
        <Card title="Risk enforcement">
          <Stat label="Guards" value={<StatusPill state={data.enforcement_enabled === null ? "unknown" : data.enforcement_enabled ? "enforced" : "enforcement_off"} />} hint="risk_config.yaml · enforcement.enabled" />
          <div className="mt-3 grid grid-cols-3 gap-2 text-center">
            <Stat label="Approved" value={data.decisions_today.approved} />
            <Stat label="Rejected" value={data.decisions_today.rejected} />
            <Stat label="Hold" value={data.decisions_today.not_applicable} />
          </div>
          <p className="mt-2 text-[11px] text-ink-3">Risk decisions today (UTC).</p>
        </Card>
        <Card title="Safety violations">
          <div className="space-y-4">
            <Stat label="Refused executions" value={data.refused_executions} hint="recorded in cycle files" />
            <Stat label="Safety events" value={data.safety_events.length} hint="refusals, non-demo accounts, kill switch" />
          </div>
        </Card>
      </Grid>

      <Grid className="lg:grid-cols-3">
        <RiskStatusCard data={data} />
        <Card title="Rejection reasons" subtitle="Why the risk layer turned BUY/SELL into HOLD (last 7 days)">
          <ReasonBars reasons={data.rejection_reasons} />
        </Card>
        <Card title="Safety timeline" subtitle="Refusals, non-DEMO accounts, kill switch">
          <Timeline
            items={data.safety_events.slice(0, 8).map((e) => ({
              id: e.id,
              ts: e.ts,
              tone: e.severity === "critical" || e.severity === "error" ? "bad" : e.severity === "warning" ? "warn" : "info",
              title: e.message,
              detail: e.category,
            }))}
            empty={<EmptyState compact title="No safety events">No refusals, non-DEMO accounts or kill-switch changes recorded.</EmptyState>}
          />
        </Card>
      </Grid>

      <Grid className="lg:grid-cols-3">
        <Card title="Current exposure" actions={<OriginBadge origin={data.exposure.origin} />}>
          {data.exposure.available ? (
            <KeyValue
              items={[
                ["Open positions", data.exposure.open_positions ?? 0],
                ["Max concurrent (config)", data.exposure.max_concurrent_positions ?? "not set"],
                ...Object.entries(data.exposure.net_lots_by_symbol ?? {}).map(([symbol, lots]) => [symbol, <span key={symbol} className="num">{formatNumber(lots, 2)} lots</span>] as [string, React.ReactNode]),
              ]}
            />
          ) : (
            <EmptyState title="Exposure unknown">{data.exposure.detail} — unknown is never shown as zero.</EmptyState>
          )}
        </Card>
        <Card title="Daily loss status" subtitle={data.daily ? `from ${String(data.daily.source)}` : undefined}>
          {data.daily ? (
            <KeyValue
              items={[
                ["Date (UTC)", String(data.daily.date ?? DASH)],
                ["Trades today", String(data.daily.trades_today ?? DASH)],
                ["P&L today", <span key="p" className="num">{formatNumber(data.daily.pnl_today as number, 2)}</span>],
                ["Daily loss limit", fraction(data.limits?.daily_level?.daily_loss_limit)],
              ]}
            />
          ) : (
            <EmptyState title="No daily state recorded">Written by the trading loop (logs/daily_state.json).</EmptyState>
          )}
        </Card>
        <Card title="Position sizing">
          {data.sizing ? (
            <KeyValue
              items={[
                ["Risk-based sizing", data.sizing.use_risk_sizing ? "on" : "off"],
                ["LLM volume", data.sizing.use_signal_volume ? "used (unsafe)" : "may only shrink the size"],
                ["Per-trade risk", fraction(data.sizing.per_trade_risk)],
                ["Rule", <span key="r" className="text-xs text-ink-2">{String(data.sizing.rule)}</span>],
              ]}
            />
          ) : (
            <p className="text-sm text-ink-3">Not available.</p>
          )}
        </Card>
      </Grid>

      <Grid className="md:grid-cols-2 xl:grid-cols-4">
        <LimitTable title="Trade level" values={data.limits?.trade_level} />
        <LimitTable title="Daily level" values={data.limits?.daily_level} />
        <LimitTable title="Account level" values={data.limits?.account_level} />
        <Card title="Hard limits (code)" subtitle="Config may only tighten these">
          <KeyValue items={Object.entries(data.hard_limits).map(([k, v]) => [titleCase(k), <span key={k} className="num">{formatPercent(v, 0)}</span>])} />
        </Card>
      </Grid>

      <Grid>
        <Card title="Recent risk decisions" padded={false}>
          <DataTable
            rows={data.recent_decisions}
            rowKey={(r) => r.id}
            dense
            empty={<EmptyState title="No risk decisions recorded" />}
            columns={[
              { key: "when", header: "Time", cell: (r) => <Timestamp iso={r.created_at} /> },
              { key: "instrument", header: "Instrument", cell: (r) => r.instrument },
              { key: "outcome", header: "Decision", cell: (r) => <StatusPill state={r.outcome} /> },
              { key: "notes", header: "Notes", wrap: true, cell: (r) => <span className="text-xs">{r.notes?.notes?.join(", ") || DASH}</span> },
            ]}
          />
        </Card>
      </Grid>
    </div>
  );
}

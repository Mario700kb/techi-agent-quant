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
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  Stat,
  StatusPill,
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

      <Grid className="lg:grid-cols-2">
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
              { key: "notes", header: "Notes", cell: (r) => <span className="text-xs">{r.notes?.notes?.join(", ") || DASH}</span> },
            ]}
          />
        </Card>
        <Card title="Safety and kill-switch events" padded={false}>
          <DataTable
            rows={data.safety_events}
            rowKey={(e) => String(e.id)}
            dense
            empty={<EmptyState title="No safety events">No refusals, non-demo accounts or kill-switch changes recorded.</EmptyState>}
            columns={[
              { key: "when", header: "Time", cell: (e) => <Timestamp iso={e.ts} /> },
              { key: "severity", header: "Severity", cell: (e) => <StatusPill state={e.severity} /> },
              { key: "message", header: "Message", cell: (e) => <span className="block max-w-[48ch] truncate text-xs" title={e.message}>{e.message}</span> },
            ]}
          />
        </Card>
      </Grid>
    </div>
  );
}

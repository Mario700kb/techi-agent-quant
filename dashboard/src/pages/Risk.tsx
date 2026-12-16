import { T, TN, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { Lock } from "lucide-react";
import { useRisk, useSignalPaper } from "../api/hooks";
import { Meter, Ribbon } from "../components/kit";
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
              {value === null ? <T>not set</T> : typeof value === "number" ? (value < 1 && value > 0 ? fraction(value) : formatNumber(value, value % 1 ? 2 : 0)) : String(value)}
            </span>,
          ])}
        />
      ) : (
        <p className="text-sm text-ink-3"><T>Not available.</T></p>
      )}
    </Card>
  );
}

function RiskStatusCard({ data }: { data: RiskOverview }) {
  const t = useT();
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
          limitLabel={limit ? t("{p} limit", { p: formatPercent(limit, 1) }) : "no limit set"}
          detail={live ? <span className="inline-flex flex-wrap items-center gap-1"><T>P&L today</T> <Money value={live.pnl_today} origin={live.origin} signed /> · {t("{n} closed trade(s)", { n: live.trades_today })}</span> : t("No DEMO deal history (gateway not connected): the daily-loss check fails closed.")}
        />
        <LimitGauge
          label="Drawdown from initial balance"
          used={dd !== null && maxDd ? dd / maxDd : null}
          limitLabel={maxDd ? t("{p} hard stop", { p: formatPercent(maxDd, 0) }) : "not set"}
          detail={data.account_state ? t("from {source}", { source: String(data.account_state.source) }) : t("No account state recorded yet.")}
        />
        <LimitGauge
          label="Open positions"
          used={open !== null && maxPos ? open / maxPos : null}
          limitLabel={maxPos ? t("max {n}", { n: maxPos }) : "no maximum set"}
          detail={open === null ? t("Positions unknown (not shown as zero).") : t("{n} open ({origin})", { n: open, origin: data.exposure.origin.toUpperCase() })}
        />
      </div>
    </Card>
  );
}

function ReasonBars({ reasons }: { reasons: Record<string, number> }) {
  const t = useT();
  const entries = Object.entries(reasons);
  if (!entries.length) return <EmptyState compact title="No risk rejections in the last 7 days" />;
  const max = Math.max(...entries.map(([, n]) => n));
  return (
    <ul className="space-y-2" aria-label={t("Rejection reasons")}>
      {entries.map(([reason, count]) => (
        <li key={reason} className="text-xs">
          <div className="flex justify-between gap-2"><span className="text-ink-2 [overflow-wrap:anywhere]"><T>{titleCase(reason)}</T></span><span className="num text-ink-3">{count}</span></div>
          <div className="mt-1 h-1.5 rounded-full bg-surface-2"><div className="h-full rounded-full bg-rose-500/80" style={{ width: `${(count / max) * 100}%` }} /></div>
        </li>
      ))}
    </ul>
  );
}

function PaperLedgerCard({ data }: { data: RiskOverview }) {
  const paper = useSignalPaper();
  const r = paper.data?.risk;
  const lim = data.limits;
  const num = (v: unknown) => (typeof v === "number" ? v : null);
  const pct = (v: number) => `${(v * 100).toFixed(2)}%`;
  return (
    <Card title="PAPER ledger" subtitle="What the risk guards decide on (F17-B1) · resets 00:00 UTC" actions={<OriginBadge origin="paper" />}>
      {r ? (
        <div>
          <Meter label="PAPER daily loss" used={Math.max(0, -(r.pnl_today_fraction ?? 0))} limit={num(lim?.daily_level?.daily_loss_limit)} format={pct} />
          <Meter label="PAPER trades today" used={r.trades_today} limit={num(lim?.daily_level?.max_daily_trades)} format={(v) => String(Math.round(v))} />
          <Meter label="PAPER open positions" used={r.open_positions} limit={num(lim?.account_level?.max_concurrent_positions)} format={(v) => String(Math.round(v))} />
          <Meter label="PAPER open risk at stops" used={r.open_risk_fraction} limit={num(lim?.account_level?.max_open_risk)} format={pct} />
          <Meter label="PAPER drawdown" used={r.drawdown} limit={num(lim?.account_level?.max_drawdown)} format={pct} note="hard stop" />
        </div>
      ) : (
        <EmptyState compact title="PAPER ledger unavailable" />
      )}
    </Card>
  );
}

function ThrottleCard({ data }: { data: RiskOverview }) {
  const t = useT();
  const throttle = (data.limits?.account_level?.drawdown_throttle ?? {}) as Record<string, number>;
  const paper = useSignalPaper();
  const dd = paper.data?.risk?.drawdown ?? null;
  const steps = Object.entries(throttle).map(([k, v]) => [Number(k), v] as const).sort((a, b) => a[0] - b[0]);
  const maxDd = typeof data.limits?.account_level?.max_drawdown === "number" ? (data.limits.account_level.max_drawdown as number) : null;
  const rows: Array<[string, string, boolean]> = [];
  let from = 0;
  let mult = 1;
  for (const [at, m] of steps) {
    rows.push([`${Math.round(from * 100)} – ${Math.round(at * 100)}%`, `${mult.toFixed(2)}×`, dd !== null && dd >= from && dd < at]);
    from = at;
    mult = m;
  }
  if (steps.length) rows.push([`${Math.round(from * 100)}%${maxDd ? ` – ${Math.round(maxDd * 100)}%` : "+"}`, `${mult.toFixed(2)}×`, dd !== null && dd >= from && (maxDd === null || dd < maxDd)]);
  if (maxDd !== null) rows.push([`≥ ${Math.round(maxDd * 100)}%`, t("halt"), dd !== null && dd >= maxDd]);
  return (
    <Card title="Drawdown throttle" subtitle="Position size multiplier by drawdown from the peak">
      {rows.length ? (
        <ul className="divide-y divide-line text-sm">
          {rows.map(([band, m, current]) => (
            <li key={band} className="flex items-center justify-between gap-2 py-2">
              <span className={current ? "text-ink" : "text-ink-3"}>{band}</span>
              <span className="flex items-center gap-2"><span className="num">{m}</span>{current && <StatusPill state="ok" label="Current" />}</span>
            </li>
          ))}
        </ul>
      ) : <p className="text-sm text-ink-3"><T>No throttle configured.</T></p>}
    </Card>
  );
}

function RiskBody({ data }: { data: RiskOverview }) {
  const st = useServerText();
  const t = useT();
  const exec = data.execution;
  const ks = data.kill_switch;
  return (
    <div className="space-y-4">
      {data.config_error && <Notice tone="bad" title="Configuration is invalid"><TN text="{error}. Run {cmd}." nodes={{ error: data.config_error, cmd: <code>uv run maq config validate</code> }} /></Notice>}
      <Ribbon label="Risk state" items={[
        { label: "Risk enforcement", value: <StatusPill state={data.enforcement_enabled === null ? "unknown" : data.enforcement_enabled ? "enforced" : "enforcement_off"} />, hint: "risk_config.yaml · enforcement.enabled" },
        { label: "Kill switch", value: <StatusPill state={ks.engaged ? "halted" : "ok"} label={ks.engaged ? t("Engaged ({mode})", { mode: String(ks.mode) }) : "Released"} />, hint: ks.engaged ? ks.reason : "operated from the host CLI only" },
        { label: "Broker writes", value: <Badge tone="bad"><Lock className="size-3" aria-hidden /><T>DISABLED@writes</T></Badge>, hint: `${exec.phase} · ${t("mode")} ${exec.mode}` },
        { label: "Decisions today (UTC)", value: <span className="text-sm text-ink"><b className="text-emerald-400">{data.decisions_today.approved}</b> {t("pre-approved")} · <b className="text-rose-400">{data.decisions_today.rejected}</b> {t("rejected")} · {data.decisions_today.not_applicable} HOLD</span>, hint: t("{r} refused execution(s) · {s} safety event(s)", { r: data.refused_executions, s: data.safety_events.length }) },
      ]} />

      <Grid className="lg:grid-cols-3">
        <RiskStatusCard data={data} />
        <PaperLedgerCard data={data} />
        <LimitTable title="Trade level" values={data.limits?.trade_level} />
      </Grid>

      <Grid className="lg:grid-cols-12">
        <Card className="lg:col-span-5" title="Rejection reasons" subtitle="Why the risk layer turned BUY/SELL into HOLD (last 7 days)">
          <ReasonBars reasons={data.rejection_reasons} />
        </Card>
        <div className="lg:col-span-3"><ThrottleCard data={data} /></div>
        <Card className="lg:col-span-4" title="Safety timeline" subtitle="Refusals, non-DEMO accounts, kill switch">
          <Timeline
            items={data.safety_events.slice(0, 8).map((e) => ({
              id: e.id,
              ts: e.ts,
              tone: e.severity === "critical" || e.severity === "error" ? "bad" : e.severity === "warning" ? "warn" : "info",
              title: st(e.message),
              detail: e.category,
            }))}
            empty={<EmptyState compact title="No safety events"><T>No refusals, non-DEMO accounts or kill-switch changes recorded.</T></EmptyState>}
          />
        </Card>
      </Grid>

      <Card title="Recent risk decisions" padded={false}>
        <DataTable
          rows={data.recent_decisions}
          rowKey={(r) => r.id}
          dense
          empty={<EmptyState title="No risk decisions recorded" />}
          columns={[
            { key: "when", header: "Time", cell: (r) => <Timestamp iso={r.created_at} /> },
            { key: "instrument", header: "Instrument", cell: (r) => <span className="font-semibold text-ink">{r.instrument}</span> },
            { key: "outcome", header: "Decision", cell: (r) => <StatusPill state={r.outcome} /> },
            { key: "notes", header: "Notes", wrap: true, cell: (r) => <span className="text-xs">{r.notes?.notes?.join(", ") || DASH}</span> },
          ]}
        />
      </Card>

      <Grid className="lg:grid-cols-3">
        <Card title="Current exposure" subtitle="MT5 DEMO account (operator trades)" actions={<OriginBadge origin={data.exposure.origin} />}>
          {data.exposure.available ? (
            <KeyValue
              items={[
                ["Open positions", data.exposure.open_positions ?? 0],
                ["Max concurrent (config)", data.exposure.max_concurrent_positions ?? t("not set")],
                ...Object.entries(data.exposure.net_lots_by_symbol ?? {}).map(([symbol, lots]) => [symbol, <span key={symbol} className="num">{t("{n} lots", { n: formatNumber(lots, 2) })}</span>] as [string, React.ReactNode]),
              ]}
            />
          ) : (
            <EmptyState title="Exposure unknown"><TN text="{detail} — unknown is never shown as zero." nodes={{ detail: st(data.exposure.detail) }} /></EmptyState>
          )}
        </Card>
        <Card title="Daily loss status" subtitle={data.daily ? t("from {source}", { source: String(data.daily.source) }) : undefined}>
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
            <EmptyState title="No daily state recorded"><T>Written by the trading loop (logs/daily_state.json).</T></EmptyState>
          )}
        </Card>
        <Card title="Position sizing">
          {data.sizing ? (
            <KeyValue
              items={[
                ["Risk-based sizing", t(data.sizing.use_risk_sizing ? "on" : "off")],
                ["LLM volume", t(data.sizing.use_signal_volume ? "used (unsafe)" : "may only shrink the size")],
                ["Per-trade risk", fraction(data.sizing.per_trade_risk)],
                ["Rule", <span key="r" className="text-xs text-ink-2">{st(String(data.sizing.rule))}</span>],
              ]}
            />
          ) : (
            <p className="text-sm text-ink-3"><T>Not available.</T></p>
          )}
        </Card>
      </Grid>

      <Grid className="md:grid-cols-2 xl:grid-cols-4">
        <Card title="Execution authorization" actions={<Lock className="size-4 text-rose-500" aria-hidden />}>
          <Stat label="Broker writes" value={<Badge tone="bad"><T>DISABLED@writes</T></Badge>} hint={`${exec.phase} · ${t("mode")} ${exec.mode}`} />
          <ul className="mt-3 space-y-1 text-xs text-ink-2">
            {exec.rules.map((rule) => <li key={rule}>• {st(rule)}</li>)}
          </ul>
        </Card>
        <LimitTable title="Daily level" values={data.limits?.daily_level} />
        <LimitTable title="Account level" values={data.limits?.account_level} />
        <Card title="Hard limits (code)" subtitle="Config may only tighten these">
          <KeyValue items={Object.entries(data.hard_limits).map(([k, v]) => [titleCase(k), <span key={k} className="num">{formatPercent(v, 0)}</span>])} />
        </Card>
      </Grid>
    </div>
  );
}

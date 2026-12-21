import { T, TN, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { Lock } from "lucide-react";
import type { ReactNode } from "react";
import { useTradeChart } from "../api/charts";
import { useLiveTicks, useRisk, useSignalPaper, useStrategyRouter } from "../api/hooks";
import { useScalping } from "../api/scalping";
import { EnginePanel, EngineState } from "../components/enginePanels";
import { EquityChart } from "../components/EquityChart";
import { IntradayStops } from "../components/intradayStop";
import { Meter } from "../components/kit";
import { ScalpingStops } from "../components/scalping";
import { sourceName, useScalpingEquity } from "../components/scalpingOverview";
import { ToolTable } from "../components/ToolTable";
import type { RiskOverview } from "../api/types";
import {
  Badge,
  Card,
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
import { DASH, formatDuration, formatNumber, formatPercent, formatSigned, titleCase } from "../lib/format";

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
          <div className="mt-1 h-1.5 rounded-full bg-surface-2"><div className="h-full rounded-full bg-ink-3" style={{ width: `${(count / max) * 100}%` }} /></div>
        </li>
      ))}
    </ul>
  );
}

const num = (v: unknown) => (typeof v === "number" ? v : null);
const share = (v: number) => `${(v * 100).toFixed(2)} %`;
const whole = (v: number) => String(Math.round(v));
const usd = (v: number) => `${v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USD`;

/** What nobody can change from here: code constants and the host's kill switch. */
function SafetyStrip({ data }: { data: RiskOverview }) {
  const t = useT();
  const st = useServerText();
  const locks = useStrategyRouter().data?.locks;
  const ks = data.kill_switch;
  const items: Array<[string, ReactNode]> = [
    ["Broker writes", data.execution.broker_writes_locked ? <span key="b" className="inline-flex items-center gap-1.5"><Lock className="size-3.5 text-ink-3" aria-hidden /><T>Locked</T></span> : <T key="b">Unlocked</T>],
    ["Manual DEMO writes", locks ? t(locks.manual_demo_writes_enabled ? "On" : "Off") : DASH],
    ["Automatic DEMO writes", locks ? t(locks.auto_demo_writes_enabled ? "On" : "Off") : DASH],
    ["Kill switch", <span key="k" className={ks.engaged ? "text-rose-400" : undefined}>{ks.engaged ? t("Engaged ({mode})", { mode: String(ks.mode) }) : t("Released")} <span className="text-ink-3">· <T>host CLI only</T></span></span>],
    ["Risk enforcement", <StatusPill key="e" state={data.enforcement_enabled === null ? "unknown" : data.enforcement_enabled ? "enforced" : "enforcement_off"} />],
  ];
  return (
    <section aria-label={t("Risk state")} className="flex flex-wrap items-center gap-x-10 gap-y-3 rounded-xl border border-line bg-surface px-4 py-3">
      <div className="mr-auto">
        <h2 className="text-[15px] font-semibold text-ink"><T>Global execution safety</T></h2>
        <p className="text-xs text-ink-3"><T>Code constants, read only: nothing here can be changed from the dashboard.</T></p>
        {ks.engaged && ks.reason && <p className="mt-1 text-xs text-rose-400">{st(ks.reason)}</p>}
      </div>
      <dl className="flex flex-wrap gap-x-8 gap-y-2">
        {items.map(([label, value]) => <div key={label}><dt className="text-xs text-ink-3">{t(label)}</dt><dd className="mt-0.5 text-[13px] text-ink">{value}</dd></div>)}
      </dl>
    </section>
  );
}

function IntradayRisk({ data }: { data: RiskOverview }) {
  const t = useT();
  const paper = useSignalPaper().data;
  const status = useTradeChart("intraday", 60_000).data?.status;
  const r = paper?.risk;
  const lim = data.limits;
  const throttle = Object.entries((lim?.account_level?.drawdown_throttle ?? {}) as Record<string, number>).map(([k, v]) => [Number(k), v] as const).sort((a, b) => a[0] - b[0]);
  const lossLimit = num(lim?.daily_level?.daily_loss_limit);
  // the open stops are counted as if they were hit: what the day can cost with nothing new opened
  const worst = r && r.pnl_today_fraction !== null && r.open_risk_fraction !== null ? Math.max(0, r.open_risk_fraction - r.pnl_today_fraction) : null;
  const perSymbol = num(lim?.account_level?.max_positions_per_symbol), sameWay = num(lim?.account_level?.max_same_direction);
  const rules = [perSymbol !== null && t("at most {n} per symbol", { n: perSymbol }), sameWay !== null && t("at most {n} in the same direction", { n: sameWay })].filter(Boolean).join(" · ");
  return (
    <EnginePanel engine="intraday" id="risk-intraday" title="Intraday PAPER" subtitle={<span>{"risk_config.yaml"} · <T>PAPER ledger · resets 00:00 UTC</T></span>} state={<EngineState status={status} />}>
      {r ? (
        <div className="space-y-5">
          <Meter label="Worst-case daily loss" used={worst} limit={lossLimit} format={share}
            detail={t("realized {pnl} · open risk at stops {risk} · against the balance at the start of the day", { pnl: `${formatSigned(r.pnl_today)} USD`, risk: usd(r.open_risk) })} />
          <Meter label="PAPER daily loss" used={Math.max(0, -(r.pnl_today_fraction ?? 0))} limit={lossLimit} format={share} />
          <Meter label="PAPER open risk at stops" used={r.open_risk_fraction} limit={num(lim?.account_level?.max_open_risk)} format={share} />
          <Meter label="PAPER open positions" used={r.open_positions} limit={num(lim?.account_level?.max_concurrent_positions)} format={whole} detail={rules || undefined} />
          <Meter label="PAPER drawdown" used={r.drawdown} limit={num(lim?.account_level?.max_drawdown)} format={share} note="hard stop"
            detail={throttle.length ? t("Smaller positions at {steps}", { steps: throttle.map(([at, m]) => `${Math.round(at * 100)} % (×${m.toFixed(2)})`).join(", ") }) : undefined} />
          <p className="flex justify-between gap-3 text-[13px]"><span className="text-ink-3"><T>Daily trade quota</T></span><span className="num text-ink">{num(lim?.daily_level?.max_daily_trades) ?? t("none")} <span className="text-ink-3">· {t("{n} today", { n: r.trades_today })}</span></span></p>
          {(paper?.equity_curve?.length ?? 0) >= 2 && <EquityChart points={paper!.equity_curve!} marks={paper!.equity_marks ?? []} baseline={paper!.initial_balance} height={150} />}
        </div>
      ) : <EmptyState compact title="PAPER ledger unavailable" />}
      <div className="border-t border-line pt-4"><IntradayStops everyMs={15_000} /></div>
    </EnginePanel>
  );
}

function ScalpingRisk() {
  const t = useT();
  const query = useScalping(15_000);
  const view = query.data;
  const { points, marks } = useScalpingEquity(view);
  const r = view?.risk;
  const c = view?.experiment?.config ?? view?.config.values;
  const known = view?.account.balance != null;
  const open = r && r.open_risk !== null ? r.open_risk + (r.reserved_risk ?? 0) : null;
  return (
    <EnginePanel engine="scalping" id="risk-scalping" title="Scalping Experimental PAPER" subtitle={<T>Experiment configuration, fixed while it runs</T>} state={view && <EngineState status={view.status} />}>
      {view && r ? (
        <div className="space-y-5">
          <Meter label="Daily drawdown" used={known ? r.day_loss : null} limit={r.day_limit} format={usd}
            detail={r.breaker_at ? <span className="text-rose-400">{t("Daily loss breaker tripped")} · <Timestamp iso={r.breaker_at} /></span> : r.day_baseline !== null ? t("from {base} at the start of the day; gains without evidence are left out", { base: usd(r.day_baseline) }) : undefined} />
          <Meter label="Open and reserved risk" used={known ? open : null} limit={r.aggregate_limit} format={usd} />
          <Meter label="Scalping open positions" used={known ? r.positions : null} limit={r.max_positions} format={whole} />
          <KeyValue items={[
            ["Risk per position", c?.risk_per_position !== undefined ? share(c.risk_per_position) : DASH],
            ["Maximum holding time", c?.max_holding_seconds !== undefined ? formatDuration(c.max_holding_seconds) : DASH],
            ["Daily trade quota", t("none")],
            ["Balance", <Money key="b" value={view.account.balance} origin="paper" />],
          ]} />
          {points.length >= 2 && <EquityChart points={points} marks={marks} baseline={view.account.initial_balance} height={150} />}
        </div>
      ) : <EmptyState compact title={query.isError ? "The scalping account could not be read." : "Loading the scalping account"} />}
      {view && <div className="flex justify-end border-t border-line pt-4"><ScalpingStops view={view} /></div>}
    </EnginePanel>
  );
}

interface Exposed { key: string; book: "intraday" | "scalping"; side: string; lots: number | null; loss: number | null; source: string }
/** Every open PAPER position with its own ledger and price source: the ledgers are never added up. */
function ExposureCard({ className }: { className?: string }) {
  const t = useT();
  const intraday = useSignalPaper().data;
  const scalping = useScalping(15_000).data;
  const source = useLiveTicks(60_000).data?.source;
  const rows: Exposed[] = [
    ...(intraday?.open ?? []).map((p): Exposed => ({ key: p.id, book: "intraday", side: `${p.side} ${p.instrument}`, lots: p.volume, loss: p.risk_money, source: sourceName(source) ?? DASH })),
    ...(scalping?.active ?? []).filter((p) => p.status === "open").map((p): Exposed => ({ key: p.id, book: "scalping", side: `${p.side} XAUUSD`, lots: p.volume, loss: p.risk_money, source: sourceName(scalping?.quote.source) ?? DASH })),
  ];
  const name = { intraday: "Intraday PAPER", scalping: "Scalping Experimental PAPER" };
  return (
    <Card title="Open exposure" subtitle="Open PAPER positions by ledger, each with its price source; the ledgers are never added up" padded={false} className={className}>
      <ToolTable id="risk-exposure" rows={rows} rowKey={(r) => r.key} empty={<EmptyState compact title="No open PAPER position" />}
        chips={[{ id: "all", label: "All ledgers", match: () => true }, { id: "intraday", label: "Intraday", match: (r) => r.book === "intraday" }, { id: "scalping", label: "Scalping", match: (r) => r.book === "scalping" }]}
        columns={[
          { key: "book", header: "Ledger", cell: (r) => <span className="text-ink">{t(name[r.book])}</span> },
          { key: "side", header: "Side", cell: (r) => r.side },
          { key: "lots", header: "Lots", align: "right", cell: (r) => <span className="num">{formatNumber(r.lots, 2)}</span> },
          { key: "loss", header: "Loss at the stop, USD", align: "right", cell: (r) => <span className="num">{formatNumber(r.loss, 2)}</span> },
          { key: "source", header: "Price source", hideBelow: "sm", cell: (r) => r.source },
        ]} />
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
  return (
    <div className="space-y-4">
      {data.config_error && <Notice tone="bad" title="Configuration is invalid"><TN text="{error}. Run {cmd}." nodes={{ error: data.config_error, cmd: <code>uv run maq config validate</code> }} /></Notice>}
      <SafetyStrip data={data} />
      <div className="grid gap-4 xl:grid-cols-2">
        <IntradayRisk data={data} />
        <ScalpingRisk />
      </div>
      <div className="grid gap-4 xl:grid-cols-12">
        <ExposureCard className="xl:col-span-8" />
        <Card className="xl:col-span-4" title="DEMO monitoring" subtitle="MT5 DEMO account (operator trades), monitored and never traded from here" actions={<OriginBadge origin={data.exposure.origin} />}>
          {data.exposure.available ? (
            <KeyValue items={[
              ["Open positions", data.exposure.open_positions ?? 0],
              ["Max concurrent (config)", data.exposure.max_concurrent_positions ?? t("not set")],
              ...Object.entries(data.exposure.net_lots_by_symbol ?? {}).map(([symbol, lots]) => [symbol, <span key={symbol} className="num">{t("{n} lots", { n: formatNumber(lots, 2) })}</span>] as [string, ReactNode]),
            ]} />
          ) : <EmptyState compact title="Exposure unknown"><TN text="{detail} — unknown is never shown as zero." nodes={{ detail: st(data.exposure.detail) }} /></EmptyState>}
        </Card>
      </div>

      <Grid className="lg:grid-cols-12">
        <Card className="lg:col-span-5" title="Rejection reasons" subtitle="Why the risk layer turned BUY/SELL into HOLD (last 7 days)">
          <p className="mb-3 text-[13px] text-ink-2"><b className="num text-ink">{data.decisions_today.approved}</b> {t("pre-approved")} · <b className="num text-ink">{data.decisions_today.rejected}</b> {t("rejected")} · <b className="num text-ink">{data.decisions_today.not_applicable}</b> HOLD <span className="text-ink-3">· {t("today, UTC")} · {t("{r} refused execution(s) · {s} safety event(s)", { r: data.refused_executions, s: data.safety_events.length })}</span></p>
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
        <ToolTable id="risk-decisions" rows={data.recent_decisions} rowKey={(r) => r.id} pageSize={10} empty={<EmptyState title="No risk decisions recorded" />}
          search={(r) => `${r.instrument} ${r.outcome} ${r.notes?.notes?.join(" ") ?? ""}`}
          chips={[{ id: "all", label: "All", match: () => true }, { id: "rejected", label: "Rejected", match: (r) => r.outcome === "rejected" }, { id: "approved", label: "Pre-approved", match: (r) => r.outcome === "approved" }]}
          columns={[
            { key: "when", header: "Time", cell: (r) => <Timestamp iso={r.created_at} /> },
            { key: "instrument", header: "Instrument", cell: (r) => <span className="font-medium text-ink">{r.instrument}</span> },
            { key: "outcome", header: "Decision", cell: (r) => <StatusPill state={r.outcome} /> },
            { key: "notes", header: "Notes", wrap: true, cell: (r) => <span className="text-xs">{r.notes?.notes?.join(", ") || DASH}</span> },
          ]} />
      </Card>

      <Grid className="lg:grid-cols-3">
        <RiskStatusCard data={data} />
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

      <Grid className="md:grid-cols-2 xl:grid-cols-5">
        <Card title="Execution authorization" actions={<Lock className="size-4 text-ink-3" aria-hidden />}>
          <Stat label="Broker writes" value={<Badge tone="neutral"><T>DISABLED@writes</T></Badge>} hint={`${exec.phase} · ${t("mode")} ${exec.mode}`} />
          <ul className="mt-3 space-y-1 text-xs text-ink-2">
            {exec.rules.map((rule) => <li key={rule}>• {st(rule)}</li>)}
          </ul>
        </Card>
        <LimitTable title="Trade level" values={data.limits?.trade_level} />
        <LimitTable title="Daily level" values={data.limits?.daily_level} />
        <LimitTable title="Account level" values={data.limits?.account_level} />
        <Card title="Hard limits (code)" subtitle="Config may only tighten these">
          <KeyValue items={Object.entries(data.hard_limits).map(([k, v]) => [titleCase(k), <span key={k} className="num">{formatPercent(v, 0)}</span>])} />
        </Card>
      </Grid>
    </div>
  );
}

import { PaperStatus, RISK_STEP } from "../components/paperExecution";
import { Lock, Play } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { blocksProgress, useOperatorActions } from "./Actions";
import { useAnalysisConfig, useAnalysisRequests, useEvents, useLiveTick, useLiveTicks, useMarket, useOverview, useRisk, useSignalPaper, useSignals } from "../api/hooks";
import { isActive } from "../components/Analysis";
import { T, TN, useT, useTr } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { managementNote } from "../api/types";
import type { EventView, LiveTicksView, Overview, SignalPaperView } from "../api/types";
import { CandleLegend } from "../components/CandleChart";
import { EquityChart } from "../components/EquityChart";
import { LineChart } from "../components/LineChart";
import { EngineHeading, ScalpingCards, ScalpingKpis, sourceName } from "../components/scalpingOverview";
import { ConsensusHeatmap, InstrumentChart, SemiGauge, tickIsFresh } from "../components/market";
import {
  ActionBadge,
  Badge,
  Card,
  ConfidenceBar,
  cx,
  DataTable,
  EmptyState,
  Freshness,
  FreshnessBadge,
  KeyValue,
  Money,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  SimulatedBadge,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { formatDuration, formatPercent, formatPrice, titleCase } from "../lib/format";

const money = (v: number, signed = false) =>
  `${signed && v > 0 ? "+" : v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const pct = (v: number, d = 1) => `${(v * 100).toFixed(d)}%`;

export function OverviewPage() {
  const query = useOverview();
  return (
    <>
      <PageHeader
        title="Overview"
        description="Paper results, AI decisions, markets and risk at a glance. Monitoring only: nothing on this dashboard can send an order."
        actions={
          <Link to="/agents" className="inline-flex min-h-9 items-center gap-1.5 rounded-md bg-sky-600 px-3 text-xs font-medium text-white hover:bg-sky-500">
            <Play className="size-3.5" aria-hidden /> <T>New analysis</T>
          </Link>
        }
      />
      <QueryView query={query}>{(data) => <OverviewBody data={data} />}</QueryView>
    </>
  );
}

/** Unrealized P&L of an open PAPER position at the live quote, from its recorded sizing; null when unknown. */
function liveProfit(p: SignalPaperView["open"][number], ticks: LiveTicksView | undefined): number | null {
  const t = ticks?.ticks.find((x) => x.instrument === p.instrument && x.available);
  const size = p.sizing;
  if (!t || t.bid === null || t.ask === null || !size?.tick_size || !size.tick_value_used) return null;
  const close = p.side === "BUY" ? t.bid : t.ask;
  const dir = p.side === "BUY" ? 1 : -1;
  return (dir * (close - p.entry_price) / size.tick_size) * size.tick_value_used * p.volume;
}

function paperStats(sp: SignalPaperView | undefined, ticks?: LiveTicksView) {
  if (!sp) return null;
  const has = sp.closed_trades > 0 || sp.open.length > 0;
  const openPnl = sp.open.reduce((s, p) => s + (liveProfit(p, ticks) ?? p.profit ?? 0), 0);
  let curve = sp.equity_curve ?? [];
  const live = sp.open.length > 0 && sp.open.some((p) => liveProfit(p, ticks) !== null);
  if (live) curve = [...curve, { ts: new Date().toISOString(), balance: sp.balance, equity: sp.balance + openPnl }];
  const equity = live ? sp.balance + openPnl : curve.length ? curve[curve.length - 1]!.equity : sp.balance + openPnl;
  return { has, openPnl, equity, curve, live };
}

/** F4: what waits for the operator, from GET /operator/actions (never the full /research/campaigns list). */
export function ResearchActions() {
  const t = useT();
  const st = useServerText();
  const q = useOperatorActions();
  const open = (q.data?.actions ?? []).filter(blocksProgress); // never blocked or optional (info) entries
  if (open.length === 0) return null;
  return (
    <Notice tone={open.some((a) => a.severity === "critical") ? "bad" : "warn"} title={t("Needs your action")}>
      <ul className="space-y-1" data-testid="overview-actions">
        {open.slice(0, 5).map((a) => (
          <li key={a.id}><Link className="underline" to={a.link}>{st(a.title, a.title_msg)}</Link></li>
        ))}
      </ul>
      <Link className="mt-1 inline-block font-medium underline" to="/actions">{t("All operator actions ({n})", { n: q.data?.count ?? open.length })}</Link>
    </Notice>
  );
}

function OverviewBody({ data }: { data: Overview }) {
  const st = useServerText();
  const signalPaper = useSignalPaper();
  const market = useMarket();
  const risk = useRisk();
  const sp = signalPaper.data;
  const liveTicks = useLiveTicks();
  const stats = paperStats(sp, liveTicks.data);
  const account = data.broker.account;
  const instruments = (market.data?.instruments ?? []).filter((q) => q.freshness !== "unavailable" || q.broker_symbol);
  const [selected, setSelected] = useState<string | null>(null);
  // The main chart reads MT5 DEMO bars: the latest signal is its default only when it is an MT5
  // instrument (a Binance signal such as ETHUSDT is shown in the Trading terminal → Binance view).
  const latest = data.latest_signal?.instrument;
  const latestMt5 = latest && market.data?.instruments.some((q) => q.instrument === latest) ? latest : undefined;
  const symbol = selected ?? latestMt5 ?? instruments[0]?.instrument ?? market.data?.instruments[0]?.instrument ?? null;
  const limits = risk.data?.limits;
  const maxOpenRisk = Number(limits?.account_level?.max_open_risk ?? NaN);
  const dailyLoss = Number(limits?.daily_level?.daily_loss_limit ?? NaN);
  const maxTrades = Number(limits?.daily_level?.max_daily_trades ?? NaN);
  const maxPositions = Number(limits?.account_level?.max_concurrent_positions ?? NaN);
  const r = sp?.risk;
  const t = useT();

  return (
    <div className="space-y-4">
      {data.kill_switch.engaged && (
        <Notice tone="bad" title={t("Kill switch engaged ({mode})", { mode: data.kill_switch.mode ?? "?" })}>
          <TN text="{reason} — by {by}. Release it with {cmd}."
            nodes={{ reason: data.kill_switch.reason, by: data.kill_switch.engaged_by, cmd: <code>uv run maq kill-switch release</code> }} />
        </Notice>
      )}
      {account && account.kind !== "demo" && (
        <Notice tone="bad" title={t("The connected account is {kind}", { kind: account.kind.toUpperCase() })}>
          <T>It is shown read-only. Only DEMO accounts are ever eligible for execution, and execution is disabled in Phase 1.</T>
        </Notice>
      )}

      <ResearchActions />

      {/* status ribbon: the safety and link states first */}
      <section aria-label={t("System status")} className="grid grid-cols-2 divide-line overflow-hidden rounded-xl border border-line bg-surface sm:grid-cols-3 xl:grid-cols-6 [&>div]:border-line [&>div]:p-3 [&>div:nth-child(n+3)]:border-t sm:[&>div:nth-child(n+3)]:border-t-0 sm:[&>div:nth-child(n+4)]:border-t xl:[&>div:nth-child(n+4)]:border-t-0 [&>div:not(:first-child)]:border-l">
        <RibbonItem label="System" value={<StatusPill state={data.system_status} />} hint={<>{t("Updated")} <Timestamp iso={data.generated_at} /></>} />
        <RibbonItem label="Trading execution" value={<Badge tone="bad" title={t("Broker writes are locked in code")}><Lock className="size-3" aria-hidden />{t("DISABLED")}</Badge>} hint={`${data.execution.phase} · ${t("broker writes locked")}`} />
        <RibbonItem label="Broker (MT5)" value={<StatusPill state={data.broker.state} />}
          hint={managementNote(data.broker) ? `${data.broker.venue} · ${t(managementNote(data.broker)!)}` : data.broker.detail ?? data.broker.venue} />
        <RibbonItem label="Account type" value={account ? <OriginBadge origin={account.origin} /> : <Badge tone="neutral"><T>UNKNOWN</T></Badge>}
          hint={account ? `${account.server ?? t("server ?")} · ${account.login_masked ?? ""}` : t("no account data")} />
        <RibbonItem label="Risk" value={<StatusPill state={data.risk_status} />} hint={t(data.kill_switch.engaged ? "kill switch engaged" : "kill switch released")} />
        <RibbonItem label="AI agents"
          value={<Badge tone={data.agents.enabled > 0 && data.agents.ok >= data.agents.enabled ? "ok" : data.agents.enabled > 0 ? "warn" : "neutral"}>{data.agents.ok}/{data.agents.enabled} OK</Badge>}
          hint={t("{failing} failing · {unavailable} unavailable · {never} never run · {disabled} disabled", { failing: data.agents.failing, unavailable: data.agents.unavailable, never: data.agents.never_run, disabled: data.agents.disabled })} />
      </section>

      {/* KPI tiles: PAPER ledger (the account the risk guards decide on), then the same for the second engine */}
      <EngineHeading id="overview-intraday" title="Intraday PAPER" source={sourceName(liveTicks.data?.source)} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Kpi label="Paper equity" value={stats?.has ? money(stats.equity) : "—"}
          hint={stats?.has && sp ? <span className={stats.equity >= sp.initial_balance ? "text-emerald-400" : "text-rose-400"}>{stats.equity >= sp.initial_balance ? "+" : "−"}{pct(Math.abs(stats.equity / sp.initial_balance - 1), 2)} {t("since start")}</span> : t("no paper trades yet")}
          spark={stats && stats.curve.length > 2 ? stats.curve.map((p) => p.equity) : undefined} origin="paper" />
        <Kpi label="Realized P&L today" value={stats?.has && r ? money(r.pnl_today, true) : "—"} hint={r ? t("{n} trade(s) today · UTC day", { n: r.trades_today }) : t("PAPER ledger")} origin="paper" />
        <Kpi label="Win rate" value={sp?.win_rate === null || sp?.win_rate === undefined ? "—" : `${Math.round(sp.win_rate * 100)}%`} hint={sp ? t("{n} closed paper trade(s)", { n: sp.closed_trades }) : "—"} />
        <Kpi label="Open risk" value={r?.open_risk_fraction === null || r?.open_risk_fraction === undefined || !stats?.has ? "—" : pct(r.open_risk_fraction)}
          hint={t("{n} open · limit {limit}", { n: sp?.open.length ?? 0, limit: Number.isFinite(maxOpenRisk) ? pct(maxOpenRisk) : "?" })} />
        <Kpi label="Signals today (UTC)" value={String(data.signals_today.total)}
          hint={<><ActionBadge action="BUY" /> {data.signals_today.buy} · <ActionBadge action="SELL" /> {data.signals_today.sell} · {data.signals_today.risk_rejected} {t("rejected")}</>} />
        <Kpi label="Drawdown" value={r && stats?.has ? pct(r.drawdown, 2) : "—"} hint="from the paper peak · hard stop 50%" />
      </div>
      <ScalpingKpis />

      <div className="grid gap-4 lg:grid-cols-12">
        <Card className="lg:col-span-8" title={symbol ? `${symbol} · M15` : t("Market")} subtitle="Completed DEMO bars, AI signals and open PAPER positions"
          actions={<OriginBadge origin="demo" />} padded={false}>
          {instruments.length > 1 && (
            <div className="flex gap-1 overflow-x-auto border-b border-line px-3 py-2" role="tablist" aria-label={t("Instrument")}>
              {instruments.slice(0, 8).map((q) => (
                <button key={q.instrument} type="button" role="tab" aria-selected={q.instrument === symbol} onClick={() => setSelected(q.instrument)}
                  className={cx("min-h-8 shrink-0 rounded-md px-2.5 text-xs font-semibold", q.instrument === symbol ? "bg-surface-2 text-ink ring-1 ring-line" : "text-ink-3 hover:text-ink")}>
                  {q.instrument}
                </button>
              ))}
            </div>
          )}
          <div className="p-3">
            {symbol ? <InstrumentChart instrument={symbol} height={380} /> : <EmptyState title="No instruments configured" />}
            <div className="mt-2"><CandleLegend /></div>
          </div>
        </Card>
        <div className="space-y-4 lg:col-span-4">
          <LatestSignalCard data={data} />
          <Card title="Agent consensus" subtitle="Latest real decisions, all instruments">
            <ConsensusHeatmap limit={10} />
          </Card>
        </div>
      </div>

      {instruments.length > 0 && (
        <section aria-labelledby="latest-prices" className="space-y-2">
        <div className="flex items-baseline justify-between gap-2">
          <h2 id="latest-prices" className="text-sm font-semibold text-ink"><T>Latest prices</T></h2>
          <Link to="/trading" className="text-xs text-accent hover:underline"><T>Trading terminal →</T></Link>
        </div>
        <div className="grid grid-cols-1 gap-3 min-[420px]:grid-cols-2 md:grid-cols-3 xl:grid-cols-6">
          {instruments.slice(0, 6).map((q) => (
            <MiniMarket key={q.instrument} instrument={q.instrument} active={q.instrument === symbol} onSelect={() => setSelected(q.instrument)} />
          ))}
        </div>
        </section>
      )}

      <ScalpingCards />

      <div className="grid gap-4 lg:grid-cols-12">
        <Card className="lg:col-span-8" title="Paper equity & drawdown"
          subtitle={(stats?.curve.length ?? 0) >= 2 ? "PAPER positions opened from AI signals, valued on recorded DEMO quotes" : "Recorded paper-trading equity points only"}
          actions={<OriginBadge origin="paper" />}>
          {sp && stats && stats.curve.length >= 2 ? (
            <div className="space-y-2">
              {stats.live && <p className="text-[11px] text-emerald-400"><T>Live: the last point values the open PAPER positions at the current DEMO quote (tick value from each position's sizing).</T></p>}
              <EquityChart points={stats.curve} marks={sp.equity_marks ?? []} baseline={sp.initial_balance} />
              <DrawdownChart points={stats.curve} />
            </div>
          ) : data.paper.equity_curve.length ? (
            <LineChart
              label={t("Paper equity")}
              series={[
                { name: t("Equity (paper)"), className: "stroke-violet-400", points: data.paper.equity_curve.map((p) => ({ t: Date.parse(p.ts), v: p.equity })) },
                { name: t("Balance (paper)"), className: "stroke-slate-400", points: data.paper.equity_curve.map((p) => ({ t: Date.parse(p.ts), v: p.balance })) },
              ]}
            />
          ) : (
            <EmptyState title="No equity recorded"><T>The curve appears once the paper trader has recorded at least two points.</T></EmptyState>
          )}
        </Card>
        <Card className="lg:col-span-4" title="Risk limits" subtitle="PAPER ledger · resets 00:00 UTC" actions={<StatusPill state={data.risk_status} />}>
          <div className="grid grid-cols-3 gap-2">
            <SemiGauge label="Daily loss" value={r ? Math.max(0, -(r.pnl_today_fraction ?? 0)) : null} max={Number.isFinite(dailyLoss) ? dailyLoss : null} format={(v) => pct(v)} />
            <SemiGauge label="Open positions" value={sp ? sp.open.length : null} max={Number.isFinite(maxPositions) ? maxPositions : null} format={(v) => String(Math.round(v))} />
            <SemiGauge label="Trades today" value={r ? r.trades_today : null} max={Number.isFinite(maxTrades) ? maxTrades : null} format={(v) => String(Math.round(v))} />
          </div>
          <div className="mt-4 border-t border-line pt-3">
            <KeyValue items={[
              ["Kill switch", <StatusPill key="k" state={data.kill_switch.engaged ? "halted" : "ok"} label={data.kill_switch.engaged ? "Engaged" : "Released"} />],
              ["Broker writes", <Badge key="b" tone="bad"><Lock className="size-3" aria-hidden /><T>Locked in code</T></Badge>],
              ["Open risk at stops", r?.open_risk_fraction === null || r?.open_risk_fraction === undefined ? "—" : t("{used} of {limit}", { used: pct(r.open_risk_fraction, 2), limit: Number.isFinite(maxOpenRisk) ? pct(maxOpenRisk) : "?" })],
            ]} />
          </div>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        <Card className="lg:col-span-4" title="P&L by instrument" subtitle="Closed and open PAPER positions">
          <PnlByInstrument sp={sp} />
        </Card>
        <PaperPositionsCard sp={sp} legacy={data.paper} className="lg:col-span-8" />
      </div>

      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        <AccountCard data={data} />
        <AnalysisActivityCard />
        <Card title="Service health" className="md:col-span-2 xl:col-span-1" actions={<Link to="/health" className="text-xs text-accent hover:underline"><T>Details</T></Link>}>
            <ul className="space-y-2 text-sm">
              {data.services.map((service) => (
                <li key={service.name} className="flex items-center justify-between gap-2">
                  <span className="text-ink-2">{t(titleCase(service.name))}</span>
                  <StatusPill state={service.state} title={service.detail ? st(service.detail, service.detail_msg) : undefined} />
                </li>
              ))}
            </ul>
          </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-12">
        <Card title="Recent activity" subtitle="Safety, broker link, analysis, ingest, configuration" padded={false} className="lg:col-span-8">
          <ActivityTable events={data.recent_activity} />
        </Card>
        <div className="lg:col-span-4"><RecentErrorsCard /></div>
      </div>
    </div>
  );
}

function RibbonItem({ label, value, hint }: { label: string; value: React.ReactNode; hint?: React.ReactNode }) {
  const tr = useTr();
  return (
    <div className="min-w-0">
      <div className="text-xs text-ink-3">{tr(label)}</div>
      <div className="mt-1">{value}</div>
      {hint && <div className="mt-1 truncate text-xs text-ink-3" title={typeof hint === "string" ? hint : undefined}>{tr(hint)}</div>}
    </div>
  );
}

function Kpi({ label, value, hint, spark, origin }: { label: string; value: string; hint?: React.ReactNode; spark?: number[]; origin?: string }) {
  const tr = useTr();
  return (
    <section className="flex min-w-0 flex-col rounded-xl border border-line bg-surface p-3 sm:p-4">
      <div className="flex items-center justify-between gap-2 text-xs text-ink-3">
        <span className="truncate">{tr(label)}</span>
        {origin && <OriginBadge origin={origin} />}
      </div>
      <div className="num mt-1 truncate text-xl font-semibold text-ink sm:text-2xl">{value}</div>
      {hint && <div className="mt-0.5 text-xs text-ink-3">{tr(hint)}</div>}
      {spark && <Sparkline values={spark} />}
    </section>
  );
}

function Sparkline({ values }: { values: number[] }) {
  const lo = Math.min(...values), hi = Math.max(...values);
  const pts = values.map((v, i) => `${((i / (values.length - 1)) * 100).toFixed(2)},${(26 - ((v - lo) / (hi - lo || 1)) * 24).toFixed(2)}`).join(" ");
  return (
    <svg viewBox="0 0 100 28" preserveAspectRatio="none" className="mt-2 h-7 w-full" aria-hidden>
      <polyline points={pts} fill="none" className="stroke-sky-400" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

function DrawdownChart({ points }: { points: { ts: string; equity: number }[] }) {
  const t = useT();
  let peak = -Infinity;
  const dd = points.map((p) => {
    peak = Math.max(peak, p.equity);
    return { t: Date.parse(p.ts), v: peak > 0 ? p.equity / peak - 1 : 0 };
  });
  const min = Math.min(...dd.map((d) => d.v), -0.001);
  const t0 = dd[0]!.t, t1 = dd[dd.length - 1]!.t;
  const x = (t: number) => ((t - t0) / Math.max(1, t1 - t0)) * 100;
  const y = (v: number) => (v / min) * 56;
  const line = dd.map((d) => `${x(d.t).toFixed(2)},${y(d.v).toFixed(2)}`).join(" ");
  return (
    <div>
      <div className="flex items-center justify-between text-xs text-ink-3">
        <span><T>Drawdown from the running peak</T></span>
        <span className="num">{t("max {n}", { n: `${(min * 100).toFixed(2)}%` })}</span>
      </div>
      <svg viewBox="0 0 100 60" preserveAspectRatio="none" className="mt-1 h-16 w-full" role="img" aria-label={t("Paper drawdown, worst {p}", { p: `${(min * 100).toFixed(2)}%` })}>
        <line x1={0} x2={100} y1={0} y2={0} className="stroke-line" vectorEffect="non-scaling-stroke" />
        <polygon points={`0,0 ${line} 100,0`} fill="#e5534b" opacity={0.16} />
        <polyline points={line} fill="none" stroke="#e5534b" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
      </svg>
    </div>
  );
}

function MiniMarket({ instrument, active, onSelect }: { instrument: string; active: boolean; onSelect: () => void }) {
  const t = useT();
  const market = useMarket();
  const signals = useSignals({ instrument, limit: 100 });
  const q = market.data?.instruments.find((x) => x.instrument === instrument);
  const tick = useLiveTick(instrument);
  const last = signals.data?.items.find((s) => !s.simulated);
  return (
    <section className={cx("relative flex min-w-0 flex-col gap-1.5 rounded-xl border bg-surface p-3", active ? "border-sky-500/60 ring-1 ring-sky-500/25" : "border-line")}>
      <div className="flex items-center gap-2">
        <span className="text-sm font-semibold text-ink">{instrument}</span>
        {last && <ActionBadge action={last.research_action} />}
        <span className="ml-auto"><FreshnessBadge freshness={q?.freshness} detail={q?.freshness_detail} /></span>
      </div>
      <div className="flex items-baseline gap-2">
        <span className="num text-base font-semibold text-ink">{formatPrice(tick?.available ? tick.bid : q?.bid, instrument)}</span>
        {tickIsFresh(tick) && (tick?.age_seconds ?? 99) < 10 && <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-emerald-400"><i className="size-1.5 animate-pulse rounded-full bg-emerald-400 motion-reduce:animate-none" /><T>live price</T></span>}
      </div>
      <InstrumentChart instrument={instrument} height={64} compact count={60} />
      <button type="button" onClick={onSelect} aria-label={t("Show {instrument} on the main chart", { instrument })} className="absolute inset-0 rounded-xl focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-500" />
    </section>
  );
}

function LatestSignalCard({ data }: { data: Overview }) {
  return (
    <Card title="Latest fusion signal" subtitle="Ensemble decision of the research agents, then the risk layer"
      actions={data.latest_signal && <span className="flex gap-1">{data.latest_signal.simulated && <SimulatedBadge />}<OriginBadge origin={data.latest_signal.data_origin} /></span>}>
      {data.latest_fusion && data.latest_signal ? (
        <div className="space-y-3">
          <div className="flex items-baseline justify-between gap-2">
            <div className="text-lg font-semibold text-ink">{data.latest_fusion.instrument}</div>
            <Timestamp iso={data.latest_fusion.created_at} />
          </div>
          <KeyValue
            items={[
              ["Fusion", <ActionBadge key="f" action={data.latest_fusion.action} />],
              ["After risk", <ActionBadge key="r" action={data.latest_signal.final_action} />],
              ["Risk (preliminary)", <StatusPill key="o" state={data.latest_signal.risk_outcome} label={RISK_STEP[data.latest_signal.risk_outcome]} />],
              ["PAPER result", <PaperStatus key="p" paper={data.latest_signal.paper_execution} />],
              ["Agreement", formatPercent(data.latest_fusion.agreement_ratio)],
              ["Confidence", <ConfidenceBar key="c" value={data.latest_fusion.average_confidence} basis={data.latest_fusion.simulated ? "simulated_heuristic" : undefined} />],
              ["Regime", <T key="g">{titleCase(data.latest_fusion.regime)}</T>],
            ]}
          />
          <Link to={`/signals/${data.latest_signal.id}`} className="inline-block text-xs font-medium text-accent hover:underline"><T>Open signal →</T></Link>
        </div>
      ) : (
        <EmptyState title="No analysis recorded yet">
          <TN text="Run {cmd} (dry run) — its cycle files appear here automatically." nodes={{ cmd: <code>uv run python scripts/run_loop.py --max-cycles 1</code> }} />
        </EmptyState>
      )}
    </Card>
  );
}

function PnlByInstrument({ sp }: { sp: SignalPaperView | undefined }) {
  const by: Record<string, number> = {};
  for (const p of [...(sp?.recent_closed ?? []), ...(sp?.open ?? [])]) if (p.profit !== null) by[p.instrument] = (by[p.instrument] ?? 0) + p.profit;
  const rows = Object.entries(by).sort((a, b) => b[1] - a[1]);
  if (!rows.length) return <EmptyState title="No paper P&L yet" compact />;
  const max = Math.max(...rows.map(([, v]) => Math.abs(v)), 0.01);
  return (
    <ul className="space-y-2 text-sm">
      {rows.map(([instrument, v]) => (
        <li key={instrument} className="grid grid-cols-[4.5rem_1fr_1fr_5.5rem] items-center">
          <span className="font-semibold text-ink">{instrument}</span>
          <span className="flex h-3.5 justify-end border-r border-line">{v < 0 && <b className="h-full rounded-l bg-rose-500" style={{ width: `${(Math.abs(v) / max) * 100}%` }} />}</span>
          <span className="flex h-3.5">{v > 0 && <b className="h-full rounded-r bg-emerald-500" style={{ width: `${(v / max) * 100}%` }} />}</span>
          <span className={cx("num text-right", v > 0 ? "text-emerald-400" : v < 0 ? "text-rose-400" : "text-ink-2")}>{money(v, true)}</span>
        </li>
      ))}
    </ul>
  );
}

function PaperPositionsCard({ sp, legacy, className }: { sp: SignalPaperView | undefined; legacy: Overview["paper"]; className?: string }) {
  const st = useServerText();
  const t = useT();
  const open = sp?.open ?? [];
  return (
    <Card title="Paper trading" subtitle="Open PAPER positions · simulated locally, never sent to a broker" actions={<OriginBadge origin="paper" />} padded={false} className={className}>
      {open.length ? (
        <DataTable
          rows={open}
          rowKey={(p) => p.id}
          columns={[
            { key: "i", header: "Instrument", cell: (p) => <span className="font-semibold text-ink">{p.instrument}</span> },
            { key: "s", header: "Side", cell: (p) => <ActionBadge action={p.side} /> },
            { key: "v", header: "Lots", align: "right", cell: (p) => <span className="num">{p.volume.toFixed(2)}</span> },
            { key: "e", header: "Entry", align: "right", cell: (p) => <span className="num">{formatPrice(p.entry_price, p.instrument)}</span> },
            { key: "sl", header: "SL", align: "right", hideBelow: "sm", cell: (p) => <span className="num">{formatPrice(p.stop_loss, p.instrument)}</span> },
            { key: "tp", header: "TP", align: "right", hideBelow: "sm", cell: (p) => <span className="num">{formatPrice(p.take_profit, p.instrument)}</span> },
            { key: "r", header: "Risk", align: "right", hideBelow: "md", cell: (p) => <span className="num">{p.risk_money === null ? "—" : money(p.risk_money)}</span> },
            { key: "p", header: "P&L", align: "right", cell: (p) => <span className={cx("num", (p.profit ?? 0) > 0 ? "text-emerald-400" : (p.profit ?? 0) < 0 ? "text-rose-400" : "")}>{p.profit === null ? "—" : money(p.profit, true)}</span> },
            { key: "o", header: "Opened", hideBelow: "lg", cell: (p) => <Timestamp iso={p.opened_at} /> },
          ]}
        />
      ) : sp && sp.closed_trades > 0 ? (
        <EmptyState title="No open PAPER position" compact>{t("{n} closed · win rate {rate}", { n: sp.closed_trades, rate: sp.win_rate === null ? "—" : `${Math.round(sp.win_rate * 100)}%` })}</EmptyState>
      ) : legacy.available ? (
        <div className="p-4">
          <KeyValue items={[
            ["Balance", <Money key="b" value={legacy.balance} origin="paper" />],
            ["Equity", <Money key="e" value={legacy.equity} origin="paper" />],
            ["Realized P&L", <Money key="p" value={legacy.realized_pnl} origin="paper" signed />],
            ["Closed trades", legacy.closed_trades],
            ["Open", legacy.open_orders.length],
            ["Updated", <Timestamp key="u" iso={legacy.updated_at} />],
          ]} />
        </div>
      ) : (
        <EmptyState title="No paper-trading results yet">{st(legacy.note)}</EmptyState>
      )}
    </Card>
  );
}

function AccountCard({ data }: { data: Overview }) {
  const t = useT();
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
              ["Margin level", account.margin_level === null ? t("— (no open positions)") : `${account.margin_level.toFixed(0)}%`],
            ]}
          />
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-3">
            <Freshness ageSeconds={account.age_seconds} staleAfter={staleAfter} /> {account.server} · {account.login_masked}
          </div>
        </div>
      ) : (
        <EmptyState compact title={data.broker.state === "rejected" ? "Non-DEMO account rejected" : "No account data"}>
          {data.broker.state === "not_configured"
            ? t("No MT5 gateway is configured (MAQ_GATEWAY_URL). The dashboard works without one.")
            : data.broker.detail ?? t("The gateway is not answering.")}
        </EmptyState>
      )}
    </Card>
  );
}

function AnalysisActivityCard() {
  const t = useT();
  const config = useAnalysisConfig();
  const requests = useAnalysisRequests(isActive(config.data?.active_request));
  const active = config.data?.active_request;
  return (
    <Card title="AI analysis activity" actions={<Link to="/agents" className="text-xs text-accent hover:underline"><T>Agents</T></Link>}>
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
                  <span className="text-ink">{r.instrument} <span className="text-ink-3">{r.timeframe} · {t(r.mode === "research" ? "research" : "simulation")}</span></span>
                  <span className="flex items-center gap-2 text-xs text-ink-3">
                    {r.duration_ms !== null && formatDuration(r.duration_ms / 1000)} <StatusPill state={r.state} />
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState compact title="No operator analysis yet"><T>Engine cycles still appear under Signals.</T></EmptyState>
          )
        }
      </QueryView>
    </Card>
  );
}

function RecentErrorsCard() {
  const st = useServerText();
  const errors = useEvents({ severity: "error", limit: 5 });
  const critical = useEvents({ severity: "critical", limit: 5 });
  const rows = [...(critical.data ?? []), ...(errors.data ?? [])].sort((a, b) => b.id - a.id).slice(0, 5);
  return (
    <Card title="Recent errors" subtitle="Errors and critical safety events" actions={<Link to="/health" className="text-xs text-accent hover:underline"><T>All events</T></Link>}>
      {rows.length ? (
        <ul className="space-y-2 text-xs">
          {rows.map((e) => (
            <li key={e.id} className="flex gap-2">
              <StatusPill state={e.severity} />
              <span className="min-w-0 text-ink-2 [overflow-wrap:anywhere]">{st(e.message)} <span className="text-ink-3">· <Timestamp iso={e.ts} /></span></span>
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
  const st = useServerText();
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
        { key: "message", header: "Message", wrap: true, cell: (e) => <span className="text-ink">{st(e.message)}</span> },
        { key: "source", header: "Source", cell: (e) => <span className="font-mono text-xs text-ink-3">{e.source}</span>, hideBelow: "lg" },
      ]}
    />
  );
}


import { PaperStatus, RISK_STEP } from "../components/paperExecution";
import { TradeIntelligence } from "../components/fusion2";
import { T, TN, useT } from "../lib/i18n";
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import { useAgents, useBars, useBroker, useLiveTick, useLiveTicks, useDeals, useMarket, useMarketHistory, usePaper, usePositions, useRisk, useSignalPaper, useSignals, useSpecs } from "../api/hooks";
import { CandleLegend, useChartHeight } from "../components/CandleChart";
import { agentColor, InstrumentChart, TIMEFRAMES, type ChartTimeframe } from "../components/market";
import type { MarketView, ServerTime } from "../api/types";
import { CryptoTerminal } from "../components/crypto";
import { ScalpingPanel } from "../components/scalping";
import { useTradeChart } from "../api/charts";
import { IntradayStops } from "../components/intradayStop";
import { sourceName } from "../components/scalpingOverview";
import { engineTab, LINK, OwnWindow, SWATCH, type Engine } from "../components/enginePanels";
import { EquityChart } from "../components/EquityChart";
import { LineChart } from "../components/LineChart";
import {
  ActionBadge,
  Badge,
  ConfidenceBar,
  Modal,
  Button,
  Card,
  cx,
  DataTable,
  EmptyState,
  FreshnessBadge,
  Grid,
  KeyValue,
  Money,
  Notice,
  OriginBadge,
  PageHeader,
  QueryView,
  StatusPill,
  Timestamp,
} from "../components/ui";
import { DASH, formatDuration, formatLatency, formatNumber, formatPercent, formatPrice, formatSigned, formatUtcOffset, linkSecurityLabel, priceDigits, titleCase } from "../lib/format";

const VENUE_KEY = "techi.trading.venue";
const SECTION_KEY = "techi.trading.paper-section";
const ENGINES: Record<Engine, { label: string; description: string }> = {
  intraday: { label: "Intraday PAPER", description: "Candles from the MT5 DEMO account, AI signals and PAPER positions — read-only. Every value is labelled DEMO, PAPER or UNAVAILABLE; nothing here can send an order." },
  scalping: { label: "Scalping Experimental PAPER", description: "Virtual XAUUSD scalping on its own USD 10,000 account, off by default. It does not change the Intraday PAPER engine." },
  crypto: { label: "Crypto PAPER", description: "Binance Spot public prices: candles and live quotes, read-only. No key, no account; nothing here can send an order." },
};

/** Three separate engines, one choice (V3.1). The two stored choices of the earlier page are read and kept. */
export function TradingPage() {
  const t = useT();
  const [engine, setEngine] = useState<Engine>(() => {
    try {
      if (window.localStorage.getItem(VENUE_KEY) === "binance") return "crypto";
      return window.localStorage.getItem(SECTION_KEY) === "scalping" ? "scalping" : "intraday";
    } catch {
      return "intraday";
    }
  });
  const choose = (next: Engine) => {
    setEngine(next);
    try {
      window.localStorage.setItem(VENUE_KEY, next === "crypto" ? "binance" : "mt5");
      if (next !== "crypto") window.localStorage.setItem(SECTION_KEY, next);
    } catch {
      /* private mode: the choice lasts for this page only */
    }
  };
  return (
    <>
      <PageHeader title="Trading terminal" />
      <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-3">
        <div className="flex flex-wrap gap-2" role="tablist" aria-label={t("PAPER engine")}>
          {(Object.keys(ENGINES) as Engine[]).map((key) => (
            <button key={key} type="button" role="tab" id={`paper-tab-${key}`} aria-selected={engine === key} aria-controls={engine === key ? `paper-panel-${key}` : undefined} onClick={() => choose(key)}
              className={engineTab(engine === key)}><i className={cx("h-1 w-3 rounded-full", SWATCH[key])} aria-hidden />{t(ENGINES[key].label)}</button>
          ))}
        </div>
        <p className="min-w-0 flex-1 basis-80 text-xs text-ink-3">{t(ENGINES[engine].description)}</p>
        {engine !== "crypto" && <span className="flex flex-wrap items-center gap-4"><Link to={`/charts/${engine}`} className={LINK}>{t("Charts and positions")}</Link><OwnWindow engine={engine} /></span>}
      </div>
      <div role="tabpanel" id={`paper-panel-${engine}`} aria-labelledby={`paper-tab-${engine}`}>
        {engine === "crypto" ? <CryptoTerminal /> : engine === "scalping" ? <ScalpingPanel /> : <Mt5Terminal />}
      </div>
    </>
  );
}

function Mt5Terminal() {
  const t = useT();
  const market = useMarket();
  const liveTicks = useLiveTicks();
  const live = (instrument: string) => liveTicks.data?.ticks.find((t) => t.instrument === instrument && t.available);
  const [picked, setPicked] = useState<string | undefined>();
  const [timeframe, setTimeframe] = useState<ChartTimeframe>("M15");
  const [showEma, setShowEma] = useState(true);
  const [showVolume, setShowVolume] = useState(true);
  const instruments = market.data?.instruments ?? [];
  const selected = picked ?? instruments.find((q) => q.freshness === "fresh")?.instrument ?? instruments.find((q) => q.broker_symbol)?.instrument ?? instruments[0]?.instrument;
  const row = (q: MarketView["instruments"][number]) => (
    <li key={q.instrument}>
      <button type="button" onClick={() => setPicked(q.instrument)} aria-pressed={q.instrument === selected}
        title={q.quote_time ? t("quote {time} · limit {limit}s", { time: q.quote_time, limit: q.threshold_seconds ?? "?" }) : undefined}
        className={cx("grid w-full grid-cols-[1fr_auto] gap-x-2 gap-y-0.5 px-3 py-2.5 text-left hover:bg-surface-2", q.instrument === selected && "bg-surface-2")}>
        <span className="min-w-0">
          <span className="block text-sm font-semibold text-ink">{q.instrument}</span>
          <span className="block truncate font-mono text-[11px] text-ink-3">{q.broker_symbol ?? DASH} · {t("spread")} {formatPrice(q.spread, q.instrument)}</span>
        </span>
        <span className="text-right">
          <span className="num block text-sm text-ink">{formatPrice(live(q.instrument)?.bid ?? q.bid, q.instrument)}</span>
          <span className="num block text-[11px] text-ink-3">{formatPrice(live(q.instrument)?.ask ?? q.ask, q.instrument)}</span>
        </span>
        <span className="col-span-2 flex flex-wrap items-center gap-1.5 text-[11px] text-ink-3">
          <FreshnessBadge freshness={q.freshness} detail={q.freshness_detail ?? q.error} />
          {q.origin !== "unavailable" && <OriginBadge origin={q.origin} />}
          <span className="num">{formatDuration(q.age_seconds)}</span>
          {q.freshness !== "fresh" && (q.freshness_detail ?? q.error) && <span className="w-full [overflow-wrap:anywhere]">{q.freshness_detail ?? q.error}</span>}
          {q.freshness === "market_closed" && q.next_open_at && <span><T>opens</T> <Timestamp iso={q.next_open_at} /></span>}
        </span>
      </button>
    </li>
  );
  return (
    <>
      <div className="space-y-4">
        <IntradayStrip />
        {instruments.length > 1 && (
          <div className="-mx-1 flex gap-1.5 overflow-x-auto px-1 pb-1 lg:hidden" role="tablist" aria-label={t("Instrument")}>
            {instruments.map((q) => (
              <button key={q.instrument} type="button" role="tab" aria-selected={q.instrument === selected} onClick={() => setPicked(q.instrument)}
                className={cx("min-h-10 shrink-0 rounded-lg border px-3 text-left text-xs", q.instrument === selected ? "border-field bg-surface-2 text-ink" : "border-line bg-surface text-ink-2")}>
                <span className="block font-semibold">{q.instrument}</span>
                <span className="num block text-[11px] text-ink-3">{formatPrice(live(q.instrument)?.bid ?? q.bid, q.instrument)}</span>
              </button>
            ))}
          </div>
        )}
        <div className="grid gap-4 lg:grid-cols-[17rem_minmax(0,1fr)] 2xl:grid-cols-[18rem_minmax(0,1fr)_22rem]">
          <div className="order-3 min-w-0 lg:order-none lg:row-span-2 2xl:row-span-1">
            <Card title="Instruments" subtitle="Only FRESH quotes are current prices. Times are UTC (hover for local)." padded={false}>
              <QueryView query={market}>
                {(data) => (
                  <>
                    <MarketSummary market={data} />
                    <ul className="divide-y divide-line">{data.instruments.filter((q) => q.freshness !== "unavailable").map(row)}</ul>
                    {data.instruments.some((q) => q.freshness === "unavailable") && (
                      <details className="border-t border-line" open={data.instruments.every((q) => q.freshness === "unavailable")}>
                        <summary className="cursor-pointer px-3 py-3 text-xs text-ink-3">{t("{n} symbols have no quotes on this account", { n: data.instruments.filter((q) => q.freshness === "unavailable").length })}</summary>
                        <ul className="divide-y divide-line border-t border-line">{data.instruments.filter((q) => q.freshness === "unavailable").map(row)}</ul>
                      </details>
                    )}
                  </>
                )}
              </QueryView>
            </Card>
          </div>
          <div className="order-1 min-w-0 lg:order-none">
            {selected ? (
              <ChartCard instrument={selected} timeframe={timeframe} onTimeframe={setTimeframe} showEma={showEma} showVolume={showVolume}
                onEma={() => setShowEma((v) => !v)} onVolume={() => setShowVolume((v) => !v)} />
            ) : (
              <Card title="Chart"><EmptyState title="No instruments monitored" /></Card>
            )}
          </div>
          <div className="order-2 grid min-w-0 gap-4 md:grid-cols-2 lg:order-none lg:col-start-2 2xl:col-start-auto 2xl:grid-cols-1 2xl:content-start">
            {selected && <AiPanel instrument={selected} />}
          </div>
        </div>
        {selected && (
          <details className="group rounded-xl border border-line bg-surface">
            <summary className="cursor-pointer list-none px-4 py-3 text-sm font-medium text-ink-2">{t("Recorded quotes")} · {selected} <span className="text-xs text-ink-3">{t("(bid per poll, from the database)")}</span></summary>
            <div className="border-t border-line p-2"><QuoteHistory instrument={selected} /></div>
          </details>
        )}
        <TradeIntelligence />
        <SignalPaperCard />
        <BrokerCard />
        <Grid className="xl:grid-cols-2">
          <PositionsCard />
          <DealsCard />
        </Grid>
        <SpecsCard />
        <PaperCard />
      </div>
    </>
  );
}

/** The engine before its market: what prices it, where its PAPER ledger stands today, and its two stops. */
function IntradayStrip() {
  const t = useT();
  const paper = useSignalPaper().data;
  const limits = useRisk().data?.limits;
  const source = useLiveTicks().data?.source;
  const view = useTradeChart("intraday", 15_000).data;
  const r = paper?.risk;
  const num = (v: unknown) => (typeof v === "number" ? v : null);
  const usd = (v: number | null | undefined) => (v === null || v === undefined ? DASH : formatNumber(v, 2));
  const worst = r && r.pnl_today_fraction !== null && r.open_risk_fraction !== null ? Math.max(0, r.open_risk_fraction - r.pnl_today_fraction) : null;
  const unit = <span className="ml-1 text-xs font-normal text-ink-3">USD</span>;
  const cells: Array<[string, ReactNode, ReactNode]> = [
    ["Balance", <>{usd(paper?.balance)}{unit}</>, r ? t("start of the day {n}", { n: usd(r.start_balance) }) : null],
    ["Equity", <>{usd(view?.account.equity)}{unit}</>, paper ? t("start {n}", { n: usd(paper.initial_balance) }) : null],
    ["Realized P&L today", <span className={r && r.pnl_today > 0 ? "text-emerald-400" : r && r.pnl_today < 0 ? "text-rose-400" : undefined}>{r ? formatSigned(r.pnl_today) : DASH}{unit}</span>, r ? t("{n} trade(s) today · UTC day", { n: r.trades_today }) : null],
    ["Worst-case daily loss", worst === null ? DASH : formatPercent(worst, 2), t("limit {n}", { n: formatPercent(num(limits?.daily_level?.daily_loss_limit), 2) })],
    ["Open positions", r ? String(r.open_positions) : DASH, t("of {n} allowed", { n: num(limits?.account_level?.max_concurrent_positions) ?? "?" })],
  ];
  return (
    <section aria-label={t("Intraday PAPER account")} className="rounded-xl border border-t-[3px] border-line border-t-intraday bg-surface">
      <div className="flex flex-wrap items-start gap-x-8 gap-y-3 px-4 py-3">
        <dl className="flex flex-wrap gap-x-8 gap-y-2 text-[13px]">
          <div><dt className="text-xs text-ink-3"><T>Price source</T></dt><dd className="text-ink">{sourceName(source) ?? DASH}</dd></div>
          <div><dt className="text-xs text-ink-3"><T>Decision engine</T></dt><dd className="text-ink">{t("AI → Fusion → risk → PAPER")}</dd></div>
        </dl>
        <div className="min-w-0 flex-1 basis-96"><IntradayStops everyMs={15_000} /></div>
      </div>
      <dl className="grid grid-cols-2 border-t border-line sm:grid-cols-3 xl:grid-cols-5">
        {cells.map(([label, value, hint]) => (
          <div key={label} className="min-w-0 border-line px-4 py-3 xl:[&:not(:first-child)]:border-l">
            <dt className="text-xs text-ink-3">{t(label)}</dt><dd className="num mt-0.5 truncate text-[22px] font-semibold leading-7 text-ink">{value}</dd>{hint && <dd className="mt-1 text-xs text-ink-3">{hint}</dd>}
          </div>
        ))}
      </dl>
    </section>
  );
}

function ChartCard({ instrument, timeframe, onTimeframe, showEma, showVolume, onEma, onVolume }: {
  instrument: string;
  timeframe: ChartTimeframe;
  onTimeframe: (tf: ChartTimeframe) => void;
  showEma: boolean;
  showVolume: boolean;
  onEma: () => void;
  onVolume: () => void;
}) {
  const t = useT();
  const market = useMarket();
  const day = useBars(instrument, "H1", 48, 60_000);
  const tick = useLiveTick(instrument);
  const quote = market.data?.instruments.find((x) => x.instrument === instrument);
  const q = quote && tick?.available && tick.bid !== null ? { ...quote, bid: tick.bid, ask: tick.ask, spread: tick.ask !== null ? tick.ask - tick.bid : quote.spread } : quote;
  const today = new Date().toISOString().slice(0, 10);
  const first = day.data?.bars.find((b) => b.time.slice(0, 10) === today);
  const change = first && q?.bid ? q.bid / first.open - 1 : null;
  return (
    <Card padded={false}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-3 py-3 sm:px-4">
        <div className="min-w-0">
          <div className="text-lg font-semibold text-ink sm:text-xl">{instrument}</div>
          <div className="text-xs text-ink-3">{q?.broker_symbol ?? DASH} · {t("MT5 DEMO quotes")}</div>
        </div>
        <div>
          <div className="num text-xl font-semibold text-ink sm:text-2xl">{formatPrice(q?.bid, instrument)}</div>
          <div className={cx("num text-xs", change === null ? "text-ink-3" : change >= 0 ? "text-emerald-400" : "text-rose-400")}>
            {change === null ? t("day change —") : t("{change} today (UTC)", { change: `${change >= 0 ? "+" : "−"}${Math.abs(change * 100).toFixed(2)}%` })}
          </div>
        </div>
        <dl className="hidden grid-cols-[auto_auto] gap-x-2 text-xs sm:grid">
          <dt className="text-ink-3"><T>Ask</T></dt><dd className="num text-ink">{formatPrice(q?.ask, instrument)}</dd>
          <dt className="text-ink-3"><T>Spread</T></dt><dd className="num text-ink">{formatPrice(q?.spread, instrument)}</dd>
        </dl>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <FreshnessBadge freshness={q?.freshness} detail={q?.freshness_detail} />
          <OriginBadge origin="demo" />
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2 px-3 pt-3 sm:px-4">
        <div className="inline-flex rounded-lg border border-line bg-surface-2 p-0.5" role="tablist" aria-label={t("Timeframe")}>
          {TIMEFRAMES.map((tf) => (
            <button key={tf} type="button" role="tab" aria-selected={tf === timeframe} onClick={() => onTimeframe(tf)}
              className={cx("min-h-8 rounded-md px-2.5 text-xs font-semibold", tf === timeframe ? "bg-surface text-ink shadow-sm ring-1 ring-line" : "text-ink-3 hover:text-ink")}>
              {tf}
            </button>
          ))}
        </div>
        <button type="button" onClick={onEma} aria-pressed={showEma} className={cx("min-h-8 rounded-md border border-line px-2.5 text-xs font-medium", showEma ? "bg-surface-2 text-ink" : "text-ink-3")}>EMA 20 / 50</button>
        <button type="button" onClick={onVolume} aria-pressed={showVolume} className={cx("min-h-8 rounded-md border border-line px-2.5 text-xs font-medium", showVolume ? "bg-surface-2 text-ink" : "text-ink-3")}><T>Volume</T></button>
      </div>
      <div className="p-3 sm:p-4">
        <ResponsiveChart instrument={instrument} timeframe={timeframe} showEma={showEma} showVolume={showVolume} />
        <div className="mt-2 space-y-1">
          <CandleLegend />
          <p className="text-[11px] text-ink-3"><T>Scroll or use + / − to zoom, drag to pan, hover or tap a candle for its values. The last candle moves with the live DEMO bid (read about once a second); the bars before it are completed.</T></p>
        </div>
      </div>
    </Card>
  );
}

/** Taller on large screens, shorter on phones. */
function ResponsiveChart(props: { instrument: string; timeframe: string; showEma: boolean; showVolume: boolean }) {
  const height = useChartHeight();
  return <InstrumentChart {...props} height={height} />;
}

function AiPanel({ instrument }: { instrument: string }) {
  const t = useT();
  const signals = useSignals({ instrument, limit: 100 });
  const paper = useSignalPaper();
  const agents = useAgents();
  const s = signals.data?.items.find((x) => !x.simulated);
  const positions = (paper.data?.open ?? []).filter((p) => p.instrument === instrument);
  const name = (id: string) => agents.data?.find((a) => a.id === id)?.display_name ?? id;
  const agreeing = s ? s.agents.filter((a) => a.action === s.research_action).length : 0;
  return (
    <>
      <Card title="AI consensus" subtitle={`${instrument} · ${t("latest real decision")}`} actions={s && <OriginBadge origin={s.data_origin} />}>
        {!s ? (
          <EmptyState title={t("No real AI decision for {instrument} yet", { instrument })} compact><T>Run an analysis from AI Agents; simulated runs are never shown here.</T></EmptyState>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-3">
              <span className="rounded-md border border-line px-2 py-1 text-base"><ActionBadge action={s.research_action} /></span>
              <div className="min-w-0">
                <div className="text-sm font-semibold text-ink">{t("{a} of {n} agents agree", { a: agreeing, n: s.agents.length })}</div>
                <div className="text-xs text-ink-3">{s.fusion ? `${formatPercent(s.fusion.agreement_ratio)} ${t("agreement")} · ${t(titleCase(s.fusion.regime))}` : t("no fusion record")} · <Timestamp iso={s.created_at} /></div>
              </div>
            </div>
            <div className="flex h-2 gap-0.5" aria-hidden>
              {s.agents.map((a) => (
                <span key={a.id} className={cx("flex-1 rounded-sm", a.action === "BUY" ? "bg-emerald-500" : a.action === "SELL" ? "bg-rose-500" : a.action === "HOLD" ? "bg-slate-500" : "bg-[repeating-linear-gradient(135deg,var(--color-surface-2)_0_3px,var(--color-line)_3px_6px)]")} />
              ))}
            </div>
            <ul className="divide-y divide-line text-sm">
              {s.agents.map((a) => (
                <li key={a.id} className="flex items-center gap-2 py-2">
                  <i className="size-2 shrink-0 rounded-sm" style={{ background: agentColor(a.agent_id) }} />
                  <span className="min-w-0 flex-1 truncate text-ink-2">{name(a.agent_id)}</span>
                  {a.action ? <ActionBadge action={a.action} /> : <StatusPill state={a.status} />}
                  <span className="w-28 shrink-0"><ConfidenceBar value={a.confidence} basis={a.confidence_basis} /></span>
                </li>
              ))}
            </ul>
            <Link to={`/signals/${s.id}`} className="inline-block text-xs font-medium text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>Open signal details →</T></Link>
          </div>
        )}
      </Card>
      <Card title="Risk decision" subtitle="Analysis only — not an execution permission" actions={s && <StatusPill state={s.risk_outcome} label={RISK_STEP[s.risk_outcome]} />}>
        {!s ? (
          <EmptyState title="Nothing evaluated" compact />
        ) : (
          <div className="space-y-2 text-sm">
            <KeyValue items={[
              ["Fusion", <ActionBadge key="f" action={s.research_action} />],
              ["After risk", <ActionBadge key="r" action={s.final_action} />],
              ["PAPER result", <PaperStatus key="p" paper={s.paper_execution} />],
            ]} />
            {(s.warnings?.items ?? []).length > 0 && (
              <ul className="space-y-1 border-t border-line pt-2 text-xs text-ink-2">
                {(s.warnings?.items ?? []).map((w) => <li key={w} className="[overflow-wrap:anywhere]">• {w}</li>)}
              </ul>
            )}
          </div>
        )}
      </Card>
      <Card title="Paper position" subtitle={`${instrument} · ${t("PAPER ledger, never sent to a broker")}`} actions={<OriginBadge origin="paper" />}>
        {positions.length ? (
          <div className="space-y-3">
            {positions.map((p) => (
              <KeyValue key={p.id} items={[
                ["Side · lots", <span key="s" className="inline-flex items-center gap-2"><ActionBadge action={p.side} /><span className="num">{p.volume.toFixed(2)}</span></span>],
                ["Entry", <span key="e" className="num">{formatPrice(p.entry_price, p.instrument)}</span>],
                ["Stop loss", <span key="sl" className="num">{formatPrice(p.stop_loss, p.instrument)}</span>],
                ["Take profit", <span key="tp" className="num">{formatPrice(p.take_profit, p.instrument)}</span>],
                ["Risk at stop", <Money key="r" value={p.risk_money} origin="paper" />],
                ["P&L", <Money key="p" value={p.profit} origin="paper" signed />],
              ]} />
            ))}
          </div>
        ) : (
          <EmptyState title={t("No open PAPER position on {instrument}", { instrument })} compact />
        )}
      </Card>
    </>
  );
}

function MarketSummary({ market }: { market: MarketView }) {
  const counts = market.summary ?? {};
  const order = ["fresh", "stale", "market_closed", "unavailable"] as const;
  return (
    <div className="space-y-2 border-b border-line px-3 py-2">
      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
        {order.filter((k) => counts[k]).map((k) => (
          <span key={k} className="inline-flex items-center gap-1"><FreshnessBadge freshness={k} /> <span className="num">{counts[k]}</span></span>
        ))}
        {!order.some((k) => counts[k]) && <span><T>No instruments monitored.</T></span>}
      </div>
      <ServerTimeNotice serverTime={market.server_time} />
    </div>
  );
}

/** What the gateway reports about the trade server's clock (MT5 times are in the server's zone). */
export function ServerTimeNotice({ serverTime }: { serverTime: ServerTime | null | undefined }) {
  const t = useT();
  if (!serverTime) return null;
  if (serverTime.warning) {
    return <Notice tone="bad" title="Broker server time looks wrong"><TN text="{warning}. Quotes from the future are shown as UNAVAILABLE, never as prices." nodes={{ warning: serverTime.warning }} /></Notice>;
  }
  if (serverTime.offset_source === "auto_unverified") {
    return (
      <Notice tone="warn" title="Broker server offset not verified">
        <TN text="The gateway could not detect the trade server's UTC offset ({detail}) and uses {offset}. Restart it with an explicit {flag} (MetaQuotes-Demo: 2 in winter, 3 in summer) or {auto} while the market is open."
          nodes={{ detail: serverTime.detail ?? t("no recent ticks"), offset: formatUtcOffset(serverTime.configured_offset_hours), flag: <code>--server-offset-hours</code>, auto: <code>auto</code> }} />
      </Notice>
    );
  }
  return (
    <p className="text-[11px] text-ink-3">
      {t("Broker server time: {offset} ({source}); converted to UTC by the gateway.", { offset: formatUtcOffset(serverTime.configured_offset_hours), source: t(serverTime.offset_source === "auto" ? "auto-detected" : serverTime.offset_source === "server_rule" ? "from the server's DST rule, not verified by ticks" : "configured") })}
    </p>
  );
}

export function BrokerCard() {
  const t = useT();
  const broker = useBroker();
  return (
    <QueryView query={broker}>
      {(b) => (
        <Grid className="lg:grid-cols-3">
          <Card title="Broker connection" actions={<StatusPill state={b.state} />}>
            <KeyValue
              items={[
                ["Access", <Badge key="ro" tone="info"><T>READ-ONLY</T></Badge>],
                ["Configured", t(b.configured ? "yes" : "no — set MAQ_GATEWAY_URL and MAQ_GATEWAY_TOKEN")],
                ["Transport", b.endpoint_transport ? t(linkSecurityLabel(b.endpoint_security, b.endpoint_transport) ?? "") : DASH],
                ["Last success", <Timestamp key="l" iso={b.last_ok_at} />],
                ["Latency", formatLatency(b.latency_ms)],
                ["MT5 terminal", t(b.terminal_connected === null ? "unknown" : b.terminal_connected ? "connected to trade server" : "NOT connected to trade server")],
                ["Gateway", b.gateway_version ? `v${b.gateway_version} · ${b.gateway_platform ?? "OS ?"} · ${t("execution")} ${b.gateway_execution ?? "?"}` : DASH],
                ["Server time", b.server_time ? `${formatUtcOffset(b.server_time.configured_offset_hours)} (${b.server_time.offset_source.replace("_", " ")})` : DASH],
                ["Failures", b.consecutive_failures ? <span key="f" className="text-amber-500">{b.consecutive_failures} · {t("retry")} <Timestamp iso={b.next_retry_at} /></span> : "0"],
                ["Detail", b.detail ?? DASH],
              ]}
            />
            {b.endpoint_warning && <div className="mt-2"><Notice tone="warn" title="Endpoint note">{b.endpoint_warning}</Notice></div>}
          </Card>
          <Card title="Account" subtitle="Read from the broker; never edited here" actions={b.account ? <OriginBadge origin={b.account.origin} /> : <OriginBadge origin="unavailable" />} className="lg:col-span-2">
            {b.account ? (
              <>
                {b.account.kind !== "demo" && <div className="mb-3"><Notice tone="bad" title={t("{kind} account", { kind: b.account.kind.toUpperCase() })}><T>Shown read-only. Only DEMO accounts are ever eligible for execution.</T></Notice></div>}
                <Grid className="sm:grid-cols-2 xl:grid-cols-4">
                  <KeyValue items={[["Balance", <Money key="b" value={b.account.balance} currency={b.account.currency} origin={b.account.origin} />], ["Equity", <Money key="e" value={b.account.equity} currency={b.account.currency} origin={b.account.origin} />]]} />
                  <KeyValue items={[["Margin", <Money key="m" value={b.account.margin} origin={b.account.origin} />], ["Free margin", <Money key="f" value={b.account.margin_free} origin={b.account.origin} />]]} />
                  <KeyValue items={[["Margin level", b.account.margin_level === null ? DASH : `${formatNumber(b.account.margin_level, 0)}%`], ["Leverage", `1:${b.account.leverage}`]]} />
                  <KeyValue items={[["Login", <span key="l" className="font-mono">{b.account.login_masked ?? DASH}</span>], ["Server", b.account.server ?? DASH]]} />
                </Grid>
                <p className="mt-3 text-[11px] text-ink-3"><T>As of</T> <Timestamp iso={b.account.as_of} /> · <TN text="broker allows trading: {allowed} · this platform: {platform}" nodes={{ allowed: t(b.account.trade_allowed_by_broker ? "yes" : "no"), platform: <strong>{t("DISABLED")}</strong> }} /></p>
              </>
            ) : (
              <EmptyState title={b.state === "rejected" ? t("{kind} account rejected", { kind: (b.rejected_account_kind ?? "non-demo").toUpperCase() }) : "No account data"}>
                {b.state === "rejected"
                  ? "Only DEMO accounts are monitored; nothing from this account is kept or shown."
                  : b.configured ? b.detail ?? "The gateway is not answering." : "No MT5 gateway is configured. The dashboard works without one."}
              </EmptyState>
            )}
          </Card>
        </Grid>
      )}
    </QueryView>
  );
}

export function SpecsCard() {
  const t = useT();
  const specs = useSpecs();
  const [diagnose, setDiagnose] = useState<string | null>(null);
  return (
    <Card title="Symbol specifications" subtitle="Read from the broker; shown only while a DEMO account is connected" padded={false}>
      <QueryView query={specs}>
        {(rows) => (
          <DataTable
            rows={rows}
            rowKey={(s) => s.instrument}
            dense
            columns={[
              { key: "instrument", header: "Instrument", cell: (s) => <span className="font-medium text-ink">{s.instrument}</span> },
              { key: "symbol", header: "Broker symbol", cell: (s) => <span className="font-mono text-xs">{s.broker_symbol ?? "—"}</span> },
              { key: "digits", header: "Digits", align: "right", cell: (s) => <span className="num">{s.digits ?? "—"}</span> },
              { key: "contract", header: "Contract", align: "right", cell: (s) => <span className="num">{formatNumber(s.contract_size, 0)}</span>, hideBelow: "sm" },
              { key: "volume", header: "Lots min / step / max", align: "right", cell: (s) => <span className="num text-xs">{s.available ? `${s.volume_min} / ${s.volume_step} / ${s.volume_max}` : "—"}</span>, hideBelow: "md" },
              { key: "ticksize", header: "Tick size", align: "right", cell: (s) => <span className="num">{s.tick_size ?? DASH}</span>, hideBelow: "lg" },
              { key: "tick", header: "Tick value", align: "right", hideBelow: "lg",
                cell: (s) => (
                  <span className="inline-flex items-center justify-end gap-1.5">
                    <span className="num">{formatNumber(s.tick_value, 4)}</span>
                    {s.tick_value_consistent === false && (
                      <Badge tone="bad" title={t("tick size x contract = {value}: sizing uses the larger of the two (the smaller volume)", { value: formatNumber(s.tick_value_contract ?? null, 4) })}>
                        <T>INCONSISTENT</T>
                      </Badge>
                    )}
                  </span>
                ) },
              { key: "origin", header: "Origin", cell: (s) => <OriginBadge origin={s.origin} /> },
              { key: "diag", header: "", cell: (s) => s.available
                ? <Button onClick={() => setDiagnose(s.instrument)} title={t("Read-only: MT5's tick-value fields and order_calc_profit; no order")}><T>Diagnose</T></Button>
                : null },
            ]}
          />
        )}
      </QueryView>
      {diagnose && <DiagnosticsDialog instrument={diagnose} onClose={() => setDiagnose(null)} />}
    </Card>
  );
}

function DiagnosticsDialog({ instrument, onClose }: { instrument: string; onClose: () => void }) {
  const t = useT();
  const query = useQuery({ queryKey: ["symbol-diagnostics", instrument], queryFn: () => api.symbolDiagnostics(instrument), staleTime: 0 });
  return (
    <Modal title={t("{instrument}: tick value diagnostics", { instrument })} onClose={onClose} labelledBy="diag-title">
      <QueryView query={query}>
        {(d) => (
          <div className="space-y-3 text-xs">
            <p className={cx("rounded-md border p-2", d.matches.trade_tick_value === false ? "border-amber-500/40 text-amber-500" : "border-line text-ink-2")}>{d.verdict}</p>
            <KeyValue items={[
              ["trade_tick_value", String(d.fields.trade_tick_value ?? DASH)],
              ["trade_tick_value_profit / loss", `${d.fields.trade_tick_value_profit ?? DASH} / ${d.fields.trade_tick_value_loss ?? DASH}`],
              ["trade_tick_size · contract", `${d.fields.trade_tick_size ?? DASH} · ${d.fields.trade_contract_size ?? DASH}`],
              ["trade_calc_mode · currency_profit", `${d.fields.trade_calc_mode ?? DASH} · ${d.fields.currency_profit ?? DASH}`],
              ["tick size x contract", d.tick_value_contract === null ? DASH : formatNumber(d.tick_value_contract, 4)],
              ["MT5 order_calc_profit implies", d.tick_value_mt5_calc === null ? DASH : formatNumber(d.tick_value_mt5_calc, 4)],
            ]} />
            <table className="w-full text-right">
              <thead className="text-ink-3"><tr><th className="text-left"><T>Side</T></th><th><T>Lots</T></th><th><T>Open → close</T></th><th><T>MT5 profit</T></th><th><T>Implied tick value</T></th></tr></thead>
              <tbody>
                {d.calc.map((r) => (
                  <tr key={`${r.side}-${r.volume}`} className="num">
                    <td className="text-left">{r.side}</td><td>{r.volume}</td>
                    <td>{formatPrice(r.price_open, instrument)} → {formatPrice(r.price_close, instrument)}</td>
                    <td>{r.profit === null ? (r.error ?? DASH) : formatNumber(r.profit, 2)}</td>
                    <td>{r.implied_tick_value === null ? DASH : formatNumber(r.implied_tick_value, 4)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="text-ink-3">{t("The price moves {move} against each position.", { move: d.move })} {d.note}.</p>
          </div>
        )}
      </QueryView>
    </Modal>
  );
}

function QuoteHistory({ instrument }: { instrument: string }) {
  const t = useT();
  const history = useMarketHistory(instrument);
  return (
    <Card title={t("{instrument} · recorded quotes", { instrument })} subtitle="Bid as read from the gateway (one point per poll)">
      <QueryView query={history}>
        {(rows) => (
          <LineChart
            label={`${instrument} bid`}
            digits={priceDigits(instrument)}
            series={[{ name: `${instrument} bid (${rows[0]?.data_origin ?? "unavailable"})`, className: "stroke-ink", points: rows.map((r) => ({ t: Date.parse(r.observed_at), v: r.bid })) }]}
          />
        )}
      </QueryView>
    </Card>
  );
}

export function PositionsCard() {
  const t = useT();
  const positions = usePositions();
  return (
    <Card title="Open positions" actions={positions.data && <OriginBadge origin={positions.data.origin} />} padded={false}>
      <QueryView query={positions}>
        {(p) =>
          p.available ? (
            <DataTable
              rows={p.items}
              rowKey={(r) => r.position_id}
              empty={<EmptyState title="No open positions" />}
              columns={[
                { key: "symbol", header: "Symbol", cell: (r) => <span className="font-medium text-ink">{r.symbol}</span> },
                { key: "side", header: "Side", cell: (r) => r.side },
                { key: "volume", header: "Lots", align: "right", cell: (r) => <span className="num">{formatNumber(r.volume)}</span> },
                { key: "open", header: "Open", align: "right", cell: (r) => <span className="num">{formatPrice(r.open_price, r.symbol)}</span> },
                { key: "sl", header: "SL", align: "right", cell: (r) => <span className="num">{formatPrice(r.sl, r.symbol)}</span> },
                { key: "tp", header: "TP", align: "right", cell: (r) => <span className="num">{formatPrice(r.tp, r.symbol)}</span> },
                { key: "pnl", header: "P&L", align: "right", cell: (r) => <Money value={r.profit} origin={p.origin} signed /> },
              ]}
            />
          ) : (
            <EmptyState title="Positions unknown">{t("{detail} — an unknown portfolio is never shown as empty.", { detail: p.detail ?? "" })}</EmptyState>
          )
        }
      </QueryView>
    </Card>
  );
}

export function DealsCard() {
  const deals = useDeals();
  return (
    <Card title="Closed positions (7 days)" actions={deals.data && <OriginBadge origin={deals.data.origin} />} padded={false}>
      <QueryView query={deals}>
        {(d) =>
          d.available ? (
            <DataTable
              rows={d.items}
              rowKey={(r) => `${r.position_id}-${r.close_time}`}
              dense
              empty={<EmptyState title="No closed positions in the last 7 days" />}
              columns={[
                { key: "closed", header: "Closed", cell: (r) => <Timestamp iso={r.close_time} /> },
                { key: "symbol", header: "Symbol", cell: (r) => r.symbol },
                { key: "side", header: "Side", cell: (r) => r.side },
                { key: "volume", header: "Lots", align: "right", cell: (r) => <span className="num">{formatNumber(r.volume)}</span> },
                { key: "profit", header: "Profit", align: "right", cell: (r) => <Money value={r.profit} origin={d.origin} signed /> },
                { key: "reason", header: "Reason", cell: (r) => titleCase(r.reason), hideBelow: "md" },
              ]}
            />
          ) : (
            <EmptyState title="Deal history unavailable">{d.detail}</EmptyState>
          )
        }
      </QueryView>
    </Card>
  );
}

const REASONS: Record<string, string> = {
  take_profit: "Take profit", stop_loss: "Stop loss", expired: "Time limit", opposite_signal: "Opposite signal",
};

/** PAPER positions opened from approved real AI signals (plan step 3). Never broker orders. */
function SignalPaperCard() {
  const tt = useT();
  const paper = useSignalPaper();
  return (
    <Card title="Signal paper trading" subtitle="Real AI signals that passed the final entry check, simulated on live DEMO quotes — never sent to a broker"
      actions={<OriginBadge origin="paper" />} padded={false}>
      <QueryView query={paper}>
        {(p) => p.open.length === 0 && p.closed_trades === 0 && !(p.excluded?.length) ? (
          <div className="p-4">
            <EmptyState title="No signal paper positions yet" compact>
              <T>A real analysis whose final signal is BUY or SELL can open one here: two agreeing agents, the preliminary risk check and the final entry check at the live price.</T>
            </EmptyState>
          </div>
        ) : (
          <div>
            <div className="grid grid-cols-2 gap-4 border-b border-line p-4 md:grid-cols-5">
              <KeyValue items={[["Balance", <Money key="b" value={p.balance} origin="paper" />]]} />
              <KeyValue items={[["Realized P&L", <Money key="r" value={p.realized_pnl} origin="paper" signed />]]} />
              <KeyValue items={[["Closed", p.closed_trades]]} />
              <KeyValue items={[["Win rate", p.win_rate === null ? DASH : formatPercent(p.win_rate)]]} />
              <KeyValue items={[["Open", p.open.length]]} />
            </div>
            {p.risk && (
              <p className="border-b border-line px-4 py-2 text-xs text-ink-3" title={tt("F17-B1: the PAPER risk guards (daily loss, trades per day, open positions and risk, drawdown) read only this ledger; trades placed by hand on the DEMO account never count.")}>
                {tt("PAPER risk ({day} UTC): P&L today", { day: p.risk.day })} <Money value={p.risk.pnl_today} origin="paper" signed />
                {p.risk.pnl_today_fraction !== null && <> ({formatPercent(p.risk.pnl_today_fraction, 2)})</>}
                {" · "}{tt("trades today {n}", { n: p.risk.trades_today })}
                {" · "}{tt("open {n} at risk {risk}", { n: p.risk.open_positions, risk: formatNumber(p.risk.open_risk, 2) })}
                {p.risk.open_risk_fraction !== null && <> ({formatPercent(p.risk.open_risk_fraction, 2)})</>}
                {" · "}{tt("drawdown {pct}", { pct: formatPercent(p.risk.drawdown, 2) })}
              </p>
            )}
            {(p.equity_curve?.length ?? 0) >= 2 && (
              <div className="border-b border-line p-4">
                <EquityChart points={p.equity_curve!} marks={p.equity_marks ?? []} baseline={p.initial_balance} height={200} />
              </div>
            )}
            <DataTable
              rows={[...p.open, ...p.recent_closed]}
              rowKey={(t) => t.id}
              dense
              columns={[
                { key: "opened", header: "Opened", cell: (t) => <Timestamp iso={t.opened_at} /> },
                { key: "instrument", header: "Instrument", cell: (t) => <span className="font-medium text-ink">{t.instrument}</span> },
                { key: "side", header: "Side", cell: (t) => <ActionBadge action={t.side} /> },
                { key: "volume", header: "Lots", align: "right", cell: (t) => <span className="num">{t.volume}</span> },
                { key: "entry", header: "Entry", align: "right", cell: (t) => <span className="num">{formatPrice(t.entry_price, t.instrument)}</span> },
                { key: "sl", header: "SL / TP", align: "right", hideBelow: "md",
                  cell: (t) => <span className="num text-xs">{formatPrice(t.stop_loss, t.instrument)} / {t.take_profit === null ? DASH : formatPrice(t.take_profit, t.instrument)}</span> },
                { key: "status", header: "Status", cell: (t) => t.status === "open"
                  ? <span className="text-xs"><T>open · until</T> <Timestamp iso={t.expires_at} /></span>
                  : <span className="text-xs">{tt("{reason} at {price}", { reason: REASONS[t.close_reason ?? ""] ? tt(REASONS[t.close_reason ?? ""]!) : t.close_reason ?? "", price: t.exit_price === null ? DASH : formatPrice(t.exit_price, t.instrument) })}
                      {t.sizing?.exit_slippage != null && Math.abs(t.sizing.exit_slippage) > 0 && (
                        <span className={t.sizing.exit_slippage > 0 ? "text-amber-500" : "text-ink-3"}> · {tt("slippage")} {formatPrice(t.sizing.exit_slippage, t.instrument)}</span>
                      )}
                    </span> },
                { key: "risk", header: "Risk at SL", align: "right", hideBelow: "lg",
                  cell: (t) => t.sizing?.loss_at_stop == null ? <span className="text-xs text-ink-3">{DASH}</span> : (
                    <span className="num text-xs" title={[
                      tt("contract {contract} · tick {tick} · tick value used {used} (reported {reported}; {source})", { contract: t.sizing.contract_size ?? "?", tick: t.sizing.tick_size ?? "?", used: t.sizing.tick_value_used ?? "?", reported: t.sizing.tick_value_reported ?? "?", source: t.sizing.tick_value_source ?? "?" }),
                      tt("SL distance {distance} (minimum {minimum}) · spread {spread} · ATR(14) {atr}", { distance: t.sizing.proposed_sl_distance ?? "?", minimum: t.sizing.minimum_sl_distance ?? "?", spread: t.sizing.spread_at_entry ?? "?", atr: t.sizing.atr_at_entry ?? "?" }),
                      ...(t.sizing.structure_stop ? [t.sizing.structure_stop.adjusted
                        ? tt("Structure stop: widened to {distance} beyond the swing at {price} (size reduced)", { distance: t.sizing.used_sl_distance ?? "?", price: t.sizing.structure_stop.level?.price ?? "?" })
                        : tt("Structure stop: kept ({detail})", { detail: t.sizing.structure_stop.level ? tt("swing at {price}", { price: t.sizing.structure_stop.level.price }) : t.sizing.structure_stop.note ?? tt("no swing") })] : []),
                    ].join("\n")}>
                      {formatNumber(t.sizing.loss_at_stop, 2)} ({t.sizing.risk_pct == null ? DASH : formatPercent(t.sizing.risk_pct, 2)})
                    </span>
                  ) },
                { key: "pnl", header: "P&L", align: "right", cell: (t) => <Money value={t.profit} origin="paper" signed /> },
              ]}
            />
            {(p.excluded?.length ?? 0) > 0 && (
              <p className="px-4 pt-2 text-[11px] text-amber-500">
                {tt("{n} position(s) left out of every statistic (sized before the tick-value check): {list}.", { n: p.excluded!.length, list: p.excluded!.map((t) => `${t.side} ${t.volume} ${t.instrument}`).join(", ") })}
              </p>
            )}
            <p className="px-4 py-2 text-[11px] text-ink-3">{p.notice} {tt("Open positions show the unrealized result at the last fresh price.")}</p>
          </div>
        )}
      </QueryView>
    </Card>
  );
}

function PaperCard() {
  const paper = usePaper();
  return (
    <Card title="Paper-trading results" subtitle="Simulated by scripts/run_paper_cycle.py — not broker results" actions={<OriginBadge origin="paper" />} padded={false}>
      <QueryView query={paper}>
        {(p) =>
          p.available ? (
            <div>
              <div className="grid grid-cols-2 gap-4 border-b border-line p-4 md:grid-cols-5">
                <KeyValue items={[["Initial", <Money key="i" value={p.initial_balance} origin="paper" />]]} />
                <KeyValue items={[["Balance", <Money key="b" value={p.balance} origin="paper" />]]} />
                <KeyValue items={[["Equity", <Money key="e" value={p.equity} origin="paper" />]]} />
                <KeyValue items={[["Realized P&L", <Money key="r" value={p.realized_pnl} origin="paper" signed />]]} />
                <KeyValue items={[["Updated", <Timestamp key="u" iso={p.updated_at} />]]} />
              </div>
              <DataTable
                rows={[...p.open_orders, ...p.recent_closed]}
                rowKey={(o) => o.id}
                dense
                columns={[
                  { key: "status", header: "Status", cell: (o) => <Badge tone={o.status === "open" ? "info" : "neutral"}>{o.status.toUpperCase()}</Badge> },
                  { key: "instrument", header: "Instrument", cell: (o) => o.instrument },
                  { key: "side", header: "Side", cell: (o) => o.side },
                  { key: "volume", header: "Lots", align: "right", cell: (o) => <span className="num">{formatNumber(o.volume)}</span> },
                  { key: "entry", header: "Entry", align: "right", cell: (o) => <span className="num">{formatPrice(o.entry_price, o.instrument)}</span> },
                  { key: "exit", header: "Exit", align: "right", cell: (o) => <span className="num">{formatPrice(o.exit_price, o.instrument)}</span> },
                  { key: "profit", header: "Profit", align: "right", cell: (o) => <Money value={o.profit} origin="paper" signed /> },
                  { key: "origin", header: "Origin", cell: (o) => <OriginBadge origin={o.data_origin} /> },
                ]}
              />
            </div>
          ) : (
            <EmptyState title="No paper-trading results yet">{p.note}</EmptyState>
          )
        }
      </QueryView>
    </Card>
  );
}

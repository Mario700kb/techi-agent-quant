// Phase 3.4: Binance Spot public market data in the Trading terminal (read-only).
// Public prices only: no Binance key, no account, no balance and no order path behind any of
// this. Values carry the origin "market" (BINANCE · PUBLIC); with the feed off or failing the
// API's reason is shown, never an empty chart or a zero price.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { aiConfig } from "../api/client";
import { useCryptoBars, useCryptoHealth, useCryptoInstruments, useCryptoPaper, useCryptoStrategy, useCryptoTick, useSignals } from "../api/hooks";
import type { CryptoHealth, CryptoInstrumentView, CryptoLedger } from "../api/types";
import { DASH, formatDuration, formatNumber, formatPercent } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { CandleChart, CandleLegend, toCandles } from "./CandleChart";
import { LiveBadge, paperLevels, signalMarkers, TF_MINUTES, TIMEFRAMES, useLiveCandles, type ChartTimeframe } from "./market";
import { ActionBadge, Badge, Button, Card, cx, DataTable, EmptyState, FreshnessBadge, KeyValue, Loading, Modal, Notice, OriginBadge, QueryView, StatusPill, Timestamp } from "./ui";
import { errorText, useReauth } from "./reauth";

/** Decimal places from Binance's tick size (0.01 -> 2); 2 when unknown. */
export function tickDigits(tick: number | null | undefined): number {
  if (!tick || tick <= 0) return 2;
  return Math.min(8, Math.max(0, Math.round(-Math.log10(tick))));
}

export function formatCrypto(value: number | null | undefined, digits: number): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function CryptoTerminal() {
  const t = useT();
  const instruments = useCryptoInstruments();
  const health = useCryptoHealth();
  const [picked, setPicked] = useState<string | undefined>();
  const [timeframe, setTimeframe] = useState<ChartTimeframe>("M15");
  const [showEma, setShowEma] = useState(true);
  const [showVolume, setShowVolume] = useState(true);
  const rows = instruments.data ?? [];
  const selected = rows.find((r) => r.symbol === picked) ?? rows.find((r) => r.freshness.state === "fresh") ?? rows[0];
  return (
    <div className="space-y-4">
      {health.data && <FeedNotice health={health.data} />}
      {rows.length > 1 && (
        <div className="-mx-1 flex gap-1.5 overflow-x-auto px-1 pb-1 lg:hidden" role="tablist" aria-label={t("Crypto instruments")}>
          {rows.map((r) => (
            <button key={r.symbol} type="button" role="tab" aria-selected={r.symbol === selected?.symbol} onClick={() => setPicked(r.symbol)}
              className={cx("min-h-10 shrink-0 rounded-lg border px-3 text-left text-xs", r.symbol === selected?.symbol ? "border-sky-500/60 bg-sky-500/10 text-ink" : "border-line bg-surface text-ink-2")}>
              <span className="block font-semibold">{r.symbol}</span>
              <span className="num block text-[11px] text-ink-3">{formatCrypto(r.bid, tickDigits(r.tick_size))}</span>
            </button>
          ))}
        </div>
      )}
      <div className="grid gap-4 lg:grid-cols-[17rem_minmax(0,1fr)] 2xl:grid-cols-[18rem_minmax(0,1fr)_22rem]">
        <div className="order-3 min-w-0 lg:order-none lg:row-span-2 2xl:row-span-1">
          <Card title="Crypto instruments" subtitle="Binance Spot public prices. Only FRESH quotes are current prices. Times are UTC." padded={false}>
            <QueryView query={instruments}>
              {(data) => (
                <ul className="divide-y divide-line">
                  {data.map((r) => (
                    <li key={r.symbol}>
                      <InstrumentRow row={r} active={r.symbol === selected?.symbol} onPick={() => setPicked(r.symbol)} />
                    </li>
                  ))}
                </ul>
              )}
            </QueryView>
          </Card>
        </div>
        <div className="order-1 min-w-0 lg:order-none">
          {selected ? (
            <CryptoChartCard row={selected} timeframe={timeframe} onTimeframe={setTimeframe} showEma={showEma} showVolume={showVolume}
              onEma={() => setShowEma((v) => !v)} onVolume={() => setShowVolume((v) => !v)} />
          ) : instruments.isPending ? <Loading /> : <Card title="Chart"><EmptyState title="No crypto instruments configured" /></Card>}
        </div>
        <div className="order-2 grid min-w-0 gap-4 md:grid-cols-2 lg:order-none lg:col-start-2 2xl:col-start-auto 2xl:grid-cols-1 2xl:content-start">
          {health.data && <EngineCard health={health.data} />}
          {selected && <RulesCard row={selected} />}
          {health.data && <FeedCard health={health.data} />}
        </div>
      </div>
      <StrategyCard />
      <CryptoPaperCard />
    </div>
  );
}

const LEDGERS: [CryptoLedger, string][] = [["binance_rule", "Trend rule"], ["binance_veto", "Rule + AI veto"], ["binance_spot", "AI-first"]];

/** Crypto plan phase 2: the three crypto PAPER ledgers on the same days and the same costs. */
export function StrategyCard() {
  const t = useT();
  const strategy = useCryptoStrategy();
  return (
    <Card title="Strategy comparison" subtitle="Same days, same costs: the daily trend rule alone, the rule with the AI veto, and AI-first" padded={false}>
      <QueryView query={strategy}>
        {(s) => (
          <div>
            {!s.enabled && <div className="p-4"><Notice tone="info" title={t("The trend strategy is off in the crypto profile")} /></div>}
            <DataTable
              rows={LEDGERS.map(([key, label]) => ({ key, label, ...s.ledgers[key] }))}
              rowKey={(row) => row.key}
              dense
              columns={[
                { key: "ledger", header: "Ledger", cell: (row) => <span className="font-medium text-ink">{t(row.label)}</span> },
                { key: "balance", header: "Balance", align: "right", cell: (row) => <span className="num">{usdt(row.balance)}</span> },
                { key: "pnl", header: "Realized P&L", align: "right", cell: (row) => <span className={cx("num", row.realized_pnl > 0 ? "text-emerald-400" : row.realized_pnl < 0 ? "text-rose-400" : "")}>{usdt(row.realized_pnl, true)}</span> },
                { key: "closed", header: "Closed", align: "right", cell: (row) => <span className="num">{row.closed_trades}</span> },
                { key: "win", header: "Win rate", align: "right", cell: (row) => <span className="num">{row.win_rate === null ? DASH : formatPercent(row.win_rate)}</span> },
                { key: "open", header: "Open", align: "right", cell: (row) => <span className="num">{row.open_positions}</span> },
                { key: "dd", header: "Drawdown", align: "right", cell: (row) => <span className="num">{formatPercent(row.drawdown, 1)}</span> },
              ]}
            />
            <ul className="divide-y divide-line border-t border-line text-xs">
              {Object.entries(s.symbols).map(([symbol, d]) => (
                <li key={symbol} className="space-y-1 px-4 py-2.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-ink">{symbol}</span>
                    <span className="text-ink-3">D1 {d.day}</span>
                    <Badge tone={d.wants_long ? "ok" : "neutral"}>{d.wants_long ? t("TREND: LONG") : t("TREND: FLAT")}</Badge>
                    <span className="num text-ink-2">{t("{n} of 12 rules long", { n: d.rules_long.length })}</span>
                  </div>
                  <div className="grid gap-0.5 text-ink-3 sm:grid-cols-2">
                    <span>{t("Trend rule")}: {d.ledgers.binance_rule ?? DASH}</span>
                    <span>{t("Rule + AI veto")}: {d.ledgers.binance_veto ?? DASH}
                      {d.veto?.votes && <> · {Object.entries(d.veto.votes).map(([a, v]) => `${a} ${v}`).join(", ")}</>}</span>
                  </div>
                </li>
              ))}
              {Object.keys(s.symbols).length === 0 && <li className="px-4 py-3 text-ink-3">{t("No daily decision yet: the first comes after the next daily close (00:00 UTC).")}</li>}
            </ul>
          </div>
        )}
      </QueryView>
    </Card>
  );
}

const usdt = (value: number | null | undefined, signed = false) =>
  value === null || value === undefined ? DASH : `${signed && value > 0 ? "+" : ""}${formatNumber(value, 2)} USDT`;

const CLOSE_REASONS: Record<string, string> = { take_profit: "take profit", stop_loss: "stop loss", expired: "time limit", opposite_signal: "SELL signal", signal: "trend exit", kill_switch: "kill switch" };

/** Phase 3.5: the separate crypto PAPER ledger (Binance Spot rules: long only, no leverage, fees). */
export function CryptoPaperCard() {
  const t = useT();
  const [ledger, setLedger] = useState<CryptoLedger>("binance_rule");
  const paper = useCryptoPaper(ledger);
  return (
    <Card title="Crypto paper trading" subtitle="Binance prices · Spot rules: long only, no leverage, 0.1 % fee per side · never sent to an exchange"
      actions={<OriginBadge origin="paper" />} padded={false}>
      <div className="flex flex-wrap gap-1.5 border-b border-line px-4 py-2" role="tablist" aria-label={t("Ledger")}>
        {LEDGERS.map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={ledger === key} onClick={() => setLedger(key)}
            className={cx("min-h-8 rounded-md px-2.5 text-xs font-semibold", ledger === key ? "bg-surface-2 text-ink ring-1 ring-line" : "text-ink-3 hover:text-ink")}>
            {t(label)}
          </button>
        ))}
      </div>
      <QueryView query={paper}>
        {(p) => p.open.length === 0 && p.closed_trades === 0 ? (
          <div className="p-4">
            <EmptyState title="No crypto paper positions yet" compact>
              {ledger === "binance_spot"
                ? t("A real analysis of BTCUSDT or ETHUSDT whose final signal is BUY can open one here: two agreeing agents, the preliminary risk check and the final entry check at the live price. A SELL only closes an open position.")
                : t("The daily trend rule opens one here when at least 6 of its 12 rules are long, and closes it when fewer are, or at the stop.")}
            </EmptyState>
          </div>
        ) : (
          <div>
            <div className="grid grid-cols-2 gap-4 border-b border-line p-4 md:grid-cols-5">
              <KeyValue items={[["Balance", <span key="b" className="num">{usdt(p.balance)}</span>]]} />
              <KeyValue items={[["Realized P&L", <span key="r" className={cx("num", p.realized_pnl > 0 ? "text-emerald-400" : p.realized_pnl < 0 ? "text-rose-400" : "")}>{usdt(p.realized_pnl, true)}</span>]]} />
              <KeyValue items={[["Closed", p.closed_trades]]} />
              <KeyValue items={[["Win rate", p.win_rate === null ? DASH : formatPercent(p.win_rate)]]} />
              <KeyValue items={[["Open", p.open.length]]} />
            </div>
            <DataTable
              rows={[...p.open, ...p.recent_closed]}
              rowKey={(row) => row.id}
              dense
              columns={[
                { key: "opened", header: "Opened", cell: (row) => <Timestamp iso={row.opened_at} /> },
                { key: "instrument", header: "Instrument", cell: (row) => <span className="font-medium text-ink">{row.instrument}</span> },
                { key: "side", header: "Side", cell: (row) => <ActionBadge action={row.side} /> },
                { key: "qty", header: "Quantity", align: "right", cell: (row) => <span className="num">{row.volume}</span> },
                { key: "entry", header: "Entry", align: "right", cell: (row) => <span className="num">{formatCrypto(row.entry_price, 2)}</span> },
                { key: "sl", header: "SL / TP", align: "right", hideBelow: "md",
                  cell: (row) => <span className="num text-xs">{formatCrypto(row.stop_loss, 2)} / {row.take_profit === null ? DASH : formatCrypto(row.take_profit, 2)}</span> },
                { key: "status", header: "Status", cell: (row) => row.status === "open"
                  ? <span className="text-xs"><T>open · until</T> <Timestamp iso={row.expires_at} /></span>
                  : <span className="text-xs">{t(CLOSE_REASONS[row.close_reason ?? ""] ?? row.close_reason ?? "")} · {formatCrypto(row.exit_price, 2)}</span> },
                { key: "pnl", header: "P&L (after fees)", align: "right",
                  cell: (row) => <span className={cx("num", (row.profit ?? 0) > 0 ? "text-emerald-400" : (row.profit ?? 0) < 0 ? "text-rose-400" : "text-ink-3")}>{usdt(row.profit, true)}</span> },
              ]}
            />
            <p className="px-4 py-2 text-[11px] text-ink-3">{t(p.notice)}</p>
          </div>
        )}
      </QueryView>
    </Card>
  );
}

function InstrumentRow({ row, active, onPick }: { row: CryptoInstrumentView; active: boolean; onPick: () => void }) {
  const tick = useCryptoTick(row.symbol);
  const digits = tickDigits(row.tick_size);
  const bid = tick?.available ? tick.bid : row.bid;
  const ask = tick?.available ? tick.ask : row.ask;
  return (
    <button type="button" onClick={onPick} aria-pressed={active}
      className={cx("grid w-full grid-cols-[1fr_auto] gap-x-2 gap-y-0.5 px-3 py-2.5 text-left hover:bg-surface-2", active && "bg-sky-500/8")}>
      <span className="min-w-0">
        <span className="block text-sm font-semibold text-ink">{row.symbol}</span>
        <span className="block truncate font-mono text-[11px] text-ink-3">{row.base_asset ?? DASH} / {row.quote_asset ?? DASH} · {row.status ?? DASH}</span>
      </span>
      <span className="text-right">
        <span className="num block text-sm text-ink">{formatCrypto(bid, digits)}</span>
        <span className="num block text-[11px] text-ink-3">{formatCrypto(ask, digits)}</span>
      </span>
      <span className="col-span-2 flex flex-wrap items-center gap-1.5 text-[11px] text-ink-3">
        <FreshnessBadge freshness={row.freshness.state} detail={row.freshness.detail} />
        {row.origin !== "unavailable" && <OriginBadge origin={row.origin} />}
        <span className="num">{formatDuration(row.freshness.age_seconds)}</span>
        {row.freshness.state !== "fresh" && <span className="w-full [overflow-wrap:anywhere]">{row.freshness.detail}</span>}
      </span>
    </button>
  );
}

function CryptoChartCard({ row, timeframe, onTimeframe, showEma, showVolume, onEma, onVolume }: {
  row: CryptoInstrumentView;
  timeframe: ChartTimeframe;
  onTimeframe: (tf: ChartTimeframe) => void;
  showEma: boolean;
  showVolume: boolean;
  onEma: () => void;
  onVolume: () => void;
}) {
  const t = useT();
  const tick = useCryptoTick(row.symbol);
  const day = useCryptoBars(row.symbol, "H1", 48, 60_000);
  const digits = tickDigits(row.tick_size);
  const bid = tick?.available ? tick.bid : row.bid;
  const ask = tick?.available ? tick.ask : row.ask;
  const today = new Date().toISOString().slice(0, 10);
  const first = day.data?.bars.find((b) => b.time.slice(0, 10) === today);
  const change = first && bid ? bid / first.open - 1 : null;
  return (
    <Card padded={false}>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-3 py-3 sm:px-4">
        <div className="min-w-0">
          <div className="text-lg font-semibold text-ink sm:text-xl">{row.symbol}</div>
          <div className="text-xs text-ink-3"><T>Binance Spot · public market data · no account</T></div>
        </div>
        <div>
          <div className="num text-xl font-semibold text-ink sm:text-2xl">{formatCrypto(bid, digits)}</div>
          <div className={cx("num text-xs", change === null ? "text-ink-3" : change >= 0 ? "text-emerald-400" : "text-rose-400")}>
            {change === null ? t("day change —") : t("{change} today (UTC)", { change: `${change >= 0 ? "+" : "−"}${Math.abs(change * 100).toFixed(2)}%` })}
          </div>
        </div>
        <dl className="hidden grid-cols-[auto_auto] gap-x-2 text-xs sm:grid">
          <dt className="text-ink-3"><T>Ask</T></dt><dd className="num text-ink">{formatCrypto(ask, digits)}</dd>
          <dt className="text-ink-3"><T>Spread</T></dt><dd className="num text-ink">{bid !== null && ask !== null ? formatCrypto(ask - bid, digits) : DASH}</dd>
        </dl>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <FreshnessBadge freshness={row.freshness.state} detail={row.freshness.detail} />
          <OriginBadge origin="market" />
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
        <CryptoChart symbol={row.symbol} timeframe={timeframe} digits={digits} showEma={showEma} showVolume={showVolume} />
        <div className="mt-2 space-y-1">
          <CandleLegend />
          <p className="text-[11px] text-ink-3"><T>Candles and prices come from Binance's public market data (no key, no account). The last candle moves with the live bid, read every 2 s; the bars before it are closed.</T></p>
        </div>
      </div>
    </Card>
  );
}

function useChartHeight(): number {
  const pick = () => (typeof window === "undefined" ? 460 : window.innerWidth < 640 ? 320 : window.innerWidth < 1024 ? 400 : 480);
  const [height, setHeight] = useState(pick);
  useEffect(() => {
    const onResize = () => setHeight(pick());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return height;
}

export function CryptoChart({ symbol, timeframe, digits, showEma, showVolume }: { symbol: string; timeframe: string; digits: number; showEma: boolean; showVolume: boolean }) {
  const t = useT();
  const height = useChartHeight();
  const bars = useCryptoBars(symbol, timeframe, 200);
  const tick = useCryptoTick(symbol);
  const signals = useSignals({ instrument: symbol, limit: 100 });
  const paper = useCryptoPaper();
  const completed = useMemo(() => toCandles(bars.data?.bars ?? []), [bars.data]);
  const forming = useMemo(() => (bars.data?.forming ? toCandles([bars.data.forming])[0] ?? null : null), [bars.data]);
  const { candles } = useLiveCandles(symbol, timeframe, completed, forming, tick);
  if (bars.isPending) return <Loading label="Loading candles" />;
  if (bars.isError || !bars.data) return <EmptyState title="Candles unavailable">{t("The API could not be reached for {instrument} candles.", { instrument: symbol })}</EmptyState>;
  if (!bars.data.available || bars.data.bars.length < 2) {
    return (
      <EmptyState title={t("No {timeframe} candles for {instrument}", { timeframe, instrument: symbol })} compact>
        {bars.data.detail ?? t("Binance returned no candles.")} {t("Nothing is drawn without real candles.")}
      </EmptyState>
    );
  }
  return (
    <CandleChart candles={candles} digits={digits} tfMinutes={TF_MINUTES[timeframe] ?? 15} height={height} showEma={showEma} showVolume={showVolume}
      livePrice={tick?.available && tick.bid !== null ? tick.bid : null} initialCount={110}
      markers={signalMarkers(signals.data?.items, t)} levels={paperLevels(paper.data?.open, symbol)}
      label={t("{instrument} {timeframe} candlestick chart, Binance public data", { instrument: symbol, timeframe })} toolbar={<LiveBadge tick={tick} />} />
  );
}

function RulesCard({ row }: { row: CryptoInstrumentView }) {
  const t = useT();
  return (
    <Card title={t("{symbol} · exchange rules", { symbol: row.symbol })} subtitle="From Binance exchangeInfo, refreshed every 6 h">
      <KeyValue items={[
        ["Status", row.status ? <Badge key="s" tone={row.status === "TRADING" ? "ok" : "warn"}>{row.status}</Badge> : DASH],
        ["Tick size", <span key="t" className="num">{row.tick_size ?? DASH}</span>],
        ["Lot step", <span key="l" className="num">{row.step_size ?? DASH}</span>],
        ["Minimum order value", <span key="m" className="num">{row.min_notional !== null ? `${formatNumber(row.min_notional)} ${row.quote_asset ?? ""}` : DASH}</span>],
        ["Last closed M15 candle", row.last_closed_candle ? <Timestamp key="c" iso={row.last_closed_candle} /> : DASH],
        ["Open gaps", <span key="g" className="num">{row.open_gaps}</span>],
        ...(row.unknown_filters.length ? [["Other filters", <span key="u" className="font-mono text-[11px]">{row.unknown_filters.join(", ")}</span>] as [string, React.ReactNode]] : []),
      ]} />
    </Card>
  );
}

export function FeedCard({ health }: { health: CryptoHealth }) {
  const t = useT();
  const share = health.rate_limit?.used_share;
  return (
    <Card title="Binance feed" subtitle="Public market data only: no key, no account, no orders">
      <KeyValue items={[
        ["State", <StatusPill key="s" state={health.state} />],
        ["Detail", <span key="d" className="text-xs [overflow-wrap:anywhere]">{health.detail}</span>],
        ["Host", <span key="h" className="font-mono text-[11px]">{health.host}</span>],
        ["Reachability check", health.gate_passed_on ?? t("not recorded")],
        ["Request weight used", share !== undefined && share !== null ? `${formatPercent(share)} ${t("of")} ${health.rate_limit?.limit ?? "?"}/min` : DASH],
        ["Clock difference", health.clock_skew_ms !== null ? `${health.clock_skew_ms} ms` : DASH],
        ["Last answer", health.last_success_at ? <Timestamp key="a" iso={health.last_success_at} /> : DASH],
        ["Closed candles stored", <span key="c" className="num">{health.candles_stored}</span>],
        ["Candles changed after closing", <span key="x" className="num" title={t("Binance sent a different final version of a candle already stored; the first version is kept and reported")}>{health.conflicts}</span>],
      ]} />
    </Card>
  );
}

function FeedNotice({ health }: { health: CryptoHealth }) {
  const t = useT();
  if (!health.enabled) {
    return (
      <Notice tone="info" title={t("The Binance feed is off")}>
        {t("Crypto prices appear here once the operator enables the Binance public market-data feed on the server (MAQ_BINANCE_ENABLED=1). It needs no key and cannot place orders.")}
      </Notice>
    );
  }
  if (health.state === "connected") return null;
  return <Notice tone={health.state === "error" ? "bad" : "warn"} title={t("Binance feed: {state}", { state: t(health.state.replace("_", " ")) })}>{health.detail}</Notice>;
}

/** Crypto plan phase 0: the crypto engine's own kill switch (MT5 is never touched from here). */
export function EngineCard({ health }: { health: CryptoHealth }) {
  const t = useT();
  const client = useQueryClient();
  const reauth = useReauth(false, [["crypto-health"]]);
  const [stopping, setStopping] = useState(false);
  const [mode, setMode] = useState<"halt_new" | "flatten">("halt_new");
  const [error, setError] = useState<string | null>(null);
  const halt = health.halt;
  const state = halt?.crypto ?? halt?.global ?? null;
  const stop = async () => {
    setError(null);
    try {
      await aiConfig.setCryptoHalt({}, true, mode, "stopped from the dashboard");
      setStopping(false);
      void client.invalidateQueries({ queryKey: ["crypto-health"] });
    } catch (failure) {
      setError(errorText(failure));
    }
  };
  const resume = () => reauth.ask({
    title: "Resume the crypto engine", confirmLabel: "Resume", danger: true,
    detail: t("New crypto analyses and PAPER positions become possible again. MT5 is not affected."),
    run: (r) => aiConfig.setCryptoHalt(r, false),
  });
  return (
    <Card title="Crypto engine" subtitle="Separate from MT5: stopping crypto never stops MT5">
      <div className="space-y-3 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          {halt?.halted
            ? <Badge tone="bad">{state?.mode === "flatten" ? t("STOPPED · closing PAPER positions") : t("STOPPED · no new positions")}</Badge>
            : <Badge tone="ok">{t("RUNNING")}</Badge>}
          {halt?.global && <Badge tone="bad">{t("global kill switch")}</Badge>}
        </div>
        {state && <p className="text-xs text-ink-3">{state.reason} · <Timestamp iso={state.engaged_at} /></p>}
        <div className="flex flex-wrap gap-2">
          {!halt?.crypto && <Button onClick={() => setStopping(true)}>{t("Stop crypto")}</Button>}
          {halt?.crypto && <Button tone="primary" onClick={resume}>{t("Resume crypto")}</Button>}
        </div>
        {halt?.global && <p className="text-xs text-ink-3">{t("The global kill switch stops every engine; it is released on the server, not from here.")}</p>}
      </div>
      {stopping && (
        <Modal title="Stop the crypto engine" onClose={() => setStopping(false)}>
          <div className="space-y-3 text-sm">
            <p className="text-ink-2">{t("No new crypto analysis or PAPER position will start. MT5 keeps running.")}</p>
            <label className="flex items-start gap-2"><input type="radio" checked={mode === "halt_new"} onChange={() => setMode("halt_new")} />
              <span>{t("Stop new positions only (open ones keep their stop loss and take profit)")}</span></label>
            <label className="flex items-start gap-2"><input type="radio" checked={mode === "flatten"} onChange={() => setMode("flatten")} />
              <span>{t("Stop and also end the open crypto PAPER positions at the next fresh price")}</span></label>
            {error && <p className="text-xs text-rose-400">{error}</p>}
            <div className="flex justify-end gap-2">
              <Button onClick={() => setStopping(false)}>{t("Cancel")}</Button>
              <Button tone="primary" onClick={() => void stop()}>{t("Stop crypto")}</Button>
            </div>
          </div>
        </Modal>
      )}
      {reauth.dialog}
    </Card>
  );
}

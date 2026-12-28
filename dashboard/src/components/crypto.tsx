// Phase 3.4: Binance Spot public market data in the Trading terminal (read-only).
// Public prices only: no Binance key, no account, no balance and no order path behind any of
// this. Values carry the origin "market" (BINANCE · PUBLIC); with the feed off or failing the
// API's reason is shown, never an empty chart or a zero price.
import { useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Icon } from "./icons";
import { StopScope } from "./StopScope";
import { aiConfig } from "../api/client";
import { useCryptoBars, useCryptoPaper, useCryptoStrategy, useCryptoTick, useSignals } from "../api/hooks";
import type { CryptoHealth, CryptoInstrumentView, CryptoLedger, MarketSource } from "../api/types";
import { DASH, formatNumber, formatPercent } from "../lib/format";
import { useT } from "../lib/i18n";
import { CandleChart, toCandles, useChartHeight } from "./CandleChart";
import { chartQuote, LiveBadge, paperLevels, signalMarkers, TF_MINUTES, useLiveCandles } from "./market";
import { Badge, Button, Card, cx, DataTable, EmptyState, KeyValue, Loading, Modal, Notice, QueryView, StatusPill, Timestamp } from "./ui";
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

/** Public market data: no terminal, no account. */
const BINANCE: MarketSource = { terminal_id: "Binance Spot", broker_server: null, account_type: null, account_login_masked: null };

export function CryptoChart({ symbol, timeframe, digits, height: given, full }: { symbol: string; timeframe: string; digits: number; height: number | null; full: boolean }) {
  const t = useT();
  const own = useChartHeight();
  const height = given ?? own;
  const bars = useCryptoBars(symbol, timeframe, 200);
  const tick = useCryptoTick(symbol);
  const signals = useSignals({ instrument: symbol, limit: 100 });
  const paper = useCryptoPaper();
  const completed = useMemo(() => toCandles(bars.data?.bars ?? []), [bars.data]);
  const forming = useMemo(() => (bars.data?.forming ? toCandles([bars.data.forming])[0] ?? null : null), [bars.data]);
  const { candles } = useLiveCandles(symbol, timeframe, completed, forming, tick);
  const { livePrice, staleQuote } = chartQuote(tick, t);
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
    <CandleChart candles={candles} digits={digits} tfMinutes={TF_MINUTES[timeframe] ?? 15} height={height} full={full} ema="var(--ink-3)" showEma={false}
      livePrice={livePrice} staleQuote={staleQuote} seriesKey={`${symbol}:${timeframe}`} source={BINANCE} initialCount={110}
      markers={signalMarkers(signals.data?.items, t)} levels={paperLevels(paper.data?.open, symbol)}
      label={t("{instrument} {timeframe} candlestick chart, Binance public data", { instrument: symbol, timeframe })} toolbar={<LiveBadge tick={tick} />} />
  );
}

export function RulesCard({ row }: { row: CryptoInstrumentView }) {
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

/** Crypto plan phase 0: the crypto engine's own kill switch (MT5 is never touched from here). */
export function CryptoStops({ health }: { health: CryptoHealth }) {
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
    <div data-keep="stop" className="space-y-2 text-sm">
      <div className="flex flex-wrap items-center gap-2 lg:justify-end">
        {!halt?.crypto && <Button size="lg" onClick={() => setStopping(true)}><span className="text-rose-400"><Icon name="stop" size={16} /></span>{t("Stop crypto")}</Button>}
        {halt?.crypto && <Button size="lg" onClick={resume}>{t("Resume crypto")}</Button>}
      </div>
      {halt?.halted && state && <p className="text-xs text-ink-3">{state.mode === "flatten" ? t("STOPPED · closing PAPER positions") : t("STOPPED · no new positions")} · {state.reason} · <Timestamp iso={state.engaged_at} /></p>}
      {halt?.global && <p className="text-xs text-ink-3">{t("The global kill switch stops every engine; it is released on the server, not from here.")}</p>}
      {stopping && (
        <Modal title="Stop the crypto engine" onClose={() => setStopping(false)}>
          <div className="space-y-3 text-sm">
            <StopScope items={[["Stops", "Crypto PAPER"], ["Keeps running", `${t("Intraday PAPER")}, ${t("Scalping Experimental PAPER")}`], ["Open positions", "depends on the choice below"]]} />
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
    </div>
  );
}

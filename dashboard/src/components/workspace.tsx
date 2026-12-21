// One workspace of the Trading Terminal (Figma V3.1): the engine's name and stops, its figures, its chart, what the operator checks beside it, and
// its records below in one card. A workspace reads its own terminal, ledger and quotes only. A position is drawn on the candles of the terminal
// and account that priced it, never on another's; one that cannot be placed stays in the tables and is named. Nothing here can reach a broker.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import type { ChartEvidence, ChartPosition, ChartSource, TradeChartView } from "../api/charts";
import { useBars, useLiveTick, useLiveTicks, useSignals } from "../api/hooks";
import { DASH, formatMoney, formatPrice, formatSigned, priceDigits } from "../lib/format";
import { useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { shortName } from "../lib/terminals";
import { CandleChart, CandleLegend, toCandles, useChartHeight, type ChartLevels, type ChartMarker, type ChartTrade } from "./CandleChart";
import { FULL_BOX, FullScreenButton, useFullScreen } from "./FullScreen";
import { chartQuote, LiveBadge, signalMarkers, sourceDiffers, TF_MINUTES, tickIsFresh, useForeignQuote, useLiveCandles } from "./market";
import { BLOCKER, REASON, REFUSAL, useCode } from "./scalping";
import { Badge, cx, EmptyState, Loading, Notice, NoRows } from "./ui";

export const XAUUSD = "XAUUSD";
export type Portfolio = "intraday" | "scalping";
const terminalOf = (x: { source?: ChartSource | null }) => x.source?.terminal_id || null; // null: not recorded, never guessed
const placed = (p: ChartPosition) => terminalOf(p) !== null && !!p.source.broker_server;
const EVIDENCE: Record<string, string> = { reliable: "Reliable", recorded: "Recorded", inconclusive: "Inconclusive", administrative: "Administrative", unknown: "Unknown" };
const kindOf = (e: ChartEvidence | null): ChartTrade["evidence"] => (e === "reliable" || e === "recorded" || e === "inconclusive" || e === "administrative" ? e : "unknown");
export const evidenceName = (e: ChartEvidence | null) => (e ? EVIDENCE[e] ?? e : DASH);

/** The frame of an engine: 3 px in its colour, the name, its facts, its stops and its figures. */
export function EngineHead({ engine, title, tags, state, words, facts, controls, sum, children }: {
  engine: "intraday" | "scalping" | "crypto"; title: string; tags?: ReactNode; state: ReactNode; words?: ReactNode; facts: ReactNode; controls: ReactNode; sum: ReactNode; children?: ReactNode;
}) {
  const t = useT();
  return (
    <section aria-label={t(title)} className={cx("rounded-xl border border-line bg-surface", engine === "intraday" && "shadow-[inset_0_3px_0_var(--engine-intraday)]", engine === "scalping" && "shadow-[inset_0_3px_0_var(--engine-scalping)]")}>
      <div className="grid items-center gap-4 px-4 py-3 lg:grid-cols-[minmax(0,1fr)_auto]">
        <div className="min-w-0">
          <div className="mb-1 flex flex-wrap items-center gap-2"><h2 className="text-[17px] font-semibold leading-6 text-ink">{t(title)}</h2>{tags}{state}{words && <span className="text-sm text-ink-3">{words}</span>}</div>
          {facts}
        </div>
        {controls}
      </div>
      {children}
      {sum}
    </section>
  );
}

interface ChartOptions { portfolio: Portfolio; instrument: string; shown: string | null; timeframe: string; ema50: boolean; signals: boolean; levels: boolean }

/** Bars, quote, positions and signals of one terminal, put on one chart. */
export function useWorkspaceChart(view: UseQueryResult<TradeChartView>, { portfolio, instrument, shown, timeframe, signals: showSignals, levels: showLevels }: ChartOptions) {
  const t = useT();
  const code = useCode();
  const intraday = portfolio === "intraday";
  const data = view.data;
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const bars = useBars(instrument, timeframe, 300, 15_000, shown ?? undefined, shown !== null); // nothing is requested before the terminal is known
  const ticks = useLiveTicks(1000, shown ?? undefined, shown !== null);
  const liveTick = useLiveTick(instrument, shown ?? undefined, shown !== null);
  const foreign = useForeignQuote(bars.data?.source, ticks.data?.source, () => void bars.refetch());
  const tick = foreign ? undefined : liveTick; // a quote of another account is neither the live price nor a forming update of these bars
  const ai = useSignals({ instrument, limit: 100 }, intraday); // the scalping workspace never reads the AI signals
  const completed = useMemo(() => toCandles(bars.data?.bars ?? []), [bars.data]);
  const forming = useMemo(() => (bars.data?.forming ? toCandles([bars.data.forming])[0] ?? null : null), [bars.data]);
  const { candles } = useLiveCandles(instrument, timeframe, completed, forming, tick, bars.data?.source);
  const { livePrice, staleQuote } = chartQuote(tick, t);
  const positions = instrument === (data?.instrument ?? XAUUSD) ? data?.positions ?? [] : [];
  const firstT = candles[0]?.t ?? null;
  const barsOk = !!bars.data && bars.data.available && bars.data.bars.length >= 2;
  const barsSource = barsOk ? bars.data!.source : undefined;
  const sameSource = (x: { source?: ChartSource | null }) => !!barsSource && terminalOf(x) !== null && terminalOf(x) === shown && !sourceDiffers(x.source, barsSource);
  const drawable = (p: ChartPosition) => placed(p) && sameSource(p);
  const selected = positions.find((p) => p.id === selectedId) ?? null;
  const selectedAt = selected?.opened_at ? Date.parse(selected.opened_at) : null;
  const older = selectedAt !== null && firstT !== null && drawable(selected!) && selectedAt < firstT;
  const focusT = selectedAt !== null && !older && drawable(selected!) ? selectedAt : undefined;
  const open = positions.filter((p) => p.status === "open");
  const result = (v: number | null) => (v === null ? DASH : `${formatSigned(v)}${data?.currency ? ` ${data.currency}` : ""}`);

  const levels: ChartLevels[] = !showLevels ? [] : positions.flatMap((p) => {
    if (!drawable(p) || !(p.status === "open" || p.id === selectedId) || p.opened_at === null || p.entry_price === null || p.stop_loss === null) return [];
    const n = open.indexOf(p) + 1;
    return [{ id: p.id, t: Date.parse(p.opened_at), side: p.side, entry: p.entry_price, sl: p.stop_loss, tp: p.take_profit, label: p.strategy,
      tag: n && (!intraday || open.length > 1) ? `#${n} ` : "", entryTag: n ? (intraday ? `#${n} ${p.side}` : null) : p.side, ...(p.closed_at ? { tEnd: Date.parse(p.closed_at) } : {}) }];
  });
  const trades: ChartTrade[] = positions.flatMap((p) => {
    if (!drawable(p) || p.status !== "closed" || p.opened_at === null || p.closed_at === null || p.entry_price === null || p.exit_price === null) return [];
    const tIn = Date.parse(p.opened_at);
    if (firstT === null || tIn < firstT) return []; // only the positions inside the loaded bars
    const text = [`${p.side} ${p.strategy}`, code(p.close_reason, REASON), t(evidenceName(p.evidence)), result(p.net)].join(" · ");
    return [{ id: p.id, side: p.side, tIn, tOut: Date.parse(p.closed_at), entry: p.entry_price, exit: p.exit_price, evidence: kindOf(p.evidence), text, result: p.net === null ? "unknown" : p.net > 0 ? "win" : p.net < 0 ? "loss" : "flat" }];
  });
  const markers: ChartMarker[] = !showSignals ? [] : intraday ? signalMarkers(ai.data?.items, t)
    : (data?.signals ?? []).filter(sameSource).map((s) => ({ t: Date.parse(s.at), action: s.side, approved: s.accepted, name: t("Signal"), detail: s.strategy ?? undefined,
      status: s.accepted ? t("accepted") : `${t("refused")}${s.code ? ` · ${code(s.code, REFUSAL)}` : ""}` }));
  return {
    instrument, timeframe, shown, bars, ticks, tick, candles, livePrice, staleQuote, levels, trades, markers, focusT, selected, selectedId, setSelectedId, older, open, barsOk,
    foreign, quoteProblem: shown !== null && !ticks.isPending && !foreign && !tickIsFresh(tick), notConfigured: ticks.data?.state === "not_configured",
    unrecorded: positions.filter((p) => !placed(p)).length,
    notDrawn: positions.filter((p) => placed(p) && (terminalOf(p) !== shown || sourceDiffers(p.source, barsSource))).length,
    ofShown: shown !== null && !bars.isPending && !barsOk ? positions.filter((p) => terminalOf(p) === shown).length : 0,
    sourceUnknown: (() => { const r = shown !== null && shown === data?.source.terminal_id ? data.source : bars.data?.source ?? undefined; return (r !== undefined && !r.broker_server && !r.account_login_masked) || (barsOk && !barsSource); })(),
    positions, view, result, money: (v: number | null) => formatMoney(v, data?.currency ?? null), terminalOf,
  };
}
export type WorkspaceChart = ReturnType<typeof useWorkspaceChart>;

/** What the operator has to know before trusting the chart: said above it, only when it is so. */
export function ChartNotices({ c, blockers, foreignPositions = false }: { c: WorkspaceChart; blockers: string[]; /** say above the chart that some positions are not on it (Scalping says it in the chart's title) */ foreignPositions?: boolean }) {
  const t = useT();
  const st = useServerText();
  const code = useCode();
  const name = c.shown ? shortName(c.shown, c.bars.data?.source?.account_login_masked) : "";
  const list: ReactNode[] = [];
  if (c.quoteProblem) list.push(<Notice key="q" tone="warn" title="Stale or missing quote">{c.notConfigured ? t("The terminal {terminal} is not configured: it gives no quotes.", { terminal: name }) : c.tick?.detail ? st(c.tick.detail) : t("No fresh quote from the terminal {terminal}: the price line is not live.", { terminal: name })}</Notice>);
  if (c.foreign) list.push(<Notice key="f" tone="warn" title="Quote from another account">{t("The latest quote was read under another terminal, server or account than these bars. No live price is drawn until the bars are read again.")}</Notice>);
  if (c.sourceUnknown) list.push(<Notice key="s" tone="warn" title="Source unknown">{t("The terminal {terminal} has not reported its broker server and account.", { terminal: name })}</Notice>);
  if (foreignPositions && c.notDrawn > 0) list.push(<Notice key="n" tone="warn" title="Positions not drawn on these candles">{t("{n} position(s) were priced by another terminal or account than these candles. They stay in the tables and are never drawn on these candles.", { n: c.notDrawn })}</Notice>);
  if (c.unrecorded > 0) list.push(<Notice key="u" tone="warn" title="Positions without a recorded source">{t("{n} position(s) have no recorded terminal or broker server. They stay in the tables and are not drawn.", { n: c.unrecorded })}</Notice>);
  if (c.ofShown > 0) list.push(<Notice key="o" tone="warn" title="Original market data unavailable">{t("The candle history of {terminal} is unavailable: the original market data source of {n} position(s). Nothing is drawn on another terminal's candles.", { terminal: name, n: c.ofShown })}</Notice>);
  if (c.view.isError && c.view.data) list.push(<Notice key="r" tone="warn" title="The chart data could not be refreshed">{t("The last read of the portfolio failed: every figure and position here is that of the last successful read.")}</Notice>);
  if (blockers.length) list.push(<Notice key="b" tone="warn" title="The engine cannot enter now"><ul className="mt-1 flex flex-wrap gap-1.5" aria-label={t("Current blockers")}>{blockers.map((b) => <li key={b}><Badge tone="warn" title={b}>{code(b, BLOCKER)}</Badge></li>)}</ul></Notice>);
  return list.length ? <div className="space-y-2" aria-label={t("Warnings")} role="group">{list}</div> : null;
}

/** Whether the panels stand beside the chart (from 1024 px). */
function useWide(): boolean {
  const [wide, setWide] = useState(() => window.innerWidth >= 1024);
  useEffect(() => {
    const fit = () => setWide(window.innerWidth >= 1024);
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, []);
  return wide;
}

/** The height the layout gives an element, followed as it changes. */
function useRoom(): [React.RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const seen = new ResizeObserver(() => setHeight(el.clientHeight));
    seen.observe(el);
    return () => seen.disconnect();
  }, []);
  return [ref, height];
}

/** The chart in its card: price in the title, choices and full screen on the right, the legend below. */
export function ChartCard({ c, title, meta, choices, ema50, engine, evidence, label }: { c: WorkspaceChart; title: ReactNode; meta: ReactNode; choices: ReactNode; ema50: boolean; engine: Portfolio; evidence?: string[]; label?: string }) {
  const t = useT();
  const screen = useFullScreen(170);
  const least = useChartHeight();
  const beside = useWide();
  const [box, room] = useRoom(); // the card is as tall as what stands beside it, and the chart fills it
  // on a phone the tables stand far below the chart: a chosen position brings the chart back into view
  const chosen = c.selectedId;
  useEffect(() => { if (chosen && window.innerWidth < 1024) box.current?.scrollIntoView?.({ block: "center" }); }, [chosen, box]);
  const color = `var(--engine-${engine})`;
  const { bars, instrument, timeframe, shown } = c;
  return (
    <section className={cx("flex min-w-0 flex-col rounded-xl border border-line bg-surface max-lg:order-last", screen.full && FULL_BOX)} aria-label={label ?? t("Chart")}>
      <header className="flex min-h-14 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-4 py-2">
        <div className="min-w-0"><h2 className="text-[15px] font-semibold leading-5 text-ink">{title}</h2><div className="text-xs leading-4 text-ink-3">{meta}</div></div>
        <div className="ml-auto flex flex-wrap items-center justify-end gap-2">{choices}<FullScreenButton full={screen.full} onClick={screen.toggle} /></div>
      </header>
      <div ref={box} className="relative min-w-0 flex-1" style={screen.full || !beside ? undefined : { minHeight: least + 72 }}><div className={screen.full || !beside ? "p-4" : "absolute inset-0 p-4"}>
        {shown === null ? (c.view.isError ? <EmptyState title="Bars unavailable" compact>{t("The terminal of this view is not known yet.")}</EmptyState> : <Loading label="Loading bars" />)
          : bars.isPending ? <Loading label="Loading bars" />
          : bars.isError || !bars.data ? <EmptyState title="Bars unavailable" compact>{t("The API could not be reached for {instrument} bars.", { instrument })}</EmptyState>
          : !c.barsOk ? <EmptyState title={t("No {timeframe} bars for {instrument}", { timeframe, instrument })} compact>{bars.data.detail ?? t("The terminal returned no bars.")} {t("Nothing is drawn from another terminal.")}</EmptyState>
          : (
            <>
              <CandleChart candles={c.candles} digits={priceDigits(instrument)} tfMinutes={TF_MINUTES[timeframe] ?? 15} height={screen.height ?? (beside ? Math.max(least, room - 72) : least)} full={screen.full} ema={color} showEma={ema50}
                markers={c.markers} levels={c.levels} trades={c.trades} selectedTradeId={c.selectedId} onSelectTrade={(id) => c.setSelectedId(id === c.selectedId ? null : id)} livePrice={c.livePrice} staleQuote={c.staleQuote}
                seriesKey={`${shown}:${instrument}:${timeframe}`} source={bars.data.source} focusT={c.focusT} initialCount={beside ? 110 : 60}
                label={t("{instrument} {timeframe} candlestick chart, DEMO bars", { instrument, timeframe })} toolbar={<LiveBadge tick={c.tick} />} />
              <CandleLegend ema={color} ema50={ema50} trades evidence={evidence} signals={c.markers.length > 0} levels={c.open.length} accepted={engine === "scalping" ? "Signal accepted by the engine" : undefined} refused={engine === "scalping" ? "Signal refused by the engine" : undefined} />
            </>
          )}
      </div></div>
    </section>
  );
}

/** The open positions beside the chart (below 2200 px; the full table is under it). */
export function OpenMini({ rows, max, left, read }: { /** where the rows come from, when they can be missing */ read?: { data: unknown; isError: boolean }; rows: Array<{ id: string; side: string; size: number | null; entry: number | null; sl: number | null; tp: number | null; net: number | null; instrument?: string }>; max: number | null; left?: (id: string) => string }) {
  const t = useT();
  const px = (v: number | null, i?: string) => formatPrice(v, i ?? XAUUSD);
  return (
    <section className="rounded-xl border border-line bg-surface min-[2200px]:hidden">
      <header className="flex min-h-14 flex-col justify-center border-b border-line px-4 py-2"><h2 className="text-[15px] font-semibold leading-5 text-ink">{t("Open positions")}</h2><p className="text-xs leading-4 text-ink-3">{t("{n} of {max} · full table below", { n: read && (read.data === undefined || (read.isError && !rows.length)) ? DASH : rows.length, max: max ?? DASH })}</p></header>
      {rows.length === 0 && read && (read.isError || read.data === undefined) ? <NoRows reads={[read]} title="None open" /> : rows.length === 0 ? <p className="p-4 text-center text-sm font-medium text-ink">{t("None open")}</p> : (
        <ul className="divide-y divide-line">
          {rows.map((p, i) => (
            <li key={p.id} className="grid grid-cols-[28px_1fr_auto] items-center gap-3 px-4 py-2 text-sm">
              <span className="num text-ink-3">#{i + 1}</span>
              <div><b className="font-medium text-ink">{p.side} {p.size?.toFixed(2) ?? DASH}</b> <span className="num text-ink-3">{t("at")} {px(p.entry, p.instrument)}</span><div className="num text-xs text-ink-3">SL {px(p.sl, p.instrument)} · TP {px(p.tp, p.instrument)}</div></div>
              <div className="num whitespace-nowrap text-right"><span className={(p.net ?? 0) > 0 ? "text-emerald-400" : (p.net ?? 0) < 0 ? "text-rose-400" : "text-ink"}>{formatSigned(p.net)}</span> <span className="text-xs text-ink-3">USD</span><div className="text-xs text-ink-3">{left?.(p.id) ?? ""}</div></div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

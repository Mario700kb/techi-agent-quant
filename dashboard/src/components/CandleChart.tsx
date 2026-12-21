import { ChartColumn, Minus, Plus, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { BarView, MarketSource, Preferences } from "../api/types";
import { usePreferences } from "../lib/preferences";
import { useT } from "../lib/i18n";

/** One OHLC candle, open time in epoch ms. */
export interface Candle {
  t: number;
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
}

/** An AI signal drawn on the candle that contains ``t``. */
export interface ChartMarker {
  t: number;
  action: "BUY" | "SELL";
  approved: boolean; // the preliminary risk check, not an entry
  paper?: string;
  detail?: string;
  /** What the marker is called ("AI" when absent) and how it ended (the risk check's words when absent): another engine's signals. */
  name?: string;
  status?: string;
}

/** A PAPER position: entry / stop / target from the entry candle to the right edge. */
export interface ChartLevels {
  /** The position's id: the React key (two positions can share time and entry). */
  id?: string;
  t: number;
  side: "BUY" | "SELL";
  entry: number;
  sl: number;
  tp: number | null;
  label: string;
  /** A closed position: the levels stop at this time instead of running to the right edge. */
  tEnd?: number;
  /** "#1 " before SL and TP on the price axis, when several positions are open. */
  tag?: string;
  /** What the entry is called on the price axis ("#1 BUY"); null draws no entry line. */
  entryTag?: string | null;
}

/** A closed PAPER position: entry and exit joined by a thin line coloured by its result. The shapes carry the evidence, not the colour. */
export interface ChartTrade {
  id: string;
  side: "BUY" | "SELL";
  tIn: number;
  tOut: number;
  entry: number;
  exit: number;
  result: "win" | "loss" | "flat" | "unknown";
  /** reliable: solid line, filled circle. recorded: long dashes, filled circle. inconclusive: dashed, hollow circle. administrative: dotted, square. unknown: dash-dot, diamond. */
  evidence: "reliable" | "recorded" | "inconclusive" | "administrative" | "unknown";
  /** The hover text (reason for the exit, evidence, result), already translated. */
  text: string;
}

/** At most this many closed positions are drawn at once (the newest; the selected one always): a dense run stays readable. */
export const MAX_DRAWN_TRADES = 40;
const CLICK_AFTER_MS = 350; // the click that ends a drag or follows a key press comes right after it

export function toCandles(bars: BarView[]): Candle[] {
  return bars.map((b) => ({ t: Date.parse(b.time), o: b.open, h: b.high, l: b.low, c: b.close, v: b.tick_volume }));
}

/** Candle colours follow the operator's BUY/SELL colour preference (incl. the colour-blind scheme). */
export function candleColors(scheme: Preferences["price_colors"]): { up: string; down: string } {
  const green = "var(--ok)";
  const red = "var(--bad)";
  if (scheme === "colorblind") return { up: "#38bdf8", down: "#f97316" };
  if (scheme === "red_up") return { up: red, down: green };
  return { up: green, down: red };
}

function ema(values: number[], n: number): number[] {
  const a = 2 / (n + 1);
  let e = values[0] ?? 0;
  return values.map((v) => (e = v * a + e * (1 - a)));
}

function niceTicks(lo: number, hi: number, n: number): number[] {
  const raw = (hi - lo || 1) / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Number(v.toFixed(10)));
  return out;
}

/** The candle columns a level covers (it starts at the left edge when it opened before the first loaded candle); ej -1 = it ended before the loaded bars. */
function levelSpan(candles: Candle[], lv: ChartLevels, tfMs: number): { ei: number; ej: number } {
  return { ei: Math.max(0, candleSlot(candles, lv.t, tfMs)), ej: lv.tEnd === undefined ? candles.length : candleSlot(candles, lv.tEnd, tfMs) };
}

/**
 * The candle a time belongs to: the one containing it, else (a gap such as a weekend) the first
 * candle after it, else (after the last bar) the last candle. -1 before the first loaded candle.
 */
export function candleSlot(candles: Candle[], t: number, tfMs: number): number {
  if (!candles.length || t < candles[0]!.t) return -1;
  const i = candles.findIndex((k) => t < k.t + tfMs);
  return i < 0 ? candles.length - 1 : i;
}

/** The operator's declared account type in words: "standard" -> "Standard", "raw_spread" -> "Raw Spread" (anything else as it is). */
export function accountTypeName(type: string | null | undefined): string | null {
  return type === "standard" ? "Standard" : type === "raw_spread" ? "Raw Spread" : type || null;
}

/** "ICMarketsSC-Demo · primary · *****361 · Standard": the known parts of a market source. */
export function sourceCaption(source: { [K in keyof MarketSource]?: string | null } | null | undefined): string | null {
  if (!source) return null;
  const parts = [source.broker_server, source.terminal_id, source.account_login_masked, accountTypeName(source.account_type)].filter((x): x is string => Boolean(x));
  return parts.length ? parts.join(" · ") : null;
}

/** Taller on large screens, shorter on phones. */
export function useChartHeight(): number {
  const pick = () => (typeof window === "undefined" ? 460 : window.innerWidth < 640 ? 320 : window.innerWidth < 1024 ? 400 : window.innerWidth < 1600 ? 440 : window.innerWidth < 2200 ? 420 : 560);
  const [height, setHeight] = useState(pick);
  useEffect(() => {
    const onResize = () => setHeight(pick());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return height;
}

/** The width of an element, followed as it changes; also of one that appears only once its data have arrived. */
export function useWidth<T extends HTMLElement>(): [(el: T | null) => void, number] {
  const [el, ref] = useState<T | null>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!el) return;
    setWidth(el.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    return () => observer.disconnect();
  }, [el]);
  return [ref, width];
}

export interface CandleChartProps {
  candles: Candle[];
  digits: number;
  /** Bar length in minutes (to place markers and positions on the right candle). */
  tfMinutes: number;
  height: number;
  compact?: boolean;
  /** EMA 20 always; ``showEma`` adds EMA 50. ``ema``: the colour of the engine whose chart this is. */
  showEma?: boolean;
  ema?: string;
  /** Height and full screen are the frame's (a card with the button in its header). */
  full?: boolean;
  showVolume?: boolean;
  markers?: ChartMarker[];
  levels?: ChartLevels[];
  /** Closed positions (entry, exit, a line between), drawn only where their candles are loaded. */
  trades?: ChartTrade[];
  selectedTradeId?: string | null;
  /** Select a closed position (Enter or Space on its mark). Given, the marks are buttons in one tab stop (arrow keys, Home, End move between them). */
  onSelectTrade?: (id: string) => void;
  /** The live bid; pass it only while the quote is fresh (the last bar can be up to one period old). */
  livePrice?: number | null;
  /** The last known price when it is NOT fresh: drawn muted and dashed with its age, never as live. */
  staleQuote?: { price: number; text: string } | null;
  /** Instrument + timeframe (+ source): the view (zoom, scroll) resets only when this changes. */
  seriesKey?: string;
  /** Where the candles were read from; null/absent shows "source unknown". */
  source?: MarketSource | null;
  /** Open the view so that this time is visible (e.g. a signal's time). */
  focusT?: number;
  /** Draw a vertical "this signal" marker at this time. */
  markT?: number;
  initialCount?: number;
  label: string;
  toolbar?: ReactNode;
}

const PAD_TOP = 8;
const TOOL = "grid size-8 place-items-center rounded-lg border border-line bg-surface text-ink-3 hover:text-ink";
const WIDE = "h-8 whitespace-nowrap rounded-lg border border-line bg-surface px-2 text-[11px] font-medium hover:text-ink";
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const two = (x: number) => String(x).padStart(2, "0");

export function CandleChart({
  candles, digits, tfMinutes, height: given, compact = false, showEma: ema50Asked = true, showVolume: volumeAsked = true, markers = [], levels = [], trades = [], selectedTradeId = null, onSelectTrade,
  livePrice, staleQuote, seriesKey, source, focusT, markT, initialCount = 100, label, toolbar, ema: emaColor = "var(--engine-intraday)", full = false,
}: CandleChartProps) {
  const { price_colors, timezone } = usePreferences();
  const t = useT();
  // the operator's own choice for this chart: volume on or off, and EMA 20, EMA 20 and 50, or none
  const [volumeOff, setVolumeOff] = useState(false);
  const [emas, setEmas] = useState<0 | 1 | 2 | null>(null);
  useEffect(() => setEmas(null), [ema50Asked]);
  const shownEmas = emas ?? (ema50Asked ? 2 : 1);
  const showEma = shownEmas === 2, showVolume = volumeAsked && !volumeOff;
  const colors = candleColors(price_colors);
  const [boxRef, width] = useWidth<HTMLDivElement>();
  const height = given;
  const [count, setCount] = useState(initialCount);
  // the scrolled-back view is anchored in TIME (open time of its last visible candle); null follows the newest bar
  const [anchorT, setAnchorT] = useState<number | null>(null);
  const [hover, setHover] = useState<{ i: number; y: number } | null>(null);
  const [markFocus, setMarkFocus] = useState<string | null>(null); // the mark that holds the one tab stop
  const drag = useRef<{ x: number; y: number; endT: number; moved: boolean; swept: boolean; touch: boolean } | null>(null); // a time: the window may roll meanwhile
  const svgRef = useRef<SVGSVGElement | null>(null);
  const settle = useRef({ drag: -Infinity, key: -Infinity }); // when a drag of the chart / a key press on a mark ended: the click that follows is not a selection
  const n = candles.length;
  const nRef = useRef(n);
  nRef.current = n;
  const tfMs = tfMinutes * 60_000;

  // reset the view only when the series really changes (instrument / timeframe), not when the window rolls
  useEffect(() => {
    setAnchorT(null);
    setHover(null);
    setCount(initialCount);
  }, [seriesKey, tfMinutes, initialCount]);
  // a new focus (a selected position) brings the view back to it, also after a drag; when the focus goes away (a position older than the
  // bars, or no selection) the view stays where it was (set while rendering, so the newest bars are never drawn for a frame)
  const viewEndT = useRef<number | null>(null);
  const focus = focusT !== undefined && Number.isFinite(focusT) ? focusT : undefined; // NaN / Infinity: no focus (and never a re-render loop)
  const [focusSeen, setFocusSeen] = useState(focus);
  if (!Object.is(focusSeen, focus)) {
    setFocusSeen(focus);
    setAnchorT(focus === undefined ? viewEndT.current : null);
  }

  const visibleCount = Math.max(1, Math.min(count, n));
  const defaultEnd = useMemo(() => {
    if (focus !== undefined) {
      const fi = candleSlot(candles, focus, tfMs);
      if (fi >= 0) return Math.min(n, fi + Math.round(visibleCount * 0.3));
    }
    return n;
  }, [candles, focus, n, tfMs, visibleCount]);
  // the anchor time may have rolled out of the window or fall in a gap: use the last candle at or before it
  const anchoredEnd = anchorT === null ? null : candles.filter((k) => k.t <= anchorT).length;
  const stop = Math.min(n, Math.max(visibleCount, anchoredEnd ?? defaultEnd));
  const start = Math.max(0, stop - visibleCount);
  viewEndT.current = stop < n ? candles[stop - 1]?.t ?? null : null; // null follows the newest bar

  // wide enough for the longest price label (crypto prices such as 60,400.00 are longer than FX)
  const widest = candles.reduce((m, k) => Math.max(m, k.h), Math.max(livePrice ?? 0, staleQuote?.price ?? 0));
  const labelW = widest.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }).length * 6.8 + 14;
  const axisW = compact ? 0 : Math.max(width < 520 ? 76 : 116, Math.ceil(labelW)); // room for "#1 BUY 2,646.20"
  const bottom = compact ? 0 : 24;
  const volH = !compact && showVolume ? Math.min(width < 520 ? 32 : 56, Math.round(height * 0.12)) : 0;
  const gap = volH ? 8 : 0;
  const plotW = Math.max(10, width - axisW);
  const plotH = height - bottom - volH - gap;

  const geo = useMemo(() => {
    const vis = candles.slice(start, stop);
    if (!vis.length) return null;
    let lo = Math.min(...vis.map((k) => k.l));
    let hi = Math.max(...vis.map((k) => k.h));
    for (const lv of levels) {
      const { ei, ej } = levelSpan(candles, lv, tfMs);
      if (ei >= stop || ej < start) continue; // not drawn here: it must not stretch the price axis
      lo = Math.min(lo, lv.sl, lv.entry, lv.tp ?? lv.entry);
      hi = Math.max(hi, lv.sl, lv.entry, lv.tp ?? lv.entry);
    }
    for (const price of [livePrice, staleQuote?.price]) {
      if (price !== null && price !== undefined) {
        lo = Math.min(lo, price);
        hi = Math.max(hi, price);
      }
    }
    const pad = (hi - lo) * 0.07 || hi * 0.001 || 1;
    lo -= pad;
    hi += pad;
    const step = plotW / visibleCount;
    const bw = Math.max(1, Math.min(14, step * 0.66));
    const x = (i: number) => (i - start + 0.5) * step;
    const y = (v: number) => PAD_TOP + (plotH - 2 * PAD_TOP) * (1 - (v - lo) / (hi - lo));
    const closes = candles.map((k) => k.c);
    return { vis, lo, hi, step, bw, x, y, e20: !compact && shownEmas > 0 ? ema(closes, 20) : null, e50: showEma && !compact ? ema(closes, 50) : null };
  }, [candles, start, stop, tfMs, levels, livePrice, staleQuote?.price, plotW, plotH, visibleCount, showEma, shownEmas, compact]);

  // mouse-wheel zoom: a non-passive listener (so the page does not scroll) bound by a callback ref, because
  // the SVG only exists once the box has a width, which is after the first render
  const bindSvg = useCallback((svg: SVGSVGElement | null) => {
    svgRef.current = svg;
    if (!svg || compact) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      setCount((c) => Math.round(Math.min(nRef.current, Math.max(20, c * (event.deltaY > 0 ? 1.12 : 0.89)))));
    };
    svg.addEventListener("wheel", onWheel, { passive: false });
    return () => svg.removeEventListener("wheel", onWheel);
  }, [compact]);

  const fmt = (v: number) => v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const parts = (t: number) => {
    const d = new Date(t);
    return timezone === "utc"
      ? { h: d.getUTCHours(), m: d.getUTCMinutes(), mo: d.getUTCMonth(), day: d.getUTCDate() }
      : { h: d.getHours(), m: d.getMinutes(), mo: d.getMonth(), day: d.getDate() };
  };
  const timeLabel = (ms: number) => {
    const p = parts(ms);
    return tfMinutes >= 1440 ? `${t(MONTHS[p.mo]!)} ${p.day}` : `${two(p.h)}:${two(p.m)}`;
  };
  const hoverLabel = (ms: number) => {
    const p = parts(ms);
    return `${t(MONTHS[p.mo]!)} ${p.day} ${two(p.h)}:${two(p.m)}`;
  };

  if (!n) return null;

  // every marker of a candle is kept (a signal before the first loaded candle has no place on this chart)
  const markerAt = new Map<number, ChartMarker[]>();
  for (const m of markers) {
    const i = candleSlot(candles, m.t, tfMs);
    if (i >= 0) markerAt.set(i, [...(markerAt.get(i) ?? []), m]);
  }
  // labels only where there is room: a dense run of signals keeps its triangles, not a pile of text
  const labelled = new Set<string>();
  if (geo && !compact) {
    const lastX: Record<string, number> = { BUY: -Infinity, SELL: -Infinity };
    for (const i of [...markerAt.keys()].sort((a, b) => a - b)) {
      if (i < start || i >= stop) continue;
      const x = geo.x(i);
      for (const action of ["BUY", "SELL"] as const) {
        if (!markerAt.get(i)!.some((m) => m.action === action) || x - lastX[action]! < 72) continue;
        labelled.add(`${i}${action}`);
        lastX[action] = x;
      }
    }
  }
  const shown = (hover ? candles[hover.i] : candles[stop - 1]) ?? candles[n - 1]!;
  const shownMarkers = (hover ? markerAt.get(hover.i) : markerAt.get(stop - 1)) ?? [];

  const pointerIndex = (clientX: number) => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect || !geo) return null;
    const mx = clientX - rect.left;
    if (mx > plotW) return null;
    return Math.min(stop - 1, Math.max(start, start + Math.floor(mx / geo.step)));
  };

  const onPointerDown = (event: React.PointerEvent<SVGSVGElement>) => {
    if (compact) return;
    settle.current.drag = -Infinity; // a new press: what follows is no longer the click of an earlier drag
    drag.current = { x: event.clientX, y: event.clientY, endT: candles[stop - 1]!.t, moved: false, swept: false, touch: event.pointerType !== "mouse" };
    (event.target as Element).setPointerCapture?.(event.pointerId);
    const i = pointerIndex(event.clientX);
    if (i !== null && event.pointerType !== "mouse") setHover({ i, y: event.clientY - (svgRef.current?.getBoundingClientRect().top ?? 0) });
  };
  const onPointerMove = (event: React.PointerEvent<SVGSVGElement>) => {
    if (compact || !geo) return;
    const d = drag.current;
    if (d) {
      const dx = event.clientX - d.x;
      if (Math.abs(dx) > 6) d.moved = true;
      if (d.moved || Math.abs(event.clientY - d.y) > 6) d.swept = true; // in any direction: no click on a mark
      if (d.moved) {
        setHover(null);
        const from = candles.filter((k) => k.t <= d.endT).length;
        const next = Math.min(n, Math.max(visibleCount, from - Math.round(dx / geo.step)));
        setAnchorT(next >= n ? null : candles[next - 1]!.t); // at the right edge it follows the newest bar again
        return;
      }
    }
    if (event.pointerType === "mouse" || d) {
      const i = pointerIndex(event.clientX);
      const rect = svgRef.current?.getBoundingClientRect();
      if (i !== null && rect) setHover({ i, y: event.clientY - rect.top });
    }
  };
  const onPointerUp = (event: React.PointerEvent<SVGSVGElement>) => {
    if (drag.current?.swept) settle.current.drag = event.timeStamp;
    drag.current = null;
  };
  /** A click or tap on a mark selects it once; the click that ends a drag, or follows Enter / Space, does not (a screen reader's click has neither). */
  const onMarkClick = (event: React.MouseEvent, id: string) => {
    const { drag: dragEnd, key } = settle.current;
    if (event.detail > 1) return; // the second click of a double click: the first one selected
    if (event.timeStamp - dragEnd < CLICK_AFTER_MS || (event.detail === 0 && event.timeStamp - key < CLICK_AFTER_MS)) return;
    onSelectTrade?.(id);
  };

  const zoom = (factor: number) => setCount((c) => Math.round(Math.min(n, Math.max(20, c * factor))));
  const reset = () => {
    setCount(initialCount);
    setAnchorT(null);
    setHover(null);
  };

  const last = candles[n - 1]!;
  const hasLive = livePrice !== null && livePrice !== undefined;
  const priceNow = livePrice ?? last.c;
  const lastUp = priceNow >= last.o;
  const caption = sourceCaption(source);
  const ticks = geo ? niceTicks(geo.lo, geo.hi, Math.max(3, Math.floor(plotH / 56))) : [];
  /** The levels of one position as the price axis names them. */
  const levelRows = (lv: ChartLevels) => {
    const rows: Array<{ name: "Entry" | "SL" | "TP"; price: number; color: string; text: string }> = [];
    if (lv.tp !== null) rows.push({ name: "TP", price: lv.tp, color: colors.up, text: `${lv.tag ?? ""}TP` });
    if (lv.entryTag !== null) rows.push({ name: "Entry", price: lv.entry, color: emaColor, text: lv.entryTag ?? lv.side });
    rows.push({ name: "SL", price: lv.sl, color: colors.down, text: `${lv.tag ?? ""}SL` });
    return rows;
  };
  const tags = (() => {
    if (!geo || compact) return [];
    const out: Array<{ key: string; y: number; ly: number; color: string; text: string; short?: string }> = levels.flatMap((lv) => {
      const { ei, ej } = levelSpan(candles, lv, tfMs);
      return ei >= stop || ej < start ? [] : levelRows(lv).map((r) => ({ key: `${lv.id ?? lv.t}-${r.name}`, y: geo.y(r.price), ly: 0, color: r.color, text: `${r.text} ${fmt(r.price)}`, short: r.text }));
    });
    if (stop === n && (hasLive || staleQuote)) out.push({ key: hasLive ? "live" : "stale", y: geo.y(hasLive ? priceNow : staleQuote!.price), ly: 0, color: hasLive ? (lastUp ? colors.up : colors.down) : "var(--ink-3)", text: fmt(hasLive ? priceNow : staleQuote!.price) });
    out.sort((a, b) => a.y - b.y).forEach((g) => { g.ly = g.y; });
    const GAP = 22, top = 10, end = plotH - 10;
    const push = () => { for (let k = 1; k < out.length; k++) out[k]!.ly = Math.max(out[k]!.ly, out[k - 1]!.ly + GAP); };
    push();
    if (out.length && out[out.length - 1]!.ly > end) { out[out.length - 1]!.ly = end; for (let k = out.length - 2; k >= 0; k--) out[k]!.ly = Math.min(out[k]!.ly, out[k + 1]!.ly - GAP); }
    if (out.length && out[0]!.ly < top) { out[0]!.ly = top; push(); }
    return out;
  })();
  const every = geo ? Math.max(1, Math.ceil((width < 520 ? 70 : 96) / geo.step)) : 1;

  return (
    <div className="group/chart relative min-w-0" title={compact ? [caption ?? t("source unknown"), hasLive ? null : staleQuote?.text].filter(Boolean).join(" · ") : undefined}>
      {!compact && (
        <div className={`absolute right-[124px] top-0 z-10 flex items-center gap-1 ${full ? "" : "opacity-0 focus-within:opacity-100 group-hover/chart:opacity-100 [@media(hover:none)]:opacity-100"}`}>
          {toolbar}
          <button type="button" onClick={() => setEmas(((shownEmas + 1) % 3) as 0 | 1 | 2)} title={t("EMA 20, EMA 20 and 50, or none")} className={`${WIDE} ${shownEmas > 0 ? "text-ink" : "text-ink-3 line-through"}`}>EMA{shownEmas === 2 ? " 20/50" : shownEmas === 1 ? " 20" : ""}</button>
          {volumeAsked && <button type="button" onClick={() => setVolumeOff(!volumeOff)} aria-pressed={!volumeOff} aria-label={t("Volume")} title={t("Volume")} className={volumeOff ? TOOL : TOOL.replace("text-ink-3", "text-ink")}><ChartColumn className="size-3.5" /></button>}
          <button type="button" onClick={() => zoom(0.8)} aria-label={t("Zoom in")} className={TOOL}><Plus className="size-3.5" /></button>
          <button type="button" onClick={() => zoom(1.25)} aria-label={t("Zoom out")} className={TOOL}><Minus className="size-3.5" /></button>
          <button type="button" onClick={reset} aria-label={t("Reset chart view")} className={TOOL}><RotateCcw className="size-3.5" /></button>
        </div>
      )}
      <div ref={boxRef} className="relative w-full select-none" style={{ height, touchAction: compact ? "auto" : "pan-y" }}>
        {width > 0 && geo && (
          <svg
            ref={bindSvg}
            width={width}
            height={height}
            role={onSelectTrade ? "group" : "img"} // marks that can be used must stay visible to a screen reader
            aria-label={!hasLive && staleQuote ? `${label}. ${staleQuote.text}` : label}
            className={compact ? undefined : "cursor-crosshair [&_text]:pointer-events-none"} // a label over a mark must not take its click
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onPointerLeave={(event) => { if (event.pointerType === "mouse") { setHover(null); drag.current = null; } }}
          >
            {!compact && ticks.map((tv) => {
              const yy = geo.y(tv);
              if (yy < 2 || yy > plotH - 2) return null;
              return (
                <g key={tv}>
                  <line x1={0} x2={plotW} y1={yy} y2={yy} className="stroke-grid" strokeWidth={1} />
                  {tags.every((g) => Math.abs(g.ly - yy) >= 14) && <text x={plotW + 8} y={yy + 4} className="num fill-ink-3" fontSize={11}>{fmt(tv)}</text>}
                </g>
              );
            })}
            {!compact && geo.vis.map((k, j) => {
              const i = start + j;
              if (i % every || geo.x(i) < 24 || geo.x(i) > plotW - 24) return null;
              return (
                <g key={`t${k.t}`}>
                  <text x={geo.x(i)} y={height - 7} textAnchor="middle" className="num fill-ink-3" fontSize={11}>{timeLabel(k.t)}</text>
                </g>
              );
            })}
            {levels.map((lv) => {
              const { ei, ej } = levelSpan(candles, lv, tfMs);
              if (ei >= stop || ej < start) return null;
              // an open position's levels cross the whole chart; a closed one keeps them inside its own time
              const xs = lv.tEnd === undefined ? 0 : Math.max(0, geo.x(Math.max(ei, start)) - geo.step / 2);
              const xe = lv.tEnd === undefined ? plotW : Math.min(plotW, geo.x(ej) + geo.step / 2);
              return <g key={`lv${lv.id ?? `${lv.t}${lv.entry}`}`}>{levelRows(lv).map((r) => <line key={r.name} data-level={r.name} x1={xs} x2={xe} y1={geo.y(r.price)} y2={geo.y(r.price)} stroke={r.color} strokeWidth={1} strokeDasharray={r.name === "Entry" ? "2 3" : "6 4"} />)}</g>;
            })}
            {volH > 0 && (() => {
              const vmax = Math.max(...geo.vis.map((k) => k.v), 1);
              return geo.vis.map((k, j) => {
                const h = Math.max(1, (k.v / vmax) * volH);
                // operator 2026-12-22: each volume bar takes its candle's colour (up / down), lighter than the candle
                return <rect key={`v${k.t}`} data-volume={k.c >= k.o ? "up" : "down"} x={geo.x(start + j) - geo.bw / 2} y={plotH + gap + volH - h} width={geo.bw} height={h}
                  fill={k.c >= k.o ? colors.up : colors.down} fillOpacity={0.45} />;
              });
            })()}
            {[[geo.e20, emaColor], [geo.e50, "var(--field)"]].filter(([series]) => series).map(([series, color]) => (
              <path key={color as string} d={geo.vis.map((_, j) => `${j ? "L" : "M"}${geo.x(start + j).toFixed(1)},${geo.y((series as number[])[start + j] ?? 0).toFixed(1)}`).join("")} fill="none" stroke={color as string} strokeWidth={1.5} strokeLinejoin="round" />
            ))}
            {geo.vis.map((k, j) => {
              const i = start + j;
              const c = k.c >= k.o ? colors.up : colors.down;
              const yo = geo.y(k.o);
              const yc = geo.y(k.c);
              return (
                <g key={`c${k.t}`} data-t={k.t}>
                  <line x1={geo.x(i)} x2={geo.x(i)} y1={geo.y(k.h)} y2={geo.y(k.l)} stroke={c} strokeWidth={1} />
                  <rect x={geo.x(i) - geo.bw / 2} y={Math.min(yo, yc)} width={geo.bw} height={Math.max(1, Math.abs(yc - yo))} fill={c} />
                </g>
              );
            })}
            {(() => {
              // closed positions: the newest MAX_DRAWN_TRADES that touch the visible candles, and the selected one always
              const seen = (k: number) => k >= start && k < stop;
              const placed = trades.flatMap((tr) => {
                const a = candleSlot(candles, tr.tIn, tfMs);
                const b = candleSlot(candles, tr.tOut, tfMs);
                return a >= 0 && b >= 0 && (seen(a) || seen(b)) ? [{ tr, a, b }] : [];
              });
              const drawn = placed.sort((p, q) => q.tr.tOut - p.tr.tOut).filter(({ tr }, k) => k < MAX_DRAWN_TRADES || tr.id === selectedTradeId);
              const cx = (k: number) => Math.min(plotW, Math.max(0, geo.x(k)));
              const cy = (v: number) => Math.min(plotH - PAD_TOP, Math.max(PAD_TOP, geo.y(v)));
              const order = [...drawn].sort((p, q) => p.tr.tOut - q.tr.tOut || p.tr.id.localeCompare(q.tr.id)).map(({ tr }) => tr.id); // left to right
              const stop1 = order.includes(markFocus ?? "") ? markFocus : order.includes(selectedTradeId ?? "") ? selectedTradeId : drawn[0]?.tr.id; // the one tab stop
              const onMarkKey = (event: React.KeyboardEvent<SVGGElement>, id: string) => {
                if (event.altKey || event.ctrlKey || event.metaKey) return;
                const at = order.indexOf(id);
                const to = event.key === "ArrowRight" ? Math.min(order.length - 1, at + 1) : event.key === "ArrowLeft" ? Math.max(0, at - 1) : event.key === "Home" ? 0 : event.key === "End" ? order.length - 1 : -1;
                if (to >= 0) {
                  event.preventDefault();
                  setMarkFocus(order[to]!);
                  [...(svgRef.current?.querySelectorAll<SVGGElement>("[data-trade]") ?? [])].find((g) => g.getAttribute("data-trade") === order[to])?.focus();
                } else if (onSelectTrade && (event.key === "Enter" || event.key === " ")) {
                  event.preventDefault(); // Space must not scroll the page
                  settle.current.key = event.timeStamp;
                  onSelectTrade(id);
                }
              };
              return drawn.map(({ tr, a, b }) => {
                const color = tr.evidence === "reliable" ? "var(--ok)" : tr.evidence === "inconclusive" ? "var(--warn)" : "var(--ink-3)"; // the evidence, as in the legend; the result is in the text
                const picked = tr.id === selectedTradeId;
                const dash = tr.evidence === "reliable" ? undefined : tr.evidence === "recorded" ? "10 2" : tr.evidence === "inconclusive" ? "5 3" : tr.evidence === "administrative" ? "1.5 3" : "6 2 1 2";
                const xi = cx(a), yi = cy(tr.entry), xo = cx(b), yo = cy(tr.exit);
                const r = picked ? 5.5 : 4.5;
                const hollow = tr.evidence !== "reliable" && tr.evidence !== "recorded";
                const shape = tr.evidence === "administrative"
                  ? <rect x={xo - r} y={yo - r} width={2 * r} height={2 * r} />
                  : tr.evidence === "unknown" ? <path d={`M${xo},${yo - r - 1}L${xo + r + 1},${yo}L${xo},${yo + r + 1}L${xo - r - 1},${yo}Z`} /> : <circle cx={xo} cy={yo} r={r} />;
                const up = tr.side === "BUY";
                return (
                  <g key={`tr${tr.id}`} data-trade={tr.id} data-evidence={tr.evidence} data-result={tr.result} data-selected={picked || undefined}
                    tabIndex={tr.id === stop1 ? 0 : -1} role={onSelectTrade ? "button" : "img"} aria-pressed={onSelectTrade ? picked : undefined} aria-label={tr.text}
                    onFocus={() => setMarkFocus(tr.id)} onKeyDown={(event) => onMarkKey(event, tr.id)} onClick={onSelectTrade ? (event) => onMarkClick(event, tr.id) : undefined}
                    className={`focus-visible:outline focus-visible:outline-2 focus-visible:outline-action${onSelectTrade ? " cursor-pointer" : ""}`}>
                    <title>{tr.text}</title>
                    {onSelectTrade && ( // an invisible, wider target: the line and the marks alone are too thin for a finger or a pointer
                      <g data-trade-hit={tr.id} fill="transparent" stroke="transparent" pointerEvents="all">
                        <line x1={xi} y1={yi} x2={xo} y2={yo} strokeWidth={14} />
                        {seen(a) && <circle cx={xi} cy={yi} r={11} stroke="none" />}
                        {seen(b) && <circle cx={xo} cy={yo} r={12} stroke="none" />}
                      </g>
                    )}
                    {picked && <line data-trade-line={tr.id} x1={xi} y1={yi} x2={xo} y2={yo} stroke={color} strokeWidth={1.5} strokeDasharray={dash} strokeLinecap="round" />}
                    {seen(a) && <path data-trade-entry={tr.id} d={up ? `M${xi},${yi - 5}L${xi + 4.5},${yi + 3}L${xi - 4.5},${yi + 3}Z` : `M${xi},${yi + 5}L${xi + 4.5},${yi - 3}L${xi - 4.5},${yi - 3}Z`}
                      fill={emaColor} stroke="var(--color-surface)" strokeWidth={0.8} />}
                    {seen(b) && (
                      <g data-trade-exit={tr.id} fill={hollow ? "var(--color-surface)" : color} stroke={color} strokeWidth={1.6}>
                        {picked && <circle cx={xo} cy={yo} r={10} fill="none" stroke="var(--ink)" strokeWidth={1.5} />}
                        {shape}
                      </g>
                    )}
                  </g>
                );
              });
            })()}
            {[...markerAt.entries()].flatMap(([i, list]) => {
              if (i < start || i >= stop) return [];
              const k = candles[i]!;
              const xx = geo.x(i);
              const sz = compact ? 4 : 6;
              return (["BUY", "SELL"] as const).map((action) => {
                const group = list.filter((m) => m.action === action);
                if (!group.length) return null;
                const buy = action === "BUY";
                const c = buy ? colors.up : colors.down;
                const dir = buy ? 1 : -1; // BUY stacks below the low, SELL above the high
                const base = buy ? geo.y(k.l) : geo.y(k.h);
                const slotY = (j: number) => base + dir * (8 + sz + j * (2 * sz + 3));
                const drawn = group.slice(0, 3);
                const outer = slotY(drawn.length - 1);
                return (
                  <g key={`m${i}${action}`} pointerEvents="none"> {/* a signal never takes the click of a mark under it */}
                    {drawn.map((m, j) => {
                      const yy = slotY(j);
                      const d = buy ? `M${xx},${yy - sz}L${xx + sz},${yy + sz}L${xx - sz},${yy + sz}Z` : `M${xx},${yy + sz}L${xx + sz},${yy - sz}L${xx - sz},${yy - sz}Z`;
                      return <path key={j} data-marker-t={k.t} d={d} fill={m.approved ? c : "var(--color-surface)"} stroke={c} strokeWidth={1.6} strokeLinejoin="round" />;
                    })}
                    {group.length > 3 && <text x={xx + sz + 3} y={outer + 4} fontSize={11} fontWeight={600} className="fill-ink-2">{`×${group.length}`}</text>}
                    {labelled.has(`${i}${action}`) && (
                      <text x={xx} y={buy ? outer + sz + 13 : outer - sz - 5} textAnchor="middle" fontSize={11} fontWeight={600} className="fill-ink-2">{group[0]?.name ?? "AI"} {action}{group.every((m) => !m.approved) ? " ✕" : ""}</text>
                    )}
                  </g>
                );
              });
            })}
            {markT !== undefined && (() => {
              const mi = candleSlot(candles, markT, tfMs);
              if (mi < start || mi >= stop) return null;
              return (
                <g pointerEvents="none">
                  <line x1={geo.x(mi)} x2={geo.x(mi)} y1={0} y2={plotH - 22} stroke="var(--color-accent)" strokeWidth={1.5} opacity={0.8} />
                  <rect x={geo.x(mi) - 36} y={plotH - 22} width={72} height={18} rx={4} fill="var(--color-accent)" />
                  <text x={geo.x(mi)} y={plotH - 9} textAnchor="middle" fontSize={11} fontWeight={600} fill="#fff">{t("this signal")}</text>
                </g>
              );
            })()}
            {stop === n && !hasLive && staleQuote && (
              <g data-line="stale" pointerEvents="none">
                <line x1={0} x2={plotW} y1={geo.y(staleQuote.price)} y2={geo.y(staleQuote.price)} className="stroke-ink-3" strokeWidth={1} strokeDasharray="5 4" opacity={0.8} />
                {!compact && (
                  <>
                    <text x={6} y={geo.y(staleQuote.price) - 5} fontSize={11} className="fill-ink-3">{staleQuote.text}</text>
                  </>
                )}
              </g>
            )}
            {stop === n && hasLive && (
              <g data-line="live" pointerEvents="none">
                <line x1={0} x2={plotW} y1={geo.y(priceNow)} y2={geo.y(priceNow)} stroke={lastUp ? colors.up : colors.down} strokeWidth={1} strokeDasharray="2 3" />
              </g>
            )}
            {!compact && tags.map((g) => (
              <g key={g.key} pointerEvents="none" data-tag={g.key}>
                {Math.abs(g.ly - g.y) > 2 && <path d={`M${plotW - 6} ${g.y}L${plotW + 2} ${g.ly}`} stroke={g.color} fill="none" />}
                <rect x={plotW + 2} y={g.ly - 10} width={axisW - 4} height={20} rx={4} fill={g.color} />
                <text x={plotW + 8} y={g.ly + 4} fontSize={11} fontWeight={600} fill="var(--on-bad)" className="num">{width < 520 && g.short ? g.short : g.text}</text>
              </g>
            ))}
            {hover && !compact && (
              <g pointerEvents="none">
                <line x1={geo.x(hover.i)} x2={geo.x(hover.i)} y1={0} y2={plotH + gap + volH} className="stroke-ink-3" strokeWidth={1} />
                {hover.y < plotH && (
                  <>
                    <line x1={0} x2={plotW} y1={hover.y} y2={hover.y} className="stroke-ink-3" strokeWidth={1} />
                    <rect x={plotW + 2} y={hover.y - 10} width={axisW - 4} height={20} rx={4} fill="var(--field)" />
                    <text x={plotW + 8} y={hover.y + 4} fontSize={11} className="num fill-ink">{fmt(geo.lo + (1 - (hover.y - PAD_TOP) / (plotH - 2 * PAD_TOP)) * (geo.hi - geo.lo))}</text>
                  </>
                )}
                <rect x={geo.x(hover.i) - 48} y={height - bottom + 3} width={96} height={19} rx={4} fill="var(--field)" />
                <text x={geo.x(hover.i)} y={height - 8} textAnchor="middle" fontSize={11} className="num fill-ink">{hoverLabel(candles[hover.i]?.t ?? last.t)}</text>
              </g>
            )}
          </svg>
        )}
      </div>
      {hover && !compact && geo && (
        <div className="pointer-events-none absolute top-2 z-20 whitespace-nowrap rounded-lg border border-field bg-surface-2 px-3 py-2 text-xs leading-[18px]" aria-live="polite"
          style={{ left: Math.max(0, Math.min(geo.x(hover.i) + 16, plotW - 230)) }}>
          <b className="text-ink">{hoverLabel(shown.t)}</b>
          <div className="num text-ink-3">O {fmt(shown.o)} · H {fmt(shown.h)}</div>
          <div className="num text-ink-3">L {fmt(shown.l)} · C {fmt(shown.c)} · {t("Vol")} {Math.round(shown.v).toLocaleString("en-US")}</div>
          {shownMarkers.map((m, j) => <div key={j} style={{ color: m.action === "BUY" ? colors.up : colors.down }}>{m.name ?? "AI"} {m.action} · {m.status ?? t(m.approved ? "pre-approved" : "rejected by risk")}{m.paper ? ` · ${m.paper}` : ""}{m.detail ? ` · ${m.detail}` : ""}</div>)}
        </div>
      )}
      {!compact && <p className="sr-only" title={t("Market data source")}>{caption ?? t("source unknown")}</p>}
    </div>
  );
}

const MARK: Array<[string, string, (up: string) => ReactNode]> = [
  ["Reliable", "reliable", () => <circle cx="6" cy="6" r="4.5" fill="var(--ok)" />], ["Recorded", "recorded", () => <circle cx="6" cy="6" r="4.5" fill="var(--ink-3)" />],
  ["Inconclusive", "inconclusive", () => <circle cx="6" cy="6" r="4" fill="none" stroke="var(--warn)" strokeWidth="1.5" />], ["Administrative", "administrative", () => <rect x="1.5" y="1.5" width="9" height="9" fill="none" stroke="var(--ink-3)" strokeWidth="1.5" />],
  ["Unknown", "unknown", () => <path d="M6 1 11 6 6 11 1 6Z" fill="none" stroke="var(--ink-3)" strokeWidth="1.5" />],
];

/** The legend under a chart. */
export function CandleLegend({ ema50 = false, ema = "var(--engine-intraday)", signals = false, trades = false, levels = null, evidence = MARK.map(([, k]) => k), accepted = "AI signal pre-approved by risk", refused = "rejected by risk" }: {
  ema50?: boolean; ema?: string; signals?: boolean; trades?: boolean; /** open positions with levels; null says nothing about them */ levels?: number | null; evidence?: string[]; accepted?: string; refused?: string;
}) {
  const { price_colors } = usePreferences();
  const t = useT();
  const { up, down } = candleColors(price_colors);
  const line = (color: string, text: string) => <span className="inline-flex items-center gap-2"><i className="h-1 w-3 rounded-sm" style={{ background: color }} aria-hidden />{text}</span>;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-3">
      {line(ema, "EMA 20")}{ema50 && line("var(--field)", "EMA 50")}
      {signals && <><span className="inline-flex items-center gap-2"><svg width="11" height="11" aria-hidden><path d="M5.5 1 10 10H1z" fill={up} /></svg>{t(accepted)}</span>
        <span className="inline-flex items-center gap-2"><svg width="11" height="11" aria-hidden><path d="M5.5 1 10 10H1z" fill="none" stroke={up} strokeWidth="1.4" /></svg>{t(refused)}</span></>}
      {trades && MARK.filter(([, k]) => evidence.includes(k)).map(([label, k, draw]) => <span key={k} className="inline-flex items-center gap-2"><svg width="12" height="12" aria-hidden>{draw(up)}</svg>{t(label)}</span>)}
      {levels !== null && (levels > 0 ? <>{line(up, "TP")}{line(down, "SL")}</> : <span>{t("No SL/TP lines: no open position")}</span>)}
    </div>
  );
}

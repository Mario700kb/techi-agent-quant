// Shared market widgets: the instrument candle chart with its AI markers and PAPER levels,
// the agent consensus heatmap and the semicircle limit gauge.
import { RISK_STEP } from "./paperExecution";
import { Link } from "react-router";
import { useEffect, useMemo, useRef, useState } from "react";
import { useAgents, useBars, useLiveSource, useLiveTick, useSignalPaper, useSignals } from "../api/hooks";
import type { LiveTickView, MarketSource, PaperExecution, SignalPaperTradeView, SignalView } from "../api/types";
import { formatPercent, priceDigits } from "../lib/format";
import { T, translate, useT, type Vars } from "../lib/i18n";
import { CandleChart, toCandles, type Candle, type ChartLevels, type ChartMarker } from "./CandleChart";
import { cx, EmptyState, Loading, Notice } from "./ui";

export const TIMEFRAMES = ["M5", "M15", "H1", "H4", "D1"] as const;
export type ChartTimeframe = (typeof TIMEFRAMES)[number];
export const TF_MINUTES: Record<string, number> = { M1: 1, M5: 5, M15: 15, M30: 30, H1: 60, H4: 240, D1: 1440 };

const MARK: Record<PaperExecution["status"], string> = { EXECUTED: "PAPER position opened", REJECTED: "no PAPER position", NOT_EXECUTED: "no PAPER position", PENDING: "PAPER result pending", UNKNOWN: "PAPER result not recorded" };

/** Real (non-simulated) BUY/SELL signals as chart markers. HOLD has nothing to mark. */
export function signalMarkers(signals: SignalView[] | undefined, t: (text: string, vars?: Vars) => string = (text, vars) => translate("en", text, vars)): ChartMarker[] {
  return (signals ?? [])
    .filter((s) => !s.simulated && s.research_action !== "HOLD")
    .map((s) => ({
      t: Date.parse(s.created_at),
      action: s.research_action as "BUY" | "SELL",
      approved: s.risk_outcome === "approved",
      paper: s.paper_execution ? t(MARK[s.paper_execution.status]) : undefined,
      detail: s.fusion ? t("{agreement} agreement", { agreement: formatPercent(s.fusion.agreement_ratio) }) : undefined,
    }));
}

/** Open PAPER positions of one instrument as entry / SL / TP levels. */
export function paperLevels(open: SignalPaperTradeView[] | undefined, instrument: string): ChartLevels[] {
  return (open ?? [])
    .filter((p) => p.instrument === instrument)
    .map((p) => ({ t: Date.parse(p.opened_at), side: p.side, entry: p.entry_price, sl: p.stop_loss, tp: p.take_profit, label: "PAPER" }));
}

/** A quote may be shown as the current price only when it is fresh: the server's verdict, else the age rule (120 s). */
export function tickIsFresh(tick: LiveTickView | undefined): boolean {
  if (!tick?.available || tick.bid === null || !tick.time) return false;
  if (tick.freshness) return tick.freshness === "fresh";
  return tick.age_seconds !== null && tick.age_seconds < 120;
}

const SOURCE_KEYS = ["terminal_id", "broker_server", "account_login_masked", "account_type"] as const;
type SourceLike = { [K in (typeof SOURCE_KEYS)[number]]?: string | null };
/** Two sources differ when a part both of them know differs (a part that is unknown on either side never does; no source at all = an older API). */
export const sourceDiffers = (a: SourceLike | null | undefined, b: SourceLike | null | undefined): boolean =>
  !!a && !!b && SOURCE_KEYS.some((key) => a[key] && b[key] && a[key] !== b[key]);

/**
 * True while the quotes come from another terminal, server, login or account type than the bars (the bars refresh every 15 s, the quotes
 * every second, so a switch shows in the quotes first): such a quote is no price for these bars. The bars are read again once per such
 * quote source, then the answer decides.
 */
export function useForeignQuote(barsSource: MarketSource | null | undefined, quoteSource: MarketSource | null | undefined, refetchBars: () => unknown): boolean {
  const foreign = sourceDiffers(barsSource, quoteSource);
  const asked = useRef<string | null>(null);
  const key = foreign ? JSON.stringify(quoteSource) : null;
  const again = useRef(refetchBars);
  again.current = refetchBars;
  useEffect(() => {
    if (key !== null && asked.current !== key) again.current();
    asked.current = key;
  }, [key]);
  return foreign;
}

/** The age of a quote in the words the live badge uses. */
export function tickAgeText(age: number): string {
  return age < 60 ? `${Math.round(age)} s` : age < 3600 ? `${Math.round(age / 60)} min` : `${Math.round(age / 3600)} h`;
}

/** What a chart may draw for a tick: the live price when fresh, otherwise the last price marked with its age. */
export function chartQuote(tick: LiveTickView | undefined, t: (text: string, vars?: Vars) => string): { livePrice: number | null; staleQuote: { price: number; text: string } | null } {
  if (tickIsFresh(tick)) return { livePrice: tick!.bid, staleQuote: null };
  if (tick?.available && tick.bid !== null) {
    return { livePrice: null, staleQuote: { price: tick.bid, text: tick.age_seconds === null || tick.age_seconds < 0 ? t("last price, age unknown") : t("last tick {age} ago", { age: tickAgeText(tick.age_seconds) }) } };
  }
  return { livePrice: null, staleQuote: null };
}

/**
 * Completed bars + the forming bar + the live tick: the forming bar moves with every fresh tick.
 * Nothing is invented: without a server forming bar the tick only starts a bar on M1, right after a
 * completed one; other timeframes keep their candles and only the price line moves. Stale ticks change nothing.
 */
export function useLiveCandles(instrument: string, timeframe: string, completed: Candle[], forming: Candle | null, tick: LiveTickView | undefined, source?: MarketSource | null): { candles: Candle[]; live: boolean } {
  const p = (TF_MINUTES[timeframe] ?? 15) * 60_000;
  // the candle collected from the ticks belongs to one instrument, timeframe AND account: after an account switch it starts again
  const key = `${instrument}:${timeframe}:${source ? SOURCE_KEYS.map((k) => source[k] ?? "").join("|") : ""}`;
  const [collected, setLive] = useState<{ key: string; candle: Candle } | null>(null);
  const live = collected?.key === key ? collected.candle : null;
  const last = completed[completed.length - 1];
  const tickT = tick?.time ? Date.parse(tick.time) : null;
  const fresh = tickIsFresh(tick) && tickT !== null;
  useEffect(() => {
    if (!fresh || !last || tickT === null || tick?.bid === null || tick?.bid === undefined) return;
    const bid = tick.bid;
    const periodStart = forming?.t ?? last.t + p;
    if (tickT < periodStart) return;
    const start = periodStart + Math.floor((tickT - periodStart) / p) * p;
    const seed = forming && forming.t === start ? forming : null;
    if (!seed && !(p === 60_000 && start === last.t + p)) return; // no server bar for this period: do not invent an open
    setLive((prev) => {
      const old = prev?.key === key ? prev.candle : null;
      if (old && old.t === start) {
        return { key, candle: { ...old, h: Math.max(old.h, bid, seed?.h ?? bid), l: Math.min(old.l, bid, seed?.l ?? bid), c: bid, v: Math.max(old.v, seed?.v ?? 0) } };
      }
      return { key, candle: seed ? { ...seed, h: Math.max(seed.h, bid), l: Math.min(seed.l, bid), c: bid } : { t: start, o: bid, h: bid, l: bid, c: bid, v: 0 } };
    });
  }, [key, fresh, tickT, tick?.bid, last?.t, forming?.t, forming?.h, forming?.l, forming?.v, p]);
  const out = [...completed];
  if (forming && (!live || live.t > forming.t)) out.push(forming);
  if (live && live.t > (out[out.length - 1]?.t ?? -Infinity)) out.push(live);
  return { candles: out, live: fresh };
}

export function LiveBadge({ tick }: { tick: LiveTickView | undefined }) {
  const t = useT();
  if (!tick) return null;
  const fresh = tickIsFresh(tick) && tick.age_seconds !== null && tick.age_seconds < 10; // "live" promises more than "still valid"
  const age = tick.age_seconds;
  return (
    <span className={cx("inline-flex min-h-8 items-center gap-1.5 rounded-md border px-2 text-[11px] font-semibold", fresh ? "border-emerald-500/40 text-emerald-400" : "border-line text-ink-3")}
      title={tick.available ? t("last tick {time} ({age}s ago)", { time: tick.time ?? "?", age: age?.toFixed(1) ?? "undefined" }) : tick.detail ?? t("no live quote")}>
      <i className={cx("size-2 rounded-full", fresh ? "animate-pulse bg-emerald-400 motion-reduce:animate-none" : "bg-ink-3")} />
      {fresh ? t("LIVE PRICE") : tick.available && age !== null && age >= 0 ? t("last tick {age} ago", { age: tickAgeText(age) }) : t("no live ticks")}
    </span>
  );
}

/**
 * The candle chart of one instrument: completed DEMO bars, the forming bar moved by the live
 * tick, the AI signals and the open PAPER positions. Unavailable bars show the API's reason.
 */
export function InstrumentChart({ instrument, timeframe = "M15", height, compact = false, count = 200, initialCount, focusT, markT, showEma = true, showVolume = true, toolbar }: {
  instrument: string;
  timeframe?: string;
  height: number;
  compact?: boolean;
  count?: number;
  initialCount?: number;
  focusT?: number;
  markT?: number;
  showEma?: boolean;
  showVolume?: boolean;
  toolbar?: React.ReactNode;
}) {
  const bars = useBars(instrument, timeframe, count, compact ? 60_000 : 15_000);
  const liveTick = useLiveTick(instrument);
  const foreign = useForeignQuote(bars.data?.source, useLiveSource(), () => void bars.refetch());
  const tick = foreign ? undefined : liveTick; // a quote of another account is no price for these bars
  const paper = useSignalPaper();
  const signals = useSignals({ instrument, limit: 100 });
  const completed = useMemo(() => toCandles(bars.data?.bars ?? []), [bars.data]);
  const forming = useMemo(() => (bars.data?.forming ? toCandles([bars.data.forming])[0] ?? null : null), [bars.data]);
  const { candles } = useLiveCandles(instrument, timeframe, completed, forming, tick, bars.data?.source);
  const t = useT();
  const { livePrice, staleQuote } = chartQuote(tick, t);
  if (bars.isPending) return compact ? <div style={{ height }} /> : <Loading label="Loading bars" />;
  if (bars.isError || !bars.data) {
    return compact
      ? <div className="grid place-items-center text-[11px] text-ink-3" style={{ height }}>{t("bars unavailable")}</div>
      : <EmptyState title="Bars unavailable">{t("The API could not be reached for {instrument} bars.", { instrument })}</EmptyState>;
  }
  if (!bars.data.available || bars.data.bars.length < 2) {
    return compact
      ? <div className="grid place-items-center px-2 text-center text-[11px] text-ink-3" style={{ height }} title={bars.data.detail ?? undefined}>{t("no bars")} · {bars.data.detail ?? t("unavailable")}</div>
      : (
        <EmptyState title={t("No {timeframe} bars for {instrument}", { timeframe, instrument })} compact>
          {bars.data.detail ?? t("The DEMO account returned no bars.")} {t("Bars are read from the MT5 DEMO account only; nothing is drawn without them.")}
        </EmptyState>
      );
  }
  return (
    <>
      {foreign && !compact && <div className="mb-2"><Notice tone="warn" title="Quote from another account">{t("The latest quote was read under another terminal, server or account than these bars. No live price is drawn until the bars are read again.")}</Notice></div>}
    <CandleChart
      candles={candles}
      digits={priceDigits(instrument)}
      tfMinutes={TF_MINUTES[timeframe] ?? 15}
      height={height}
      compact={compact}
      showEma={showEma}
      showVolume={showVolume}
      markers={signalMarkers(signals.data?.items, t)}
      levels={paperLevels(paper.data?.open, instrument)}
      livePrice={livePrice}
      staleQuote={staleQuote}
      seriesKey={`${instrument}:${timeframe}`}
      source={bars.data.source}
      focusT={focusT}
      markT={markT}
      initialCount={initialCount ?? (compact ? 48 : 110)}
      label={t("{instrument} {timeframe} candlestick chart, DEMO bars", { instrument, timeframe })}
      toolbar={<>{!compact && <LiveBadge tick={tick} />}{toolbar}</>}
    />
    </>
  );
}

const AGENT_ORDER = ["gpt", "claude", "gemini", "deepseek"]; // a fifth agent (NVIDIA) gets its row with its first answer
const AGENT_COLORS: Record<string, string> = { gpt: "#3987e5", claude: "#d95926", gemini: "#9085e9", deepseek: "#d55181", nvidia: "#c98500" };
export const agentColor = (id: string) => AGENT_COLORS[id] ?? "#818c9e";

const CELL: Record<string, string> = {
  BUY: "bg-emerald-500/75 text-white",
  SELL: "bg-rose-500/75 text-white",
  HOLD: "bg-slate-600/60 text-ink-2",
};

/** Agents × the latest real decisions: what each voted, the fusion result and the risk outcome. */
export function ConsensusHeatmap({ limit = 12 }: { limit?: number }) {
  const t = useT();
  const signals = useSignals({ limit: limit * 2 });
  const agents = useAgents();
  const rows = (signals.data?.items ?? []).filter((s) => !s.simulated).slice(0, limit).reverse();
  if (signals.isPending) return <Loading />;
  if (!rows.length) return <EmptyState title="No real AI decisions yet" compact>{"Each analysis run adds a column here."}</EmptyState>;
  const ids = [...new Set([...AGENT_ORDER, ...rows.flatMap((s) => s.agents.map((a) => a.agent_id))])].filter((id) => rows.some((s) => s.agents.some((a) => a.agent_id === id)) || AGENT_ORDER.includes(id));
  const name = (id: string) => agents.data?.find((a) => a.id === id)?.display_name ?? id;
  const cols = `minmax(4.5rem,auto) repeat(${rows.length}, minmax(1.4rem, 1fr))`;
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto pb-1">
        <div className="grid min-w-[22rem] items-center gap-[3px] text-xs" style={{ gridTemplateColumns: cols }} role="table" aria-label={t("Agent votes on the latest decisions")}>
          <span />
          {rows.map((s) => <span key={s.id} className="truncate text-center font-mono text-[10px] text-ink-3" title={`${s.instrument} · ${s.created_at}`}>{s.instrument.slice(0, 3)}</span>)}
          {ids.map((id) => (
            <Row key={id} label={<><i className="size-2 shrink-0 rounded-sm" style={{ background: agentColor(id) }} />{name(id).split(" ")[0]}</>}>
              {rows.map((s) => {
                const out = s.agents.find((a) => a.agent_id === id);
                const action = out?.action;
                return (
                  <span key={s.id} title={`${name(id)} · ${s.instrument} · ${action ?? out?.status ?? t("not selected")}`}
                    className={cx("grid h-7 place-items-center rounded font-mono text-[11px] font-semibold", action ? CELL[action] : "bg-[repeating-linear-gradient(135deg,var(--color-surface-2)_0_3px,var(--color-line)_3px_6px)] text-ink-3")}>
                    {action ? action[0] : "–"}
                  </span>
                );
              })}
            </Row>
          ))}
          <Row label={<b className="text-ink"><T>Fusion</T></b>}>
            {rows.map((s) => (
              <Link key={s.id} to={`/signals/${s.id}`} title={t("Open {instrument} {action}", { instrument: s.instrument, action: s.research_action })}
                className={cx("grid h-7 place-items-center rounded font-mono text-[11px] font-semibold ring-1 ring-inset ring-white/25 hover:ring-white/60", CELL[s.research_action])}>
                {s.research_action[0]}
              </Link>
            ))}
          </Row>
          <Row label={<T>Risk (preliminary)</T>}>
            {rows.map((s) => (
              <span key={s.id} className={cx("text-center text-xs font-bold", s.risk_outcome === "approved" ? "text-emerald-400" : s.risk_outcome === "rejected" ? "text-rose-400" : "text-ink-3")}
                title={t(RISK_STEP[s.risk_outcome] ?? s.risk_outcome)}>{s.risk_outcome === "approved" ? "✓" : s.risk_outcome === "rejected" ? "✕" : "·"}</span>
            ))}
          </Row>
        </div>
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-ink-3">
        <span className="inline-flex items-center gap-1"><i className="size-2.5 rounded-sm bg-emerald-500/75" />B BUY</span>
        <span className="inline-flex items-center gap-1"><i className="size-2.5 rounded-sm bg-rose-500/75" />S SELL</span>
        <span className="inline-flex items-center gap-1"><i className="size-2.5 rounded-sm bg-slate-600/60" />H HOLD</span>
        <span><T>– abstained · ✓ pre-approved by risk, not an entry · ✕ rejected · click Fusion to open</T></span>
      </div>
    </div>
  );
}

function Row({ label, children }: { label: React.ReactNode; children: React.ReactNode }) {
  return (
    <>
      <span className="flex items-center gap-1.5 whitespace-nowrap pr-2 text-ink-2">{label}</span>
      {children}
    </>
  );
}

/** A semicircle gauge of a used limit; unknown is drawn empty and says so. */
export function SemiGauge({ value, max, format, label }: { value: number | null | undefined; max: number | null | undefined; format: (v: number) => string; label: string }) {
  const t = useT();
  const known = value !== null && value !== undefined && max !== null && max !== undefined && max > 0;
  const r = known ? Math.min(1, Math.max(0, value / max)) : 0;
  const tone = !known ? "var(--color-ink-3)" : r >= 0.9 ? "#e5534b" : r >= 0.66 ? "#e0a526" : "var(--color-accent)";
  const cx0 = 100, cy = 96, R = 78;
  const a = Math.PI * (1 - Math.max(r, 0.005));
  const ex = cx0 + R * Math.cos(a), ey = cy - R * Math.sin(a);
  return (
    <figure className="m-0 text-center">
      <svg viewBox="0 0 200 112" className="mx-auto w-full max-w-[11rem]" role="meter" aria-label={t(label)} aria-valuenow={known ? value : undefined} aria-valuemin={0} aria-valuemax={max ?? undefined}>
        <path d={`M${cx0 - R},${cy}A${R},${R} 0 0 1 ${cx0 + R},${cy}`} fill="none" className="stroke-surface-2" strokeWidth={13} strokeLinecap="round" />
        {known && <path d={`M${cx0 - R},${cy}A${R},${R} 0 0 1 ${ex.toFixed(1)},${ey.toFixed(1)}`} fill="none" stroke={tone} strokeWidth={13} strokeLinecap="round" />}
        <text x={cx0} y={cy - 14} textAnchor="middle" fontSize={30} fontWeight={650} className="fill-ink">{known ? format(value) : "—"}</text>
        <text x={cx0} y={cy + 10} textAnchor="middle" fontSize={16} className="fill-ink-3">{known ? t("of {max}", { max: format(max) }) : t("unknown")}</text>
      </svg>
      <figcaption className="-mt-1 text-xs text-ink-2">{t(label)}</figcaption>
    </figure>
  );
}

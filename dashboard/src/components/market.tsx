// Shared market widgets: the instrument candle chart with its AI markers and PAPER levels,
// the agent consensus heatmap and the semicircle limit gauge.
import { Link } from "react-router";
import { useAgents, useBars, useMarket, useSignalPaper, useSignals } from "../api/hooks";
import type { SignalPaperTradeView, SignalView } from "../api/types";
import { formatPercent, priceDigits } from "../lib/format";
import { CandleChart, toCandles, type ChartLevels, type ChartMarker } from "./CandleChart";
import { cx, EmptyState, Loading } from "./ui";

export const TIMEFRAMES = ["M5", "M15", "H1", "H4", "D1"] as const;
export type ChartTimeframe = (typeof TIMEFRAMES)[number];
export const TF_MINUTES: Record<string, number> = { M1: 1, M5: 5, M15: 15, M30: 30, H1: 60, H4: 240, D1: 1440 };

/** Real (non-simulated) BUY/SELL signals as chart markers. HOLD has nothing to mark. */
export function signalMarkers(signals: SignalView[] | undefined): ChartMarker[] {
  return (signals ?? [])
    .filter((s) => !s.simulated && s.research_action !== "HOLD")
    .map((s) => ({
      t: Date.parse(s.created_at),
      action: s.research_action as "BUY" | "SELL",
      approved: s.risk_outcome === "approved",
      detail: s.fusion ? `${formatPercent(s.fusion.agreement_ratio)} agreement` : undefined,
    }));
}

/** Open PAPER positions of one instrument as entry / SL / TP levels. */
export function paperLevels(open: SignalPaperTradeView[] | undefined, instrument: string): ChartLevels[] {
  return (open ?? [])
    .filter((p) => p.instrument === instrument)
    .map((p) => ({ t: Date.parse(p.opened_at), side: p.side, entry: p.entry_price, sl: p.stop_loss, tp: p.take_profit, label: "PAPER" }));
}

/**
 * The candle chart of one instrument: completed DEMO bars, the live bid, the AI signals and the
 * open PAPER positions. Unavailable bars show the API's reason, never an empty chart.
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
  const bars = useBars(instrument, timeframe, count, compact ? 60_000 : 30_000);
  const market = useMarket();
  const paper = useSignalPaper();
  const signals = useSignals({ instrument, limit: 100 });
  const quote = market.data?.instruments.find((q) => q.instrument === instrument);
  const live = quote?.freshness === "fresh" ? quote.bid : null;
  if (bars.isPending) return compact ? <div style={{ height }} /> : <Loading label="Loading bars" />;
  if (bars.isError || !bars.data) {
    return compact
      ? <div className="grid place-items-center text-[11px] text-ink-3" style={{ height }}>bars unavailable</div>
      : <EmptyState title="Bars unavailable">The API could not be reached for {instrument} bars.</EmptyState>;
  }
  if (!bars.data.available || bars.data.bars.length < 2) {
    return compact
      ? <div className="grid place-items-center px-2 text-center text-[11px] text-ink-3" style={{ height }} title={bars.data.detail ?? undefined}>no bars · {bars.data.detail ?? "unavailable"}</div>
      : (
        <EmptyState title={`No ${timeframe} bars for ${instrument}`} compact>
          {bars.data.detail ?? "The DEMO account returned no bars."} Bars are read from the MT5 DEMO account only; nothing is drawn without them.
        </EmptyState>
      );
  }
  return (
    <CandleChart
      candles={toCandles(bars.data.bars)}
      digits={priceDigits(instrument)}
      tfMinutes={TF_MINUTES[timeframe] ?? 15}
      height={height}
      compact={compact}
      showEma={showEma}
      showVolume={showVolume}
      markers={signalMarkers(signals.data?.items)}
      levels={paperLevels(paper.data?.open, instrument)}
      livePrice={live}
      focusT={focusT}
      markT={markT}
      initialCount={initialCount ?? (compact ? 48 : 110)}
      label={`${instrument} ${timeframe} candlestick chart, DEMO bars`}
      toolbar={toolbar}
    />
  );
}

const AGENT_ORDER = ["gpt", "claude", "gemini", "deepseek"];
const AGENT_COLORS: Record<string, string> = { gpt: "#3987e5", claude: "#d95926", gemini: "#9085e9", deepseek: "#d55181" };
export const agentColor = (id: string) => AGENT_COLORS[id] ?? "#818c9e";

const CELL: Record<string, string> = {
  BUY: "bg-emerald-500/75 text-white",
  SELL: "bg-rose-500/75 text-white",
  HOLD: "bg-slate-600/60 text-ink-2",
};

/** Agents × the latest real decisions: what each voted, the fusion result and the risk outcome. */
export function ConsensusHeatmap({ limit = 12 }: { limit?: number }) {
  const signals = useSignals({ limit: limit * 2 });
  const agents = useAgents();
  const rows = (signals.data?.items ?? []).filter((s) => !s.simulated).slice(0, limit).reverse();
  if (signals.isPending) return <Loading />;
  if (!rows.length) return <EmptyState title="No real AI decisions yet" compact>Each analysis run adds a column here.</EmptyState>;
  const ids = [...new Set([...AGENT_ORDER, ...rows.flatMap((s) => s.agents.map((a) => a.agent_id))])].filter((id) => rows.some((s) => s.agents.some((a) => a.agent_id === id)) || AGENT_ORDER.includes(id));
  const name = (id: string) => agents.data?.find((a) => a.id === id)?.display_name ?? id;
  const cols = `minmax(4.5rem,auto) repeat(${rows.length}, minmax(1.4rem, 1fr))`;
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto pb-1">
        <div className="grid min-w-[22rem] items-center gap-[3px] text-xs" style={{ gridTemplateColumns: cols }} role="table" aria-label="Agent votes on the latest decisions">
          <span />
          {rows.map((s) => <span key={s.id} className="truncate text-center font-mono text-[10px] text-ink-3" title={`${s.instrument} · ${s.created_at}`}>{s.instrument.slice(0, 3)}</span>)}
          {ids.map((id) => (
            <Row key={id} label={<><i className="size-2 shrink-0 rounded-sm" style={{ background: agentColor(id) }} />{name(id).split(" ")[0]}</>}>
              {rows.map((s) => {
                const out = s.agents.find((a) => a.agent_id === id);
                const action = out?.action;
                return (
                  <span key={s.id} title={`${name(id)} · ${s.instrument} · ${action ?? out?.status ?? "not selected"}`}
                    className={cx("grid h-7 place-items-center rounded font-mono text-[11px] font-semibold", action ? CELL[action] : "bg-[repeating-linear-gradient(135deg,var(--color-surface-2)_0_3px,var(--color-line)_3px_6px)] text-ink-3")}>
                    {action ? action[0] : "–"}
                  </span>
                );
              })}
            </Row>
          ))}
          <Row label={<b className="text-ink">Fusion</b>}>
            {rows.map((s) => (
              <Link key={s.id} to={`/signals/${s.id}`} title={`Open ${s.instrument} ${s.research_action}`}
                className={cx("grid h-7 place-items-center rounded font-mono text-[11px] font-semibold ring-1 ring-inset ring-white/25 hover:ring-white/60", CELL[s.research_action])}>
                {s.research_action[0]}
              </Link>
            ))}
          </Row>
          <Row label="Risk">
            {rows.map((s) => (
              <span key={s.id} className={cx("text-center text-xs font-bold", s.risk_outcome === "approved" ? "text-emerald-400" : s.risk_outcome === "rejected" ? "text-rose-400" : "text-ink-3")}
                title={s.risk_outcome}>{s.risk_outcome === "approved" ? "✓" : s.risk_outcome === "rejected" ? "✕" : "·"}</span>
            ))}
          </Row>
        </div>
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-ink-3">
        <span className="inline-flex items-center gap-1"><i className="size-2.5 rounded-sm bg-emerald-500/75" />B buy</span>
        <span className="inline-flex items-center gap-1"><i className="size-2.5 rounded-sm bg-rose-500/75" />S sell</span>
        <span className="inline-flex items-center gap-1"><i className="size-2.5 rounded-sm bg-slate-600/60" />H hold</span>
        <span>– abstained · ✓ approved · ✕ rejected · click Fusion to open</span>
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
  const known = value !== null && value !== undefined && max !== null && max !== undefined && max > 0;
  const r = known ? Math.min(1, Math.max(0, value / max)) : 0;
  const tone = !known ? "var(--color-ink-3)" : r >= 0.9 ? "#e5534b" : r >= 0.66 ? "#e0a526" : "var(--color-accent)";
  const cx0 = 100, cy = 96, R = 78;
  const a = Math.PI * (1 - Math.max(r, 0.005));
  const ex = cx0 + R * Math.cos(a), ey = cy - R * Math.sin(a);
  return (
    <figure className="m-0 text-center">
      <svg viewBox="0 0 200 112" className="mx-auto w-full max-w-[11rem]" role="meter" aria-label={label} aria-valuenow={known ? value : undefined} aria-valuemin={0} aria-valuemax={max ?? undefined}>
        <path d={`M${cx0 - R},${cy}A${R},${R} 0 0 1 ${cx0 + R},${cy}`} fill="none" className="stroke-surface-2" strokeWidth={13} strokeLinecap="round" />
        {known && <path d={`M${cx0 - R},${cy}A${R},${R} 0 0 1 ${ex.toFixed(1)},${ey.toFixed(1)}`} fill="none" stroke={tone} strokeWidth={13} strokeLinecap="round" />}
        <text x={cx0} y={cy - 14} textAnchor="middle" fontSize={30} fontWeight={650} className="fill-ink">{known ? format(value) : "—"}</text>
        <text x={cx0} y={cy + 10} textAnchor="middle" fontSize={16} className="fill-ink-3">{known ? `of ${format(max)}` : "unknown"}</text>
      </svg>
      <figcaption className="-mt-1 text-xs text-ink-2">{label}</figcaption>
    </figure>
  );
}

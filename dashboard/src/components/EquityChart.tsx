import { useMemo, useRef, useState } from "react";
import { formatSigned } from "../lib/format";
import { useLanguage, useT } from "../lib/i18n";
import { usePreferences } from "../lib/preferences";
import { useWidth } from "./CandleChart";
import { FULL_BOX, FullScreenButton, useFullScreen } from "./FullScreen";
import { cx } from "./ui";

export interface EquityPointView { ts: string; balance: number; equity: number }
/** ``counted: false``: a close that is no evidence of performance (hollow amber mark). */
export interface EquityMark { ts: string; profit: number; reason: string | null; instrument?: string; side?: string; balance_after?: number; counted?: boolean }

const DAY = 86_400_000;
const RANGES = { "1D": DAY, "1W": 7 * DAY, "1M": 31 * DAY, "3M": 92 * DAY, ALL: Infinity } as const;
type Range = keyof typeof RANGES;
const COMPACT: Range[] = ["1W", "1M", "ALL"];
const AXIS = 64; // the values stand on the right, next to "now"
const money = (v: number) => v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const short = (v: number) => (Math.abs(v) < 1e-9 ? 0 : v).toLocaleString("en-US", { maximumFractionDigits: 0 });

/** Round axis values: 1, 2 or 5 times a power of ten, about ``n`` of them. */
function ticks(lo: number, hi: number, n: number): number[] {
  const raw = Math.max((hi - lo) / n, 1e-9), p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * p).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}

/**
 * Equity (area, green above the starting balance and red below), the realized balance and the fall from the running peak, from recorded points
 * only: the line is flat between two of them, because nothing in between was recorded. Closes are marked; hovering shows the values at that time.
 */
export function EquityChart({ points, marks = [], baseline, currency = "USD", height: given = 170, drawdown = true, ranges = true, advanced = false, first = "ALL" }: {
  points: EquityPointView[];
  marks?: EquityMark[];
  baseline: number;
  currency?: string;
  height?: number;
  drawdown?: boolean;
  ranges?: boolean;
  /** The Performance tab: every range, the metrics strip, the series to show and the full screen. */
  advanced?: boolean;
  /** The range at the start. */
  first?: Range;
}) {
  const t = useT();
  const language = useLanguage();
  const { timezone } = usePreferences();
  const [box, measured] = useWidth<HTMLDivElement>();
  const width = measured || 720;
  const svg = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  const [range, setRange] = useState<Range>(first)
  const [hidden, setHidden] = useState<ReadonlySet<string>>(new Set());
  const screen = useFullScreen(240);
  const height = screen.height ?? given;
  const all = useMemo(() => {
    let peak = baseline;
    return points.map((p) => { peak = Math.max(peak, p.equity); return { t: Date.parse(p.ts), e: p.equity, b: p.balance, dd: peak > 0 ? p.equity / peak - 1 : 0 }; });
  }, [points, baseline]);
  if (all.length < 2) {
    return <div className="flex items-center justify-center rounded-lg border border-dashed border-line text-xs text-ink-3" style={{ height }}>{t("Not enough recorded points yet.")}</div>;
  }
  const last = all[all.length - 1]!;
  const cut = last.t - RANGES[range];
  // the point before the window goes with it: the line is flat from there
  const from = all.findIndex((d) => d.t >= cut);
  const window = from > 0 ? [{ ...all[from - 1]!, t: cut }, ...all.slice(from)] : all;
  const data = window.length > 1 ? window : all;
  const t0 = data[0]!.t, t1 = last.t;
  const values = [...data.flatMap((d) => [d.e, d.b]), baseline];
  const margin = Math.max((Math.max(...values) - Math.min(...values)) * 0.1, 1);
  const v0 = Math.min(...values) - margin, v1 = Math.max(...values) + margin;
  const plotW = Math.max(width - AXIS, 80);
  const top = 6, ddH = drawdown ? 34 : 0, ddTop = height + 14, total = height + (drawdown ? ddH + 14 : 0) + 22;
  const x = (at: number) => ((at - t0) / Math.max(t1 - t0, 1)) * plotW;
  const y = (v: number) => top + (1 - (v - v0) / (v1 - v0)) * (height - top);
  const worst = Math.min(...data.map((d) => d.dd), 0);
  const yd = (v: number) => ddTop + (worst < 0 ? v / worst : 0) * ddH;
  const step = (get: (d: (typeof data)[number]) => number) => data.map((d, i) => (i ? `H${x(d.t).toFixed(1)}V${get(d).toFixed(1)}` : `M${x(d.t).toFixed(1)},${get(d).toFixed(1)}`)).join("");
  const equityPath = step((d) => y(d.e));
  const close = (level: number) => `V${level.toFixed(1)}H0Z`;
  const base = y(baseline);
  const long = t1 - t0 > 1.5 * DAY;
  const zone = timezone === "utc" ? { timeZone: "UTC" } : {};
  const locale = language === "sq" ? "sq-AL" : "en-GB";
  const time = (at: number) => new Date(at).toLocaleString(locale, long ? { day: "numeric", month: "short", ...zone } : { hour: "2-digit", minute: "2-digit", hourCycle: "h23", ...zone });
  const n = Math.max(2, Math.min(7, Math.floor(plotW / 110)));
  const change = last.e - baseline;
  const maxDd = Math.min(...all.map((d) => d.dd));
  const point = hover === null ? null : data[hover] ?? null;

  const onMove = (event: React.MouseEvent<SVGSVGElement>) => {
    const rect = svg.current?.getBoundingClientRect();
    if (!rect) return;
    const at = t0 + ((event.clientX - rect.left) / plotW) * (t1 - t0);
    let best = 0;
    data.forEach((d, i) => { if (d.t <= at) best = i; });
    setHover(best);
  };

  return (
    <div className={screen.full ? `${FULL_BOX} space-y-2` : "space-y-2"}>
      <div className="flex min-h-8 flex-wrap items-center gap-x-4 gap-y-1 text-[13px]">
        <span className="text-ink">{t("Equity")} <b className="num">{money(last.e)}</b></span>
        <span className={cx("num", change >= 0 ? "text-emerald-400" : "text-rose-400")}>{formatSigned(change)} ({((change / baseline) * 100).toFixed(2)} %)</span>
        {advanced && last.b !== last.e && <span className="text-ink-3">{t("Realized balance")} <b className="num text-ink">{money(last.b)}</b></span>}
        <span className="text-ink-3">{t("max drawdown")} <b className="num text-ink">{Math.abs(maxDd * 100).toFixed(2)} %</b></span>
        <span className="ml-auto flex items-center gap-2">{ranges && (
          <span className="inline-flex rounded-lg border border-line bg-surface-2 p-0.5" role="group" aria-label={t("Period")}>
            {(advanced ? (Object.keys(RANGES) as Range[]) : COMPACT).map((r) => (
              <button key={r} type="button" aria-pressed={range === r} onClick={() => { setRange(r); setHover(null); }}
                className={cx("h-7 rounded-md px-2.5 text-xs font-medium", range === r ? "bg-surface text-ink ring-1 ring-line" : "text-ink-3 hover:text-ink")}>{t(r)}</button>
            ))}
          </span>
        )}
        {advanced && <FullScreenButton full={screen.full} onClick={screen.toggle} />}</span>
      </div>
      <div ref={box} className="relative">
        <svg ref={svg} width={width} height={total} viewBox={`0 0 ${width} ${total}`} className="block max-w-full" role="img"
          aria-label={t("Paper equity and realized balance")} onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
          {ticks(v0, v1, 3).map((v) => (
            <g key={v}>
              <line x1={0} x2={plotW} y1={y(v)} y2={y(v)} className="stroke-grid" />
              {Math.abs(y(v) - base) > 14 && <text x={plotW + 8} y={y(v) + 4} className="num fill-ink-3 text-[11px]">{short(v)}</text>}
            </g>
          ))}
          {Array.from({ length: n }, (_, i) => t0 + ((t1 - t0) * i) / (n - 1)).map((at, i) => (
            <text key={at} x={x(at)} y={total - 5} textAnchor={i === 0 ? "start" : i === n - 1 ? "end" : "middle"} className="fill-ink-3 text-[11px]">{time(at)}</text>
          ))}
          <svg x={0} y={0} width={plotW} height={base}><path d={equityPath + close(base)} className="fill-emerald-500/15" /></svg>
          <svg x={0} y={base} width={plotW} height={Math.max(height - base, 0)} viewBox={`0 ${base} ${plotW} ${Math.max(height - base, 1)}`}><path d={equityPath + close(base)} className="fill-rose-500/20" /></svg>
          <line x1={0} x2={plotW} y1={base} y2={base} className="stroke-ink-3" strokeDasharray="4 4" />
          <rect x={plotW + 2} y={base - 10} width={AXIS - 4} height={20} rx={4} className="fill-surface-2" />
          <text x={plotW + 8} y={base + 4} className="num fill-ink text-[11px]">{short(baseline)}</text>
          {!hidden.has("bal") && <path d={step((d) => y(d.b))} fill="none" className="stroke-ink-3" strokeWidth={1.25} />}
          {!hidden.has("eq") && <path d={equityPath} fill="none" className="stroke-ink" strokeWidth={1.75} />}
          {!hidden.has("mk") && marks.map((m, i) => {
            const at = Date.parse(m.ts);
            if (at < t0 || at > t1) return null;
            // At the balance *after* the close (the new step level), at the close time.
            const level = m.balance_after ?? data.reduce((best, d) => (Math.abs(d.t - at) < Math.abs(best.t - at) ? d : best), data[0]!).b;
            return (
              <circle key={`${m.ts}-${i}`} cx={x(at)} cy={y(level)} r={m.counted === false ? 3.5 : 4} strokeWidth={m.counted === false ? 1.75 : 1.5}
                className={m.counted === false ? "fill-surface stroke-amber-400" : cx("stroke-surface", m.profit >= 0 ? "fill-emerald-400" : "fill-rose-400")}>
                <title>{t("{side} {instrument} closed ({reason}): {profit}", { side: m.side ?? "", instrument: m.instrument ?? "", reason: m.reason ?? "?", profit: formatSigned(m.profit) })}</title>
              </circle>
            );
          })}
          {drawdown && !hidden.has("dd") && (
            <g role="img" aria-label={t("Paper drawdown, worst {p}", { p: `${(worst * 100).toFixed(2)}%` })}>
              <line x1={0} x2={plotW} y1={ddTop} y2={ddTop} className="stroke-line" />
              <path d={step((d) => yd(d.dd)) + close(ddTop)} className="fill-rose-500/20" />
              <path d={step((d) => yd(d.dd))} fill="none" className="stroke-rose-400" />
              <text x={4} y={ddTop + 12} className="fill-ink-3 text-[11px]">{t("Drawdown from the running peak")}</text>
              <text x={plotW + 8} y={ddTop + 4} className="num fill-ink-3 text-[11px]">0 %</text>
              <text x={plotW + 8} y={ddTop + ddH} className="num fill-ink-3 text-[11px]">{worst < 0 ? `−${Math.abs(worst * 100).toFixed(1)} %` : ""}</text>
            </g>
          )}
          {point && (
            <g>
              <line x1={x(point.t)} x2={x(point.t)} y1={top} y2={drawdown ? ddTop + ddH : height} className="stroke-ink-3" strokeDasharray="3 3" />
              <circle cx={x(point.t)} cy={y(point.e)} r={3.5} className="fill-ink" />
            </g>
          )}
        </svg>
        {point && (
          <div className="pointer-events-none absolute top-1 z-10 rounded-md border border-line bg-surface-2 px-2.5 py-1.5 text-xs text-ink-3" style={{ left: Math.max(0, Math.min(x(point.t) + 10, plotW - 180)) }}>
            <div>{new Date(point.t).toLocaleString(locale, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23", ...zone })}{timezone === "utc" ? " UTC" : ""}</div>
            <div>{t("Equity")} <b className="num text-ink">{money(point.e)} {currency}</b></div>
            <div>{t("Balance")} <b className="num text-ink">{money(point.b)} {currency}</b></div>
            <div>{t("Drawdown")} <b className="num text-ink">{Math.abs(point.dd * 100).toFixed(2)} %</b></div>
          </div>
        )}
      </div>
      {advanced && (
        <div className="flex flex-wrap items-center gap-2 pt-1" role="group" aria-label={t("Series visibility")}>
          <span className="text-xs text-ink-3">{t("Series visibility")}</span>
          {([["eq", "Equity", "bg-ink"], ["bal", "Realized balance", "bg-ink-3"], ["mk", "Trade markers", "bg-emerald-400"], ["dd", "Drawdown", "bg-rose-400"]] as const).map(([k, label, tone]) => (
            <button key={k} type="button" aria-pressed={!hidden.has(k)} onClick={() => setHidden((h) => { const next = new Set(h); if (!next.delete(k)) next.add(k); return next; })}
              className={cx("inline-flex h-8 items-center gap-2 rounded-full border px-3 text-[13px]", hidden.has(k) ? "border-line text-ink-3 line-through opacity-60" : "border-field bg-surface-2 text-ink")}>
              <i className={cx("h-[3px] w-3 rounded-sm", tone)} aria-hidden />{t(label)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** The booked result of each UTC day that has one, newest on the right. */
export function DayBars({ closes, days = 14, label, height = 92 }: { closes: Array<{ ts: string; profit: number }>; days?: number; label: string; height?: number }) {
  const t = useT();
  const language = useLanguage();
  const [box, measured] = useWidth<HTMLDivElement>();
  const width = measured || 720;
  const by = new Map<string, number>();
  for (const c of closes) by.set(c.ts.slice(0, 10), (by.get(c.ts.slice(0, 10)) ?? 0) + c.profit);
  const rows = [...by.entries()].sort(([a], [b]) => a.localeCompare(b)).slice(-days);
  if (rows.length === 0) return <p className="text-xs text-ink-3">{t("No closed position yet.")}</p>;
  const lo = Math.min(0, ...rows.map(([, v]) => v)), hi = Math.max(0, ...rows.map(([, v]) => v));
  const pad = Math.max((hi - lo) * 0.08, 0.5);
  const y = (v: number) => ((hi + pad - v) / (hi - lo + 2 * pad)) * height;
  const plotW = Math.max(width - AXIS, 80), slot = plotW / Math.max(rows.length, 5), bar = Math.min(slot * 0.62, 48);
  const name = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString(language === "sq" ? "sq-AL" : "en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  const every = Math.ceil(56 / slot);
  return (
    <div ref={box}>
      <svg width={width} height={height + 20} viewBox={`0 0 ${width} ${height + 20}`} className="block max-w-full" role="img" aria-label={`${label}: ${rows.map(([d, v]) => `${name(d)} ${formatSigned(v)}`).join(", ")}`}>
        {ticks(lo - pad, hi + pad, 3).map((v) => (
          <g key={v}>
            <line x1={0} x2={plotW} y1={y(v)} y2={y(v)} className={Math.abs(v) < 1e-9 ? "stroke-ink-3" : "stroke-grid"} />
            <text x={plotW + 8} y={y(v) + 4} className="num fill-ink-3 text-[11px]">{short(v)}</text>
          </g>
        ))}
        {rows.map(([day, v], i) => (
          <g key={day}>
            <rect x={i * slot + (slot - bar) / 2} y={Math.min(y(0), y(v))} width={bar} height={Math.max(Math.abs(y(v) - y(0)), 1)} rx={2} className={v >= 0 ? "fill-emerald-400" : "fill-rose-400"}>
              <title>{`${name(day)}: ${formatSigned(v)} USD`}</title>
            </rect>
            {(rows.length - 1 - i) % every === 0 && <text x={i * slot + slot / 2} y={height + 15} textAnchor="middle" className="fill-ink-3 text-[11px]">{name(day)}</text>}
          </g>
        ))}
      </svg>
    </div>
  );
}

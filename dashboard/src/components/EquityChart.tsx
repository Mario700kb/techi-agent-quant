import { useId, useMemo, useRef, useState } from "react";
import { usePreferences } from "../lib/preferences";
import { useT } from "../lib/i18n";

export interface EquityPointView { ts: string; balance: number; equity: number }
export interface EquityMark { ts: string; profit: number; reason: string | null; instrument?: string; side?: string; balance_after?: number }

const money = (v: number) => v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const short = (v: number) => (Math.abs(v) >= 10_000 ? `${(v / 1000).toFixed(1)}K` : v.toLocaleString("en-US", { maximumFractionDigits: 0 }));

/**
 * Equity (area, green above the starting balance and red below) and realized balance (a step
 * line), from recorded points only. Closes are marked; hovering shows the values at that time.
 */
export function EquityChart({ points, marks = [], baseline, currency = "USD", height = 240 }: {
  points: EquityPointView[];
  marks?: EquityMark[];
  baseline: number;
  currency?: string;
  height?: number;
}) {
  const t = useT();
  const id = useId().replace(/:/g, "");
  const { timezone } = usePreferences();
  const ref = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  const data = useMemo(() => points.map((p) => ({ t: Date.parse(p.ts), e: p.equity, b: p.balance })), [points]);
  if (data.length < 2) {
    return <div className="flex items-center justify-center rounded-lg border border-dashed border-line text-xs text-ink-3" style={{ height }}>{t("Not enough recorded points yet.")}</div>;
  }
  const width = 720;
  const pad = { top: 16, right: 16, bottom: 28, left: 64 };
  const t0 = data[0]!.t;
  const t1 = data[data.length - 1]!.t;
  const values = [...data.flatMap((d) => [d.e, d.b]), baseline];
  let v0 = Math.min(...values);
  let v1 = Math.max(...values);
  const margin = Math.max((v1 - v0) * 0.12, 1);
  v0 -= margin;
  v1 += margin;
  const x = (t: number) => pad.left + ((t - t0) / Math.max(t1 - t0, 1)) * (width - pad.left - pad.right);
  const y = (v: number) => pad.top + (1 - (v - v0) / (v1 - v0)) * (height - pad.top - pad.bottom);
  const yBase = y(baseline);
  const equityPath = data.map((d, i) => `${i ? "L" : "M"}${x(d.t).toFixed(1)},${y(d.e).toFixed(1)}`).join(" ");
  const areaPath = `${equityPath} L${x(t1).toFixed(1)},${yBase.toFixed(1)} L${x(t0).toFixed(1)},${yBase.toFixed(1)} Z`;
  const balancePath = data.map((d, i) => {
    if (i === 0) return `M${x(d.t).toFixed(1)},${y(d.b).toFixed(1)}`;
    return `H${x(d.t).toFixed(1)} V${y(d.b).toFixed(1)}`; // a step: the balance changes at closes only
  }).join(" ");
  const ticksY = Array.from({ length: 4 }, (_, i) => v0 + ((v1 - v0) * (i + 0.5)) / 4);
  const ticksX = Array.from({ length: 5 }, (_, i) => t0 + ((t1 - t0) * i) / 4);
  const time = (t: number) => new Date(t).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", ...(timezone === "utc" ? { timeZone: "UTC" } : {}) });
  const last = data[data.length - 1]!;
  const change = last.e - baseline;
  const point = hover === null ? null : data[hover]!;

  const onMove = (event: React.MouseEvent<SVGSVGElement>) => {
    const box = ref.current?.getBoundingClientRect();
    if (!box) return;
    const at = t0 + (((event.clientX - box.left) / box.width) * width - pad.left) / (width - pad.left - pad.right) * (t1 - t0);
    let best = 0;
    data.forEach((d, i) => { if (Math.abs(d.t - at) < Math.abs(data[best]!.t - at)) best = i; });
    setHover(best);
  };

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-4 text-xs">
        <span className="flex items-center gap-1.5"><span className="size-2.5 rounded-full bg-emerald-400" />{t("Equity")} <span className="num text-ink">{money(last.e)}</span></span>
        <span className="flex items-center gap-1.5"><span className="size-2.5 rounded-full bg-sky-400" />{t("Realized balance")} <span className="num text-ink">{money(last.b)}</span></span>
        <span className={change >= 0 ? "num text-emerald-400" : "num text-rose-400"}>
          {change >= 0 ? "+" : "−"}{money(Math.abs(change))} ({((change / baseline) * 100).toFixed(2)}%)
        </span>
        <span className="text-ink-3">{t("vs {baseline} {currency}", { baseline: money(baseline), currency })}</span>
      </div>
      <svg ref={ref} viewBox={`0 0 ${width} ${height}`} className="w-full" role="img" aria-label={t("Paper equity and realized balance")}
        onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        <defs>
          <linearGradient id={`up-${id}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#34d399" stopOpacity="0.35" /><stop offset="100%" stopColor="#34d399" stopOpacity="0.02" />
          </linearGradient>
          <linearGradient id={`down-${id}`} x1="0" y1="1" x2="0" y2="0">
            <stop offset="0%" stopColor="#fb7185" stopOpacity="0.35" /><stop offset="100%" stopColor="#fb7185" stopOpacity="0.02" />
          </linearGradient>
          <clipPath id={`above-${id}`}><rect x="0" y="0" width={width} height={yBase} /></clipPath>
          <clipPath id={`below-${id}`}><rect x="0" y={yBase} width={width} height={height - yBase} /></clipPath>
        </defs>
        {ticksY.map((v) => (
          <g key={v}>
            <line x1={pad.left} x2={width - pad.right} y1={y(v)} y2={y(v)} className="stroke-line" strokeDasharray="2 4" />
            <text x={pad.left - 8} y={y(v) + 4} textAnchor="end" className="fill-ink-3 text-[10px]">{short(v)}</text>
          </g>
        ))}
        {ticksX.map((tx) => <text key={tx} x={x(tx)} y={height - 8} textAnchor="middle" className="fill-ink-3 text-[10px]">{time(tx)}</text>)}
        <path d={areaPath} fill={`url(#up-${id})`} clipPath={`url(#above-${id})`} />
        <path d={areaPath} fill={`url(#down-${id})`} clipPath={`url(#below-${id})`} />
        <line x1={pad.left} x2={width - pad.right} y1={yBase} y2={yBase} className="stroke-slate-500" strokeDasharray="4 4" />
        <path d={balancePath} fill="none" className="stroke-sky-400" strokeWidth={1.5} />
        <path d={equityPath} fill="none" className="stroke-emerald-400" strokeWidth={2} clipPath={`url(#above-${id})`} />
        <path d={equityPath} fill="none" className="stroke-rose-400" strokeWidth={2} clipPath={`url(#below-${id})`} />
        {marks.map((m) => {
          const at = Date.parse(m.ts);
          if (at < t0 || at > t1) return null;
          // At the balance *after* the close (the new step level), at the close time.
          const level = m.balance_after ?? data.reduce((best, d) => (Math.abs(d.t - at) < Math.abs(best.t - at) ? d : best), data[0]!).b;
          return (
            <circle key={m.ts} cx={x(at)} cy={y(level)} r={4.5} className={m.profit >= 0 ? "fill-emerald-400 stroke-surface" : "fill-rose-400 stroke-surface"} strokeWidth={2}>
              <title>{t("{side} {instrument} closed ({reason}): {profit}", { side: m.side ?? "", instrument: m.instrument ?? "", reason: m.reason ?? "?", profit: `${m.profit >= 0 ? "+" : ""}${money(m.profit)}` })}</title>
            </circle>
          );
        })}
        {point && (
          <g>
            <line x1={x(point.t)} x2={x(point.t)} y1={pad.top} y2={height - pad.bottom} className="stroke-ink-3" strokeDasharray="3 3" />
            <circle cx={x(point.t)} cy={y(point.e)} r={4} className={point.e >= baseline ? "fill-emerald-400" : "fill-rose-400"} />
            <circle cx={x(point.t)} cy={y(point.b)} r={3} className="fill-sky-400" />
            <g transform={`translate(${Math.min(x(point.t) + 10, width - pad.right - 150)},${pad.top + 4})`}>
              <rect width={150} height={52} rx={6} className="fill-surface-2 stroke-line" />
              <text x={8} y={16} className="fill-ink-3 text-[10px]">{time(point.t)}</text>
              <text x={8} y={31} className="fill-emerald-400 text-[11px]">{t("Equity")} {money(point.e)}</text>
              <text x={8} y={45} className="fill-sky-400 text-[11px]">{t("Balance")} {money(point.b)}</text>
            </g>
          </g>
        )}
      </svg>
    </div>
  );
}

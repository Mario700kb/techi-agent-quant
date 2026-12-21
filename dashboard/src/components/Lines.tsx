// Several recorded series on one time axis (V3.1 line chart): values on the right, a dot at the newest point, no point invented between two.
import { useId } from "react";
import { useWidth } from "./CandleChart";
import { useLanguage, useT } from "../lib/i18n";

export interface LineSeries { name: string; color: string; points: Array<{ t: number; v: number }>; dash?: boolean; area?: boolean; /** the area from the zero line: green above it, red below */ zero?: boolean }

export function Lines({ series, label, height = 180, unit = "", digits, limit, legend = true, numbered = false, axis = true }: { series: LineSeries[]; label: string; height?: number; unit?: string; digits?: number; limit?: { v: number; label: string }; legend?: boolean; /** ``t`` is the number of a trade, not a time */ numbered?: boolean; /** the labels under the chart */ axis?: boolean }) {
  const t = useT();
  const id = useId();
  const language = useLanguage();
  const [box, measured] = useWidth<HTMLDivElement>();
  const width = measured || 480;
  const drawn = series.filter((s) => s.points.length > 1);
  const all = drawn.flatMap((s) => s.points);
  if (!all.length) return <div ref={box} className="grid place-items-center rounded-lg border border-dashed border-line text-xs text-ink-3" style={{ height }}>{t("Not enough recorded points yet.")}</div>;
  const t0 = Math.min(...all.map((p) => p.t)), t1 = Math.max(...all.map((p) => p.t));
  const vs = [...all.map((p) => p.v), ...(series.some((x) => x.zero) ? [0] : []), ...(limit ? [limit.v] : [])];
  const pad = (Math.max(...vs) - Math.min(...vs)) * 0.1 || 1, lo = Math.min(...vs) - pad, hi = Math.max(...vs) + pad;
  const plotW = Math.max(60, width - 64), top = 12, plotH = height - (axis ? 24 : 6);
  const x = (at: number) => 8 + ((at - t0) / Math.max(1, t1 - t0)) * (plotW - 8), y = (v: number) => top + (1 - (v - lo) / (hi - lo)) * (plotH - top);
  const raw = (hi - lo) / 4, p10 = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].map((m) => m * p10).find((s) => s >= raw) ?? raw;
  const marks: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) marks.push(v);
  const fmt = (v: number) => `${(Math.abs(v) < step * 1e-6 ? 0 : v).toLocaleString("en-US", { minimumFractionDigits: digits ?? 0, maximumFractionDigits: digits ?? (step < 1 ? 2 : 0) }).replace("-", "−")}${unit}`;
  const long = t1 - t0 > 36 * 3_600_000, n = Math.max(2, Math.min(6, Math.floor(plotW / 80)));
  const time = (at: number) => numbered ? `#${Math.round(at)}` : new Date(at).toLocaleString(language === "sq" ? "sq-AL" : "en-GB", long ? { day: "numeric", month: "short", timeZone: "UTC" } : { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "UTC" });
  return (
    <div ref={box}>
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="block max-w-full" role="img" aria-label={`${label}: ${drawn.map((s) => `${s.name} ${fmt(s.points.at(-1)!.v)}`).join(", ")}`}>
        {marks.map((v) => <g key={v}><line x1={8} x2={plotW} y1={y(v)} y2={y(v)} className="stroke-grid" /><text x={plotW + 8} y={y(v) + 4} className="num fill-ink-3 text-[11px]">{fmt(v)}</text></g>)}
        {axis && Array.from({ length: n }, (_, i) => t0 + ((t1 - t0) * i) / (n - 1)).map((at, i) => <text key={i} x={x(at)} y={height - 6} textAnchor={i === 0 ? "start" : i === n - 1 ? "end" : "middle"} className="fill-ink-3 text-[11px]">{time(at)}</text>)}
        {limit && <><line x1={8} x2={plotW} y1={y(limit.v)} y2={y(limit.v)} className="stroke-amber-400" strokeDasharray="4 4" /><text x={12} y={y(limit.v) - 4} className="fill-amber-400 text-[11px]">{limit.label}</text></>}
        {drawn.map((s) => {
          const path = s.points.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join("");
          return <g key={s.name}>{s.zero && <>
            <clipPath id={`${id}-up`}><rect x={0} y={0} width={plotW} height={Math.max(0, y(0))} /></clipPath><clipPath id={`${id}-down`}><rect x={0} y={y(0)} width={plotW} height={Math.max(0, height - y(0))} /></clipPath>
            {([["up", "var(--ok)"], ["down", "var(--bad)"]] as const).map(([k, c]) => <path key={k} d={`${path}L${x(s.points.at(-1)!.t)},${y(0)}L${x(s.points[0]!.t)},${y(0)}Z`} fill={c} fillOpacity={0.18} clipPath={`url(#${id}-${k})`} />)}
            <line x1={8} x2={plotW} y1={y(0)} y2={y(0)} className="stroke-ink-3" strokeDasharray="4 4" /></>}
            {s.area && <path d={`${path}L${x(s.points.at(-1)!.t)},${y(lo)}L${x(s.points[0]!.t)},${y(lo)}Z`} fill={s.color} fillOpacity={0.1} />}<path d={path} fill="none" stroke={s.color} strokeWidth={1.75} strokeDasharray={s.dash ? "4 3" : undefined} /><circle cx={x(s.points.at(-1)!.t)} cy={y(s.points.at(-1)!.v)} r={3} fill={s.color} /></g>;
        })}
      </svg>
      {legend && <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-3">{series.map((s) => <span key={s.name} className="inline-flex items-center gap-2"><i className="h-1 w-3 rounded-sm" style={{ background: s.color }} aria-hidden />{s.name}</span>)}</div>}
    </div>
  );
}

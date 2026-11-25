import { useId } from "react";
import { formatNumber, formatTimestamp } from "../lib/format";
import { useT } from "../lib/i18n";

export interface Series {
  name: string;
  points: Array<{ t: number; v: number }>;
  className: string; // stroke colour, e.g. "stroke-sky-400"
}

/**
 * A small dependency-free SVG line chart. Draws only the points it is given:
 * with fewer than two points it says so instead of drawing a line.
 */
export function LineChart({ series, height = 180, digits = 2, label }: {
  series: Series[];
  height?: number;
  digits?: number;
  label: string;
}) {
  const t = useT();
  const id = useId();
  const all = series.flatMap((s) => s.points);
  if (all.length < 2) {
    return (
      <div className="flex items-center justify-center rounded-lg border border-dashed border-line text-xs text-ink-3" style={{ height }}>
        {t("Not enough recorded points to draw {label} yet.", { label: t(label).toLowerCase() })}
      </div>
    );
  }
  const width = 640;
  const pad = { top: 10, right: 12, bottom: 22, left: 56 };
  const t0 = Math.min(...all.map((p) => p.t));
  const t1 = Math.max(...all.map((p) => p.t));
  let v0 = Math.min(...all.map((p) => p.v));
  let v1 = Math.max(...all.map((p) => p.v));
  if (v0 === v1) {
    v0 -= 1;
    v1 += 1;
  }
  const x = (t: number) => pad.left + ((t - t0) / Math.max(t1 - t0, 1)) * (width - pad.left - pad.right);
  const y = (v: number) => pad.top + (1 - (v - v0) / (v1 - v0)) * (height - pad.top - pad.bottom);
  const ticks = [v0, (v0 + v1) / 2, v1];
  // F-07: room for the widest tick label (10 px mono ≈ 6.2 units per character), e.g. "10,836.72"
  pad.left = Math.max(pad.left, 10 + Math.ceil(6.2 * Math.max(...ticks.map((tick) => formatNumber(tick, digits).length))));
  return (
    <figure aria-labelledby={`${id}-caption`}>
      <svg viewBox={`0 0 ${width} ${height}`} className="h-auto w-full" role="img" aria-label={t(label)}>
        {ticks.map((tick) => (
          <g key={tick}>
            <line x1={pad.left} x2={width - pad.right} y1={y(tick)} y2={y(tick)} className="stroke-line" strokeDasharray="3 4" />
            <text x={pad.left - 6} y={y(tick) + 3} textAnchor="end" className="fill-ink-3 font-mono text-[10px]">
              {formatNumber(tick, digits)}
            </text>
          </g>
        ))}
        <text x={pad.left} y={height - 6} className="fill-ink-3 text-[10px]">{formatTimestamp(new Date(t0).toISOString())}</text>
        <text x={width - pad.right} y={height - 6} textAnchor="end" className="fill-ink-3 text-[10px]">
          {formatTimestamp(new Date(t1).toISOString())}
        </text>
        {series.map((s) => (
          <polyline
            key={s.name}
            fill="none"
            strokeWidth={1.8}
            strokeLinejoin="round"
            className={s.className}
            points={s.points.map((p) => `${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ")}
          />
        ))}
      </svg>
      <figcaption id={`${id}-caption`} className="mt-1 flex flex-wrap gap-3 text-[11px] text-ink-3">
        {series.map((s) => (
          <span key={s.name} className="inline-flex items-center gap-1">
            <svg width="14" height="4" aria-hidden><line x1="0" x2="14" y1="2" y2="2" strokeWidth="2" className={s.className} /></svg>
            {s.name}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}

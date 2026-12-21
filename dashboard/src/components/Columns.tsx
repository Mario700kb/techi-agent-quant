// Column charts of the V3.1 design: neutral grey unless the colour says something (a gain, a loss, a limit). Parts of one column are stacked.
import { useWidth } from "./CandleChart";

export type Fill = "scalping" | "neutral" | "ok" | "bad" | "warn" | "hatch" | "strong";
export interface ColumnPart { value: number; fill?: Fill; label?: string }
export interface ColumnBar { label: string; parts: ColumnPart[]; title?: string }

const FILL: Record<Exclude<Fill, "hatch">, string> = { scalping: "fill-scalping", neutral: "fill-ink-3", ok: "fill-emerald-400", bad: "fill-rose-400", warn: "fill-amber-400", strong: "fill-ink" };
const AXIS = 52;

/** Round steps: 1, 2 or 5 times a power of ten. */
export function axisTicks(max: number, n = 3): number[] {
  if (max <= 0) return [0];
  const raw = max / n, p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * p).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = 0; v <= max + step * 1e-6; v += step) out.push(v);
  return out;
}

export function ColumnChart({ bars, label, height = 180, whole = false, signed = false, format = (v) => v.toLocaleString("en-US", { maximumFractionDigits: 2 }) }: {
  bars: ColumnBar[]; label: string; height?: number; /** counts: no fraction on the axis */ whole?: boolean; /** gains and losses: one part per column, from the zero line */ signed?: boolean; format?: (v: number) => string;
}) {
  const [box, measured] = useWidth<HTMLDivElement>();
  const width = measured || 640;
  const total = (b: ColumnBar) => b.parts.reduce((s, p) => s + p.value, 0);
  const max = Math.max(...bars.map(total), whole ? 1 : 1e-9) * 1.08;
  const plotW = Math.max(width - AXIS, 80), slot = plotW / Math.max(bars.length, 1), w = Math.min(slot * 0.62, 48);
  const low = signed ? Math.min(0, ...bars.map(total)) * 1.08 : 0, high = signed ? Math.max(0, ...bars.map(total)) * 1.08 || (low ? 0 : 1) : max;
  const y = (v: number) => height - ((v - low) / (high - low)) * (height - 8);
  const steps = signed ? [...axisTicks(-low).slice(1).map((v) => -v).reverse(), ...axisTicks(high)] : axisTicks(max);
  const longest = Math.max(...bars.map((b) => b.label.length), 1);
  const every = Math.max(1, Math.ceil((longest * 6.4 + 10) / slot));
  return (
    <div ref={box}>
      <svg width={width} height={height + 22} viewBox={`0 0 ${width} ${height + 22}`} className="block max-w-full" role="img"
        aria-label={`${label}: ${bars.map((b) => `${b.label} ${b.parts.map((p) => `${p.label ? `${p.label} ` : ""}${format(p.value)}`).join(" + ")}`).join(", ")}`}>
        <defs>
          <pattern id="hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="5" height="5" className="fill-surface-2" /><line x1="0" y1="0" x2="0" y2="5" className="stroke-field" strokeWidth="2" /></pattern>
        </defs>
        {steps.filter((v) => !whole || Number.isInteger(v)).map((v) => (
          <g key={v}>
            <line x1={0} x2={plotW} y1={y(v)} y2={y(v)} className={v === 0 ? "stroke-field" : "stroke-grid"} />
            <text x={plotW + 8} y={y(v) + 4} className="num fill-ink-3 text-[11px]">{format(v)}</text>
          </g>
        ))}
        {bars.map((b, i) => {
          let base = 0;
          return (
            <g key={`${b.label}-${i}`}>
              {b.parts.map((p, j) => {
                if (signed) return <rect key={j} x={i * slot + (slot - w) / 2} width={w} y={Math.min(y(0), y(p.value))} height={Math.max(Math.abs(y(p.value) - y(0)), 1)} rx={2} className={FILL[p.fill === "hatch" ? "neutral" : p.fill ?? "neutral"]}><title>{`${b.label}: ${format(p.value)}`}</title></rect>;
                const from = base;
                base += p.value;
                if (p.value <= 0) return null;
                return (
                  <rect key={j} x={i * slot + (slot - w) / 2} width={w} y={y(base)} height={Math.max(y(from) - y(base) - (from > 0 ? 1 : 0), 1)} rx={b.parts.length === 1 ? 2 : 0}
                    className={p.fill === "hatch" ? undefined : FILL[p.fill ?? "neutral"]} fill={p.fill === "hatch" ? "url(#hatch)" : undefined}>
                    <title>{b.title ?? `${b.label}: ${p.label ? `${p.label} ` : ""}${format(p.value)}`}</title>
                  </rect>
                );
              })}
              {(bars.length - 1 - i) % every === 0 && <text x={i * slot + slot / 2} y={height + 16} textAnchor="middle" className="fill-ink-3 text-[11px]">{b.label}</text>}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

/** A horizontal share of a whole, with its own denominator in words (the research pipeline). */
export function ShareRow({ label, share, value, note, locked = false }: { label: string; share: number; value: string; note: string; locked?: boolean }) {
  return (
    <div className="grid grid-cols-[110px_minmax(0,1fr)] items-center gap-x-3 gap-y-1 text-[13px] lg:grid-cols-[180px_minmax(0,1fr)_200px]">
      <span className="text-ink">{label}</span>
      <span className="h-6 overflow-hidden rounded-md bg-surface-2">
        {locked ? <span className="block h-full bg-[repeating-linear-gradient(135deg,var(--surface-2)_0_4px,var(--line)_4px_8px)]" />
          : share > 0 && <span className="block h-full rounded-md bg-ink-3" style={{ width: `${Math.max(Math.min(share, 1) * 100, 1)}%` }} />}
      </span>
      <span className="col-start-2 text-xs text-ink-3 lg:col-start-3"><b className="num text-[13px] text-ink">{value}</b> {note}</span>
    </div>
  );
}

// What the sections of the Controls page share about recorded AI-signal PAPER outcomes: the period, the columns in R, and the label of a small sample.
import type { ReactNode } from "react";
import type { DiagOutcome } from "../api/types";
import { DASH, formatPercent, formatSigned } from "../lib/format";
import { useT } from "../lib/i18n";
import { Pick } from "./controlSections";
import { Badge } from "./ui";

const WINDOWS = [["", "All recorded"], ["90", "Last 90 days"], ["30", "Last 30 days"], ["7", "Last 7 days"]] as const;

export const inR = (value: number | null | undefined) => (value === null || value === undefined ? DASH : `${formatSigned(value, 2)} R`);
export const pct = (value: number | null | undefined) => formatPercent(value, 1);

export function since(days: string): string | undefined {
  return days ? new Date(Date.now() - Number(days) * 86_400_000).toISOString().slice(0, 10) : undefined;
}

/** One choice for every section that reads the PAPER outcomes: they share the read, so they show the same period. */
export interface PeriodChoice { days: string; setDays: (days: string) => void }
export function PeriodPick({ days, setDays }: PeriodChoice) {
  return <Pick label="Period" value={days} onChange={setDays} options={WINDOWS} />;
}

export function SampleBadge({ ok }: { ok: boolean }) {
  const t = useT();
  return ok ? null : <Badge tone="warn" title={t("Fewer than 30 decided trades: the rate is not yet meaningful.")}>{t("Small sample")}</Badge>;
}

export function outcomeColumns<T extends DiagOutcome>(first: { key: string; header: string; cell: (row: T) => ReactNode }) {
  return [
    first,
    { key: "trades", header: "Trades", align: "right" as const, cell: (row: T) => row.trades },
    { key: "win_rate", header: "Win rate", align: "right" as const, cell: (row: T) => pct(row.win_rate) },
    { key: "avg_r", header: "Average R", align: "right" as const, cell: (row: T) => inR(row.avg_r) },
    { key: "total_r", header: "Total R", align: "right" as const, cell: (row: T) => inR(row.total_r) },
  ];
}

export function Nothing({ text }: { text: string }) {
  const t = useT();
  return <div className="p-4 text-sm text-ink-3">{t(text)}</div>;
}

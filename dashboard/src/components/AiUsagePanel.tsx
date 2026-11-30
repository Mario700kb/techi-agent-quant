import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { aiConfig, api } from "../api/client";
import type { BudgetLevel } from "../api/types";
import { useT } from "../lib/i18n";
import { DASH, formatMoney, formatNumber, formatPercent } from "../lib/format";
import type { Tone } from "../lib/status";
import { Badge, Button, Card, DataTable, Grid, LimitGauge, Notice, Stat, Timestamp } from "./ui";

// A7: AI cost & usage from provider telemetry, advisory budget warnings (never enforced, never read by the
// scheduler), and the status of the recorded decision snapshots and of the Learning Engine gate.
const LEVEL: Record<BudgetLevel, { label: string; tone: Tone }> = {
  unset: { label: "No budget set", tone: "neutral" },
  ok: { label: "Within budget", tone: "ok" },
  warn: { label: "Near budget", tone: "warn" },
  over: { label: "Over budget", tone: "bad" },
};

export function AiUsagePanel() {
  const t = useT();
  const qc = useQueryClient();
  const usage = useQuery({ queryKey: ["ai-usage"], queryFn: api.aiUsage });
  const snapshots = useQuery({ queryKey: ["ai-snapshots"], queryFn: api.aiSnapshots });
  const gate = useQuery({ queryKey: ["ai-learning-gate"], queryFn: api.aiLearningGate });
  const [daily, setDaily] = useState("");
  const [monthly, setMonthly] = useState("");
  const save = useMutation({
    mutationFn: () => aiConfig.updateAiBudget({ daily_usd: daily ? Number(daily) : null, monthly_usd: monthly ? Number(monthly) : null, warn_at: 0.8 }),
    onSuccess: (data) => qc.setQueryData(["ai-usage"], data),
  });
  const u = usage.data;
  const s = snapshots.data;
  return (
    <>
      <section aria-label={t("AI cost and usage")}>
        <Card title="AI cost and usage" subtitle={u ? <>{t("Provider telemetry of real calls")} · <Timestamp iso={u.generated_at} /></> : undefined} padded={false}>
          {!u ? (
            <p className="p-4 text-sm text-ink-3">{t("Loading")}</p>
          ) : (
            <>
              <div className="grid gap-4 border-b border-line p-3 sm:grid-cols-3 lg:grid-cols-6 sm:p-4">
                <Stat label="Today" value={formatMoney(u.today.usd)} hint={t("{n} calls", { n: u.today.calls })} />
                <Stat label="Month to date" value={formatMoney(u.month.usd)} hint={t("{n} analyses", { n: u.month.analyses })} />
                <Stat label="Projected month" value={formatMoney(u.month.projected_usd)} hint={t("7-day rate: {v}", { v: formatMoney(u.month.projected_usd_7d_rate) })} />
                <Stat label="Cost per analysis" value={formatMoney(u.month.cost_per_analysis)} />
                <Stat label="Cost per actionable signal" value={formatMoney(u.month.cost_per_actionable_signal)} />
                <Stat label="Cost per PAPER trade" value={formatMoney(u.month.cost_per_paper_trade)} />
              </div>
              <div className="grid gap-4 border-b border-line p-3 sm:grid-cols-2 sm:p-4">
                <div className="space-y-3">
                  <LimitGauge label="Daily budget" used={u.budget.daily_usd ? u.budget.daily.used / u.budget.daily_usd : null} limitLabel={u.budget.daily_usd ? formatMoney(u.budget.daily_usd) : "No budget set"} />
                  <LimitGauge label="Monthly budget" used={u.budget.monthly_usd ? u.budget.monthly.used / u.budget.monthly_usd : null} limitLabel={u.budget.monthly_usd ? formatMoney(u.budget.monthly_usd) : "No budget set"} />
                  <div className="flex flex-wrap gap-2">
                    <Badge tone={LEVEL[u.budget.daily.level].tone}>{t("Today")}: {t(LEVEL[u.budget.daily.level].label)}</Badge>
                    <Badge tone={LEVEL[u.budget.monthly.projected_level].tone}>{t("Projected month")}: {t(LEVEL[u.budget.monthly.projected_level].label)}</Badge>
                  </div>
                </div>
                <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
                  <Notice tone="info" title="Warnings only">{t("Budgets never hold, skip or change a scheduled or manual analysis.")}</Notice>
                  <div className="flex flex-wrap items-end gap-2">
                    <label className="text-xs text-ink-3">{t("Daily budget (USD)")}<input aria-label={t("Daily budget (USD)")} inputMode="decimal" className="mt-1 block w-28 rounded-md border border-line bg-surface px-2 py-1 text-sm" value={daily} onChange={(e) => setDaily(e.target.value)} placeholder={u.budget.daily_usd?.toString() ?? DASH} /></label>
                    <label className="text-xs text-ink-3">{t("Monthly budget (USD)")}<input aria-label={t("Monthly budget (USD)")} inputMode="decimal" className="mt-1 block w-28 rounded-md border border-line bg-surface px-2 py-1 text-sm" value={monthly} onChange={(e) => setMonthly(e.target.value)} placeholder={u.budget.monthly_usd?.toString() ?? DASH} /></label>
                    <Button type="submit" disabled={save.isPending}>{t("Save warnings")}</Button>
                  </div>
                </form>
              </div>
              <DataTable
                rows={[...u.by_day].reverse().filter((d) => d.calls > 0).slice(0, 14)}
                rowKey={(d) => d.day}
                dense
                empty={<div className="p-4 text-sm text-ink-3">{t("No real analysis run in this period.")}</div>}
                columns={[
                  { key: "day", header: "Day", cell: (d) => d.day },
                  { key: "calls", header: "Calls", align: "right", cell: (d) => d.calls },
                  { key: "in", header: "Input tokens", align: "right", cell: (d) => formatNumber(d.input_tokens, 0) },
                  { key: "out", header: "Output tokens", align: "right", cell: (d) => formatNumber(d.output_tokens, 0) },
                  { key: "reason", header: "Reasoning tokens", align: "right", cell: (d) => (d.reasoning_reported ? formatNumber(d.reasoning_tokens, 0) : t("not reported")) },
                  { key: "cached", header: "Cached input", align: "right", cell: (d) => (d.cached_reported ? formatNumber(d.cached_tokens, 0) : t("not reported")) },
                  { key: "usd", header: "Cost", align: "right", cell: (d) => formatMoney(d.usd) },
                ]}
              />
            </>
          )}
        </Card>
      </section>

      <section aria-label={t("Snapshot evidence")}>
        <Card title="Snapshot evidence" subtitle="Recorded decision inputs: coverage, integrity, retention, replay and the Learning Engine gate.">
          {!s ? (
            <p className="text-sm text-ink-3">{t("Loading")}</p>
          ) : (
            <Grid className="grid-cols-2 sm:grid-cols-3 lg:grid-cols-6">
              <Stat label="Coverage" value={formatPercent(s.coverage.coverage, 0)} hint={`${s.coverage.with_snapshot} / ${s.coverage.runs}`} />
              <Stat label="Integrity verified" value={s.integrity.verified ?? 0} hint={t("mismatch: {n}", { n: s.integrity.mismatch ?? 0 })} />
              <Stat label="Retention" value={formatNumber((s.retention.body_bytes ?? 0) / 1024, 0) + " KB"} hint={t("kept with each run; never pruned")} />
              <Stat label="Replay reproduces the record" value={s.replay.integrity.v1_live_reproduces_recorded === null ? DASH : formatPercent(s.replay.integrity.v1_live_reproduces_recorded, 0)} />
              <Stat label="Learning eligible" value={gate.data ? `${gate.data.accepted} / ${gate.data.records_in}` : DASH} hint={t("protected window: monitoring only")} />
              <Stat label="Request format" value={Object.keys(s.request_formats).join(", ") || DASH} />
            </Grid>
          )}
        </Card>
      </section>
    </>
  );
}

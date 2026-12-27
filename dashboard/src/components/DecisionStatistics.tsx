import { useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { api } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { DecisionFigures, DecisionInterval, DecisionPeriod, DecisionSubject } from "../api/types";
import { DASH, formatMoney, formatNumber, formatPercent, formatSigned } from "../lib/format";
import { useT } from "../lib/i18n";
import { Card, DataTable, Notice, QueryView, Timestamp } from "./ui";

const PERIODS: Array<{ key: DecisionPeriod; label: string }> = [
  { key: "day", label: "Today's session" }, { key: "week", label: "This week" }, { key: "month", label: "This month" }, { key: "all", label: "All recorded" },
];

/** A share or a mean with the range it can honestly claim; a dash for the range while there are too few sessions. */
function Range({ value, unit }: { value: DecisionInterval; unit: "share" | "r" }) {
  const t = useT();
  const show = (v: number | null) => (v === null ? DASH : unit === "share" ? formatPercent(v, 0) : formatSigned(v, 2));
  if (value.n === 0) return <>{DASH}</>;
  return (
    <span title={t("{n} cases in {s} sessions", { n: value.n, s: value.sessions })}>
      {show(value.estimate)}{unit === "r" && " R"}
      <span className="block text-xs text-ink-3">{value.ci_low === null ? t(value.sessions < 5 ? "too few sessions" : "the same in every session") : `${show(value.ci_low)} … ${show(value.ci_high)}`}</span>
    </span>
  );
}

function columns<T extends DecisionFigures>() {
  return [
    { key: "answers", header: "Valid answers", align: "right" as const, cell: (x: T) => `${x.answers} / ${x.asked}` },
    { key: "mix", header: "BUY / SELL / HOLD", align: "right" as const, cell: (x: T) => `${x.buy} / ${x.sell} / ${x.hold}` },
    { key: "calls", header: "Share of BUY or SELL", align: "right" as const, cell: (x: T) => <Range value={x.call_share} unit="share" /> },
    { key: "trades", header: "PAPER trades it voted for", align: "right" as const, cell: (x: T) => x.paper_trades },
    { key: "r", header: "Average R (fused decision only)", align: "right" as const, cell: (x: T) => (x.paper_r ? <Range value={x.paper_r} unit="r" /> : DASH) },
    { key: "conf", header: "Average confidence", align: "right" as const, cell: (x: T) => formatNumber(x.avg_confidence, 2) },
    { key: "cost", header: "Estimated cost", align: "right" as const, cell: (x: T) => formatMoney(x.cost_usd) },
  ];
}

/** What each agent and each of its versions did, for the session, the week, the month and all time. Nothing is frozen for it. */
export function DecisionStatistics() {
  const t = useT();
  const refresh = useRefresh();
  const [period, setPeriod] = useState<DecisionPeriod>("week");
  const query = useQuery({ queryKey: ["decision-statistics"], queryFn: api.decisionStatistics, refetchInterval: Math.max(refresh || 0, 300_000) });
  const name = (s: DecisionSubject) => (s.subject === "fusion" ? t("Fused decision") : s.subject);
  return (
    <QueryView query={query}>
      {(view) => {
        const subjects = view.periods[period].subjects;
        const versions = subjects.flatMap((s) => s.versions.map((v) => ({ ...v, id: `${s.subject}:${v.first}`, name: name(s) })));
        const history = period === "all" ? [] : view.history[period];
        const seen = [...new Set(history.flatMap((h) => h.subjects.map((s) => s.subject)))].sort((a, b) => Number(a === "fusion") - Number(b === "fusion") || a.localeCompare(b));
        return (
          <div className="space-y-4">
            <Notice tone="info" title="Measured all the time: a changed model, prompt or fusion rule starts a new version by itself">
              {t("Ranges are 95 % and count one session as one observation. A PAPER trade has one result, whoever voted for it: it says nothing about how good one agent is, so only the fused decision shows R. Where the price went after a call is not shown: it needs the decision OD-07.")}
            </Notice>
            <div role="group" aria-label={t("Statistics period")} className="flex flex-wrap gap-2">
              {PERIODS.map((p) => (
                <button key={p.key} type="button" aria-pressed={p.key === period} onClick={() => setPeriod(p.key)}
                  className={`min-h-10 rounded-md border border-line px-3 text-sm ${p.key === period ? "bg-surface-2 font-medium text-ink" : "text-ink-2"}`}>{t(p.label)}</button>
              ))}
            </div>
            <section aria-label={t("Decisions by agent")}>
              <Card title="Decisions by agent" subtitle="Gold analyses, scheduled and started by hand." padded={false}>
                <DataTable rows={subjects} rowKey={(s) => s.subject} empty={<div className="p-4 text-sm text-ink-3">{t("No real analysis run in this period.")}</div>}
                  columns={[{ key: "agent", header: "Agent", cell: (s) => <span className="font-medium text-ink">{name(s)}</span> }, ...columns<DecisionSubject>(),
                    { key: "versions", header: "Versions", align: "right" as const, cell: (s) => s.versions_seen }]} />
              </Card>
            </section>
            {versions.length > 0 && (
              <section aria-label={t("Decisions by version")}>
                <Card title="Decisions by version" subtitle="Two versions met different markets: their difference is no test of the change." padded={false}>
                  <DataTable rows={versions} rowKey={(v) => v.id}
                    columns={[{ key: "agent", header: "Agent", cell: (v) => <span className="font-medium text-ink">{v.name}</span> },
                      { key: "version", header: "Version", wrap: true, cell: (v) => (
                        <span className="font-mono text-xs">{(v.fusion ? [v.fusion, v.epoch, v.request] : [v.model, v.prompt, v.request]).filter(Boolean).map((x, i) => <Fragment key={i}>{i > 0 && " · "}{x}</Fragment>)}</span>) },
                      { key: "from", header: "From", cell: (v) => <Timestamp iso={v.first} relative={false} /> },
                      ...columns<(typeof versions)[number]>()]} />
                </Card>
              </section>
            )}
            {history.length > 0 && (
              <section aria-label={t("Earlier periods")}>
                <Card title="Earlier periods" subtitle="Calls (BUY or SELL) of all valid answers. The total R of the PAPER trades belongs to the fused decision." padded={false}>
                  <DataTable rows={history} rowKey={(h) => h.from}
                    columns={[{ key: "from", header: "From", cell: (h) => h.from },
                      ...seen.map((s) => ({ key: s, header: s === "fusion" ? "Fused decision" : s, align: "right" as const, cell: (h: (typeof history)[number]) => {
                        const x = h.subjects.find((y) => y.subject === s);
                        return x ? <>{x.calls} / {x.answers}{x.total_r !== null && x.trades > 0 && <span className="block text-xs text-ink-3">{formatSigned(x.total_r, 2)} R</span>}</> : DASH;
                      } }))]} />
                </Card>
              </section>
            )}
          </div>
        );
      }}
    </QueryView>
  );
}

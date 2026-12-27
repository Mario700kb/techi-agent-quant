// Controls, section C: what each agent and each of its versions answered, and how reliably. No price and no cost: they have their own places.
import { useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import { oneByOne, useAiDiagnostics } from "../api/hooks";
import type { DecisionFigures, DecisionInterval, DecisionPeriod, DecisionSubject } from "../api/types";
import { DASH, formatLatency, formatNumber, formatPercent, formatSigned } from "../lib/format";
import { AGENT_HOLD_REASONS } from "../lib/holdReasons";
import { T, useT } from "../lib/i18n";
import { Nothing, pct } from "./diagnosticsShared";
import { TechDetails } from "./kit";
import { Seg } from "./kitV31";
import { Card, DataTable, Notice, QueryView, Timestamp } from "./ui";

const PERIODS = [["day", "Today's session"], ["week", "This week"], ["month", "This month"], ["all", "All recorded"]] as const satisfies ReadonlyArray<readonly [DecisionPeriod, string]>;
const NO_RUN = "No real analysis run in this period.";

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

function useColumns() {
  const t = useT();
  // an agent every run was made without has no answer to describe: dashes, and its availability says why
  return <X extends DecisionFigures>() => [
    { key: "answers", header: "Valid answers", align: "right" as const, cell: (x: X) => <span title={t("Of the answers received, how many passed the checks")}>{x.asked > 0 ? `${x.answers} / ${x.asked}` : DASH}{typeof x.validity_rate === "number" && <span className="block text-xs text-ink-3">{pct(x.validity_rate)}</span>}</span> },
    { key: "available", header: "Answered", align: "right" as const, cell: (x: X) => (
      <span title={typeof x.left_out === "number" ? t("Runs the provider answered, of all runs that wanted this agent ({n} made without it)", { n: x.left_out }) : undefined}>{pct(x.availability_rate)}
        {x.asked === 0 && (x.left_out ?? 0) > 0 ? <span className="block text-xs text-amber-700 dark:text-amber-300">{t("unavailable: left out of {n} runs", { n: x.left_out! })}</span> : typeof x.failed === "number" && <span className="block text-xs text-ink-3">{t("{n} failed", { n: x.failed })}</span>}</span>) },
    { key: "mix", header: "BUY / SELL / HOLD", align: "right" as const, cell: (x: X) => (x.asked > 0 ? `${x.buy} / ${x.sell} / ${x.hold}` : DASH) },
    { key: "calls", header: "Share of BUY or SELL", align: "right" as const, cell: (x: X) => <Range value={x.call_share} unit="share" /> },
    { key: "conf", header: "Average confidence", align: "right" as const, cell: (x: X) => formatNumber(x.avg_confidence, 2) },
    { key: "lat", header: "Latency P50 / P95", align: "right" as const, cell: (x: X) => (typeof x.latency_p50_ms === "number" ? `${formatLatency(x.latency_p50_ms)} / ${formatLatency(x.latency_p95_ms)}` : DASH) },
    { key: "trades", header: "PAPER trades it voted for", align: "right" as const, cell: (x: X) => (x.asked > 0 ? x.paper_trades : DASH) },
    { key: "r", header: "Average R (fused decision only)", align: "right" as const, cell: (x: X) => (x.paper_r ? <Range value={x.paper_r} unit="r" /> : DASH) },
  ];
}

/** For the session, the week, the month and all time. Nothing is frozen for it. */
export function DecisionStatistics() {
  const t = useT();
  const columns = useColumns();
  const [period, setPeriod] = useState<DecisionPeriod>("week");
  const query = useQuery({ queryKey: ["decision-statistics"], queryFn: ({ signal }) => oneByOne(api.decisionStatistics, signal), refetchInterval: 300_000 });
  const name = (s: DecisionSubject) => (s.subject === "fusion" ? t("Fused decision") : s.subject);
  return (
    <QueryView query={query}>
      {(view) => {
        const { from, subjects } = view.periods[period];
        const versions = subjects.flatMap((s) => s.versions.map((v) => ({ ...v, id: `${s.subject}:${v.first}`, name: name(s) })));
        const history = period === "all" ? [] : view.history[period];
        const seen = [...new Set(history.flatMap((h) => h.subjects.map((s) => s.subject)))].sort((a, b) => Number(a === "fusion") - Number(b === "fusion") || a.localeCompare(b));
        return (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Seg label="Statistics period" options={PERIODS} value={period} onChange={setPeriod} />
              <Link to="/signals?view=usage" className="text-[13px] text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>Costs are in Usage and cost</T></Link>
            </div>
            <Notice tone="info" title="Measured all the time: a changed model, prompt or fusion rule starts a new version by itself">
              {t("Ranges are 95 % and count one session as one observation. A PAPER trade has one result, whoever voted for it: it says nothing about how good one agent is, so only the fused decision shows R. Where the price went after a call is in Decision Intelligence · OD-07 above.")}
            </Notice>
            <section aria-label={t("Decisions by agent")}>
              <Card title="Decisions by agent" subtitle="Gold analyses, scheduled and started by hand." padded={false}>
                <DataTable rows={subjects} rowKey={(s) => s.subject} empty={<Nothing text={NO_RUN} />}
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
            <TechDetails lazy summary="Agents' own reasons for HOLD"><HoldReasons from={period === "all" ? undefined : from.length === 7 ? `${from}-01` : from} /></TechDetails>
          </div>
        );
      }}
    </QueryView>
  );
}

/** Its own read, of the same record as the sections below: counted from 00:00 UTC of the first day. */
function HoldReasons({ from }: { from: string | undefined }) {
  const t = useT();
  const query = useAiDiagnostics(from);
  return (
    <section aria-label={t("Agents' own reasons for HOLD")}>
      <p className="mb-2 text-xs text-ink-3">{from ? t("Every real analysis run since {date}, 00:00 UTC.", { date: from }) : t("Every real analysis run that is recorded.")}</p>
      <QueryView query={query}>{(view) => (
        <DataTable rows={view.frequency.agents} rowKey={(a) => a.agent_id} empty={<Nothing text={NO_RUN} />}
          columns={[
            { key: "agent", header: "Agent", cell: (a) => <span className="font-medium text-ink">{a.agent_id}</span> },
            { key: "hold", header: "HOLD", align: "right", cell: (a) => a.hold },
            { key: "share", header: "HOLD share", align: "right", cell: (a) => pct(a.hold_share) },
            { key: "why", header: "Agent's reasons for HOLD", wrap: true, cell: (a) => Object.entries(a.hold_reasons ?? {}).map(([reason, n]) => `${t(AGENT_HOLD_REASONS[reason] ?? reason)} ${n}`).join(" · ") || DASH },
          ]} />
      )}</QueryView>
    </section>
  );
}

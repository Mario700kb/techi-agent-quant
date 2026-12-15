// v03.22.0 (U2.3 / U4.3): the research program overview (every evidence stage apart, so a positive backtest is never
// read as a qualified strategy) and the XAUUSD data-governance summary with a chronological exposure timeline.
// Read only: no classification or data access is offered here.
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { DataGovernanceSpan } from "../../api/types";
import { KpiRow, KpiTile } from "../kit";
import { Card, DataTable, Notice, QueryView } from "../ui";
import { T, useT } from "../../lib/i18n";
import { useOperatorActions } from "../../pages/Actions";

export function ProgramOverviewCard() {
  const t = useT();
  const q = useQuery({ queryKey: ["program-summary"], queryFn: api.programSummary, staleTime: 60_000 });
  const actions = useOperatorActions();
  return (
    <Card title="Research program overview" subtitle={t("authoritative ledgers and records")}>
      <QueryView query={q}>{(p) => (
        <div className="space-y-3">
          <KpiRow className="lg:grid-cols-6">
            <KpiTile label="Campaigns" value={p.campaigns.total} hint={Object.entries(p.campaigns.by_status).map(([k, v]) => `${k} ${v}`).join(" · ")} />
            <KpiTile label="Strategy versions" value={p.strategy_versions} />
            <KpiTile label="N_sel (exploratory)" value={p.ledger.n_sel ?? "–"} hint={t("ledger {s}", { s: p.ledger.status ?? "?" })} />
            <KpiTile label="N_raw (executions)" value={p.ledger.n_raw ?? "–"} />
            <KpiTile label="N_conf (confirmatory)" value={p.confirmatory.n_conf} hint={t("alpha left {a}", { a: p.confirmatory.alpha_left.toFixed(4) })} />
            <KpiTile label="Qualified strategies" value={p.qualified_strategies} />
          </KpiRow>
          <KpiRow className="lg:grid-cols-6">
            <KpiTile label="Jobs running / queued" value={`${p.jobs.leased ?? 0} / ${p.jobs.queued ?? 0}`} hint={t("{n} failed in total", { n: p.jobs.failed ?? 0 })} />
            <KpiTile label="Completed campaigns" value={p.campaigns.by_status.completed ?? 0} hint={t("{n} without a qualified candidate", { n: p.failed_hypotheses.campaigns_without_candidate })} />
            <KpiTile label="Failed confirmatory hypotheses" value={p.failed_hypotheses.confirmatory} />
            <KpiTile label="Pending operator actions" value={actions.data?.count ?? "–"} />
            <KpiTile label="FS-1 looks left" value={p.budgets.fs1_looks_left} />
            <KpiTile label="Campaign AI ceiling" value={`${p.budgets.campaign_ai_ceiling_usd} USD`} />
          </KpiRow>
          <DataTable rows={p.stages} rowKey={(s) => s.id} dense columns={[
            { key: "n", header: "#", cell: (s) => p.stages.indexOf(s) + 1, align: "right" },
            { key: "s", header: "Evidence stage", cell: (s) => <code>{s.id}</code> },
            { key: "m", header: "What it means", cell: (s) => s.meaning, wrap: true },
          ]} />
          <Notice tone="warn" title="A positive backtest is not a qualified strategy"><T>{p.notice}</T></Notice>
        </div>
      )}</QueryView>
    </Card>
  );
}

const CLASS_COLOR: Record<string, string> = { D: "#257de0", C: "#f47230", V: "#8e5bd6", H: "#6b7280", E: "#0f9f7a", U: "#b0b0aa" };
const CLASS_NAME: Record<string, string> = {
  D: "development", C: "previously exposed", V: "independent validation", H: "protected hold-out", E: "confirmatory span E", U: "embargo",
};

function Timeline({ spans }: { spans: DataGovernanceSpan[] }) {
  const t = useT();
  const from = Date.UTC(2010, 0, 1), to = Date.UTC(2027, 6, 1);
  const x = (iso: string | null) => 190 + ((Math.min(Date.parse(iso ?? new Date(to).toISOString()), to) - from) / (to - from)) * 590;
  const years = Array.from({ length: 18 }, (_, i) => 2010 + i);
  const h = 24 * spans.length + 30;
  return (
    <svg viewBox={`0 0 800 ${h}`} className="w-full" role="img" aria-label={t("XAUUSD data spans by class over time")}>
      {years.map((y) => (
        <g key={y}>
          <line x1={x(`${y}-01-01T00:00:00Z`)} x2={x(`${y}-01-01T00:00:00Z`)} y1={4} y2={h - 18} stroke="currentColor" strokeOpacity={0.12} />
          {y % 2 === 0 && <text x={x(`${y}-01-01T00:00:00Z`)} y={h - 4} fontSize={10} textAnchor="middle" fill="currentColor" fillOpacity={0.6}>{y}</text>}
        </g>
      ))}
      {spans.map((s, i) => (
        <g key={s.id}>
          <text x={184} y={22 + i * 24} fontSize={11} textAnchor="end" fill="currentColor">{`${s.class} · ${t(CLASS_NAME[s.class] ?? s.label)}`}</text>
          <rect x={x(s.start)} y={10 + i * 24} width={Math.max(3, x(s.end) - x(s.start))} height={16} rx={4}
            fill={CLASS_COLOR[s.class] ?? "#999"} fillOpacity={s.status === "consumed" || s.status === "burned" ? 0.45 : 0.9}>
            <title>{`${s.id}: ${s.start.slice(0, 10)} … ${(s.end ?? "open").slice(0, 10)} · ${s.status} · ${s.provider}`}</title>
          </rect>
        </g>
      ))}
    </svg>
  );
}

export function DataGovernanceCard() {
  const t = useT();
  const q = useQuery({ queryKey: ["data-governance"], queryFn: api.dataGovernance, staleTime: 60_000 });
  return (
    <Card title="XAUUSD data governance and exposure" subtitle={t("span registers (read only)")}>
      <QueryView query={q}>{(g) => (
        <div className="space-y-3">
          <Timeline spans={g.spans} />
          <p className="text-xs text-ink-3"><T>Faded bars are consumed or previously exposed periods. Hover a bar for its details.</T></p>
          <DataTable rows={g.spans} rowKey={(s) => s.id} dense columns={[
            { key: "c", header: "Class", cell: (s) => <code>{s.class}</code> },
            { key: "i", header: "Span", cell: (s) => s.id, wrap: true },
            { key: "r", header: "Coverage", cell: (s) => `${s.start.slice(0, 10)} … ${(s.end ?? t("open")).slice(0, 10)}` },
            { key: "p", header: "Provider", cell: (s) => s.provider },
            { key: "e", header: "Exposure", cell: (s) => s.exposure },
            { key: "u", header: "Permitted use", cell: (s) => s.permitted_use ?? "–", wrap: true },
          ]} />
          <Notice tone="info" title="Is there an independent confirmatory period left?"><T>{g.remaining_confirmatory}</T></Notice>
          <p className="text-xs text-ink-3"><T>{g.notice}</T></p>
        </div>
      )}</QueryView>
    </Card>
  );
}

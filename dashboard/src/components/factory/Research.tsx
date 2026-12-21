// Strategy Factory research dashboard (v03.4, Phase B). Every value comes from GET /factory/research
// (recorded rows) or the existing /overview (broker, execution locks); nothing is invented, and an
// absent value is shown as such. Readiness, backtest outcome and trading eligibility stay three
// separate statuses. Research only: no control on this page starts a backtest, PAPER or an order.
import { useOverview } from "../../api/hooks";
import type {
  ResearchArtifact,
  ResearchBacktest,
  ResearchCampaign,
  ResearchCandidate,
  ResearchGateRow,
  ResearchOverview,
  ResearchVersionStatus,
} from "../../api/types";
import type { ReactNode } from "react";
import { DASH } from "../../lib/format";
import { T, useT } from "../../lib/i18n";
import { LineChart } from "../LineChart";
import { Badge, Card, cx, DataTable, EmptyState, Grid, LimitGauge, Notice, Stat, Timeline } from "../ui";

const GATES: Array<[keyof ResearchGateRow["gates"], string]> = [
  ["G1_expectancy", "G1 expectancy > 0"],
  ["G2_benchmark", "G2 > benchmark p95"],
  ["G3_drawdown", "G3 max DD ≤ 10 %"],
  ["G4_dsr", "G4 DSR ≥ 0.95"],
  ["G5_trades", "G5 ≥ 100 trades"],
];

export function num(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  // a tiny probability is shown as it is (1.9e-7), never rounded to a misleading 0.000000
  if (value !== 0 && Math.abs(value) < 10 ** -digits) return value.toExponential(1);
  return value.toFixed(digits);
}

/** The corrected DSR is stored to 12 decimals: an exact 0 means "below 1e-12", never zero. */
function dsrText(value: number | null | undefined): string {
  return value === 0 ? "<1e-12" : dsrNum(value);
}

/** F-06: one format in a DSR column: an exponent below 1e-3 (never a rounded 0.000001), else 6 decimals. */
export function dsrNum(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  if (value === 0) return "<1e-12";
  return Math.abs(value) < 1e-3 ? value.toExponential(2) : value.toFixed(6);
}

export function short(hash: string | null | undefined): string {
  return hash ? `${hash.slice(0, 12)}…` : DASH;
}

/** The three statuses, never merged into one. */
export function StatusTriple({ v }: { v: ResearchVersionStatus }) {
  const t = useT();
  return (
    <div className="flex flex-wrap gap-1.5">
      <Badge tone={v.readiness.label === "BACKTEST READY" ? "info" : "neutral"} title={t("Research readiness: evidence complete for a backtest")}>
        {v.readiness.label}
      </Badge>
      <Badge tone={v.outcome.label === "PASS" ? "ok" : v.outcome.label === "FAIL" ? "bad" : "neutral"} title={t("Outcome of the latest recorded backtest")}>
        {v.outcome.label}
      </Badge>
      <Badge tone="neutral" title={v.eligibility.reason}>{v.eligibility.label}</Badge>
    </div>
  );
}

export function Kpis({ data }: { data: ResearchOverview }) {
  const accepted = data.candidates.filter((c) => c.status === "accepted").length;
  const refused = data.candidates.filter((c) => c.status === "refused").length;
  const spent = data.campaigns.reduce((sum, c) => sum + c.budget.usd_spent, 0);
  // v03.5.0: N is the program FAMILY's count, the same for every member program: counted once per family
  // (the per-program sum showed 3 x 270 = 810 in production)
  const perFamily = new Map<string, number>();
  for (const a of data.accounting) perFamily.set(a.family ?? a.program, Math.max(perFamily.get(a.family ?? a.program) ?? 0, a.backtest_runs));
  const runs = data.counters?.dsr_n ?? [...perFamily.values()].reduce((sum, n) => sum + n, 0);
  const campaignCount = data.counters?.campaigns ?? data.campaigns.length;
  const passing = data.backtests.filter((b) => b.verdict === "PASS").length;
  const generated = data.versions.filter((v) => v.source === "generated").length;
  // eligibility is the recorded status (GET /factory/research), never inferred from a verdict
  const qualified = data.versions.filter((v) => v.eligibility.eligible).length;
  const t = useT();
  const tiles: Array<[string, ReactNode, string]> = [
    ["Strategy versions", data.versions.length, t("{n} AI-generated, immutable", { n: generated })],
    // v03.4.6 (review MEDIUM-1): promotion eligibility, not a campaign's "QUALIFIED CANDIDATES" result;
    // it needs the hold-out and forward PAPER, which no version has yet
    ["Eligible for promotion", qualified,
      qualified ? t("of {n} versions", { n: data.versions.length }) : "none: needs hold-out and forward PAPER"],
    ["Backtest trials", data.backtests.length, t("{n} passing", { n: passing })],
    ["Configurations counted (N)", runs, "program family, counted once, failures included"],
    ["Research campaigns", campaignCount, campaignCount ? data.campaigns.map((c) => c.name).join(", ") : "none yet"],
    ["Qualified (campaign PASS)", data.counters?.qualified ?? 0, data.counters ? t("{n} failed · {a} archived", { n: data.counters.failed, a: data.counters.archived }) : "lifecycle: qualification passed or later"],
    ["AI candidates", `${accepted} / ${refused}`, "accepted / refused"],
    ["AI generation spend", `${spent.toFixed(4)} USD`, "recorded per call"],
  ];
  return (
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-line bg-line sm:grid-cols-4 xl:grid-cols-8" aria-label={t("Research totals")}>
      {tiles.map(([label, value, hint]) => (
        <div key={label} className="bg-surface px-3 py-2.5"><Stat label={label} value={value} hint={hint} tone="neutral" /></div>
      ))}
    </div>
  );
}

function inStates(data: ResearchOverview, states: string[]): number {
  return data.versions.filter((v) => v.lifecycle && states.includes(v.lifecycle)).length;
}

export function Pipeline({ data }: { data: ResearchOverview }) {
  const t = useT();
  const generated = data.candidates.length;
  const stages: Array<{ name: string; count: number | null; note: string }> = [
    { name: "AI research", count: data.campaigns.length, note: "campaigns pre-registered" },
    { name: "Generation", count: generated, note: "candidates proposed" },
    { name: "Registry", count: data.versions.filter((v) => v.source === "generated").length, note: "AI versions registered" },
    { name: "Backtest", count: data.backtests.length, note: "trials recorded" },
    // v03.5.0: lifecycle states (GET /factory/research ``versions[].lifecycle``), each a recorded transition
    { name: "Validation", count: inStates(data, ["holdout_pending", "holdout_validated"]), note: "one-time hold-out pending or validated" },
    { name: "PAPER", count: inStates(data, ["qualified_paper_eligible", "paper_active", "paper_paused", "paper_completed"]), note: "Qualified PAPER (8 weeks, 100 trades)" },
    { name: "Approval", count: inStates(data, ["demo_eligible"]), note: "DEMO eligible (operator transition)" },
  ];
  return (
    <Card title="Research pipeline" subtitle="Each stage counts recorded rows only">
      <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7" aria-label={t("Research pipeline")}>
        {stages.map((s, i) => (
          <li key={s.name} className={cx("rounded-lg border border-line bg-surface-2 px-2.5 py-2", s.count === null && "opacity-60")}>
            <div className="text-[11px] font-medium uppercase tracking-wide text-ink-3">{i + 1}. {t(s.name)}</div>
            <div className="num text-lg font-semibold text-ink">{s.count === null ? DASH : s.count}</div>
            <div className="text-[11px] text-ink-3">{t(s.note)}</div>
          </li>
        ))}
      </ol>
    </Card>
  );
}

export function VersionStatuses({ versions, selected, onSelect }: { versions: ResearchVersionStatus[]; selected?: string | null; onSelect?: (id: string) => void }) {
  return (
    <Card title="Strategy status" subtitle="Readiness, backtest outcome and trading eligibility are separate · select a row for its detail">
      <DataTable rows={versions} rowKey={(v) => v.version_id} dense onRowClick={onSelect ? (v) => onSelect(v.version_id) : undefined}
        empty={<EmptyState compact title="No strategy version recorded" />} columns={[
        { key: "id", header: "Strategy", cell: (v) => <span className={cx("font-medium", v.version_id === selected && "text-ink underline decoration-field underline-offset-2 hover:decoration-ink")} aria-current={v.version_id === selected ? "true" : undefined}>{v.strategy_id} v{v.version}</span> },
        { key: "src", header: "Source", cell: (v) => v.source },
        { key: "tf", header: "Market", hideBelow: "md", cell: (v) => <span className="text-xs">{v.instrument && v.timeframe ? `${v.instrument} · ${v.timeframe}` : DASH}</span> },
        { key: "st", header: "Readiness / outcome / eligibility", cell: (v) => <StatusTriple v={v} />, wrap: true },
        { key: "why", header: "Eligibility reason", cell: (v) => <span className="text-xs text-ink-3">{v.eligibility.reason}</span>, wrap: true },
      ]} />
    </Card>
  );
}

export function GateMatrix({ bt }: { bt: ResearchBacktest }) {
  const t = useT();
  return (
    <Card title={t("G1–G5 acceptance matrix · {strategy} v{version}", { strategy: bt.strategy_id ?? "", version: bt.version ?? "" })}
      subtitle={t("Trial row {row} · {verdict} · corrected DSR N = {n}, max over all configurations {max}", { row: bt.row, verdict: bt.verdict, n: bt.corrected_dsr_n ?? DASH, max: dsrNum(bt.corrected_dsr_max) })}>
      <div className="max-w-full overflow-x-auto" role="region" aria-label={t("Acceptance matrix")} tabIndex={0}>
        <table className="w-full border-collapse text-xs">
          <thead>
            <tr className="text-left text-ink-3">
              <th className="px-2 py-1.5 font-medium"><T>Gate run</T></th>
              {GATES.map(([, label]) => <th key={label} className="px-2 py-1.5 font-medium">{t(label)}</th>)}
              <th className="px-2 py-1.5 font-medium"><T>Run@verdict</T></th>
            </tr>
          </thead>
          <tbody>
            {bt.gate_matrix.map((r) => (
              <tr key={`${r.scenario}-${r.slippage}`} className="border-t border-line">
                <td className="px-2 py-1.5 font-medium text-ink">{r.scenario} / s={r.slippage.toFixed(2)}</td>
                {GATES.map(([key]) => {
                  const v = r.values;
                  const detail = key === "G1_expectancy" ? num(v.expectancy, 3) : key === "G2_benchmark" ? `${num(v.net)} vs ${num(v.benchmark_p95)}`
                    : key === "G3_drawdown" ? `${num((v.max_drawdown ?? NaN) * 100)} %` : key === "G4_dsr" ? dsrText(v.dsr_corrected ?? v.dsr_recorded)
                    : String(v.trades ?? DASH);
                  return (
                    <td key={key} className="px-2 py-1.5">
                      <span className={cx("num font-semibold", r.gates[key] ? "text-teal-400" : "text-rose-400")}>{r.gates[key] ? "PASS" : "FAIL"}</span>
                      <span className="num ml-1 text-ink-3">{detail}</span>
                    </td>
                  );
                })}
                <td className="px-2 py-1.5 font-semibold">{r.verdict}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function MonthlyBars({ months, label }: { months: Array<[string, number, "in" | "out"]>; label: string }) {
  const t = useT();
  if (months.length === 0) return <EmptyState title="No monthly results recorded" compact />;
  const width = 640, height = 160, pad = 28;
  const max = Math.max(...months.map(([, v]) => Math.abs(v)), 1);
  const bw = (width - 2 * pad) / months.length;
  const zero = height / 2;
  const split = months.findIndex(([, , seg]) => seg === "out");
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="h-40 w-full" role="img" aria-label={t(label)}>
      <line x1={pad} x2={width - pad} y1={zero} y2={zero} className="stroke-line" />
      {months.map(([m, v, seg], i) => {
        const h = (Math.abs(v) / max) * (zero - 10);
        return (
          <rect key={`${m}-${seg}`} x={pad + i * bw + 1} width={Math.max(bw - 2, 1)} y={v >= 0 ? zero - h : zero} height={h}
            className={cx(seg === "in" ? (v >= 0 ? "fill-ink" : "fill-rose-300/45") : (v >= 0 ? "fill-teal-400/90" : "fill-rose-500/80"))}>
            <title>{`${m} (${t(seg === "in" ? "in-sample" : "out-of-sample")}): ${v.toFixed(2)} USD`}</title>
          </rect>
        );
      })}
      {split > 0 && (
        // v03.4.6 review F-02: the out-of-sample (gate-judged) months are marked apart from the in-sample ones
        <g aria-label={t("in-sample | out-of-sample boundary")}>
          <line x1={pad + split * bw} x2={pad + split * bw} y1={4} y2={height - 16} className="stroke-ink-3" strokeDasharray="3 3" />
          <text x={pad + split * bw - 4} y={12} textAnchor="end" className="fill-ink-3 text-[10px]"><T>in-sample</T></text>
          <text x={pad + split * bw + 4} y={12} className="fill-ink-3 text-[10px]"><T>out-of-sample</T></text>
        </g>
      )}
      <text x={pad} y={height - 4} className="fill-ink-3 text-[10px]">{months[0]?.[0]}</text>
      <text x={width - pad} y={height - 4} textAnchor="end" className="fill-ink-3 text-[10px]">{months[months.length - 1]?.[0]}</text>
    </svg>
  );
}

export function Performance({ bt, artifact }: { bt: ResearchBacktest | undefined; artifact: ResearchArtifact | undefined }) {
  const t = useT();
  const base = bt?.series.find((s) => s.slippage === 0.1) ?? bt?.series[0];
  const oos = base?.out_of_sample?.daily ?? [];
  const equity = [{ name: t("Equity (OOS)"), className: "stroke-ink", points: oos.map((d) => ({ t: Date.parse(String(d[0])), v: Number(d[1]) })) }];
  const drawdown = [{ name: t("Drawdown % (OOS, daily close)"), className: "stroke-rose-400", points: oos.map((d) => ({ t: Date.parse(String(d[0])), v: Number(d[2]) })) }];
  const run = artifact?.gate_runs.find((r) => r.slippage === 0.1) ?? artifact?.gate_runs[0];
  const own = base?.out_of_sample?.monthly_net;
  const months: Array<[string, number, "in" | "out"]> = own
    ? [...Object.entries(base?.in_sample?.monthly_net ?? {}).map(([m, v]) => [m, v, "in"] as [string, number, "in"]),
       ...Object.entries(own).map(([m, v]) => [m, v, "out"] as [string, number, "out"])]
    : [...Object.entries(run?.in_sample ?? {}).map(([m, v]) => [m, v, "in"] as [string, number, "in"]),
       ...Object.entries(run?.out_of_sample ?? {}).map(([m, v]) => [m, v, "out"] as [string, number, "out"])];
  return (
    <Grid className="lg:grid-cols-2">
      <Card title="Equity and drawdown" subtitle={base ? t("{scenario} / s={slippage}, out-of-sample", { scenario: base.scenario, slippage: base.slippage.toFixed(2) }) : "Recorded daily curves"}>
        {oos.length > 1 ? (
          <div className="space-y-2">
            <LineChart series={equity} label={t("Equity")} />
            <LineChart series={drawdown} label={t("Drawdown")} height={120} />
          </div>
        ) : (
          <EmptyState compact title="No daily curve recorded for this trial">
            <T>Daily curves are persisted for trials run after v03.4; the recorded trial holds metrics only.</T>
          </EmptyState>
        )}
      </Card>
      <Card title="Monthly performance"
        subtitle={own && base ? t("{scenario} / s={slippage} · recorded with the trial", { scenario: base.scenario, slippage: base.slippage.toFixed(2) })
          : run ? t("{scenario} / s={slippage} · analysis artifact row {row} (reconstruction, not original trial output)", { scenario: run.scenario, slippage: run.slippage.toFixed(2), row: String(artifact?.row) }) : "From a recorded analysis artifact"}>
        <MonthlyBars months={months} label="Monthly net result" />
      </Card>
    </Grid>
  );
}

/** Historical research, offline backtest, PAPER and DEMO are different worlds: say which is which. */
export function StageLegend() {
  const t = useT();
  const stages: Array<[string, string, "info" | "neutral" | "warn"]> = [
    ["HISTORICAL RESEARCH", "dataset statistics and AI proposals from data before the hold-out", "info"],
    ["OFFLINE BACKTEST", "recorded trials on historical data, never trading", "info"],
    ["PAPER", "not available until v03.6 (forward validation)", "neutral"],
    ["DEMO", "locked: broker writes disabled", "warn"],
  ];
  return (
    <div className="flex flex-wrap gap-2" aria-label={t("Stages")}>
      {stages.map(([name, detail, tone]) => (
        <span key={name} className="flex items-center gap-1.5 rounded-md border border-line bg-surface-2 px-2 py-1 text-[11px] text-ink-3">
          <Badge tone={tone}>{name}</Badge>{t(detail)}
        </span>
      ))}
    </div>
  );
}

type CostRow = { key: string; scenario: string; slippage: number;
  c?: { spread?: number; slippage?: number; swap?: number; commission?: number } };

export function BenchmarkAndCosts({ bt, artifact }: { bt: ResearchBacktest; artifact?: ResearchArtifact }) {
  const t = useT();
  const recorded: CostRow[] = bt.series.map((s) => ({ key: `${s.scenario}-${s.slippage}`, scenario: s.scenario, slippage: s.slippage, c: s.out_of_sample?.costs }));
  // v03.4.1: a trial recorded before cost series existed shows the aggregates of its verified analysis
  // reconstruction (bound to this trial row), labelled as such; nothing is estimated or filled in.
  const reconstructed: CostRow[] = recorded.length === 0 && artifact
    ? artifact.gate_runs.map((r) => ({ key: `${r.scenario}-${r.slippage}`, scenario: r.scenario, slippage: r.slippage, c: {
        spread: r.oos_summary.spread_cost_usd ?? undefined, slippage: r.oos_summary.slippage_cost_usd ?? undefined,
        swap: r.oos_summary.swap_usd ?? undefined, commission: r.oos_summary.commission_usd ?? undefined } }))
    : [];
  const costs = recorded.length ? recorded : reconstructed;
  const costSubtitle = recorded.length || !artifact
    ? "Out-of-sample spread, slippage, swap and commission per gate run (USD)"
    : t("Out-of-sample totals per gate run (USD) · reconstructed analysis, artifact row {row} bound to trial row {trial} (not original trial output)", { row: artifact.row, trial: String(artifact.bound_trial_row) });
  return (
    <Grid className="lg:grid-cols-2">
      <Card title="Benchmark comparison" subtitle="Out-of-sample net vs 200 seeded random strategies (median and p95), gate runs">
        <DataTable rows={bt.gate_matrix} rowKey={(r) => `${r.scenario}-${r.slippage}`} dense columns={[
          { key: "g", header: "Gate run", cell: (r) => `${r.scenario} / s=${r.slippage.toFixed(2)}` },
          { key: "n", header: "Strategy net", cell: (r) => num(r.values.net), align: "right" },
          { key: "m", header: "Benchmark median", cell: (r) => num(r.values.benchmark_median ?? null), align: "right" },
          { key: "p", header: "Benchmark p95", cell: (r) => num(r.values.benchmark_p95), align: "right" },
          { key: "x", header: "G2", cell: (r) => <span className={cx("font-semibold", r.gates.G2_benchmark ? "text-teal-400" : "text-rose-400")}>{r.gates.G2_benchmark ? "PASS" : "FAIL"}</span> },
        ]} />
      </Card>
      <Card title="Trading cost breakdown" subtitle={costSubtitle}>
        {costs.length === 0 ? (
          <EmptyState compact title="No cost breakdown recorded for this trial"><T>Recorded for trials run after v03.4.</T></EmptyState>
        ) : (
          <DataTable rows={costs} rowKey={(x) => x.key} dense columns={[
            { key: "g", header: "Gate run", cell: (x) => `${x.scenario} / s=${x.slippage.toFixed(2)}` },
            { key: "s", header: "Spread", cell: (x) => num(x.c?.spread), align: "right" },
            { key: "l", header: "Slippage", cell: (x) => num(x.c?.slippage), align: "right" },
            { key: "w", header: "Swap (P&L, − = charged)", cell: (x) => num(x.c?.swap), align: "right" },
            { key: "c", header: "Commission", cell: (x) => num(x.c?.commission), align: "right" },
          ]} />
        )}
      </Card>
    </Grid>
  );
}

export function Provenance({ bt, data }: { bt: ResearchBacktest; data: ResearchOverview }) {
  const t = useT();
  const cand = bt.candidate ? data.candidates.find((c) => c.id === bt.candidate) : undefined;
  return (
    <Card title="Research provenance" subtitle={cand ? t("AI candidate · campaign {campaign}", { campaign: String(bt.campaign) }) : "Hand-written specification (bundled file)"}>
      {cand ? (
        <dl className="grid gap-2 text-xs md:grid-cols-2">
          <div><dt className="text-ink-3"><T>Hypothesis</T></dt><dd className="text-ink">{cand.hypothesis}</dd></div>
          <div><dt className="text-ink-3"><T>Family / model</T></dt><dd className="text-ink">{cand.family} · {cand.model}</dd></div>
          <div><dt className="text-ink-3"><T>Evidence references</T></dt><dd className="num text-ink">{(cand.evidence_refs ?? []).join(", ")}</dd></div>
          <div><dt className="text-ink-3"><T>Known limitations</T></dt><dd className="text-ink">{(cand.known_limitations ?? []).join("; ") || DASH}</dd></div>
          <div><dt className="text-ink-3"><T>Research context / snapshot</T></dt><dd className="num text-ink">{short(cand.context_sha256 ?? null)} / {short(bt.snapshot_sha256 ?? null)}</dd></div>
          <div><dt className="text-ink-3"><T>Version / trial</T></dt><dd className="num text-ink">{t("{version} / trial row {row}", { version: short(bt.version_id), row: bt.row })}</dd></div>
        </dl>
      ) : (
        <p className="text-xs text-ink-3">{t("Version {version} · trial row {row} · trial sha {sha} · server {server}", { version: short(bt.version_id), row: bt.row, sha: short(bt.trial_sha256), server: bt.server ?? DASH })}</p>
      )}
    </Card>
  );
}

export function CampaignBudget({ campaigns }: { campaigns: ResearchCampaign[] }) {
  const t = useT();
  return (
    <Card title="Research campaign budget" subtitle="Pre-registered limits: ≤ 10 candidates, ≤ 2 calls, ≤ 2 USD">
      {campaigns.length === 0 ? (
        <EmptyState compact title="No research campaign yet"><T>A campaign is pre-registered by the operator before any AI generation.</T></EmptyState>
      ) : (
        <div className="space-y-4">
          {campaigns.map((c) => (
            <div key={c.name} className="space-y-2">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-medium text-ink">{c.name}</span>
                <Badge tone={c.budget.frozen ? "info" : "neutral"}>{c.budget.frozen ? "FROZEN" : "OPEN"}</Badge>
                <span className="text-xs text-ink-3">{t("{model} · pre-registration {hash} · prior N {n}", { model: c.model ?? DASH, hash: short(c.preregistration_sha256), n: c.prior_runs_at_creation ?? DASH })}</span>
                <span className="text-xs text-ink-3">· {Object.entries(c.lifecycle ?? {}).map(([k, n]) => `${n} ${k.replace("_", " ")}`).join(", ") || t("no candidates")}</span>
              </div>
              <LimitGauge label="Generation calls" used={c.budget.calls_used / c.budget.max_calls} limitLabel={t("{n} calls", { n: c.budget.max_calls })} />
              <LimitGauge label="Unique candidates" used={c.budget.candidates_accepted / c.budget.max_candidates} limitLabel={t("{n} candidates", { n: c.budget.max_candidates })} />
              <LimitGauge label="AI spend" used={c.budget.usd_spent / c.budget.max_usd} limitLabel={`${c.budget.max_usd.toFixed(2)} USD`} />
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}

export function Leaderboard({ data }: { data: ResearchOverview }) {
  const ranked = data.backtests.filter((b) => b.verdict === "PASS")
    .sort((a, b) => (b.corrected_dsr_max ?? 0) - (a.corrected_dsr_max ?? 0));
  const others: ResearchCandidate[] = data.candidates;
  return (
    <Card title="Candidate leaderboard" subtitle="Only candidates that pass all six gate runs are ranked; the rest are listed with their reasons">
      {ranked.length === 0 ? (
        <Notice tone="info" title="No candidate passes the gates"><T>Nothing is ranked. Failed, refused and unevaluated candidates stay recorded below.</T></Notice>
      ) : (
        <DataTable rows={ranked} rowKey={(b) => String(b.row)} dense columns={[
          { key: "r", header: "#", cell: (b) => ranked.indexOf(b) + 1 },
          { key: "s", header: "Strategy", cell: (b) => `${b.strategy_id} v${b.version}` },
          { key: "d", header: "Corrected DSR", cell: (b) => num(b.corrected_dsr_max, 4), align: "right" },
        ]} />
      )}
      <div className="mt-3">
        <DataTable rows={others} rowKey={(c) => String(c.id)} dense empty={<EmptyState compact title="No AI candidate yet" />} columns={[
          { key: "id", header: "Candidate", cell: (c) => c.strategy_id ?? `#${c.id}` },
          { key: "st", header: "Lifecycle", cell: (c) => <Badge tone={c.status === "refused" ? "neutral" : "info"}>{(c.lifecycle ?? c.status).replace("_", " ").toUpperCase()}</Badge> },
          { key: "ev", header: "Evidence", cell: (c) => <EvidenceCell evidence={c.evidence} /> },
          { key: "v", header: "Version", cell: (c) => <span className="num text-xs">{short(c.version_id)}</span> },
          { key: "f", header: "Family", cell: (c) => c.family ?? DASH },
          { key: "h", header: "Hypothesis / reason", cell: (c) => <span className="text-xs">{c.status === "refused" ? c.problems.join("; ") : c.hypothesis}</span>, wrap: true },
          { key: "m", header: "Model", cell: (c) => c.model ?? DASH },
        ]} />
      </div>
    </Card>
  );
}

function EvidenceCell({ evidence }: { evidence: Record<string, string> }) {
  const t = useT();
  const entries = Object.entries(evidence);
  if (entries.length === 0) return <span className="text-xs text-ink-3">{DASH}</span>;
  const refused = entries.filter(([, v]) => v !== "INHERITED");
  return (
    <span title={entries.map(([k, v]) => `${k}: ${v}`).join("\n")} className={cx("text-xs font-medium", refused.length ? "text-rose-400" : "text-teal-400")}>
      {refused.length ? t("{n} refused", { n: refused.length }) : t("{n}/{total} inherited", { n: entries.length, total: entries.length })}
    </span>
  );
}

export function Activity({ data, limit = 12, filter = "", actions }: { data: ResearchOverview; limit?: number; filter?: string; actions?: ReactNode }) {
  const needle = filter.trim().toLowerCase();
  const t = useT();
  const rows = needle ? data.activity.filter((a) => `${a.what} ${a.ref} ${a.hash ?? ""}`.toLowerCase().includes(needle)) : data.activity;
  return (
    <Card title="Recent activity and audit trail" actions={actions} subtitle={t(data.chain.attested?.length ? "Append-only records · {chain} ({rows} rows; attested: row {attested})" : "Append-only records · {chain} ({rows} rows)", {
      chain: data.chain.ok ? t("chain verified") : t("chain BROKEN at row {n}", { n: String(data.chain.first_bad) }), rows: data.chain.rows, attested: data.chain.attested?.join(", ") ?? "" })}>
      <Timeline empty={<EmptyState compact title={needle ? "No activity matches the filter" : "No activity recorded"} />} items={rows.slice(0, limit).map((a, i) => ({
        id: `${a.at}-${i}`, ts: a.at, tone: a.what.includes("FAIL") || a.what.includes("refused") ? "warn" : "neutral",
        title: a.what, detail: `${a.ref}${a.hash ? ` · ${a.hash}` : ""}`,
      }))} />
    </Card>
  );
}

function markupText(markup: Record<string, unknown> | null): string {
  const entries = Object.entries(markup ?? {}).filter(([, v]) => typeof v === "number" || typeof v === "string");
  return entries.length ? entries.map(([k, v]) => `${k.replaceAll("_", " ")} ${String(v)}`).join(" · ") : DASH;
}

export function CostProfiles({ data }: { data: ResearchOverview }) {
  const t = useT();
  return (
    <Card title="Broker cost profiles" subtitle="Recorded execution-spread evidence per broker server and account type · the frozen profile a backtest pays">
      <DataTable rows={data.cost_profiles} rowKey={(p) => String(p.row)} dense empty={<EmptyState compact title="No broker cost profile recorded" />} columns={[
        { key: "b", header: "Basis", cell: (p) => <Badge tone="warn">{t("{server} modeled (frozen profile)", { server: p.server ?? t("unknown server") })}</Badge> },
        { key: "r", header: "Row", cell: (p) => <span className="num text-xs">{p.row}</span>, align: "right" },
        { key: "s", header: "Server", cell: (p) => p.server ?? DASH },
        { key: "a", header: "Account", cell: (p) => p.account_type ?? DASH },
        { key: "v", header: "Evidence", cell: (p) => <Badge tone={p.verdict === "PASS" ? "info" : "neutral"}>{p.verdict}</Badge> },
        { key: "p50", header: "p50", cell: (p) => num(p.overall?.p50 ?? p.overall?.median), align: "right" },
        { key: "p95", header: "p95", cell: (p) => num(p.overall?.p95), align: "right" },
        { key: "m", header: "Markup", hideBelow: "md", wrap: true, cell: (p) => <span className="num text-xs [overflow-wrap:anywhere]">{markupText(p.markup)}</span> },
        { key: "rp", header: "Representativeness", hideBelow: "lg", cell: (p) => p.representativeness ?? DASH },
        { key: "h", header: "Profile", cell: (p) => <span className="num text-xs">{short(p.profile_sha256)}</span> },
      ]} />
    </Card>
  );
}

export function Connectivity() {
  const t = useT();
  const overview = useOverview();
  const data = overview.data;
  return (
    <Card title="Broker connectivity and execution locks" subtitle="From the live system status">
      {data ? (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <Badge tone={data.broker.state === "connected" ? "ok" : "warn"}>{t("MT5 gateway: {state}", { state: t(`${data.broker.state.replace("_", " ")}@mt5`) })}</Badge>
          <Badge tone="neutral">{data.broker.account?.server ?? DASH}</Badge>
          <Badge tone={data.execution.broker_writes_locked ? "info" : "bad"}>
            {t(data.execution.broker_writes_locked ? "Broker writes LOCKED" : "Broker writes UNLOCKED")}
          </Badge>
          <Badge tone="neutral">{t("Execution {mode}", { mode: t(data.broker.execution) })}</Badge>
        </div>
      ) : (
        <EmptyState compact title="System status not loaded" />
      )}
    </Card>
  );
}


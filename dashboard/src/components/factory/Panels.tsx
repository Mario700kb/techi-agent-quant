// v03.4.5: the Strategy Factory tab panels that read GET /factory/research. They arrange the existing
// cards (Research.tsx, Campaigns.tsx, MarketResearch.tsx); the few new cards only show recorded fields
// (no number is estimated or filled in) and say so when a field is absent.
import { useState } from "react";
import type { ResearchArtifact, ResearchBacktest, ResearchCampaign, ResearchOverview } from "../../api/types";
import { DASH } from "../../lib/format";
import { T, useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import { Badge, Button, Card, cx, DataTable, EmptyState, Grid, KeyValue, Notice, Stat, Timeline, Timestamp } from "../ui";
import { CampaignPanel, researchSources } from "./Campaigns";
import { MarketResearch } from "./MarketResearch";
import {
  dsrNum,
  Activity, BenchmarkAndCosts, CampaignBudget, Connectivity, GateMatrix, Kpis, Leaderboard, num, Performance,
  Pipeline, Provenance, short, StageLegend,
} from "./Research";
import { useSearchParam } from "./Tabs";

/** Opens another tab, optionally with its own URL parameters (e.g. ``{ trial: "25" }``). */
export type Go = (tab: string, extra?: Record<string, string | null>) => void;

// ------------------------------------------------------------------------------------------ Overview
function campaignStage(c: ResearchCampaign): { label: string; tone: "ok" | "info" | "neutral" | "warn" } {
  if (c.results) return { label: "RESULTS RECORDED", tone: "ok" };
  if (c.snapshot) return { label: "SNAPSHOT TAKEN", tone: "info" };
  if (c.budget.frozen) return { label: "FROZEN", tone: "info" };
  return { label: "OPEN", tone: "neutral" };
}

export function CampaignComparison({ campaigns, go }: { campaigns: ResearchCampaign[]; go: Go }) {
  return (
    <Card title="Campaign comparison" subtitle="Per campaign, as recorded: budget used, candidates and the recorded result"
      actions={campaigns.length ? <Button onClick={() => go("campaigns")}><T>Campaign details</T></Button> : undefined}>
      <DataTable rows={campaigns} rowKey={(c) => c.name} dense
        empty={<EmptyState compact title="No research campaign yet"><T>A campaign is pre-registered by the operator before any AI generation.</T></EmptyState>}
        columns={[
          { key: "n", header: "Campaign", cell: (c) => <span className="font-medium text-ink">{c.name}</span> },
          { key: "st", header: "Status", cell: (c) => { const s = campaignStage(c); return <Badge tone={s.tone}>{s.label}</Badge>; } },
          { key: "calls", header: "Calls used", align: "right", cell: (c) => <span className="num">{c.budget.calls_used} / {c.budget.max_calls}</span> },
          { key: "usd", header: "USD spent", align: "right", cell: (c) => <span className="num">{c.budget.usd_spent.toFixed(4)}</span> },
          { key: "cand", header: "Accepted / refused", align: "right", cell: (c) => <span className="num">{c.candidates.accepted} / {c.candidates.refused}</span> },
          { key: "res", header: "Result", cell: (c) => c.results
            ? <Badge tone={c.results.label === "NO QUALIFIED CANDIDATES" ? "warn" : "ok"}>{c.results.label}</Badge>
            : <span className="text-xs text-ink-3"><T>no result recorded</T></span> },
          { key: "dsr", header: "DSR basis N", align: "right", cell: (c) => <span className="num">{c.snapshot?.dsr_basis_n ?? c.results?.dsr_basis_n ?? DASH}</span> },
        ]} />
    </Card>
  );
}

/** The append-only chain check, with the rows accepted through a row-specific attestation. */
export function ChainStatus({ data }: { data: ResearchOverview }) {
  const t = useT();
  const c = data.chain;
  const snapshots = data.market_research ?? [];
  return (
    <Card title="Evidence chain" subtitle="Hash chain of the append-only research records, checked on every read"
      actions={<Badge tone={c.ok ? "ok" : "bad"}>{c.ok ? "CHAIN VERIFIED" : "CHAIN BROKEN"}</Badge>}>
      <KeyValue items={[
        ["Rows checked", <span className="num">{c.rows}</span>],
        ["First broken row", <span className="num">{c.first_bad ?? DASH}</span>],
        ["Head", <span className="num text-xs" title={c.head ?? undefined}>{short(c.head)}</span>],
        ["Attested rows", c.attested?.length
          ? <span title={t("Accepted through a row-specific signed-zero attestation")}>{c.attested.map((r) => `#${r}`).join(", ")}</span>
          : <span className="text-ink-3"><T>none</T></span>],
        ["Market-research snapshots", snapshots.length
          ? t("{verified} of {total} sha256-verified", { verified: snapshots.filter((s) => s.verified).length, total: snapshots.length }) : <span className="text-ink-3"><T>none recorded</T></span>],
      ]} />
    </Card>
  );
}

export function ProgramAccounting({ data }: { data: ResearchOverview }) {
  return (
    <Card title="Program accounting" subtitle="Backtest configurations counted per program family (cumulative across M5, M15 and H1): the N of the deflated Sharpe ratio, the same for every member">
      <DataTable rows={data.accounting} rowKey={(a) => a.program} dense empty={<EmptyState compact title="No backtest recorded yet" />} columns={[
        { key: "p", header: "Program", cell: (a) => <span className="font-mono text-xs">{a.program}</span> },
        { key: "f", header: "Family", cell: (a) => <span className="font-mono text-xs">{a.family ?? a.program}</span> },
        { key: "t", header: "Trials", align: "right", cell: (a) => <span className="num">{a.backtest_trials}</span> },
        { key: "r", header: "Configurations (N)", align: "right", cell: (a) => <span className="num">{a.backtest_runs}</span> },
      ]} />
    </Card>
  );
}

function RecentActivity({ data, go }: { data: ResearchOverview; go: Go }) {
  return (
    <Card title="Recent activity" subtitle="Latest five records; the full audit trail is in the Evidence tab"
      actions={data.activity.length ? <Button onClick={() => go("evidence")}><T>Audit trail</T></Button> : undefined}>
      <Timeline empty={<EmptyState compact title="No activity recorded" />} items={data.activity.slice(0, 5).map((a, i) => ({
        id: `${a.at}-${i}`, ts: a.at, tone: a.what.includes("FAIL") || a.what.includes("refused") ? "warn" : "neutral",
        title: a.what, detail: a.ref,
      }))} />
    </Card>
  );
}

export function OverviewPanel({ data, go }: { data: ResearchOverview; go: Go }) {
  return (
    <div className="space-y-4">
      <StageLegend />
      <Kpis data={data} />
      <Pipeline data={data} />
      <Grid className="xl:grid-cols-3">
        <div className="min-w-0 space-y-4 xl:col-span-2">
          <CampaignComparison campaigns={data.campaigns} go={go} />
          <RecentActivity data={data} go={go} />
        </div>
        <div className="min-w-0 space-y-4">
          <ChainStatus data={data} />
          <ProgramAccounting data={data} />
          <Connectivity />
        </div>
      </Grid>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ Research
function CampaignProvenance({ campaigns }: { campaigns: ResearchCampaign[] }) {
  const t = useT();
  return (
    <Card title="Campaign research provenance" subtitle="What each campaign's generator was allowed to see, and the hashes frozen in its snapshot">
      <DataTable rows={campaigns} rowKey={(c) => c.name} dense
        empty={<EmptyState compact title="No research campaign yet"><T>The provenance of a campaign is recorded at its pre-registration and snapshot.</T></EmptyState>}
        columns={[
          { key: "n", header: "Campaign", cell: (c) => <span className="font-medium text-ink">{c.name}</span> },
          { key: "p", header: "AI research", cell: (c) => <Badge tone={c.ai_research_effective === "excluded" ? "info" : "warn"}>{c.ai_research_effective === "excluded" ? "EXCLUDED" : "ELIGIBLE ONLY"}</Badge> },
          { key: "s", header: "Research sources", wrap: true, cell: (c) => <span className="text-xs">{researchSources(c, t)}</span> },
          { key: "snap", header: "Snapshot", cell: (c) => <span className="num text-xs" title={c.snapshot?.sha256}>{short(c.snapshot?.sha256)}</span> },
          { key: "ds", header: "Dataset", hideBelow: "lg", cell: (c) => <span className="num text-xs" title={c.snapshot?.dataset_sha256}>{short(c.snapshot?.dataset_sha256)}</span> },
          { key: "ctx", header: "Generation contexts", align: "right", hideBelow: "md", cell: (c) => <span className="num">{c.snapshot?.research_sources?.generation_contexts.length ?? DASH}</span> },
        ]} />
    </Card>
  );
}

export function ResearchPanel({ data, go }: { data: ResearchOverview; go: Go }) {
  const items = data.market_research ?? [];
  return (
    <div className="space-y-4">
      <MarketResearch items={items} part="research" />
      {items.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
          <span><T>The snapshot's modeled cost efficiency is shown with the broker cost profiles.</T></span>
          <Button onClick={() => go("market-costs")}><T>Market costs</T></Button>
        </div>
      )}
      <CampaignProvenance campaigns={data.campaigns} />
    </div>
  );
}

// ------------------------------------------------------------------------------------------ Campaigns
export function CampaignsPanel({ data }: { data: ResearchOverview }) {
  return (
    <div className="space-y-4">
      <Grid className="xl:grid-cols-3">
        <div className="min-w-0 xl:col-span-2"><CampaignPanel data={data} /></div>
        <CampaignBudget campaigns={data.campaigns} />
      </Grid>
      <Leaderboard data={data} />
    </div>
  );
}

// ------------------------------------------------------------------------------------------ Backtests
function TrialsTable({ backtests, selected, onSelect }: { backtests: ResearchBacktest[]; selected: number | undefined; onSelect: (row: number) => void }) {
  const t = useT();
  return (
    <Card title="Recorded backtest trials" subtitle="One row per trial (newest first) · select a row for its gate matrix, curves and costs"
      actions={backtests.length > 1 ? (
        <select aria-label={t("Recorded trial")} className="rounded-md border border-line bg-surface-2 px-2 py-1 text-xs text-ink"
          value={selected ?? ""} onChange={(e) => onSelect(Number(e.target.value))}>
          {backtests.map((b) => <option key={b.row} value={b.row}>{`${b.strategy_id} v${b.version} · ${b.verdict}${b.campaign ? ` · ${b.campaign}` : ""} · ${t("row {n}", { n: b.row })}`}</option>)}
        </select>
      ) : undefined}>
      <DataTable rows={backtests} rowKey={(b) => String(b.row)} dense onRowClick={(b) => onSelect(b.row)}
        empty={<EmptyState compact title="No backtest recorded yet" />} columns={[
          { key: "r", header: "Trial row", cell: (b) => <span className={cx("num", b.row === selected && "font-semibold text-ink underline decoration-field underline-offset-2 hover:decoration-ink")} aria-current={b.row === selected ? "true" : undefined}>#{b.row}</span> },
          { key: "s", header: "Strategy", cell: (b) => <span className="text-xs">{b.strategy_id ?? DASH} v{b.version ?? DASH}</span> },
          { key: "c", header: "Campaign", hideBelow: "md", cell: (b) => b.campaign ?? DASH },
          { key: "sv", header: "Server", hideBelow: "lg", cell: (b) => b.server ?? DASH },
          { key: "v", header: "Verdict", cell: (b) => <Badge tone={b.verdict === "PASS" ? "ok" : b.verdict === "FAIL" ? "bad" : "warn"}>{b.verdict}</Badge> },
          { key: "n", header: "Configurations / gate runs", align: "right", cell: (b) => <span className="num">{b.runs} / {b.gate_runs}</span> },
          { key: "d", header: "Corrected DSR (N · max over configurations)", align: "right", hideBelow: "md", cell: (b) => <span className="num text-xs">{b.corrected_dsr_n ?? DASH} · {dsrNum(b.corrected_dsr_max)}</span> },
          { key: "t", header: "Recorded", hideBelow: "lg", cell: (b) => <Timestamp iso={b.created_at} /> },
        ]} />
    </Card>
  );
}

/** Bar counts of the recorded split indices: in-sample [0, is_end), out-of-sample [is_end, oos_end), hold-out after. */
function SplitCard({ bt }: { bt: ResearchBacktest }) {
  const t = useT();
  const s = bt.split;
  return (
    <Card title="In-sample / out-of-sample split" subtitle="From the trial's recorded split indices; the hold-out is never read by research or backtests">
      {s ? (
        <Grid className="grid-cols-2 lg:grid-cols-4">
          <Stat label="Bars in the dataset" value={s.bars.toLocaleString("en-US")} hint={s.first_utc ? t("from {time} UTC", { time: s.first_utc.slice(0, 16).replace("T", " ") }) : undefined} tone="neutral" />
          <Stat label="In-sample bars" value={s.is_end.toLocaleString("en-US")} hint="development window" tone="neutral" />
          <Stat label="Out-of-sample bars" value={(s.oos_end - s.is_end).toLocaleString("en-US")} hint="the gates are judged here" tone="neutral" />
          <Stat label="Hold-out bars (never read)" value={(s.bars - s.oos_end).toLocaleString("en-US")} hint={s.holdout_from_utc ? t("from {time} UTC", { time: s.holdout_from_utc.slice(0, 16).replace("T", " ") }) : undefined} tone="neutral" />
        </Grid>
      ) : <EmptyState compact title="No split recorded for this trial" />}
    </Card>
  );
}

const sum = (m: Record<string, number> | undefined): number | null => (m && Object.keys(m).length ? Object.values(m).reduce((a, b) => a + b, 0) : null);

/** Every gate configuration with recorded series, in-sample and out-of-sample side by side but never merged. */
function ConfigurationsTable({ bt }: { bt: ResearchBacktest }) {
  return (
    <Card title="All gate configurations: in-sample vs out-of-sample" subtitle="Sums of the recorded monthly net results (USD) per configuration; in-sample and out-of-sample stay separate columns">
      {bt.series.length === 0 ? (
        <EmptyState compact title="No per-configuration series recorded for this trial">
          <T>Series are recorded for trials run after v03.4; the acceptance matrix holds this trial's out-of-sample gate values.</T>
        </EmptyState>
      ) : (
        <DataTable rows={bt.series} rowKey={(x) => `${x.scenario}-${x.slippage}`} dense columns={[
          { key: "g", header: "Configuration", cell: (x) => `${x.scenario} / s=${x.slippage.toFixed(2)}` },
          { key: "im", header: "IS months", align: "right", cell: (x) => <span className="num">{x.in_sample ? Object.keys(x.in_sample.monthly_net).length : DASH}</span> },
          { key: "in", header: "IS net (Σ monthly)", align: "right", cell: (x) => <span className="num text-ink">{num(sum(x.in_sample?.monthly_net))}</span> },
          { key: "om", header: "OOS months", align: "right", cell: (x) => <span className="num">{x.out_of_sample ? Object.keys(x.out_of_sample.monthly_net).length : DASH}</span> },
          { key: "on", header: "OOS net (Σ monthly)", align: "right", cell: (x) => <span className="num text-teal-400">{num(sum(x.out_of_sample?.monthly_net))}</span> },
          { key: "od", header: "OOS daily points", align: "right", hideBelow: "md", cell: (x) => <span className="num">{x.out_of_sample?.daily.length ?? DASH}</span> },
        ]} />
      )}
    </Card>
  );
}

export function BacktestsPanel({ data }: { data: ResearchOverview }) {
  const [trial, setTrial] = useSearchParam("trial");
  const bt = data.backtests.find((b) => String(b.row) === trial) ?? data.backtests[0];
  const artifact = bt ? data.artifacts.find((a) => a.bound_trial_row === bt.row) : undefined;
  return (
    <div className="space-y-4">
      <TrialsTable backtests={data.backtests} selected={bt?.row} onSelect={(row) => setTrial(String(row))} />
      {bt ? <GateMatrix bt={bt} /> : <Card title="G1–G5 acceptance matrix"><EmptyState compact title="No backtest recorded yet" /></Card>}
      {bt && <SplitCard bt={bt} />}
      {bt && <ConfigurationsTable bt={bt} />}
      <Performance bt={bt} artifact={artifact} />
      {bt && <BenchmarkAndCosts bt={bt} artifact={artifact} />}
      {bt && <Provenance bt={bt} data={data} />}
    </div>
  );
}

// ------------------------------------------------------------------------------------------ Evidence
function MarketResearchRecords({ data }: { data: ResearchOverview }) {
  return (
    <Card title="Market-research snapshot records" subtitle="Recorded snapshots, newest first; the identity (sha256) is re-verified on every read">
      <DataTable rows={data.market_research ?? []} rowKey={(s) => String(s.row)} dense
        empty={<EmptyState compact title="No snapshot record" />} columns={[
          { key: "r", header: "Row", cell: (s) => <span className="num">#{s.row}</span> },
          { key: "h", header: "Snapshot sha256", cell: (s) => <span className="num text-xs" title={s.sha256 ?? undefined}>{short(s.sha256)}</span> },
          { key: "v", header: "Identity", cell: (s) => <Badge tone={s.verified ? "ok" : "bad"}>{s.verified ? "VERIFIED" : "MISMATCH"}</Badge> },
          { key: "f", header: "Format / window", hideBelow: "md", cell: (s) => <span className="text-xs">{s.format ?? DASH} · {s.window ?? DASH}</span> },
          { key: "t", header: "Recorded", cell: (s) => <Timestamp iso={s.created_at} /> },
          { key: "b", header: "By", hideBelow: "lg", cell: (s) => s.recorded_by ?? DASH },
        ]} />
    </Card>
  );
}

function Artifacts({ artifacts }: { artifacts: ResearchArtifact[] }) {
  const st = useServerText();
  return (
    <Card title="Analysis artifacts" subtitle="Deterministic reconstructions bound to a recorded trial (not original trial output)">
      <DataTable rows={artifacts} rowKey={(a) => String(a.row)} dense empty={<EmptyState compact title="No analysis artifact recorded" />} columns={[
        { key: "r", header: "Row", cell: (a) => <span className="num">#{a.row}</span> },
        { key: "k", header: "Kind", cell: (a) => <span className="font-mono text-xs">{a.kind}</span> },
        { key: "b", header: "Bound trial", align: "right", cell: (a) => <span className="num">{a.bound_trial_row ?? DASH}</span> },
        { key: "l", header: "Label", wrap: true, cell: (a) => <span className="text-xs">{a.label ? st(a.label) : DASH}</span> },
        { key: "d", header: "Verified digests", align: "right", hideBelow: "md", cell: (a) => <span className="num">{a.verified_digests ?? DASH}</span> },
        { key: "g", header: "Gate runs", align: "right", hideBelow: "md", cell: (a) => <span className="num">{a.gate_runs.length}</span> },
        { key: "t", header: "Recorded", hideBelow: "lg", cell: (a) => <Timestamp iso={a.created_at} /> },
      ]} />
    </Card>
  );
}

export function EvidencePanel({ data }: { data: ResearchOverview }) {
  const t = useT();
  const [filter, setFilter] = useState("");
  return (
    <div className="space-y-4">
      {!data.chain.ok && (
        <Notice tone="bad" title="The evidence chain does not verify"><T>Records after the first broken row cannot be trusted until the chain is repaired.</T></Notice>
      )}
      <Grid className="xl:grid-cols-3">
        <ChainStatus data={data} />
        <div className="min-w-0 xl:col-span-2"><MarketResearchRecords data={data} /></div>
      </Grid>
      <Artifacts artifacts={data.artifacts} />
      <Activity data={data} limit={data.activity.length} filter={filter} actions={
        <input type="search" aria-label={t("Filter activity")} placeholder={t("Filter activity")} value={filter} onChange={(e) => setFilter(e.target.value)}
          className="w-44 rounded-md border border-line bg-surface-2 px-2 py-1 text-xs text-ink placeholder:text-ink-3 focus:border-action focus:outline-none" />
      } />
    </div>
  );
}

// UI-4 Research dashboard (A3 Integrated Research Engine + A4 evidence). C2 (OD-45): the page is Strategy Research (the one
// campaign workflow); its former tabs live in Advanced Tools and Learning, and the panels are exported for them.
//
// Research records only: a job only queues work for the Docker research engine (its broker runs it, never the API);
// an import validates and records sealed evidence; nothing here can reach a broker, change a lock or promote a
// strategy. Engineering acceptance, financial result, qualification and learning eligibility are shown apart, and
// LEGACY_UNVERIFIED archives are never mixed with sealed evidence.

import { LearningGate } from "../lib/learning";
import { ResearchResult } from "../components/factory/Manager";
import { BacktestsView, CandidatesTable, HistoryView, LessonsView, LifecycleView, RecordedStudiesCard, ResearchOverview } from "../components/researchViews";
import { useQuery } from "@tanstack/react-query";
import { useState, type ChangeEvent, type FormEvent } from "react";
import { Navigate, useSearchParams } from "react-router";
import { api, researchApi } from "../api/client";
import { oneByOne, useRefresh } from "../api/hooks";
import type { AgentEstimate, LifecycleTrace, DiagnosticsGroup, HypothesisStatus, HypothesisView, Lesson, ResearchLearning, ResearchBacktestSpec, ResearchEvidenceSummary, ResearchInputCost, ResearchInputDataset, ResearchInputStrategy, ResearchPackage, ResearchStatuses } from "../api/types";
import { KpiRow, KpiTile, TechDetails } from "../components/kit";
import { LIFECYCLE_GATE_LABEL, LifecycleNextText } from "../components/LifecyclePipeline";
import { LineChart } from "../components/LineChart";
import { FIELD, errorText, useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { useSearchParam } from "../components/factory/Tabs";
import { Badge, Button, Card, DataTable, EmptyState, Grid, KeyValue, Notice, PageHeader, QueryView, Timestamp } from "../components/ui";
import { DASH, formatNumber, formatPercent, formatSigned } from "../lib/format";
import { CampaignsCard } from "./ResearchCampaigns";
import { DataGovernanceCard, ProgramOverviewCard } from "../components/research/ProgramOverview";
import { ScalpStudyCard } from "../components/ScalpStudyCard";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import type { Tone } from "../lib/status";

const FINANCIAL: Record<ResearchStatuses["financial"], { tone: Tone; label: string }> = {
  positive: { tone: "ok", label: "Net positive" },
  negative: { tone: "bad", label: "Net negative" },
  flat: { tone: "neutral", label: "Net flat" },
  no_trades: { tone: "warn", label: "No trades" },
};
const SOURCE: Record<string, string> = { docker_engine: "Docker engine", mt5_native_tester: "Native MT5 tester" };
const short = (sha: string | null | undefined) => (sha ? `${sha.slice(0, 12)}…` : DASH);
const money = (v: number | null | undefined) => formatSigned(v ?? null, 2);
const INVALIDATE = [["research-overview"], ["research-evidence"], ["research-packages"], ["research-jobs"], ["research-learning"]];

async function fileBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

/** C2: the former Research tabs, kept as deep links into their new homes. */
export const RESEARCH_LEGACY_TABS: Record<string, string> = {
  overview: "/advanced?tab=research-overview", jobs: "/advanced?tab=jobs", evidence: "/advanced?tab=evidence",
  compare: "/advanced?tab=compare", learning: "/learning", data: "/advanced?tab=data", legacy: "/advanced?tab=legacy",
  windows: "/advanced?tab=windows",
};

/** The views of the area, named as in the row above the content. */
const VIEW_TITLE: Record<string, string> = { campaigns: "Campaigns", lifecycle: "Lifecycle", lessons: "Lessons and hypotheses", candidates: "Candidates", backtests: "Backtests and datasets", history: "History" };

function CandidatesView() {
  return (
    <div className="space-y-4">
      <CandidatesTable detail={(r) => <div className="text-ink">{r.research && <ResearchResult res={r.research} state={r.state} />}</div>} />
      <TechDetails lazy summary="Qualification stages and dossiers"><LearningGate>{(l) => <div className="space-y-4"><QualificationCard l={l} /><DossierCard strategies={l.comparison.strategies.map((x) => x.strategy_version)} /></div>}</LearningGate></TechDetails>
    </div>
  );
}

/** Research & Learning: one view at a time (Figma V3.1). */
export function ResearchPage() {
  const [params] = useSearchParams();
  const overview = useQuery({ queryKey: ["research-overview"], queryFn: api.researchOverview, refetchInterval: useRefresh() });
  const windowOpen = useWindowOpen(overview.data?.reauth_expires_at ?? null);
  const reauth = useReauth(windowOpen, INVALIDATE);
  // a campaign link of an earlier release (?campaign=) opens the campaign list
  const view = params.get("view") ?? (params.get("campaign") ? "campaigns" : "overview");
  const legacy = params.get("tab");
  const target = legacy ? RESEARCH_LEGACY_TABS[legacy] : undefined;
  if (target) {  // the former tab's other parameters (e.g. ?evidence=) are kept
    const [path = "/advanced", query = ""] = target.split("?");
    const next = new URLSearchParams(query);
    params.forEach((value, key) => { if (key !== "tab") next.set(key, value); });
    return <Navigate to={`${path}?${next.toString()}`} replace />;
  }
  return (
    <>
      <PageHeader title={VIEW_TITLE[view] ?? "Overview@research"} description="Research records only: nothing here sends an order, promotes a strategy or changes Intraday, Scalping or Fusion." />
      {view === "campaigns" ? <CampaignsCard ask={reauth.ask} />
        : view === "lifecycle" ? <LifecycleView />
        : view === "lessons" ? <div className="space-y-4"><RecordedStudiesCard /><LessonsView /><TechDetails lazy summary="Learning monitor: rounds, accounting, comparison"><LearningMonitor /></TechDetails><TechDetails lazy summary="Experiments and hypotheses"><HypothesesPanel ask={reauth.ask} /></TechDetails></div>
        : view === "candidates" ? <CandidatesView />
        : view === "backtests" ? <BacktestsView />
        : view === "history" ? <div className="space-y-4"><HistoryView /><ScalpStudyCard /><TechDetails lazy summary="Research program, trials and data spans"><ProgramOverviewCard /></TechDetails></div>
        : <ResearchOverview />}
      {reauth.dialog}
    </>
  );
}

/** The shared reauth + comparison state of the research tools (Advanced Tools, Learning). */
export function useResearchTools() {
  const [compare, setCompare] = useState<string[]>([]);
  const overview = useQuery({ queryKey: ["research-overview"], queryFn: api.researchOverview, refetchInterval: useRefresh() });
  const windowOpen = useWindowOpen(overview.data?.reauth_expires_at ?? null);
  const reauth = useReauth(windowOpen, INVALIDATE);
  const toggle = (id: string) => setCompare((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id].slice(-6)));
  return { overview, reauth, compare, setCompare, toggle };
}

/** The four statuses of one evidence record, always apart: never one merged verdict. */
export function StatusSet({ statuses }: { statuses: ResearchStatuses }) {
  const t = useT();
  const financial = FINANCIAL[statuses.financial];
  return (
    <div className="flex flex-wrap gap-1">
      <Badge tone="ok" title={t("The evidence contract and its provenance hold.")}>{t("Engineering PASS")}</Badge>
      <Badge tone={financial.tone} title={t("A financial result is never a qualification.")}>{t(financial.label)}</Badge>
      <Badge tone="neutral" title={t("Only the campaign gates qualify a strategy; evidence never does.")}>{t("Not qualified")}</Badge>
      <Badge tone={statuses.learning_eligible ? "info" : "neutral"}>{statuses.learning_eligible ? t("Learning-eligible") : t("Not learning-eligible")}</Badge>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ overview
export function OverviewPanel() {
  const t = useT();
  const query = useQuery({ queryKey: ["research-overview"], queryFn: api.researchOverview, refetchInterval: useRefresh() });
  return (
    <QueryView query={query}>{(data) => (
      <div className="space-y-4">
        <Notice tone="info" title="Evidence is a record, never a permission">
          <T>Engineering acceptance, the financial result, qualification and learning eligibility are separate statuses. No research result promotes a strategy or opens a PAPER or DEMO position.</T>
        </Notice>
        {!data.capabilities.promotion_enabled && (
          <Notice tone="neutral" title="Strategy promotion is disabled in this release">
            <T>Approvals and promotion transitions are refused by the server.</T>
          </Notice>
        )}
        <KpiRow>
          <KpiTile label="Jobs queued" value={data.jobs.queued} hint={t("{n} running", { n: data.jobs.leased })} />
          <KpiTile label="Jobs finished" value={data.jobs.succeeded} hint={t("{n} failed", { n: data.jobs.failed })} />
          <KpiTile label="Sealed evidence" value={data.evidence.total} hint={t("{n} learning-eligible", { n: data.evidence.learning_eligible })} />
          <KpiTile label="Native references" value={data.evidence.by_source.mt5_native_tester ?? 0} />
          <KpiTile label="Legacy archives" value={data.legacy} hint={t("LEGACY_UNVERIFIED")} />
          <KpiTile label="Windows packages" value={data.packages} />
        </KpiRow>
        <Grid className="xl:grid-cols-2">
          <Card title="Latest evidence">
            <DataTable rows={data.latest} rowKey={(r) => r.evidence_id} empty={<EmptyState compact title="No evidence imported yet" />} columns={[
              { key: "id", header: "Evidence", cell: (r) => <code className="text-xs">{short(r.evidence_id)}</code> },
              { key: "source", header: "Source", cell: (r) => t(SOURCE[r.source] ?? r.source) },
              { key: "trades", header: "Trades", align: "right", cell: (r) => r.trades },
              { key: "net", header: "Net", align: "right", cell: (r) => money(r.net) },
              { key: "status", header: "Statuses", wrap: true, cell: (r) => <StatusSet statuses={r.statuses} /> },
            ]} />
          </Card>
          <Card title="Capabilities">
            <KeyValue items={[
              [t("Evidence store"), data.capabilities.evidence_store ? t("configured") : t("not configured")],
              [t("Research inputs"), data.capabilities.input_store ? t("configured") : t("not configured")],
              [t("EX5 allow-list"), data.capabilities.native_allowlist ? t("configured") : t("not configured")],
              [t("Strategy promotion"), data.capabilities.promotion_enabled ? t("enabled") : t("disabled")],
            ]} />
          </Card>
        </Grid>
      </div>
    )}</QueryView>
  );
}

// ------------------------------------------------------------------------------------------ jobs
export function JobsPanel() {
  const t = useT();
  const jobs = useQuery({ queryKey: ["research-jobs"], queryFn: api.researchJobs, refetchInterval: useRefresh() });
  return (
    <div className="space-y-4">
      <SubmitJob onDone={() => void jobs.refetch()} />
      <Card title="Job queue" subtitle={t("The Docker research engine's broker leases and runs queued jobs; the API never runs them.")}>
        <QueryView query={jobs}>{(data) => (
          <DataTable rows={data.jobs} rowKey={(j) => j.id} empty={<EmptyState compact title="No research jobs" />} columns={[
            { key: "id", header: "Job", cell: (j) => <code className="text-xs">{j.id.slice(0, 8)}</code> },
            { key: "kind", header: "Kind", cell: (j) => j.kind },
            { key: "state", header: "State", cell: (j) => <Badge tone={j.state === "succeeded" ? "ok" : j.state === "failed" ? "bad" : "info"}>{t(j.state)}</Badge> },
            { key: "spec", header: "Specification", cell: (j) => <code className="text-xs">{short(j.spec_sha256)}</code> },
            { key: "evidence", header: "Evidence", cell: (j) => (j.evidence.length ? j.evidence.map((e) => <code key={e} className="mr-1 text-xs">{short(e)}</code>) : DASH) },
            { key: "created", header: "Queued", cell: (j) => <Timestamp iso={j.created_at} /> },
            { key: "error", header: "Error", wrap: true, cell: (j) => j.error ?? DASH },
          ]} />
        )}</QueryView>
      </Card>
    </div>
  );
}

function SubmitJob({ onDone }: { onDone: () => void }) {
  const t = useT();
  const inputs = useQuery({ queryKey: ["research-inputs"], queryFn: ({ signal }) => oneByOne(api.researchInputs, signal), staleTime: 60_000 });
  const [form, setForm] = useState({ strategy_version: "", dataset: "", cost_model: "", start: "2024-01-02", end: "2026-07-31", seed: "7" });
  const [message, setMessage] = useState<{ tone: Tone; text: string } | null>(null);
  const set = (key: keyof typeof form) => (e: ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setForm({ ...form, [key]: e.target.value });
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const spec: ResearchBacktestSpec = {
      format: "techi-research-job/1", kind: "backtest", strategy_version: form.strategy_version.trim(), dataset: form.dataset.trim(),
      cost_model: form.cost_model.trim(), seed: Number(form.seed),
      window: { start: `${form.start}T00:00:00Z`, end: `${form.end}T00:00:00Z` },
    };
    try {
      const job = await researchApi.submitJob(spec);
      setMessage({ tone: "ok", text: t("Job {id} is {state}.", { id: job.id.slice(0, 8), state: t(job.state) }) });
      onDone();
    } catch (failure) {
      setMessage({ tone: "bad", text: errorText(failure, t) });
    }
  };
  const options = (values: Array<{ value: string; label: string }>, key: keyof typeof form) => (
    values.length ? (
      <select className={FIELD} value={form[key]} onChange={set(key)}>
        <option value="">{t("Select…")}</option>
        {values.map((v) => <option key={v.value} value={v.value}>{v.label}</option>)}
      </select>
    ) : <input className={FIELD} value={form[key]} onChange={set(key)} placeholder="sha256" />
  );
  const data = inputs.data;
  const strategy = data?.strategies.find((s) => s.sha256 === form.strategy_version);
  const dataset = data?.dataset_details?.find((d) => d.sha256 === form.dataset);
  const plan = windowPlan(dataset, strategy);
  const pickDataset = (e: ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
    const next = data?.dataset_details?.find((d) => d.sha256 === e.target.value);
    const proposal = windowPlan(next, strategy);
    setForm({ ...form, dataset: e.target.value, ...(proposal ? { start: proposal.start, end: proposal.end } : {}) });
  };
  const pickStrategy = (e: ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
    const next = data?.strategies.find((s) => s.sha256 === e.target.value);
    const proposal = windowPlan(dataset, next);
    setForm({ ...form, strategy_version: e.target.value, ...(proposal ? { start: proposal.start, end: proposal.end } : {}) });
  };
  const datasetOptions = data?.dataset_details?.length
    ? data.dataset_details.map((d) => ({ value: d.sha256, label: datasetLabel(d) }))
    : (data?.datasets ?? []).map((d) => ({ value: d, label: short(d) }));
  const costOptions = data?.cost_details?.length
    ? data.cost_details.map((c) => ({ value: c.sha256, label: costLabel(c) }))
    : (data?.cost_models ?? []).map((c) => ({ value: c, label: short(c) }));
  return (
    <Card title="Queue a backtest" subtitle={t("Registered inputs only; a window reaching 2026-08-10 is refused (hold-out).")}>
      <form onSubmit={submit} className="grid gap-3 md:grid-cols-3">
        <label className="text-xs text-ink-3"><T>Strategy version</T>
          {data?.strategies.length ? (
            <select className={FIELD} value={form.strategy_version} onChange={pickStrategy}>
              <option value="">{t("Select…")}</option>
              {data.strategies.map((s) => <option key={s.sha256} value={s.sha256}>{strategyLabel(s)}</option>)}
            </select>
          ) : <input className={FIELD} value={form.strategy_version} onChange={set("strategy_version")} placeholder="sha256" />}
        </label>
        <label className="text-xs text-ink-3"><T>Dataset</T>
          {datasetOptions.length ? (
            <select className={FIELD} value={form.dataset} onChange={pickDataset}>
              <option value="">{t("Select…")}</option>
              {datasetOptions.map((v) => <option key={v.value} value={v.value}>{v.label}</option>)}
            </select>
          ) : <input className={FIELD} value={form.dataset} onChange={set("dataset")} placeholder="sha256" />}
        </label>
        <label className="text-xs text-ink-3"><T>Cost model</T>
          {options(costOptions, "cost_model")}
        </label>
        <label className="text-xs text-ink-3"><T>Window start (UTC)</T><input type="date" className={FIELD} value={form.start} min={plan?.earliest} max={plan?.latest ?? "2026-08-09"} onChange={set("start")} /></label>
        <label className="text-xs text-ink-3"><T>Window end (UTC)</T><input type="date" className={FIELD} value={form.end} min={plan?.earliest} max={plan?.latest ?? "2026-08-09"} onChange={set("end")} /></label>
        <label className="text-xs text-ink-3"><T>Seed</T><input type="number" min={0} className={FIELD} value={form.seed} onChange={set("seed")} /></label>
        {dataset && (
          <p className="md:col-span-3 text-xs text-ink-3" data-testid="window-plan">
            {t("Data {first} → {last} UTC (class {cls}).", { first: day(dataset.first_bar), last: day(dataset.last_bar), cls: dataset.span_class ?? "?" })}{" "}
            {strategy?.warmup_bars
              ? t("Warm-up: at least {bars} {tf} bars before the window start; earliest start {earliest}.", { bars: strategy.warmup_bars, tf: strategy.timeframe ?? "", earliest: plan?.earliest ?? "?" })
              : t("Warm-up uses the bars before the window start.")}{" "}
            {t("The window must stay inside this dataset; the server re-checks the span register (U, V and H are refused).")}
          </p>
        )}
        <div className="md:col-span-3 flex items-center gap-3">
          <Button type="submit" tone="primary"><T>Queue job</T></Button>
          {message && <span role="status" className={message.tone === "ok" ? "text-xs text-emerald-500" : "text-xs text-rose-500"}>{message.text}</span>}
          {data && !data.configured && <span className="text-xs text-ink-3"><T>The research input store is not configured: enter the sha256 values.</T></span>}
        </div>
      </form>
    </Card>
  );
}

const TF_MINUTES: Record<string, number> = { M1: 1, M5: 5, M15: 15, M30: 30, H1: 60, H4: 240, D1: 1440 };
const day = (iso: string | null | undefined) => (iso ? iso.slice(0, 10) : "?");

function strategyLabel(s: ResearchInputStrategy): string {
  const name = s.strategy_id ?? short(s.sha256);
  const version = s.version ?? s.label;
  return [name, version ? `v${version}` : null, s.timeframe].filter(Boolean).join(" · ");
}

function datasetLabel(d: ResearchInputDataset): string {
  const tf = (d.timeframe ?? "").replace("PERIOD_", "");
  return [d.symbol, tf, d.source, `${day(d.first_bar)} → ${day(d.last_bar)}`, d.span_class].filter(Boolean).join(" · ");
}

function costLabel(c: ResearchInputCost): string {
  const commission = c.commission_zero_reason ? "0 USD (cost in spread)" : c.commission_per_lot_round_turn != null ? `${c.commission_per_lot_round_turn} USD/lot RT` : null;
  return [c.name ?? c.profile ?? short(c.sha256), c.scenario, commission].filter(Boolean).join(" · ");
}

/** The window the dataset allows for this strategy: warm-up bars first (whole days, rounded up), the last bar's day as the end. */
function windowPlan(d: ResearchInputDataset | undefined, s: ResearchInputStrategy | undefined): { earliest: string; latest: string; start: string; end: string } | null {
  if (!d?.first_bar || !d.last_bar) return null;
  const minutes = (s?.warmup_bars ?? 0) * (TF_MINUTES[s?.timeframe ?? ""] ?? 1);
  const first = new Date(d.first_bar);
  const warmDays = Math.ceil(minutes / (60 * 23)) + 1; // about 23 trading hours a day, plus the first partial day
  const earliest = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth(), first.getUTCDate() + warmDays));
  const latest = day(d.last_bar);
  const start = earliest.toISOString().slice(0, 10);
  if (start >= latest) return null;
  return { earliest: start, latest, start, end: latest };
}

// ------------------------------------------------------------------------------------------ evidence
export function EvidencePanel({ ask, compare, toggle, storeReady }: { ask: Ask; compare: string[]; toggle: (id: string) => void; storeReady: boolean }) {
  const t = useT();
  const [selected, setSelected] = useSearchParam("evidence");
  const list = useQuery({ queryKey: ["research-evidence"], queryFn: () => api.researchEvidence({ limit: 200 }), refetchInterval: useRefresh() });
  const upload = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const content = await fileBase64(file);
    ask({
      title: t("Import sealed evidence"),
      detail: t("{name} is validated against the evidence contract (hashes, provenance, hold-out, allow-list) before anything is recorded.", { name: file.name }),
      confirmLabel: t("Import"),
      run: (reauth) => researchApi.importEvidence(reauth, file.name, content),
    });
  };
  return (
    <div className="space-y-4">
      <Card title="Sealed evidence" subtitle={t("techi-research-evidence/1 bundles; Docker and native sources are never equivalent.")} actions={
        storeReady
          ? <label className="cursor-pointer text-xs text-ink"><input type="file" accept=".zip" className="hidden" onChange={(e) => void upload(e)} aria-label={t("Import a sealed bundle")} /><T>Import a sealed bundle</T></label>
          : <span className="text-xs text-ink-3"><T>Import needs the evidence store</T></span>
      }>
        <QueryView query={list}>{(data) => (
          <DataTable<ResearchEvidenceSummary> rows={data.evidence} rowKey={(r) => r.evidence_id} selected={selected} onRowClick={(r) => setSelected(r.evidence_id)}
            empty={<EmptyState compact title="No evidence imported yet" />} columns={[
              { key: "cmp", header: "Compare", cell: (r) => <input type="checkbox" aria-label={t("Compare")} checked={compare.includes(r.evidence_id)} onClick={(e) => e.stopPropagation()} onChange={() => toggle(r.evidence_id)} /> },
              { key: "id", header: "Evidence", cell: (r) => <code className="text-xs">{short(r.evidence_id)}</code> },
              { key: "source", header: "Source", cell: (r) => t(SOURCE[r.source] ?? r.source) },
              { key: "window", header: "Window", cell: (r) => `${r.window_start.slice(0, 10)} → ${r.window_end.slice(0, 10)}` },
              { key: "trades", header: "Trades", align: "right", cell: (r) => r.trades },
              { key: "net", header: "Net", align: "right", cell: (r) => money(r.net) },
              { key: "statuses", header: "Statuses", wrap: true, cell: (r) => <StatusSet statuses={{ engineering: r.engineering_verdict, financial: r.financial_verdict, qualification: "not_qualified", eligibility: r.eligibility_status, learning_eligible: r.learning_eligible, promotion_eligible: false }} /> },
            ]} />
        )}</QueryView>
      </Card>
      {selected && <EvidenceDetail id={selected} />}
    </div>
  );
}

function EvidenceDetail({ id }: { id: string }) {
  const t = useT();
  const detail = useQuery({ queryKey: ["research-evidence", id], queryFn: () => api.researchEvidenceDetail(id) });
  const equity = useQuery({ queryKey: ["research-equity", id], queryFn: () => api.researchEquity(id) });
  const trades = useQuery({ queryKey: ["research-trades", id], queryFn: () => api.researchTrades(id) });
  return (
    <QueryView query={detail}>{(d) => {
      const m = d.metrics as Record<string, number | null>;
      return (
        <div className="space-y-4">
          <Card title={t("Evidence {id}", { id: short(d.evidence_id) })} subtitle={t(SOURCE[d.source] ?? d.source)}>
            <div className="space-y-3">
              <StatusSet statuses={{ engineering: d.engineering_verdict, financial: d.financial_verdict, qualification: "not_qualified", eligibility: d.eligibility_status, learning_eligible: d.learning_eligible, promotion_eligible: false }} />
              <KpiRow>
                <KpiTile label="Net" value={money(m.net)} />
                <KpiTile label="Profit factor" value={formatNumber(m.profit_factor, 2)} />
                <KpiTile label="Expectancy" value={money(m.expectancy)} />
                <KpiTile label="Win rate" value={formatPercent(m.win_rate, 1)} />
                <KpiTile label="Trades" value={d.trades} />
                <KpiTile label="Max drawdown" value={formatNumber(m.max_drawdown, 2)} />
              </KpiRow>
            </div>
          </Card>
          <Card title="Equity and drawdown" subtitle={t("Cumulative trade net from trades.csv, not a broker balance.")}>
            <QueryView query={equity}>{(e) => (
              <LineChart label="Equity and drawdown" series={[
                { name: t("Cumulative net"), className: "stroke-ink", points: e.points.filter((p) => p.t).map((p) => ({ t: Date.parse(p.t!), v: p.equity })) },
                { name: t("Drawdown"), className: "stroke-rose-400", points: e.points.filter((p) => p.t).map((p) => ({ t: Date.parse(p.t!), v: p.drawdown })) },
              ]} />
            )}</QueryView>
          </Card>
          <DiagnosticsCard id={id} />
          <Card title="Trades">
            <QueryView query={trades}>{(tr) => (
              <DataTable rows={tr.trades} rowKey={(r) => String(r.seq)} dense columns={[
                { key: "seq", header: "#", align: "right", cell: (r) => r.seq },
                { key: "side", header: "Side", cell: (r) => String(r.side) },
                { key: "entry", header: "Entry", cell: (r) => String(r.entry_time) },
                { key: "exit", header: "Exit", cell: (r) => String(r.exit_time) },
                { key: "volume", header: "Volume", align: "right", cell: (r) => String(r.volume) },
                { key: "reason", header: "Exit reason", cell: (r) => String(r.exit_reason || DASH) },
                { key: "net", header: "Net", align: "right", cell: (r) => String(r.net) },
              ]} />
            )}</QueryView>
          </Card>
          <Card title="Provenance and integrity">
            <KeyValue items={[
              [t("Evidence id"), <code key="e" className="break-all text-xs">{d.evidence_id}</code>],
              [t("Bundle sha256"), <code key="b" className="break-all text-xs">{d.raw.bundle_sha256}</code>],
              [t("Stored as"), <code key="s" className="break-all text-xs">{d.raw.storage_ref}</code>],
              [t("Strategy version"), <code key="v" className="break-all text-xs">{d.strategy_version}</code>],
              [t("Package"), d.package_id ?? DASH],
              [t("EX5"), short(d.engine.ex5_sha256)],
              [t("Terminal build"), d.engine.terminal_build ?? DASH],
              [t("Engine image"), short(d.engine.image)],
              [t("Dataset"), `${d.instrument} ${d.timeframe} · ${short(d.dataset_sha256)} · ${t(d.data_authorization)}`],
              [t("Window"), `${d.window_start.slice(0, 10)} → ${d.window_end.slice(0, 10)}`],
              [t("Imported"), <Timestamp key="i" iso={d.imported_at} relative={false} />],
            ]} />
            <TechDetails summary={t("Files and limitations")}>
              <ul className="space-y-1 text-xs">
                {Object.entries(d.files).map(([name, f]) => <li key={name}><code>{name}</code> · {f.bytes} B · <code>{short(f.sha256)}</code></li>)}
                {d.eligibility.limitations.map((l) => <li key={l} className="text-ink-3">{l}</li>)}
              </ul>
            </TechDetails>
          </Card>
        </div>
      );
    }}</QueryView>
  );
}

// ------------------------------------------------------------------------------------------ compare
const COMPARE_LABELS: Record<string, string> = {
  trades: "Trades", wins: "Wins", losses: "Losses", net: "Net", gross_profit: "Gross profit", gross_loss: "Gross loss",
  profit_factor: "Profit factor", expectancy: "Expectancy", win_rate: "Win rate", max_drawdown: "Max drawdown",
  commission: "Commission", swap: "Swap",
};

export function ComparePanel({ ids, clear }: { ids: string[]; clear: () => void }) {
  const t = useT();
  const query = useQuery({ queryKey: ["research-compare", ids], queryFn: () => api.researchCompare(ids), enabled: ids.length >= 2 });
  if (ids.length < 2) return <EmptyState title="Select two to six evidence records to compare"><T>Use the Compare boxes in the Evidence tab.</T></EmptyState>;
  return (
    <Card title="Strategy and version comparison" actions={<Button onClick={clear}><T>Clear</T></Button>}>
      <QueryView query={query}>{(data) => (
        <div className="space-y-3">
          <Notice tone="info" title="Native and Docker sources are never equivalent"><T>Values are shown side by side, never merged or ranked as a qualification.</T></Notice>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead><tr><th className="p-2 text-left text-xs text-ink-3"><T>Metric</T></th>{data.items.map((i) => <th key={i.evidence_id} className="p-2 text-right text-xs"><code>{short(i.evidence_id)}</code><div className="text-ink-3">{t(SOURCE[i.source] ?? i.source)}</div></th>)}</tr></thead>
              <tbody>
                {data.metrics.map((k) => (
                  <tr key={k} className="border-t border-line"><td className="p-2 text-ink-2">{t(COMPARE_LABELS[k] ?? k)}</td>
                    {data.items.map((i) => <td key={i.evidence_id} className="p-2 text-right tabular-nums">{k === "win_rate" ? formatPercent(i.values[k], 1) : formatNumber(i.values[k], 2)}</td>)}</tr>
                ))}
                <tr className="border-t border-line"><td className="p-2 text-ink-2"><T>Statuses</T></td>{data.items.map((i) => <td key={i.evidence_id} className="p-2"><StatusSet statuses={i.statuses} /></td>)}</tr>
              </tbody>
            </table>
          </div>
        </div>
      )}</QueryView>
    </Card>
  );
}

// ------------------------------------------------------------------------------------------ legacy
export function LegacyPanel() {
  const t = useT();
  const query = useQuery({ queryKey: ["research-legacy"], queryFn: api.researchLegacy, refetchInterval: useRefresh() });
  return (
    <div className="space-y-4">
      <Notice tone="warn" title="LEGACY_UNVERIFIED: historical reference only">
        <T>These archives predate the evidence contract: no EX5 or terminal binding, never sealed, never learning- or promotion-eligible. They are kept unchanged for diagnostics.</T>
      </Notice>
      <Card title="Legacy archives">
        <QueryView query={query}>{(data) => (
          <DataTable rows={data.legacy} rowKey={(r) => r.id} empty={<EmptyState compact title="No legacy archives" />} columns={[
            { key: "label", header: "Label", cell: (r) => r.label },
            { key: "class", header: "Classification", cell: () => <Badge tone="warn">LEGACY_UNVERIFIED</Badge> },
            { key: "strategy", header: "Strategy", cell: (r) => r.strategy_id ?? DASH },
            { key: "sha", header: "Archive sha256", cell: (r) => <code className="text-xs">{short(r.id)}</code> },
            { key: "rows", header: "Trade rows", align: "right", cell: (r) => String(r.summary.trades_rows ?? DASH) },
            { key: "note", header: "Note", wrap: true, cell: (r) => r.note },
          ]} />
        )}</QueryView>
        <p className="mt-2 text-xs text-ink-3">{t("Summaries are computed from the archive's own files and are not verified.")}</p>
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ native Windows workflow
export function WindowsPanel({ ask, ready }: { ask: Ask; ready: boolean }) {
  const t = useT();
  const query = useQuery({ queryKey: ["research-packages"], queryFn: api.researchPackages, refetchInterval: useRefresh() });
  const pick = (title: string, run: (content: string, name: string) => (reauth: { password?: string; code?: string }) => Promise<unknown>) =>
    async (e: ChangeEvent<HTMLInputElement>) => {
      const file = e.target.files?.[0];
      e.target.value = "";
      if (!file) return;
      const content = await fileBase64(file);
      ask({ title, detail: file.name, confirmLabel: t("Continue"), run: run(content, file.name) });
    };
  return (
    <div className="space-y-4">
      <Notice tone="info" title="Native Windows tests are manual">
        <T>AQ builds the package on the host; the operator runs it by hand on Windows and returns the collection. MT5 is never started remotely and no account credential is ever part of a package.</T>
      </Notice>
      <QueryView query={query}>{(data) => (
        <>
          <Card title="Workflow">
            <ol className="list-decimal space-y-1 pl-5 text-sm">{data.steps.map((s) => <li key={s}>{t(s)}</li>)}</ol>
            <div className="mt-3">
              {ready
                ? <label className="cursor-pointer text-xs text-ink"><input type="file" accept=".zip" className="hidden" aria-label={t("Register an issued package")}
                    onChange={(e) => void pick(t("Register an issued package"), (c, n) => (r) => researchApi.registerPackage(r, n, c))(e)} /><T>Register an issued package</T></label>
                : <span className="text-xs text-ink-3"><T>Registration needs the evidence store and the EX5 allow-list</T></span>}
            </div>
          </Card>
          <Card title="Issued packages">
            <DataTable<ResearchPackage> rows={data.packages} rowKey={(p) => p.package_id} empty={<EmptyState compact title="No packages registered" />} columns={[
              { key: "id", header: "Package", cell: (p) => p.package_id },
              { key: "rev", header: "Revision", align: "right", cell: (p) => p.revision },
              { key: "ex5", header: "EX5", cell: (p) => <code className="text-xs">{short(p.ex5_sha256)}</code> },
              { key: "window", header: "Tester window", cell: (p) => `${String(p.spec.from_date ?? DASH)} → ${String(p.spec.to_date ?? DASH)}` },
              { key: "state", header: "State", cell: (p) => <Badge tone={p.state === "evidence_imported" ? "ok" : "info"}>{p.state === "evidence_imported" ? t("Evidence imported") : t("Awaiting collection")}</Badge> },
              { key: "seal", header: "Collection", cell: (p) => (p.state === "awaiting_collection" && ready
                ? <label className="cursor-pointer text-xs text-ink"><input type="file" accept=".zip" className="hidden" aria-label={t("Seal a collection")}
                    onChange={(e) => void pick(t("Seal and import the collection"), (c, n) => (r) => researchApi.sealCollection(r, p.package_id, n, c))(e)} /><T>Seal a collection</T></label>
                : (p.evidence_id ? <code className="text-xs">{short(p.evidence_id)}</code> : DASH)) },
            ]} />
          </Card>
        </>
      )}</QueryView>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ A5 learning
const HYPOTHESIS: Record<HypothesisStatus, Tone> = { proposed: "neutral", under_test: "info", supported: "ok", rejected: "bad", retired: "neutral" };
const pct = (v: number | null | undefined) => formatPercent(v ?? null, 1);

function GroupTable({ title, groups }: { title: string; groups: Record<string, DiagnosticsGroup> }) {
  const rows = Object.entries(groups).map(([key, g]) => ({ key, ...g }));
  if (!rows.length) return null;
  return (
    <div>
      <p className="mb-1 text-xs font-medium text-ink-2"><T>{title}</T></p>
      <DataTable rows={rows} rowKey={(r) => r.key} dense columns={[
        { key: "key", header: "Group", cell: (r) => r.key },
        { key: "trades", header: "Trades", align: "right", cell: (r) => r.trades },
        { key: "net", header: "Net", align: "right", cell: (r) => money(r.net) },
        { key: "win", header: "Win rate", align: "right", cell: (r) => pct(r.win_rate) },
        { key: "exp", header: "Expectancy", align: "right", cell: (r) => money(r.expectancy) },
        { key: "r", header: "Mean R", align: "right", cell: (r) => formatNumber(r.mean_r, 2) },
      ]} />
    </div>
  );
}

/** A5: structured diagnostics of one evidence record; what the evidence does not carry is shown as unavailable. */
function DiagnosticsCard({ id }: { id: string }) {
  const t = useT();
  const d = useQuery({ queryKey: ["research-diagnostics", id], queryFn: () => api.researchDiagnostics(id) });
  return (
    <Card title="Diagnostics" subtitle={t("Computed from this evidence only: never a qualification, promotion, PAPER or DEMO permission.")}>
      <QueryView query={d}>{(x) => (
        <div className="space-y-4">
          <KpiRow>
            <KpiTile label="Expectancy" value={money(x.summary.expectancy)} />
            <KpiTile label="Payoff ratio" value={formatNumber(x.summary.payoff_ratio, 2)} />
            <KpiTile label="Mean R" value={formatNumber(x.r.mean, 2)} />
            <KpiTile label="Longest losing run" value={x.summary.longest_losing_run} />
            <KpiTile label="MFE (R, mean)" value={x.excursions ? formatNumber(x.excursions.mfe_r.mean, 2) : DASH} />
            <KpiTile label="MAE (R, mean)" value={x.excursions ? formatNumber(x.excursions.mae_r.mean, 2) : DASH} />
          </KpiRow>
          <div>
            <p className="mb-1 text-xs font-medium text-ink-2"><T>Failure reasons</T></p>
            {x.failure_reasons.length === 0 ? <p className="text-xs text-ink-3"><T>None of the taxonomy rules fired.</T></p> : (
              <ul className="space-y-1 text-xs">
                {x.failure_reasons.map((f) => (
                  <li key={f.code}><Badge tone="warn">{f.code}</Badge> <span className="text-ink-3">{t("{metric} = {value} (threshold {threshold}): {detail}", { metric: f.metric, value: String(f.value), threshold: String(f.threshold), detail: f.detail })}</span></li>
                ))}
              </ul>
            )}
          </div>
          <Grid className="lg:grid-cols-2">
            <GroupTable title="Sessions (UTC, DST-aware)" groups={x.sessions} />
            <GroupTable title="Exit reasons" groups={x.exits} />
            <GroupTable title="Sides" groups={x.sides} />
            <GroupTable title="Months" groups={x.months} />
          </Grid>
          <KeyValue items={[
            [t("Costs"), x.costs.in_fill_prices ? t("inside the fill prices (not itemized)") : `${t("commission")} ${money(x.costs.commission)} · ${t("spread")} ${money(x.costs.spread_cost)} · ${t("slippage")} ${money(x.costs.slippage_cost)} · ${t("swap")} ${money(x.costs.swap)}`],
            [t("R basis"), `${x.r.basis} (${x.r.trades_with_r}/${x.r.trades_with_r + x.r.trades_without_r})`],
            [t("Drawdown"), `${formatNumber(x.summary.max_drawdown, 2)} · ${x.summary.drawdown_basis}`],
          ]} />
          {x.profiles && (
            <div>
              <p className="mb-1 text-xs font-medium text-ink-2"><T>Research versus deployment profile</T></p>
              <DataTable rows={(["RESEARCH", "DEPLOYMENT_PARITY"] as const).map((k) => ({ k, ...x.profiles![k] }))} rowKey={(r) => r.k} dense columns={[
                { key: "k", header: "Profile", cell: (r) => r.k },
                { key: "taken", header: "Trades taken", align: "right", cell: (r) => `${r.trades_taken} / ${r.trades_taken + r.trades_not_taken}` },
                { key: "net", header: "Net", align: "right", cell: (r) => money(r.net_taken) },
                { key: "dd", header: "Max drawdown", align: "right", cell: (r) => pct(r.max_drawdown_fraction) },
                { key: "latch", header: "Latch", cell: (r) => (r.latch.fired ? t("fired") : t("not fired")) },
                { key: "breaches", header: "Breaches recorded", align: "right", cell: (r) => r.breaches.length },
              ]} />
              <p className="mt-1 text-xs text-ink-3">{t("Span: {label}. RESEARCH results are never promotion-eligible.", { label: x.span?.label ?? DASH })}</p>
            </div>
          )}
          {Object.keys(x.unavailable).length > 0 && (
            <Notice tone="info" title="Not in this evidence">
              <ul className="text-xs">{Object.entries(x.unavailable).map(([k, v]) => <li key={k}><code>{k}</code>: {v}</li>)}</ul>
            </Notice>
          )}
        </div>
      )}</QueryView>
    </Card>
  );
}

/** A5: strategy comparison (sources never pooled, never ranked), the failure taxonomy and hypothesis tracking. */
/** Learning (C2): ONE monitoring view of the existing learning services; nothing here starts an improvement (the
 * campaigns do, through the factory generator). Tier D (development diagnostics), G (reproduced) and X (restricted)
 * stay apart. */
export function LearningMonitor() {
  const t = useT();
  return (
    <LearningGate>{(l) => (
      <div className="space-y-4">
        <Notice tone="info" title="Research view, not a qualification">{t(l.notice)}</Notice>
        {l.development && <DevelopmentLearningCard d={l.development} hypotheses={l.hypotheses} />}
        <LessonsCard lessons={l.lessons} />
        <Card title="Strategy comparison" subtitle={t("One row per evidence record; Docker engine and native MT5 tester results are never pooled or ranked.")}>
          {l.comparison.strategies.length === 0 ? <EmptyState title="No accepted evidence yet" /> : l.comparison.strategies.map((s) => (
            <div key={s.strategy_version} className="mb-4 space-y-2">
              <p className="text-xs"><T>Strategy version</T> <code>{short(s.strategy_version)}</code></p>
              {Object.entries(s.by_source).map(([source, rows]) => (
                <div key={source}>
                  <p className="mb-1 text-xs text-ink-3">{t(SOURCE[source] ?? source)}</p>
                  <DataTable rows={rows} rowKey={(r) => r.evidence_id} dense columns={[
                    { key: "id", header: "Evidence", cell: (r) => <code>{short(r.evidence_id)}</code> },
                    { key: "auth", header: "Data", cell: (r) => t(r.data_authorization) },
                    { key: "trades", header: "Trades", align: "right", cell: (r) => r.trades },
                    { key: "net", header: "Net", align: "right", cell: (r) => money(r.net) },
                    { key: "exp", header: "Expectancy", align: "right", cell: (r) => money(r.expectancy) },
                    { key: "pf", header: "Profit factor", align: "right", cell: (r) => formatNumber(r.profit_factor, 2) },
                    { key: "dd", header: "Max drawdown", align: "right", cell: (r) => formatNumber(r.max_drawdown, 2) },
                    { key: "r", header: "Mean R", align: "right", cell: (r) => formatNumber(r.mean_r, 2) },
                    { key: "fail", header: "Failure reasons", cell: (r) => r.failure_reasons.join(", ") || DASH },
                  ]} />
                </div>
              ))}
            </div>
          ))}
        </Card>
        <AccountingCard l={l} />
        <QualificationCard l={l} />
        <Card title="Dataset visibility (OD-18)" subtitle={`${l.spans.format} · ${short(l.spans.sha256)}`}>
          <DataTable rows={l.spans.spans} rowKey={(r) => r.id} dense columns={[
            { key: "id", header: "Span", cell: (r) => r.id },
            { key: "class", header: "Class", cell: (r) => <Badge tone={r.span_class === "D" ? "ok" : r.span_class === "H" ? "bad" : "warn"}>{r.span_class}</Badge> },
            { key: "label", header: "Meaning", cell: (r) => t(r.label) },
            { key: "from", header: "From", cell: (r) => r.start.slice(0, 16) },
            { key: "to", header: "To", cell: (r) => r.end ? r.end.slice(0, 16) : t("open") },
          ]} />
          {l.spans.validation_spans.length === 0 && <p className="mt-2 text-xs text-ink-3"><T>No validation span is registered: validation stays blocked until A6 data are authorized.</T></p>}
        </Card>
        <Card title="Failure taxonomy" subtitle={l.taxonomy.format}>
          <KeyValue items={Object.entries(l.taxonomy.thresholds).map(([k, v]) => [k, String(v)] as [string, string])} />
        </Card>
        <Card title="Blocked until decided">
          <ul className="space-y-1 text-xs text-ink-3">{Object.entries(l.blocked).map(([k, v]) => <li key={k}><code>{k}</code>: {v}</li>)}</ul>
        </Card>
      </div>
    )}</LearningGate>
  );
}

/** Tier D: the development lessons of eligible evidence and every improvement round of the campaigns. */
function DevelopmentLearningCard({ d, hypotheses }: { d: NonNullable<ResearchLearning["development"]>; hypotheses: HypothesisView[] }) {
  const t = useT();
  const st = useServerText();
  const eligible = d.records.filter((r) => r.eligible);
  const improvement = hypotheses.filter((h) => h.content.source === "campaign_ai");
  return (
    <Card title="Development learning (tier D)" subtitle={t("techi-dev-lesson/1: development-only diagnostics of eligible D evidence, used by the campaigns' improvement rounds. Tier G (reproduced) and tier X (restricted) observations are listed in the lesson registry and are never reclassified.")}>
      <KeyValue items={[
        [t("Eligible evidence records"), `${eligible.length} / ${d.records.length}`],
        [t("Development lessons"), eligible.reduce((n, r) => n + r.lessons.length, 0)],
        [t("Improvement rounds"), d.rounds.length],
        [t("Policy"), short(d.policy_sha256)],
      ]} />
      <ul className="mt-2 space-y-1 text-xs text-ink-3">{Object.entries(d.tiers).map(([k, v]) => <li key={k}><b>{t("Tier")} {k}</b>: {t(v)}</li>)}</ul>
      {d.attribution && (
        <KeyValue items={[
          [t("Lessons linked to candidates"), `${d.attribution.totals.lessons} · ${d.attribution.totals.candidates} ${t("candidates")}`],
          [t("Candidates with complete evidence (technical)"), d.attribution.totals.technical.evaluated_with_evidence],
          [t("Candidates with positive net (development data)"), d.attribution.totals.financial.positive_net],
          [t("Development pass"), d.attribution.totals.financial.development_pass],
          [t("Predictions held / failed"), `${d.attribution.totals.predictions.held} / ${d.attribution.totals.predictions.failed}`],
        ]} />
      )}
      {d.attribution && <p className="mt-1 text-xs text-ink-3">{st(d.attribution.notice)} {st(d.attribution.links)}</p>}
      {d.weaknesses && (
        <TechDetails summary={t("Recurring weaknesses and execution costs by timeframe")}>
          <p className="mb-2 text-xs text-ink-3"><T>Informational, derived on read: never a gate, a filter or a blacklist. Spread and slippage are modeled costs derived from the recorded fills.</T></p>
          <p className="mb-2 text-xs text-ink-3">{st(d.weaknesses.notice)}</p>
          <DataTable rows={Object.entries(d.weaknesses.timeframes).map(([tf, x]) => ({ tf, ...x }))} rowKey={(r) => r.tf} dense columns={[
            { key: "tf", header: "Timeframe", cell: (r) => r.tf },
            { key: "v", header: "Versions with complete evidence", align: "right", cell: (r) => r.evaluated_with_evidence },
            { key: "pass", header: "Development pass", align: "right", cell: (r) => r.development_pass },
            { key: "rec", header: "Recurring weaknesses", wrap: true, cell: (r) => r.recurring.join(", ") || DASH },
            { key: "spread", header: "Spread", align: "right", cell: (r) => (r.execution_costs ? money(r.execution_costs.spread_cost) : DASH) },
            { key: "slip", header: "Slippage", align: "right", cell: (r) => (r.execution_costs ? money(r.execution_costs.slippage_cost) : DASH) },
            { key: "com", header: "Commission", align: "right", cell: (r) => (r.execution_costs ? money(r.execution_costs.commission) : DASH) },
            { key: "share", header: "Cost share of gross before costs", align: "right", cell: (r) => formatPercent(r.execution_costs?.share_of_gross_before_execution ?? null) },
          ]} />
        </TechDetails>
      )}
      {d.market_adjusted && (
        <TechDetails summary={t("Results without the market's own move")}>
          <p className="mb-2 text-xs text-ink-3"><T>Development data only, never a gate and never sent to the generator. The benchmark is the median of random strategies with the same trade count, sides, holding times, volumes and costs.</T></p>
          <DataTable rows={Object.entries(d.market_adjusted.timeframes).map(([tf, x]) => ({ tf, ...x }))} rowKey={(r) => r.tf} dense columns={[
            { key: "tf", header: "Timeframe", cell: (r) => r.tf },
            { key: "n", header: "Versions", align: "right", cell: (r) => r.versions },
            { key: "out", header: "Too few trades or no data", align: "right", cell: (r) => r.small_sample + r.unavailable },
            { key: "net", header: "Positive net", align: "right", cell: (r) => r.net_positive },
            { key: "without", header: "Positive without the market", align: "right", cell: (r) => r.net_positive_without_market },
            { key: "bench", header: "Above the matched benchmark", align: "right", cell: (r) => `${r.above_benchmark} / ${r.compared}` },
            { key: "both", header: "All three", align: "right", cell: (r) => r.net_positive_and_both },
          ]} />
          <DataTable rows={d.records.filter((r) => r.eligible && r.market?.status === "available")} rowKey={(r) => r.evidence_id} dense columns={[
            { key: "v", header: "Strategy version", cell: (r) => <code>{short(r.strategy_version)}</code> },
            { key: "tf", header: "Timeframe", cell: (r) => r.timeframe ?? DASH },
            { key: "net", header: "Net", align: "right", cell: (r) => money(r.market?.whole?.net ?? null) },
            { key: "market", header: "Market part", align: "right", cell: (r) => money(r.market?.whole?.market_part ?? null) },
            { key: "without", header: "Net without the market", align: "right", cell: (r) => money(r.market?.whole?.net_without_market ?? null) },
            { key: "buy", header: "BUY without the market", align: "right", cell: (r) => money(r.market?.by_side?.buy.net_without_market ?? null) },
            { key: "sell", header: "SELL without the market", align: "right", cell: (r) => money(r.market?.by_side?.sell.net_without_market ?? null) },
            { key: "bench", header: "Net above the benchmark", align: "right", cell: (r) => money(r.market?.benchmark?.net_above_benchmark ?? null) },
          ]} />
          <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-ink-3">{d.market_adjusted.limitations.map((x) => <li key={x}>{st(x)}</li>)}</ul>
        </TechDetails>
      )}
      <TechDetails summary={t("Lessons by evidence record")}>
        <DataTable rows={d.records} rowKey={(r) => r.evidence_id} dense columns={[
          { key: "id", header: "Evidence", cell: (r) => <code>{short(r.evidence_id)}</code> },
          { key: "v", header: "Strategy version", cell: (r) => <code>{short(r.strategy_version)}</code> },
          { key: "eligible", header: "Eligible", cell: (r) => <Badge tone={r.eligible ? "ok" : "neutral"}>{t(r.eligible ? "eligible" : "not eligible")}</Badge> },
          { key: "lessons", header: "Lessons", wrap: true, cell: (r) => r.eligible ? r.lessons.map((x) => x.kind).join(", ") || DASH : r.reasons.join("; ") },
        ]} />
      </TechDetails>
      <TechDetails summary={t("Improvement rounds and results")}>
        <DataTable rows={d.rounds} rowKey={(r) => `${r.campaign}-${r.id ?? r.source}-${r.status}`} dense empty={<EmptyState compact title="No improvement round yet" />} columns={[
          { key: "c", header: "Campaign", cell: (r) => r.campaign },
          { key: "kind", header: "Kind", cell: (r) => t(r.kind === "generate" ? "generation" : "improvement") },
          { key: "source", header: "Improves", cell: (r) => (r.source ? <code>{short(r.source)}</code> : DASH) },
          { key: "status", header: "Status", cell: (r) => t(r.status) },
          { key: "lessons", header: "Lessons used", align: "right", cell: (r) => r.lessons },
          { key: "versions", header: "New versions", align: "right", cell: (r) => r.versions.length },
          { key: "refused", header: "Rejected proposals", align: "right", cell: (r) => r.refused_proposals },
          { key: "reason", header: "Reason", wrap: true, cell: (r) => (r.error ? st(r.error) : DASH) },
        ]} />
      </TechDetails>
      <TechDetails summary={`${t("Improvement hypotheses")} · ${improvement.length}`}>
        <ul className="space-y-1 text-xs">{improvement.map((h) => <li key={h.key}><code>{h.key}</code> {h.content.title} · {t(h.content.status)}</li>)}</ul>
      </TechDetails>
    </Card>
  );
}

/** Advanced Tools: hypotheses (propose, status), experiments and the AI diagnostic agents (estimates). */
export function HypothesesPanel({ ask }: { ask: Ask }) {
  const t = useT();
  return (
    <LearningGate>{(l) => (
      <div className="space-y-4">
        <Card title="Hypotheses" subtitle={t("Each change is a new immutable version. Supported or rejected needs learning-eligible evidence of the same strategy.")}>
          {l.hypotheses.length === 0 ? <p className="text-xs text-ink-3"><T>No hypothesis yet.</T></p> : (
            <div className="space-y-3">{l.hypotheses.map((h) => <HypothesisRow key={h.key} h={h} edges={l.hypothesis_edges[h.content.status] ?? []} ask={ask} />)}</div>
          )}
          <ProposeHypothesis ask={ask} />
        </Card>
        <ExperimentsCard l={l} ask={ask} />
        <AgentsCard l={l} />
        <Card title="Failure taxonomy" subtitle={l.taxonomy.format}>
          <KeyValue items={Object.entries(l.taxonomy.thresholds).map(([k, v]) => [k, String(v)] as [string, string])} />
        </Card>
        <Card title="Blocked until decided">
          <ul className="space-y-1 text-xs text-ink-3">{Object.entries(l.blocked).map(([k, v]) => <li key={k}><code>{k}</code>: {v}</li>)}</ul>
        </Card>
      </div>
    )}</LearningGate>
  );
}

export function HypothesisRow({ h, edges, ask }: { h: HypothesisView; edges: HypothesisStatus[]; ask: Ask }) {
  const t = useT();
  const [next, setNext] = useState<HypothesisStatus | "">("");
  const [reason, setReason] = useState("");
  const [refs, setRefs] = useState("");
  const [versions, setVersions] = useState("");
  const c = h.content;
  return (
    <div className="rounded-lg border border-line p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <code>{h.key}</code><span className="font-medium text-ink">{c.title}</span>
        <Badge tone={HYPOTHESIS[c.status]}>{t(c.status)}</Badge>
        <span className="text-ink-3">v{h.version}</span>
      </div>
      <p className="mt-1 text-ink-3">{c.mechanism}</p>
      <p className="mt-1"><T>Prediction</T>: <code>{c.prediction.metric}</code> {c.prediction.direction} {c.prediction.size} · <T>Falsified by</T>: {c.falsification}</p>
      {c.study && <p className="mt-1 text-ink-3"><T>Judged by</T>: {[c.study.criteria, c.study.baseline, c.study.dataset, c.study.stop_rule].filter(Boolean).join(" · ") || DASH}{c.study.trial_budget ? ` · ${t("at most {n} counted trials", { n: c.study.trial_budget })}` : ""}</p>}
      {c.evidence_refs.length > 0 && <p className="mt-1 text-ink-3"><T>Evidence</T>: {c.evidence_refs.map(short).join(", ")}</p>}
      {edges.length > 0 && (
        <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={(e) => {
          e.preventDefault();
          if (!next) return;
          const evidence_refs = refs.split(/[\s,]+/).filter(Boolean), applies_to = versions.split(/[\s,]+/).filter(Boolean);
          ask({ title: t("Move {key} to {status}", { key: h.key, status: t(next) }), confirmLabel: "Save",
            run: (r) => researchApi.hypothesisStatus(r, h.key, { status: next, reason, evidence_refs, ...(applies_to.length && next === "under_test" ? { applies_to } : {}), base_version: h.version }),
            done: () => { setNext(""); setReason(""); setRefs(""); setVersions(""); } });
        }}>
          <select className={FIELD} value={next} onChange={(e) => setNext(e.target.value as HypothesisStatus)} aria-label={t("New status")}>
            <option value="">{t("New status")}</option>
            {edges.filter((s) => c.applies_to.length > 0 || s !== "rejected").map((s) => <option key={s} value={s}>{t(s)}</option>)}
          </select>
          <input className={FIELD} placeholder={t("Reason")} value={reason} onChange={(e) => setReason(e.target.value)} />
          <input className={`${FIELD} font-mono`} placeholder={t("Evidence ids (sha256)")} value={refs} onChange={(e) => setRefs(e.target.value)} />
          {c.applies_to.length === 0 && next === "under_test" && <input className={`${FIELD} font-mono`} placeholder={t("Strategy version (sha256)")} value={versions} onChange={(e) => setVersions(e.target.value)} />}
          <Button type="submit" disabled={!next || reason.trim().length < 3 || (next === "under_test" && c.applies_to.length === 0 && !versions.trim())}><T>Save</T></Button>
        </form>
      )}
    </div>
  );
}

export function ProposeHypothesis({ ask }: { ask: Ask }) {
  const t = useT();
  const empty = { title: "", mechanism: "", metric: "summary.expectancy", direction: "increase", size: "0", falsification: "", strategy: "", source: "operator", criteria: "", budget: "" };
  const [f, setF] = useState(empty);
  const set = (k: keyof typeof empty) => (e: ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setF({ ...f, [k]: e.target.value });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    ask({ title: "Propose hypothesis", confirmLabel: "Propose",
      run: (r) => researchApi.proposeHypothesis(r, { title: f.title, mechanism: f.mechanism, falsification: f.falsification, source: f.source,
        prediction: { metric: f.metric, direction: f.direction, size: Number(f.size) }, applies_to: f.strategy ? [f.strategy] : [],
        ...(f.criteria.trim() || f.budget ? { study: { ...(f.criteria.trim() ? { criteria: f.criteria.trim() } : {}), ...(f.budget ? { trial_budget: Number(f.budget) } : {}) } } : {}) }),
      done: () => setF(empty) });
  };
  return (
    <form onSubmit={submit} aria-label={t("Propose hypothesis")} className="mt-4 grid gap-2 sm:grid-cols-2">
      <input className={FIELD} placeholder={t("Title")} maxLength={120} value={f.title} onChange={set("title")} />
      <input className={`${FIELD} font-mono`} placeholder={t("Strategy version (sha256), empty before one exists")} value={f.strategy} onChange={set("strategy")} />
      <textarea className={`${FIELD} sm:col-span-2`} placeholder={t("Mechanism: why it should hold")} maxLength={2000} value={f.mechanism} onChange={set("mechanism")} />
      <input className={`${FIELD} font-mono`} placeholder={t("Metric, e.g. sessions.asia.expectancy")} value={f.metric} onChange={set("metric")} />
      <div className="flex gap-2">
        <select className={FIELD} value={f.direction} onChange={set("direction")} aria-label={t("Direction")}>
          {["increase", "decrease", "at_least", "at_most"].map((d) => <option key={d} value={d}>{t(d)}</option>)}
        </select>
        <input className={FIELD} inputMode="decimal" value={f.size} onChange={set("size")} aria-label={t("Size")} />
        <select className={FIELD} value={f.source} onChange={set("source")} aria-label={t("Source")}>
          {["operator", "external_research", "mt5_research"].map((d) => <option key={d} value={d}>{t(d)}</option>)}
        </select>
      </div>
      <textarea className={`${FIELD} sm:col-span-2`} placeholder={t("Falsification: the observation that rejects it")} maxLength={1000} value={f.falsification} onChange={set("falsification")} />
      <textarea className={`${FIELD} sm:col-span-2`} placeholder={t("Criteria: baseline, data and what counts as passed, before the test")} maxLength={1000} value={f.criteria} onChange={set("criteria")} />
      <input className={FIELD} type="number" min={1} max={100} placeholder={t("Counted trials at most")} value={f.budget} onChange={set("budget")} />
      <div className="sm:col-span-2">
        <Button type="submit" tone="primary" disabled={!f.title.trim() || !f.mechanism.trim() || !f.falsification.trim() || (f.strategy !== "" && !/^[0-9a-f]{64}$/.test(f.strategy))}><T>Propose hypothesis</T></Button>
      </div>
    </form>
  );
}

export function LessonsCard({ lessons }: { lessons: Lesson[] }) {
  const t = useT();
  return (
    <Card title="Lesson registry" subtitle={t("Deterministic observations from eligible evidence: correlations, never proven improvements. Only Tier-G lessons may ever reach a generator.")}>
      {lessons.length === 0 ? <p className="text-xs text-ink-3"><T>No lesson yet.</T></p> : (
        <DataTable rows={lessons} rowKey={(r) => r.lesson_id} dense columns={[
          { key: "pattern", header: "Pattern", cell: (r) => <span><Badge tone={r.pattern.kind === "failure" ? "warn" : "ok"}>{r.pattern.code}</Badge></span> },
          { key: "evidence", header: "Evidence", cell: (r) => r.evidence_refs.map(short).join(", ") },
          { key: "n", header: "Sample", align: "right", cell: (r) => r.uncertainty.sample_size },
          { key: "ci", header: "95% interval (net/trade)", cell: (r) => r.uncertainty.ci95 ? `${formatNumber(r.uncertainty.ci95[0], 2)} … ${formatNumber(r.uncertainty.ci95[1], 2)}` : DASH },
          { key: "tier", header: "Tier", cell: (r) => <Badge tone={r.tier === "G" ? "ok" : "neutral"} title={r.not_generator_visible_because.join("; ")}>{r.tier}</Badge> },
          { key: "span", header: "Span", cell: (r) => r.span_class },
          { key: "hyp", header: "Proposed hypothesis", cell: (r) => r.proposed_hypothesis.title },
        ]} />
      )}
    </Card>
  );
}

export function ExperimentsCard({ l, ask }: { l: ResearchLearning; ask: Ask }) {
  const t = useT();
  const [title, setTitle] = useState("");
  const [profile, setProfile] = useState("DEPLOYMENT_PARITY");
  const [trials, setTrials] = useState("");
  const [kind, setKind] = useState("independent_hypothesis");
  return (
    <Card title="Experiment history (OD-17)" subtitle={t("Immutable: a new version only appends trials. Every execution counts in N_raw; N_sel counts selection trials (stress scenarios and technical reruns excluded).")}>
      {l.experiments.length === 0 ? <p className="text-xs text-ink-3"><T>No experiment registered yet.</T></p> : (
        <DataTable rows={l.experiments} rowKey={(r) => r.key} dense columns={[
          { key: "key", header: "Experiment", cell: (r) => <code>{r.key}</code> },
          { key: "title", header: "Title", cell: (r) => r.content.title },
          { key: "profile", header: "Profile", cell: (r) => r.content.profile },
          { key: "trials", header: "Trials", align: "right", cell: (r) => r.content.trials.length },
          { key: "kinds", header: "Kinds", cell: (r) => [...new Set(r.content.trials.map((x) => x.kind))].join(", ") || DASH },
          { key: "v", header: "Version", align: "right", cell: (r) => r.version },
        ]} />
      )}
      <form className="mt-3 flex flex-wrap items-end gap-2" aria-label={t("Register experiment")} onSubmit={(e) => {
        e.preventDefault();
        const ids = trials.split(/[\s,]+/).filter(Boolean);
        ask({ title: "Register experiment", confirmLabel: "Register",
          run: (r) => researchApi.registerExperiment(r, { title, purpose: "development", profile, hypotheses: [], trials: ids.map((id) => ({ evidence_id: id, kind })) }),
          done: () => { setTitle(""); setTrials(""); } });
      }}>
        <input className={FIELD} placeholder={t("Title")} value={title} onChange={(e) => setTitle(e.target.value)} />
        <select className={FIELD} value={profile} onChange={(e) => setProfile(e.target.value)} aria-label={t("Profile")}>
          <option value="DEPLOYMENT_PARITY">{t("DEPLOYMENT_PARITY")}</option><option value="RESEARCH">{t("RESEARCH")}</option>
        </select>
        <select className={FIELD} value={kind} onChange={(e) => setKind(e.target.value)} aria-label={t("Trial kind")}>
          {l.trial_kinds.filter((k) => k !== "technical_rerun").map((k) => <option key={k} value={k}>{t(k)}</option>)}
        </select>
        <input className={`${FIELD} font-mono`} placeholder={t("Evidence ids (sha256)")} value={trials} onChange={(e) => setTrials(e.target.value)} />
        <Button type="submit" disabled={!title.trim()}><T>Register experiment</T></Button>
      </form>
    </Card>
  );
}

export function AccountingCard({ l }: { l: ResearchLearning }) {
  const t = useT();
  const a = l.trial_accounting;
  return (
    <Card title="Trial accounting for G4" subtitle={t("N_sel (statistical selection trials) binds G4; N_raw counts every backtest execution and is never reset. Mandatory stress scenarios and technical reruns are executions, not selection trials.")}>
      <KpiRow>
        <KpiTile label="Selection trials (N_sel, binding)" value={a.n_sel ?? DASH} />
        <KpiTile label="Backtest executions (N_raw)" value={a.n_raw} />
        <KpiTile label="Factory runs" value={a.components.factory_runs} />
        <KpiTile label="Research trials" value={a.components.research_trials} />
        <KpiTile label="Hold-out looks" value={a.components.holdout_looks ?? DASH} />
        <KpiTile label="N_eff (reported)" value={a.reported.research_n_eff.n_eff ?? DASH} />
        <KpiTile label="G4 minimum DSR" value={formatNumber(a.g4_min_dsr, 2)} />
      </KpiRow>
      <TechDetails summary={t("Methodology limitations")}><ul className="space-y-1 text-xs">{a.limitations.map((x) => <li key={x}>{x}</li>)}</ul></TechDetails>
      {a.selection && (
        <TechDetails summary={t("Selection units and representative Sharpe ratios")}>
          <KeyValue items={[
            [t("Methodology"), a.format ?? DASH], [t("Superseded"), a.superseded ?? DASH],
            [t("Factory trials"), a.selection.factory_trials], [t("Research units"), a.selection.research_units],
            [t("Stress scenarios (not counted)"), a.selection.stress_scenarios_not_counted],
            [t("Annualization"), a.selection.annualization],
          ]} />
          <DataTable rows={a.selection.units} rowKey={(u) => `${u.kind}:${u.ref}`} dense columns={[
            { key: "kind", header: "Unit", cell: (u) => t(u.kind) },
            { key: "ref", header: "Reference", cell: (u) => <code>{short(u.ref)}</code> },
            { key: "sharpe", header: "Representative daily SR", align: "right", cell: (u) => formatNumber(u.sharpe, 4) },
            { key: "calendar", header: "Calendar", cell: (u) => u.calendar },
          ]} />
        </TechDetails>
      )}
    </Card>
  );
}

const STAGE_LABELS: Record<string, string> = {
  research_eligible: "Research eligible", development_candidate: "Development candidate", robustness_candidate: "Robustness candidate",
  exploratory_paper_eligible: "Exploratory PAPER eligible", formally_qualified_paper: "Formally qualified PAPER",
  controlled_demo_eligible: "Controlled DEMO eligible", real_eligible: "REAL eligible",
};

export function QualificationCard({ l }: { l: ResearchLearning }) {
  const t = useT();
  const q = l.qualification;
  if (!q) return null;
  return (
    <Card title="Qualification stage (OD-40)" subtitle={t("Computed from recorded evidence; nothing is promoted or activated here. G4 is diagnostic up to exploratory PAPER and mandatory for formally qualified PAPER and controlled DEMO.")}>
      <DataTable rows={q.versions} rowKey={(v) => v.strategy_version} dense columns={[
        { key: "strategy", header: "Strategy", cell: (v) => v.strategy_id ? `${v.strategy_id} v${v.version_label ?? ""}` : <code>{short(v.strategy_version)}</code> },
        { key: "stage", header: "Stage", cell: (v) => (v.stage ? t(STAGE_LABELS[v.stage] ?? v.stage) : DASH) },
        { key: "executions", header: "Backtest executions", align: "right", cell: (v) => v.executions },
        { key: "selection", header: "Selection trials", align: "right", cell: (v) => v.selection_trials },
        { key: "qualification", header: "Qualification", cell: (v) => t(v.qualification) },
        { key: "paper", header: "Exploratory PAPER", cell: (v) => (v.exploratory_paper.eligible ? t("eligible (operator approval, non-executing)") : t("not eligible")) },
      ]} />
      <TechDetails summary={t("Gates, screens and DSR per version")}>
        <ul className="space-y-2 text-xs">
          {q.versions.map((v) => (
            <li key={v.strategy_version}>
              <code>{short(v.strategy_version)}</code> · {t("next blocked by")}: {v.next_blocked_by ?? DASH} · G4 {t(v.g4.role)}
              {v.g4.dsr && typeof v.g4.dsr.dsr_n_sel === "number" ? ` · DSR(N_sel) ${formatNumber(v.g4.dsr.dsr_n_sel as number, 3)}` : ""}
              <pre className="mt-1 overflow-x-auto whitespace-pre-wrap text-[11px] text-ink-3">{JSON.stringify(v.screens, null, 1)}</pre>
            </li>
          ))}
        </ul>
        <p className="mt-2 text-xs text-ink-3">{t("Exploratory PAPER is never financially qualified and never submits broker orders. REAL trading is prohibited.")}</p>
      </TechDetails>
    </Card>
  );
}

const TRACE_LABEL: Record<string, string> = { campaign: "Campaign", origin: "Origin", development: "Development screen", combined_stress: "Combined stress",
  robustness: "Robustness", learning: "Learning", candidate: "Candidate", qualification: "Qualification", paper: "PAPER eligible", demo: "DEMO eligible" };
const TRACE_TONE = { done: "ok", failed: "bad", pending: "neutral", unavailable: "warn" } as const;

/** The server's read-only lifecycle trace of one version: steps, next required action, blockers, native MT5 summary. */
export function LifecycleTraceView({ trace }: { trace: LifecycleTrace }) {
  const t = useT();
  const nat = trace.native;
  return (
    <div className="space-y-2 rounded border border-line p-2" data-testid="lifecycle-trace">
      <div className="flex flex-wrap items-center gap-1">
        <b>{t("Lifecycle trace")}</b>
        {trace.steps.map((x) => (
          <span key={x.id} className="inline-flex items-center gap-0.5">
            <Badge tone={TRACE_TONE[x.status] ?? "neutral"} title={x.id === trace.current_step ? t("current step") : undefined}>{`${t(TRACE_LABEL[x.id] ?? x.id)}: ${t(x.status)}`}</Badge>
            {x.automation === "gate" && <span className="text-[10px] font-semibold text-amber-600" title={`${t("gate")}: ${t(LIFECYCLE_GATE_LABEL[x.gate ?? ""] ?? x.gate ?? "")}`}>{t("gate")}</span>}
          </span>
        ))}
      </div>
      {trace.automation && (
        <p className="flex flex-wrap items-center gap-2">
          <span>{t("Automatic lifecycle")}: <b>{t(trace.automation.automatic ? "on" : "off")}</b></span>
          <LifecycleNextText next={trace.automation.next} />
        </p>
      )}
      {trace.next_required_action && <p><b>{t("Next required action")}</b>: {trace.next_required_action}</p>}
      {trace.blocked_by.length > 0 && <ul className="list-disc pl-4">{trace.blocked_by.map((b) => <li key={b}>{t("Blocked by")}: {b}</li>)}</ul>}
      <p className="text-ink-3">{t("Read-only trace: eligibility only, never permission to trade; it promotes nothing.")}</p>
      {nat && (
        <TechDetails summary={`${t("Native MT5")} · ${t(nat.capability.status)}`}>
          <p><Badge tone="warn">{t("no native run claimed")}</Badge> {t("MQL5 parity verified")}: {t(nat.capability.mql5_parity_verified ? "yes" : "no")}</p>
          <ul className="mt-1 list-disc pl-4">
            {nat.capability.gaps.map((g) => <li key={`${g.element}-${g.code}`}>{g.element}: {g.code}{g.detail ? ` (${g.detail})` : ""}</li>)}
            {nat.capability.gaps.length === 0 && <li>{t("no capability gap")}</li>}
          </ul>
        </TechDetails>
      )}
    </div>
  );
}

export function DossierCard({ strategies }: { strategies: string[] }) {
  const t = useT();
  const [version, setVersion] = useState("");
  const chosen = version || strategies[0] || "";
  const dossier = useQuery({ queryKey: ["research-dossier", chosen], queryFn: () => api.researchDossier(chosen), enabled: /^[0-9a-f]{64}$/.test(chosen) });
  return (
    <Card title="Strategy dossier (OD-19)" subtitle={t("Lineage, evidence, lessons, experiments, hypotheses, validation and the trial accounting of one version. Promotion stays with factory/promotion; nothing is activated here.")}>
      <select className={FIELD} value={chosen} onChange={(e) => setVersion(e.target.value)} aria-label={t("Strategy version")}>
        {strategies.map((s) => <option key={s} value={s}>{short(s)}</option>)}
      </select>
      {chosen && (
        <QueryView query={dossier}>{(d) => (
          <div className="mt-3 space-y-2 text-xs">
            {d.lifecycle_trace && <LifecycleTraceView trace={d.lifecycle_trace} />}
            <KeyValue items={[
              [t("Lifecycle state"), d.lifecycle_state ?? t("not a registered factory version")],
              [t("Promotion"), t(d.promotion)],
              [t("Lessons"), `${d.lessons.length} (${d.lessons.filter((x) => x.tier === "G").length} Tier-G)`],
              [t("Experiments"), d.experiments.map((x) => x.key).join(", ") || DASH],
              [t("Hypotheses"), d.hypotheses.map((x) => x.key).join(", ") || DASH],
              [t("Validated (reproduced)"), Object.values(d.validations).filter((v) => v.verdict === "reproduced").length],
              [t("Generator context"), d.generator_context.sent ? t("sent") : t("preview only, never sent")],
            ]} />
            <DataTable rows={Object.entries(d.dsr).map(([id, x]) => ({ id, ...x }))} rowKey={(r) => r.id} dense columns={[
              { key: "id", header: "Evidence", cell: (r) => <code>{short(r.id)}</code> },
              { key: "dsr", header: "DSR at N_sel", align: "right", cell: (r) => (r.available ? formatNumber(r.dsr_n_sel ?? null, 3) : t(r.reason ?? "unavailable")) },
              { key: "raw", header: "DSR at N_raw", align: "right", cell: (r) => formatNumber(r.dsr_n_raw ?? null, 3) },
              { key: "eff", header: "DSR at N_eff", align: "right", cell: (r) => formatNumber(r.dsr_n_eff ?? null, 3) },
              { key: "g4", header: "G4 (report)", cell: (r) => r.g4_status ? t(r.g4_status) : DASH },
            ]} />
          </div>
        )}</QueryView>
      )}
    </Card>
  );
}

export function AgentsCard({ l }: { l: ResearchLearning }) {
  const t = useT();
  const g = l.agents.gates;
  const [role, setRole] = useState(l.agents.roles[0] ?? "strategy_diagnostics");
  const [ids, setIds] = useState("");
  const [model, setModel] = useState("claude-sonnet-5-5");
  const [budget, setBudget] = useState(String(g.default_run_usd));
  const [result, setResult] = useState<AgentEstimate | null>(null);
  const [error, setError] = useState<string | null>(null);
  return (
    <Card title="AI diagnostic agents" subtitle={t("Estimates only: paid research calls are not released in this build. Generator-facing roles see Tier-G lessons only; post-mortem outputs are quarantined.")}>
      <div className="mb-2 flex flex-wrap gap-2 text-xs">
        <Badge tone={g.released ? "ok" : "bad"}>{t(g.released ? "paid runs released" : "paid runs not released")}</Badge>
        <Badge tone={g.server_ceiling ? "ok" : "neutral"}>{t("server ceiling")}: {g.server_ceiling ? t("on") : t("off")}</Badge>
        <Badge tone={g.panel_switch ? "ok" : "neutral"}>{t("panel switch")}: {g.panel_switch ? t("on") : t("off")}</Badge>
        <span className="text-ink-3">{t("Per-run budget at most {usd} USD", { usd: String(g.max_run_usd) })}</span>
      </div>
      <form className="flex flex-wrap items-end gap-2" aria-label={t("Estimate an agent run")} onSubmit={async (e) => {
        e.preventDefault();
        setError(null);
        try {
          setResult(await researchApi.estimateAgent({ role, evidence_ids: ids.split(/[\s,]+/).filter(Boolean), model, budget_usd: Number(budget) }));
        } catch (err) { setResult(null); setError(errorText(err)); }
      }}>
        <select className={FIELD} value={role} onChange={(e) => setRole(e.target.value)} aria-label={t("Role")}>
          {l.agents.roles.map((r) => <option key={r} value={r}>{t(r)}</option>)}
        </select>
        <input className={`${FIELD} font-mono`} placeholder={t("Evidence ids (sha256)")} value={ids} onChange={(e) => setIds(e.target.value)} />
        <input className={FIELD} value={model} onChange={(e) => setModel(e.target.value)} aria-label={t("Model")} />
        <input className={FIELD} inputMode="decimal" value={budget} onChange={(e) => setBudget(e.target.value)} aria-label={t("Budget (USD)")} />
        <Button type="submit" disabled={!ids.trim()}><T>Estimate</T></Button>
      </form>
      {error && <p className="mt-2 text-xs text-rose-400">{error}</p>}
      {result && (
        <KeyValue items={[
          [t("Tokens"), `${result.estimate.tokens_in} in · ≤ ${result.estimate.tokens_out_max} out`],
          [t("Cost (upper bound)"), result.estimate.usd_max == null ? t("unpriced model: refused") : `${result.estimate.usd_max} USD`],
          [t("Within budget"), result.estimate.within_budget ? t("yes") : t("no")],
          [t("Refused by"), result.gates.refused_by.map((x) => t(x)).join(", ") || DASH],
          [t("Call made"), t("no")],
        ]} />
      )}
    </Card>
  );
}

// ------------------------------------------------------------------------------------------ A6 data
const BASIS_TONE: Record<string, Tone> = { observed: "ok", modeled: "warn", unavailable: "neutral" };

/** A6: historical datasets, cost profiles and v2 protocol drafts. Acquisition only: nothing here validates or runs. */
const GIB = 1024 ** 3;

function AcquisitionCard() {
  const t = useT();
  const aq = useQuery({ queryKey: ["research-acquisition"], queryFn: api.researchAcquisition });
  return (
    <Card title="Historical data acquisition" subtitle={t("Third-party tick feeds, downloaded by the host command research-data acquire. Never a broker account's execution cost; never V automatically.")}>
      <QueryView query={aq}>{(a) => (
        <div className="space-y-3">
          {!a.configured && <Notice tone="warn" title={t("Acquisition store not configured")}>{t("Set MAQ_RESEARCH_ACQUISITION_DIR to show the downloaded partitions.")}</Notice>}
          <DataTable rows={Object.entries(a.sources)} rowKey={([k]) => k} dense columns={[
            { key: "src", header: "Source", cell: ([, s]) => s.name },
            { key: "st", header: "Status", cell: ([, s]) => <Badge tone={s.status === "available" ? "ok" : "bad"} title={s.blocked_reason ?? undefined}>{t(s.status)}</Badge> },
            { key: "cov", header: "Coverage", cell: ([, s]) => s.coverage },
            { key: "ba", header: "Bid / ask", cell: ([, s]) => s.bid_ask },
            { key: "ts", header: "Timestamps", cell: ([, s]) => s.timestamps },
            { key: "lic", header: "Licence", cell: ([, s]) => s.licence },
          ]} />
          {a.partitions.length === 0 ? <p className="text-xs text-ink-3"><T>No partition has been downloaded yet.</T></p> : (
            <DataTable rows={a.partitions} rowKey={(r) => `${r.source}/${r.symbol}/${r.partition}`} dense columns={[
              { key: "p", header: "Partition", cell: (r) => `${r.source} · ${r.symbol} · ${r.partition}` },
              { key: "state", header: "State", cell: (r) => <Badge tone={r.state === "verified" ? "ok" : r.state === "downloading" ? "warn" : "bad"} title={r.last_error ?? undefined}>{t(r.state)}</Badge> },
              { key: "ticks", header: "Ticks", align: "right", cell: (r) => r.quality.ticks?.toLocaleString() ?? DASH },
              { key: "q", header: "Quality", cell: (r) => <Badge tone={r.quality.ok ? "ok" : "bad"}>{r.quality.ok ? t("ok") : t("issues")}</Badge> },
              { key: "spr", header: "Source spread", cell: (r) => <Badge tone={r.quality.spread?.varies ? "ok" : "warn"} title={r.quality.spread?.meaning}>{r.quality.spread?.varies ? t("varies") : t("constant markup")}</Badge> },
              { key: "orig", header: "Original", cell: (r) => r.original ? <code title={r.original.sha256}>{`${short(r.original.sha256)} · ${(r.original.bytes / 1e6).toFixed(1)} MB`}</code> : DASH },
              { key: "bars", header: "M1 bars", align: "right", cell: (r) => r.derived?.rows ?? DASH },
              { key: "imp", header: "Import", cell: (r) => <Badge tone={r.import.status === "registered" ? "ok" : "warn"}>{t(r.import.status)}</Badge> },
            ]} />
          )}
          <KeyValue items={[
            ["2018-2023 originals (zipped)", `${a.estimate_2018_2023.originals_gib.low}-${a.estimate_2018_2023.originals_gib.high} GiB`],
            ["2018-2023 derived M1 bars", `${a.estimate_2018_2023.derived_m1_gib.low}-${a.estimate_2018_2023.derived_m1_gib.high} GiB`],
            ["Uncompressed ticks (never stored)", `${a.estimate_2018_2023.uncompressed_ticks_gib_never_stored.low}-${a.estimate_2018_2023.uncompressed_ticks_gib_never_stored.high} GiB`],
            ["Store used", `${(a.used_bytes / GIB).toFixed(3)} GiB`],
          ]} />
          <p className="text-xs text-ink-3">{a.estimate_2018_2023.assumption}</p>
        </div>
      )}</QueryView>
    </Card>
  );
}

export function DataPanel() {
  const t = useT();
  const ds = useQuery({ queryKey: ["research-datasets"], queryFn: api.researchDatasets });
  const cp = useQuery({ queryKey: ["research-cost-profiles"], queryFn: api.researchCostProfiles });
  const pr = useQuery({ queryKey: ["research-protocols"], queryFn: api.researchProtocols });
  return (
    <div className="space-y-4">
      <DataGovernanceCard />
      <AcquisitionCard />
      <Card title="Historical datasets" subtitle={t("Registered by the host command research-data; the hold-out is refused from the file header before any row is read.")}>
        <QueryView query={ds}>{(d) => (
          <div className="space-y-2">
            {Object.entries(d.blocked).filter(([, v]) => v).map(([k, v]) => <Notice key={k} tone="warn" title={t(k)}>{t(v ?? "")}</Notice>)}
            {d.datasets.length === 0 ? <p className="text-xs text-ink-3"><T>No dataset is registered yet.</T></p> : (
              <DataTable rows={d.datasets} rowKey={(r) => r.key} dense columns={[
                { key: "key", header: "Dataset", cell: (r) => <code>{short(r.sha256)}</code> },
                { key: "sym", header: "Symbol", cell: (r) => `${r.symbol ?? DASH} ${r.timeframe ?? ""}` },
                { key: "years", header: "Years", cell: (r) => (r.years ?? []).join(", ") || DASH },
                { key: "rows", header: "Rows", align: "right", cell: (r) => r.rows ?? DASH },
                { key: "q", header: "Quality", cell: (r) => <Badge tone={r.quality?.ok ? "ok" : "bad"}>{r.quality?.ok ? t("ok") : t("issues")}</Badge> },
                { key: "tz", header: "Time zone", cell: (r) => t(r.time?.status ?? "unknown") },
                { key: "cls", header: "Proposed class", cell: (r) => <Badge tone="warn" title={r.classification?.reason}>{r.classification?.proposed_class ?? "U"}</Badge> },
              ]} />
            )}
          </div>
        )}</QueryView>
      </Card>
      <Card title="Trading cost profiles" subtitle={t("Observed values name their source; modeled values state their assumption; unavailable values are never estimated.")}>
        <QueryView query={cp}>{(c) => (
          c.profiles.length === 0 ? <p className="text-xs text-ink-3"><T>No cost profile is registered yet.</T></p> : (
            <DataTable rows={c.profiles} rowKey={(r) => r.key} dense columns={[
              { key: "name", header: "Profile", cell: (r) => r.content.name },
              { key: "acct", header: "Account", cell: (r) => `${r.content.account.server} · ${r.content.account.type}` },
              { key: "comp", header: "Components", cell: (r) => (
                <span className="flex flex-wrap gap-1">{Object.entries(r.content.components).map(([k, v]) => <Badge key={k} tone={BASIS_TONE[v.basis]} title={v.assumption ?? v.source}>{k}: {t(v.basis)}</Badge>)}</span>
              ) },
              { key: "spread", header: "Spread sessions", cell: (r) => Object.entries(r.content.spread_by_session).map(([k, v]) => `${k}: ${v.basis}`).join(", ") },
            ]} />
          )
        )}</QueryView>
      </Card>
      <Card title="First v2 campaign protocol" subtitle={t("A draft record: never executed from here. Gates G1-G5 are frozen; the profile is DEPLOYMENT_PARITY.")}>
        <QueryView query={pr}>{(p) => (
          <div className="space-y-2 text-xs">
            <p className="font-medium text-ink-2"><T>Before it can run</T></p>
            <ul className="list-disc space-y-1 pl-5">{p.skeleton_blockers.map((b) => <li key={b}>{t(b)}</li>)}</ul>
            <KeyValue items={Object.entries(p.gates).map(([k, v]) => [k, v] as [string, string])} />
            <p className="text-ink-3">{t("Drafts stored: {n}", { n: String(p.drafts.length) })}</p>
          </div>
        )}</QueryView>
      </Card>
    </div>
  );
}

// UI-4 Research dashboard (A3 Integrated Research Engine + A4 evidence). One page inside the existing dashboard.
//
// Research records only: a job only queues work for the Docker research engine (its broker runs it, never the API);
// an import validates and records sealed evidence; nothing here can reach a broker, change a lock or promote a
// strategy. Engineering acceptance, financial result, qualification and learning eligibility are shown apart, and
// LEGACY_UNVERIFIED archives are never mixed with sealed evidence.

import { useQuery } from "@tanstack/react-query";
import { useState, type ChangeEvent, type FormEvent } from "react";
import { api, researchApi } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { ResearchBacktestSpec, ResearchEvidenceSummary, ResearchPackage, ResearchStatuses } from "../api/types";
import { KpiRow, KpiTile, TechDetails } from "../components/kit";
import { LineChart } from "../components/LineChart";
import { FIELD, errorText, useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { TabBar, TabPanels, useSearchParam, useTab, type TabDef } from "../components/factory/Tabs";
import { Badge, Button, Card, DataTable, EmptyState, Grid, KeyValue, Notice, PageHeader, QueryView, Timestamp } from "../components/ui";
import { DASH, formatNumber, formatPercent, formatSigned } from "../lib/format";
import { T, useT } from "../lib/i18n";
import type { Tone } from "../lib/status";

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "jobs", label: "Backtest jobs" },
  { id: "evidence", label: "Evidence" },
  { id: "compare", label: "Compare" },
  { id: "legacy", label: "Legacy evidence" },
  { id: "windows", label: "Native Windows tests" },
] as const satisfies ReadonlyArray<TabDef<string>>;
type TabId = (typeof TABS)[number]["id"];

const FINANCIAL: Record<ResearchStatuses["financial"], { tone: Tone; label: string }> = {
  positive: { tone: "ok", label: "Net positive" },
  negative: { tone: "bad", label: "Net negative" },
  flat: { tone: "neutral", label: "Net flat" },
  no_trades: { tone: "warn", label: "No trades" },
};
const SOURCE: Record<string, string> = { docker_engine: "Docker engine", mt5_native_tester: "Native MT5 tester" };
const short = (sha: string | null | undefined) => (sha ? `${sha.slice(0, 12)}…` : DASH);
const money = (v: number | null | undefined) => formatSigned(v ?? null, 2);
const INVALIDATE = [["research-overview"], ["research-evidence"], ["research-packages"], ["research-jobs"]];

async function fileBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

export function ResearchPage() {
  const [tab, setTab] = useTab(TABS);
  const [compare, setCompare] = useState<string[]>([]);
  const overview = useQuery({ queryKey: ["research-overview"], queryFn: api.researchOverview, refetchInterval: useRefresh() });
  const windowOpen = useWindowOpen(overview.data?.reauth_expires_at ?? null);
  const reauth = useReauth(windowOpen, INVALIDATE);
  const toggle = (id: string) => setCompare((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id].slice(-6)));
  return (
    <>
      <PageHeader title="Research" description="Backtest jobs, sealed evidence and native Windows tests. Research records only: nothing here sends an order, changes a lock or promotes a strategy." />
      <TabBar tabs={TABS} selected={tab} onSelect={(id) => setTab(id)} label="Research sections" idPrefix="research" />
      <TabPanels tabs={TABS} selected={tab} idPrefix="research" render={(id: TabId) => {
        switch (id) {
          case "overview": return <OverviewPanel />;
          case "jobs": return <JobsPanel />;
          case "evidence": return <EvidencePanel ask={reauth.ask} compare={compare} toggle={toggle} storeReady={Boolean(overview.data?.capabilities.evidence_store)} />;
          case "compare": return <ComparePanel ids={compare} clear={() => setCompare([])} />;
          case "legacy": return <LegacyPanel />;
          case "windows": return <WindowsPanel ask={reauth.ask} ready={Boolean(overview.data?.capabilities.evidence_store && overview.data?.capabilities.native_allowlist)} />;
        }
      }} />
      {reauth.dialog}
    </>
  );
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
function OverviewPanel() {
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
function JobsPanel() {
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
  const inputs = useQuery({ queryKey: ["research-inputs"], queryFn: api.researchInputs, staleTime: 60_000 });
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
  return (
    <Card title="Queue a backtest" subtitle={t("Registered inputs only; a window reaching 2026-08-10 is refused (hold-out).")}>
      <form onSubmit={submit} className="grid gap-3 md:grid-cols-3">
        <label className="text-xs text-ink-3"><T>Strategy version</T>
          {options((data?.strategies ?? []).map((s) => ({ value: s.sha256, label: `${s.strategy_id ?? short(s.sha256)} ${s.label ?? ""}` })), "strategy_version")}
        </label>
        <label className="text-xs text-ink-3"><T>Dataset</T>
          {options((data?.datasets ?? []).map((d) => ({ value: d, label: short(d) })), "dataset")}
        </label>
        <label className="text-xs text-ink-3"><T>Cost model</T>
          {options((data?.cost_models ?? []).map((c) => ({ value: c, label: short(c) })), "cost_model")}
        </label>
        <label className="text-xs text-ink-3"><T>Window start (UTC)</T><input type="date" className={FIELD} value={form.start} onChange={set("start")} /></label>
        <label className="text-xs text-ink-3"><T>Window end (UTC)</T><input type="date" className={FIELD} value={form.end} max="2026-08-09" onChange={set("end")} /></label>
        <label className="text-xs text-ink-3"><T>Seed</T><input type="number" min={0} className={FIELD} value={form.seed} onChange={set("seed")} /></label>
        <div className="md:col-span-3 flex items-center gap-3">
          <Button type="submit" tone="primary"><T>Queue job</T></Button>
          {message && <span role="status" className={message.tone === "ok" ? "text-xs text-emerald-500" : "text-xs text-rose-500"}>{message.text}</span>}
          {data && !data.configured && <span className="text-xs text-ink-3"><T>The research input store is not configured: enter the sha256 values.</T></span>}
        </div>
      </form>
    </Card>
  );
}

// ------------------------------------------------------------------------------------------ evidence
function EvidencePanel({ ask, compare, toggle, storeReady }: { ask: Ask; compare: string[]; toggle: (id: string) => void; storeReady: boolean }) {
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
          ? <label className="cursor-pointer text-xs text-sky-500"><input type="file" accept=".zip" className="hidden" onChange={(e) => void upload(e)} aria-label={t("Import a sealed bundle")} /><T>Import a sealed bundle</T></label>
          : <span className="text-xs text-ink-3"><T>Import needs the evidence store</T></span>
      }>
        <QueryView query={list}>{(data) => (
          <DataTable<ResearchEvidenceSummary> rows={data.evidence} rowKey={(r) => r.evidence_id} selected={selected} onRowClick={(r) => setSelected(r.evidence_id)}
            empty={<EmptyState compact title="No evidence imported yet" />} columns={[
              { key: "cmp", header: "Compare", cell: (r) => <input type="checkbox" aria-label={t("Compare")} checked={compare.includes(r.evidence_id)} onClick={(e) => e.stopPropagation()} onChange={() => toggle(r.evidence_id)} /> },
              { key: "id", header: "Evidence", cell: (r) => <code className="text-xs">{short(r.evidence_id)}</code> },
              { key: "source", header: "Source", cell: (r) => t(SOURCE[r.source] ?? r.source) },
              { key: "window", header: "Window", hideBelow: "lg", cell: (r) => `${r.window_start.slice(0, 10)} → ${r.window_end.slice(0, 10)}` },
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
                { name: t("Cumulative net"), className: "stroke-sky-400", points: e.points.filter((p) => p.t).map((p) => ({ t: Date.parse(p.t!), v: p.equity })) },
                { name: t("Drawdown"), className: "stroke-rose-400", points: e.points.filter((p) => p.t).map((p) => ({ t: Date.parse(p.t!), v: p.drawdown })) },
              ]} />
            )}</QueryView>
          </Card>
          <Card title="Trades">
            <QueryView query={trades}>{(tr) => (
              <DataTable rows={tr.trades} rowKey={(r) => String(r.seq)} dense columns={[
                { key: "seq", header: "#", align: "right", cell: (r) => r.seq },
                { key: "side", header: "Side", cell: (r) => String(r.side) },
                { key: "entry", header: "Entry", cell: (r) => String(r.entry_time) },
                { key: "exit", header: "Exit", hideBelow: "md", cell: (r) => String(r.exit_time) },
                { key: "volume", header: "Volume", align: "right", cell: (r) => String(r.volume) },
                { key: "reason", header: "Exit reason", hideBelow: "lg", cell: (r) => String(r.exit_reason || DASH) },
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

function ComparePanel({ ids, clear }: { ids: string[]; clear: () => void }) {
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
function LegacyPanel() {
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
function WindowsPanel({ ask, ready }: { ask: Ask; ready: boolean }) {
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
                ? <label className="cursor-pointer text-xs text-sky-500"><input type="file" accept=".zip" className="hidden" aria-label={t("Register an issued package")}
                    onChange={(e) => void pick(t("Register an issued package"), (c, n) => (r) => researchApi.registerPackage(r, n, c))(e)} /><T>Register an issued package</T></label>
                : <span className="text-xs text-ink-3"><T>Registration needs the evidence store and the EX5 allow-list</T></span>}
            </div>
          </Card>
          <Card title="Issued packages">
            <DataTable<ResearchPackage> rows={data.packages} rowKey={(p) => p.package_id} empty={<EmptyState compact title="No packages registered" />} columns={[
              { key: "id", header: "Package", cell: (p) => p.package_id },
              { key: "rev", header: "Revision", align: "right", cell: (p) => p.revision },
              { key: "ex5", header: "EX5", cell: (p) => <code className="text-xs">{short(p.ex5_sha256)}</code> },
              { key: "window", header: "Tester window", hideBelow: "lg", cell: (p) => `${String(p.spec.from_date ?? DASH)} → ${String(p.spec.to_date ?? DASH)}` },
              { key: "state", header: "State", cell: (p) => <Badge tone={p.state === "evidence_imported" ? "ok" : "info"}>{p.state === "evidence_imported" ? t("Evidence imported") : t("Awaiting collection")}</Badge> },
              { key: "seal", header: "Collection", cell: (p) => (p.state === "awaiting_collection" && ready
                ? <label className="cursor-pointer text-xs text-sky-500"><input type="file" accept=".zip" className="hidden" aria-label={t("Seal a collection")}
                    onChange={(e) => void pick(t("Seal and import the collection"), (c, n) => (r) => researchApi.sealCollection(r, p.package_id, n, c))(e)} /><T>Seal a collection</T></label>
                : (p.evidence_id ? <code className="text-xs">{short(p.evidence_id)}</code> : DASH)) },
            ]} />
          </Card>
        </>
      )}</QueryView>
    </div>
  );
}

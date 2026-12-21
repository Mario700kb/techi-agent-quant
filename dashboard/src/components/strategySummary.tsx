// Strategies and Research, the first look (V3.1): where the registered versions stand. Counted from the version list; a version is in exactly one
// lifecycle state, and a research result next to it is evidence, never a state.
import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { useManagerList, useRefresh } from "../api/hooks";
import type { ManagerRow, OperatorAction } from "../api/types";
import { formatNumber } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { blocksProgress, gateLabel, useOperatorActions } from "../pages/Actions";
import { ColumnChart, ShareRow } from "./Columns";
import { LINK } from "./enginePanels";
import { STATE_LABEL } from "./factory/Manager";
import { KpiTile } from "./kit";
import { Badge, Card, EmptyState, QueryView, Timestamp } from "./ui";

const FRAMES = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"];
const useVersions = () => useManagerList({ view: "active" });
const shown = Object.keys(STATE_LABEL) as ManagerRow["state"][];

export function VersionCharts() {
  const t = useT();
  const list = useVersions();
  const rows = list.data?.versions ?? [];
  const states = shown.map((s) => ({ s, n: rows.filter((r) => r.state === s).length })).filter((x) => x.n > 0);
  const frames = [...new Set(rows.map((r) => r.timeframe))].sort((a, b) => FRAMES.indexOf(a) - FRAMES.indexOf(b));
  const of = (tf: string, match: (r: ManagerRow) => boolean) => rows.filter((r) => r.timeframe === tf && match(r)).length;
  if (!list.data) return null; // the list below shows the loading and the error
  return (
    <div className="grid gap-4 xl:grid-cols-12">
      <Card className="xl:col-span-7" title="Versions by lifecycle state" subtitle={t("{n} versions, archived ones left out", { n: rows.length })}>
        {states.length ? <ColumnChart whole height={150} label={t("Versions by lifecycle state")} bars={states.map(({ s, n }) => ({ label: t(STATE_LABEL[s]), parts: [{ value: n, fill: s === "qualification_passed" || s === "holdout_validated" ? "ok" : "neutral" }] }))} /> : <EmptyState compact title="No strategy version recorded" />}
      </Card>
      <Card className="xl:col-span-5" title="Recorded verdicts by timeframe" subtitle="Backtest verdict of each version: passed, failed, none yet">
        {frames.length ? <ColumnChart whole height={150} label={t("Recorded verdicts by timeframe")} bars={frames.map((tf) => ({ label: tf, parts: [
          { value: of(tf, (r) => r.verdict === "PASS"), fill: "ok", label: "PASS" }, { value: of(tf, (r) => r.verdict === "FAIL"), fill: "bad", label: "FAIL" },
          { value: of(tf, (r) => r.verdict !== null && r.verdict !== "PASS" && r.verdict !== "FAIL"), fill: "warn", label: t("Inconclusive") }, { value: of(tf, (r) => r.verdict === null), fill: "neutral", label: t("no backtest") }] }))} /> : <EmptyState compact title="No strategy version recorded" />}
      </Card>
    </div>
  );
}

const RESEARCH_GATES = ["operator_start", "operator_ai_budget", "dataset_admission", "operator_recovery", "protected_validation", "promotion_approval", "native_evidence"];
const ACTIVE = ["running", "paused", "draft"];

/** The research page's first look: what runs, what ended, what waits and how far the versions got. */
export function ResearchSummary() {
  const t = useT();
  const st = useServerText();
  const program = useQuery({ queryKey: ["program-summary"], queryFn: api.programSummary, staleTime: 60_000 });
  const campaigns = useQuery({ queryKey: ["research-campaigns"], queryFn: api.researchCampaigns, refetchInterval: useRefresh() });
  const versions = useVersions().data?.versions;
  const waiting: OperatorAction[] = (useOperatorActions().data?.actions ?? []).filter((a) => RESEARCH_GATES.includes(a.gate) && blocksProgress(a));
  const p = program.data;
  const list = campaigns.data?.campaigns ?? [];
  const active = list.filter((c) => ACTIVE.includes(c.status));
  const ended = list.filter((c) => c.status === "completed").slice(0, 5);
  const development = (versions ?? []).filter((r) => r.research?.development === "pass").length;
  return (
    <div className="space-y-4">
      <section aria-label={t("Research at a glance")} className="grid grid-cols-2 gap-2 lg:grid-cols-5">
        <KpiTile label="Campaigns" value={p?.campaigns.total ?? "—"} hint={p ? t("{r} running · {c} completed", { r: p.campaigns.by_status.running ?? 0, c: p.campaigns.by_status.completed ?? 0 }) : undefined} />
        <KpiTile label="Strategy versions" value={p?.strategy_versions ?? "—"} hint={t("{n} passed development", { n: development })} />
        <KpiTile label="Qualified strategies" value={p?.qualified_strategies ?? "—"} hint="a positive backtest is not a qualification" />
        <KpiTile label="Research jobs" value={p ? `${p.jobs.leased ?? 0} · ${p.jobs.queued ?? 0}` : "—"} hint="running · queued" />
        <KpiTile label="Needs your decision" value={<span className={waiting.length ? "text-amber-400" : undefined}>{waiting.length}</span>} hint={p ? t("AI ceiling {n} USD per campaign", { n: formatNumber(p.budgets.campaign_ai_ceiling_usd, 2) }) : undefined} />
      </section>
      <div className="grid gap-4 xl:grid-cols-12">
        <Card className="xl:col-span-5" title="Campaigns at work" subtitle="Running, paused or not started yet" padded={false} actions={<a href="#campaigns" className={LINK}><T>All campaigns</T></a>}>
          <QueryView query={campaigns}>{() => active.length ? (
            <ul className="divide-y divide-line">{active.slice(0, 5).map((c) => (
              <li key={c.key} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
                <span className="font-mono text-xs text-ink-3">{c.key}</span><Link to={`/research?campaign=${encodeURIComponent(c.key)}`} reloadDocument className="min-w-0 flex-1 truncate text-[13px] font-medium text-ink hover:underline">{c.name}</Link>
                <span className="text-xs text-ink-3">{t("{n} strategies", { n: c.strategies })}</span><Badge tone={c.status === "running" ? "ok" : "warn"}>{t(c.status)}</Badge>
              </li>))}</ul>
          ) : <EmptyState compact title="No campaign is at work" />}</QueryView>
        </Card>
        <Card className="xl:col-span-4" title="Recent outcomes" subtitle="Completed campaigns, the newest first" padded={false}>
          <QueryView query={campaigns}>{() => ended.length ? (
            <ul className="divide-y divide-line">{ended.map((c) => (
              <li key={c.key} className="px-4 py-3"><span className="font-mono text-xs text-ink-3">{c.key} · {c.outcome ?? "—"}</span><span className="block truncate text-[13px] text-ink">{c.name}</span><span className="text-xs text-ink-3"><Timestamp iso={c.created_at} /></span></li>))}</ul>
          ) : <EmptyState compact title="No completed campaign yet" />}</QueryView>
        </Card>
        <Card className="xl:col-span-3" title="Needs your approval" subtitle="Research stops here until you decide" padded={false} actions={<Link to="/actions" className={LINK}><T>All</T></Link>}>
          {waiting.length ? (
            <ul className="divide-y divide-line">{waiting.slice(0, 5).map((a) => (
              <li key={a.id} className="px-4 py-3"><Link to={a.link} className="text-[13px] font-medium text-ink hover:underline">{st(a.title, a.title_msg)}</Link><span className="block text-xs text-ink-3">{gateLabel(a.gate, t)}</span></li>))}</ul>
          ) : <EmptyState compact title="Nothing waits for you" />}
        </Card>
      </div>
      <ResearchPipeline />
    </div>
  );
}

/** How far the registered versions got: each row with its own denominator. */
export function ResearchPipeline({ link = false }: { link?: boolean }) {
  const t = useT();
  const versions = useVersions().data?.versions;
  const n = (match: (r: ManagerRow) => boolean) => (versions ?? []).filter(match).length;
  const total = versions?.length ?? 0;
  const tested = n((r) => r.state !== "registered" || r.research?.development != null);
  const development = n((r) => r.research?.development === "pass");
  const robust = n((r) => r.research?.robustness === "pass");
  const reached = (states: ManagerRow["state"][]) => n((r) => states.includes(r.state));
  const later: ManagerRow["state"][] = ["qualified_paper_eligible", "paper_active", "paper_paused", "paper_completed", "demo_eligible"];
  const qualified = reached(["qualification_passed", "holdout_pending", "holdout_validated", ...later]);
  const validated = reached(["holdout_validated", ...later]);
  const share = (x: number, whole: number) => (whole ? x / whole : 0);
  return (
    <Card title="Research pipeline" subtitle="Strategy versions, each row with its own denominator. Research never feeds Intraday, Scalping or Fusion."
      actions={link ? <Link to="/research" className={LINK}><T>Open</T></Link> : undefined}>
      {versions ? (
        <div className="space-y-2">
          <ShareRow label={t("Registered")} share={share(total, total)} value={String(total)} note={t("versions in the strategy registry")} />
          <ShareRow label={t("Backtested")} share={share(tested, total)} value={String(tested)} note={t("of {n} versions", { n: total })} />
          <ShareRow label={t("Development")} share={share(development, total)} value={String(development)} note={t("of {n} backtested", { n: tested })} />
          <ShareRow label={t("Robustness")} share={share(robust, total)} value={String(robust)} note={t("of {n} that passed development", { n: development })} />
          <ShareRow label={t("Qualification")} share={share(qualified, total)} value={String(qualified)} note={t("passed every gate")} />
          <ShareRow label={t("Validation (hold-out)")} share={share(validated, total)} value={String(validated)} note={t("of {n} qualified", { n: qualified })} />
          <ShareRow label={t("PAPER eligible")} share={share(reached(later), total)} value={String(reached(later))} note={t("needs your approval")} />
          <ShareRow label="DEMO" share={0} value="—" note={t("locked in code")} locked />
        </div>
      ) : <EmptyState compact title="The version list could not be read" />}
    </Card>
  );
}

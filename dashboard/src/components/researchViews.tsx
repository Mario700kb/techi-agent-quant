// Research & Learning (Figma V3.1): the views of the area over the records the research engine already keeps. Read only, and never a permission: a
// development or robustness result is evidence, a candidate is not a qualified strategy, and nothing here reaches Intraday, Scalping or Fusion.
import { useQueries, useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import { campaignRecord, useManagerList, useRefresh } from "../api/hooks";
import type { CampaignAiRequest, CampaignRow, CampaignSummary, ManagerRow, ResearchLearning, StudyReason } from "../api/types";
import { DASH, formatNumber, formatPercent, formatSigned } from "../lib/format";
import { T, useLanguage, useT } from "../lib/i18n";
import { LearningGate, useLearning } from "../lib/learning";
import { useServerText } from "../lib/serverText";
import { blocksProgress, gateLabel, useOperatorActions } from "../pages/Actions";
import { outcomeLabel } from "../pages/ResearchCampaigns";
import { ColumnChart, type Fill } from "./Columns";
import { LINK } from "./enginePanels";
import { StateBadge } from "./factory/Manager";
import { KpiTile } from "./kit";
import { Lines } from "./Lines";
import { ResearchPipeline } from "./strategySummary";
import { ToolTable } from "./ToolTable";
import { Badge, Card, cx, DataTable, EmptyState, NoRows, QueryView, StatusDot, Timestamp } from "./ui";

const RESEARCH_GATES = ["operator_start", "operator_ai_budget", "dataset_admission", "operator_recovery", "protected_validation", "promotion_approval", "native_evidence"];
const ACTIVE = ["running", "paused", "draft"];
export const isActive = (c: Pick<CampaignRow, "status">) => ACTIVE.includes(c.status);
const TONE: Record<string, "ok" | "warn" | "neutral"> = { running: "neutral", paused: "warn", draft: "warn", completed: "neutral", cancelled: "neutral", stopped_limit: "warn" };
const name = (r: { strategy_id: string; version: string }) => `${r.strategy_id} v${r.version}`;

export const useCampaigns = () => useQuery({ queryKey: ["research-campaigns"], queryFn: api.researchCampaigns, refetchInterval: useRefresh() });
const detailOf = (c: Pick<CampaignRow, "key" | "status">) => campaignRecord(c.key, isActive(c));
const versionsOf = (d: CampaignSummary) => Object.keys(d.evaluations ?? {}).length;
/** AI money of a campaign: what was spent and its ceiling; a campaign without AI has none. */
const spendOf = (d: CampaignSummary | undefined) => (!d?.budget || d.budget.applicable === false ? null : { spent: d.budget.spent_usd, limit: d.budget.max_ai_usd });

/** A thin bar with its two numbers. Neutral, amber once the limit is reached. */
export function Usage({ label, value, limit, digits = 0, reached = false }: { label?: string; value: number; limit: number; digits?: number; reached?: boolean }) {
  const t = useT();
  const text = `${formatNumber(value, digits)} / ${formatNumber(limit, digits)}`;
  const full = reached && limit > 0 && value / limit >= 0.99;
  const bar = <span className="block h-2 flex-1 overflow-hidden rounded-full bg-surface-2"><i className={cx("block h-full rounded-full", full ? "bg-amber-400" : "bg-ink-3")} style={{ width: `${limit > 0 ? Math.min(100, (value / limit) * 100) : 0}%` }} /></span>;
  return label ? <div><div className="mb-1 text-xs text-ink-3">{t(label)} · <span className="num">{text}</span></div><div className="flex">{bar}</div></div>
    : <div className="flex min-w-40 items-center gap-2">{bar}<span className="num whitespace-nowrap text-xs text-ink-3">{text}</span></div>;
}
/** Read by itself only for a campaign at work; a finished one shows it once its record was opened (the list of the server does not carry it yet). */
export function CampaignUsage({ c, what }: { c: CampaignRow; what: "versions" | "spend" }) {
  const t = useT();
  const d = useQuery({ ...detailOf(c), enabled: isActive(c) }).data;
  if (!d) return <span className="text-ink-3" title={t("Open the campaign to read it.")}>{DASH}</span>;
  if (what === "versions") return <Usage value={versionsOf(d)} limit={Math.max(d.limits.max_generated || d.strategies.length, versionsOf(d))} />;
  const s = spendOf(d);
  return s ? <Usage value={s.spent} limit={s.limit} digits={2} reached /> : <span className="text-ink-3">{DASH}</span>;
}
/** Why a campaign stands where it does, in the server's words. */
export function CampaignWhy({ c }: { c: CampaignRow }) {
  const t = useT();
  const st = useServerText();
  const d = useQuery(detailOf(c)).data;
  if (!d) return <>{DASH}</>;
  if (d.outcome_view) return <>{st(d.outcome_view.summary)}</>;
  const p = d.progress;
  return <>{t("{done} of {all} backtests finished", { done: p.by_state.succeeded ?? 0, all: p.planned })}</>;
}

// ------------------------------------------------------------------------------------------ overview
export function ResearchOverview() {
  const t = useT();
  const st = useServerText();
  const query = useCampaigns();
  const program = useQuery({ queryKey: ["program-summary"], queryFn: api.programSummary, staleTime: 60_000 }).data;
  const registry = useManagerList({ view: "active" }), versions = registry.data?.versions;
  const asked = useOperatorActions();
  const waiting = (asked.data?.actions ?? []).filter((a) => RESEARCH_GATES.includes(a.gate) && blocksProgress(a));
  const list = (query.data?.campaigns ?? []).filter((c) => c.status !== "cancelled");
  const active = list.filter(isActive), done = list.filter((c) => !isActive(c));
  const latest = [...active, ...done].slice(0, 3); // their records are heavy for the server and are read one by one
  const details = useQueries({ queries: latest.map(detailOf) });
  const known = latest.map((c, i) => ({ c, d: details[i]?.data })).filter((x): x is { c: CampaignRow; d: CampaignSummary } => x.d !== undefined);
  const money = known.map((x) => ({ key: x.c.key, s: spendOf(x.d) })).filter((x): x is { key: string; s: { spent: number; limit: number } } => x.s !== null);
  const candidates = (versions ?? []).filter((r) => r.research?.development === "pass");
  const first = waiting[0];
  return (
    <div className="space-y-4">
      <section aria-label={t("Research at a glance")} className="grid grid-cols-2 gap-2 lg:grid-cols-5">
        <KpiTile label="Campaigns" value={program?.campaigns.total ?? DASH} hint={program ? t("{r} running · {p} paused · {c} completed", { r: program.campaigns.by_status.running ?? 0, p: program.campaigns.by_status.paused ?? 0, c: program.campaigns.by_status.completed ?? 0 }) : undefined} />
        <KpiTile label="Versions evaluated" value={known.length ? known.reduce((a, x) => a + versionsOf(x.d), 0) : DASH} hint={known.length ? t("by the latest {n} campaigns", { n: known.length }) : undefined} />
        <KpiTile label="Candidates" value={versions ? candidates.length : DASH} hint={program ? t("passed development · {n} qualified", { n: program.qualified_strategies }) : undefined} />
        <KpiTile label="Needs your approval" value={asked.data ? waiting.length : DASH} hint={first ? first.target.label ?? first.target.id : asked.data ? t("nothing waits") : asked.isError ? t("could not be read") : undefined} />
        <KpiTile label="Research AI spend" value={money.length ? formatNumber(money.reduce((a, x) => a + x.s.spent, 0), 2) : DASH} unit="USD" hint={known.length ? t("sum of the latest {n} campaigns", { n: known.length }) : undefined} />
      </section>
      <div className="grid gap-4 2xl:grid-cols-12">
        <Card className="2xl:col-span-8" title="Active campaigns" subtitle="progress and AI budget" padded={false} actions={<Link to="/research?view=campaigns" className={LINK}><T>All campaigns</T></Link>}>
          <QueryView query={query}>{() => active.length ? (
            <ul className="divide-y divide-line">{active.slice(0, 5).map((c) => <ActiveRow key={c.key} c={c} />)}</ul>
          ) : <EmptyState compact title="No campaign is at work"><T>Start one with New campaign. The last outcomes are below.</T></EmptyState>}</QueryView>
        </Card>
        <Card className="2xl:col-span-4" title="Needs your approval" subtitle={waiting.length > 1 ? t("blocks work · {n} waiting", { n: waiting.length }) : "blocks work"}>
          {first ? (
            <div className="grid gap-3">
              <div className="text-sm text-ink"><span className="font-mono text-xs">{first.target.label ?? first.target.id}</span> · {st(first.title, first.title_msg)}</div>
              {first.detail && <p className="text-[13px] text-ink-3 [overflow-wrap:anywhere]">{st(first.detail)}</p>}
              <div className="flex flex-wrap gap-2"><Link to={first.link} className="inline-flex h-8 items-center rounded-lg border border-field px-3 text-[13px] font-medium text-ink hover:bg-surface-2">{gateLabel(first.gate, t)}…</Link>{waiting.length > 1 && <Link to="/actions" className={cx(LINK, "self-center")}><T>All</T></Link>}</div>
              {first.reauth_required && <p className="text-xs text-ink-3"><T>It asks for your password and authenticator code.</T></p>}
            </div>
          ) : <NoRows reads={[asked]} title="Nothing waits for you" />}
        </Card>
        <Card className="2xl:col-span-4" title="Recent outcomes" subtitle="completed campaigns" padded={false}>
          <QueryView query={query}>{() => done.length ? (
            <ul className="divide-y divide-line">{done.slice(0, 3).map((c) => (
              <li key={c.key} className="px-4 py-3"><div className="font-mono text-xs text-ink"><Link to={`/research?view=campaigns&campaign=${encodeURIComponent(c.key)}`} className="hover:underline">{c.key}</Link> · {c.outcome ?? t(c.status)}</div><div className="mt-1 text-xs text-ink-3 [overflow-wrap:anywhere]"><CampaignWhy c={c} /></div></li>))}</ul>
          ) : <EmptyState compact title="No completed campaign yet" />}</QueryView>
        </Card>
        <Card className="2xl:col-span-4" title="Candidate progression" subtitle="each candidate through the lifecycle" padded={false}>
          {candidates.length ? <ul className="divide-y divide-line">{candidates.slice(0, 4).map((r) => (
            <li key={r.version_id} className="px-4 py-3"><Link to={`/strategies/${r.version_id}`} className="font-mono text-xs text-ink hover:underline">{name(r)}</Link><Steps r={r} /></li>))}</ul>
            : <NoRows reads={[registry]} title="No version passed the development screens" />}
        </Card>
        <Card className="2xl:col-span-4" title="Lessons and failed hypotheses" padded={false} actions={<Link to="/research?view=lessons" className={LINK}><T>All</T></Link>}>
          <LearningGate compact>{(l) => <LessonList l={l} lessons={2} failed={2} />}</LearningGate>
        </Card>
        <div className="grid min-w-0 2xl:col-span-8"><ResearchPipeline /></div>
        <Card className="2xl:col-span-4" title="AI budget by campaign" subtitle="USD spent of the ceiling">
          {money.length ? <ColumnChart height={198} label={t("AI budget by campaign")} bars={money.map((x) => ({ label: x.key, title: `${x.key}: ${formatNumber(x.s.spent, 2)} / ${formatNumber(x.s.limit, 2)} USD`, parts: [{ value: x.s.spent, fill: x.s.limit > 0 && x.s.spent / x.s.limit >= 0.99 ? "warn" : "neutral" }] }))} />
            : <NoRows reads={[query, ...details]} title="The latest campaigns used no AI" />}
          <p className="mt-2 text-xs text-ink-3"><T>Research results are not used by Intraday, Scalping or Fusion.</T></p>
        </Card>
      </div>
    </div>
  );
}

function ActiveRow({ c }: { c: CampaignRow }) {
  const t = useT();
  const d = useQuery(detailOf(c)).data;
  const s = spendOf(d);
  return (
    <li className="grid items-center gap-3 px-4 py-3 lg:grid-cols-[96px_minmax(0,1fr)_220px_220px]">
      <span className="font-mono text-xs text-ink">{c.key}</span>
      <div className="min-w-0"><div className="flex flex-wrap items-center gap-2 text-[13px] font-medium text-ink"><Link to={`/research?view=campaigns&campaign=${encodeURIComponent(c.key)}`} className="hover:underline">{c.name}</Link><Badge tone={TONE[c.status] ?? "neutral"}>{t(c.status)}</Badge></div>
        <div className="text-xs text-ink-3"><CampaignWhy c={c} /></div></div>
      {d ? <Usage label="Versions evaluated" value={versionsOf(d)} limit={Math.max(d.limits.max_generated || d.strategies.length, versionsOf(d))} /> : <span />}
      {s ? <Usage label="AI spend USD" value={s.spent} limit={s.limit} digits={2} reached /> : <span className="text-xs text-ink-3">{d && t("no AI budget")}</span>}
    </li>
  );
}

const PASSED: ManagerRow["state"][] = ["qualification_passed", "holdout_pending", "holdout_validated", "qualified_paper_eligible", "paper_active", "paper_paused", "paper_completed", "demo_eligible"];
/** Robustness, qualification, hold-out and PAPER of one version: done, failed or still to come. */
export function Steps({ r }: { r: ManagerRow }) {
  const t = useT();
  const robust = r.research?.robustness;
  const step = (label: string, tone: "ok" | "bad" | "wait") => (
    <span className="inline-flex items-center gap-2 text-xs text-ink">{tone === "wait" ? <i className="size-2 rounded-full border-[1.5px] border-ink-3" aria-hidden /> : <StatusDot tone={tone} />}{t(label)}<span className="sr-only"> · {t(tone === "ok" ? "passed" : tone === "bad" ? "failed" : "waiting")}</span></span>);
  return (
    <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
      {step("Robustness", robust === "pass" ? "ok" : robust === "fail" ? "bad" : "wait")}
      {step("Qualification", PASSED.includes(r.state) ? "ok" : r.state === "qualification_failed" ? "bad" : "wait")}
      {step("Validation (hold-out)", PASSED.indexOf(r.state) >= 2 ? "ok" : "wait")}
      {step("PAPER eligible", PASSED.indexOf(r.state) >= 3 ? "ok" : "wait")}
    </div>
  );
}

// ------------------------------------------------------------------------------------------ lessons
/** The lessons the evaluated versions left, the most frequent first. */
function lessonsOf(l: ResearchLearning) {
  const kinds = new Map<string, { observation: string; versions: Set<string> }>();
  for (const r of l.development?.records ?? []) if (r.eligible) for (const x of r.lessons) {
    const k = kinds.get(x.kind) ?? { observation: x.observation, versions: new Set() };
    k.versions.add(r.strategy_version);
    kinds.set(x.kind, k);
  }
  return [...kinds].map(([kind, k]) => ({ kind, observation: k.observation, n: k.versions.size })).sort((a, b) => b.n - a.n);
}
const words = (kind: string) => { const s = kind.replace(/_/g, " "); return s.charAt(0).toUpperCase() + s.slice(1); };
const Row = ({ tag, title, detail }: { tag?: string; title: ReactNode; detail: ReactNode }) => (
  <li className="grid grid-cols-[auto_minmax(0,1fr)] items-center gap-3 px-4 py-3">{tag ? <Badge tone="neutral">{tag}</Badge> : <span />}<div><div className="text-[13px] font-medium text-ink [overflow-wrap:anywhere]">{title}</div><div className="text-xs text-ink-3 [overflow-wrap:anywhere]">{detail}</div></div></li>);
export function LessonList({ l, lessons, failed }: { l: ResearchLearning; lessons: number; failed: number }) {
  const t = useT();
  const st = useServerText();
  const learned = lessonsOf(l).slice(0, lessons);
  const refused = l.hypotheses.filter((h) => h.content.status === "rejected").slice(0, failed);
  if (!learned.length && !refused.length) return <EmptyState compact title={lessons ? "No lesson recorded yet" : "No failed hypothesis recorded"} />;
  return (
    <ul className="divide-y divide-line">
      {learned.map((x) => <Row key={x.kind} tag={t("lesson")} title={t(words(x.kind))} detail={t("seen in {n} versions", { n: x.n })} />)}
      {refused.map((h) => <Row key={h.key} tag={t("failed")} title={h.content.title} detail={h.content.status_reason ? st(h.content.status_reason) : h.key} />)}
    </ul>
  );
}
/** Why a study ended as it did; the words of the register's reasons. */
const REASON: Record<StudyReason, string> = {
  no_edge_before_costs: "no advantage shown before costs", after_costs: "not enough after costs", overfitting: "did not hold on other data", no_power: "too few cases to tell",
  blocked: "blocked: data or licence", not_measured: "not measured yet", void: "void: wrong method", not_stated: "reason not stated", go: "passed its criteria",
};
const VERDICT: Record<string, "ok" | "bad" | "warn" | "neutral"> = { GO: "ok", NO_GO: "bad", REJECTED: "bad", FAIL: "bad", INCONCLUSIVE: "warn", MIXED: "warn", INVALID: "warn" };
const VERDICT_WORD: Record<string, string> = {
  NO_GO: "NO-GO", INCONCLUSIVE: "INCONCLUSIVE", UNTESTED: "UNTESTED", NOT_MEASURED: "NOT MEASURED", INVALID: "INVALID", DIAGNOSIS: "DIAGNOSIS", MEASURING: "MEASURING", MIXED: "MIXED", NOT_APPLICABLE: "NOT APPLICABLE",
};
const ENDED = ["NO_GO", "REJECTED", "FAIL"];
/** What was already tested (OD-64): the reviewed register of studies, with the ended families above it. */
export function RecordedStudiesCard() {
  const t = useT();
  const query = useQuery({ queryKey: ["recorded-studies"], queryFn: api.recordedStudies, staleTime: Infinity });
  return (
    <Card title="Recorded studies" subtitle="what was already tested, with the verdict and its reason; a new idea starts here" padded={false}>
      <QueryView query={query}>{(data) => (
        <>
          <details className="border-b border-line px-4 py-3 text-[13px]">
            <summary className="cursor-pointer text-ink">{t("Ended families")} · <span className="num">{data.families.length}</span></summary>
            <ul className="mt-2 divide-y divide-line">{data.families.map((f) => (
              <li key={f.key} className="py-2"><span className="text-ink">{f.title}</span> <Badge tone="neutral">{t(f.state === "parked" ? "parked" : "closed family")}</Badge>
                <div className="text-xs text-ink-3">{f.decision}</div><div className="text-xs text-ink-3">{t("Opens again with")}: {f.reopens_with}</div></li>
            ))}</ul>
          </details>
          <ToolTable id="recorded-studies" rows={data.records} rowKey={(r) => r.id} pageSize={10} search={(r) => `${r.id} ${r.title} ${r.family} ${r.instrument ?? ""} ${r.timeframes.join(" ")}`}
            chips={[{ id: "all", label: "All", match: () => true }, { id: "ended", label: "Refused", match: (r) => ENDED.includes(r.status) },
              { id: "unclear", label: "Not settled", match: (r) => ["INCONCLUSIVE", "MIXED", "INVALID"].includes(r.status) }, { id: "open", label: "Not measured", match: (r) => ["UNTESTED", "NOT_MEASURED"].includes(r.status) }]}
            empty={<EmptyState compact title="No study recorded" />} columns={[
              { key: "title", header: "Study", cell: (r) => <div className="min-w-56 whitespace-normal text-ink">{r.title}<div className="font-mono text-xs text-ink-3">{r.id}</div></div> },
              { key: "status", header: "Verdict", cell: (r) => <Badge tone={VERDICT[r.status] ?? "neutral"} title={r.status_text}>{VERDICT_WORD[r.status] ?? r.status}</Badge> },
              { key: "reason", header: "Reason", cell: (r) => (r.reason_class ? t(REASON[r.reason_class]) : DASH) },
              { key: "market", header: "Market", cell: (r) => [r.instrument, r.timeframes.join(", ")].filter(Boolean).join(" · ") || DASH },
              { key: "date", header: "Date", cell: (r) => r.date },
            ]} />
        </>
      )}</QueryView>
    </Card>
  );
}

export function LessonsView() {
  return (
    <LearningGate>{(l) => (
      <div className="grid gap-4 2xl:grid-cols-2">
        <Card title="Lessons the next campaign uses" subtitle="from evaluated versions on development data" padded={false}><LessonList l={l} lessons={8} failed={0} /></Card>
        <Card title="Failed hypotheses, and why" padded={false}><LessonList l={l} lessons={0} failed={8} /></Card>
      </div>
    )}</LearningGate>
  );
}

// ------------------------------------------------------------------------------------------ lifecycle
export function LifecycleView() {
  const t = useT();
  const rows: Array<[string, string]> = [
    ["Campaign", "one question with its limits, dataset, costs and AI budget"], ["Strategy versions", "generated or registered, never changed afterwards"], ["Evidence", "backtests, stress, robustness, stored per version"],
    ["Qualification", "the fixed gates per candidate"], ["Validation", "sealed hold-out, one look"], ["Approval", "operator, password and code"],
  ];
  return (
    <div className="grid gap-4 2xl:grid-cols-12">
      <div className="grid min-w-0 2xl:col-span-7"><ResearchPipeline /></div>
      <Card className="2xl:col-span-5" title="How the records relate" subtitle="one campaign to an approved PAPER version">
        <ol className="grid gap-2 text-[13px]">{rows.map(([a, b], i) => <li key={a} className="grid grid-cols-[24px_140px_minmax(0,1fr)] items-center gap-3"><span className="num text-ink-3">{i + 1}</span><b className="font-medium text-ink">{t(a)}</b><span className="text-ink-3">{t(b)}</span></li>)}</ol>
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ candidates
const mark = (t: (s: string) => string, v: string | null | undefined) => (v === "pass" ? <span className="text-emerald-400">{t("passed")}</span> : v === "fail" ? <span className="text-rose-400">{t("failed")}</span> : <span className="text-ink-3">{v ? t(v) : t("not run")}</span>);
export function CandidatesTable({ detail }: { detail: (r: ManagerRow) => ReactNode }) {
  const t = useT();
  const query = useManagerList({ view: "active" });
  return (
    <Card title="Candidates and qualification" subtitle="Nothing is promoted automatically. PAPER use needs qualification, validation, native acceptance and your approval." padded={false}>
      <QueryView query={query}>{(data) => {
        const rows = data.versions.filter((r) => r.research?.development === "pass");
        return <ToolTable id="candidates" rows={rows} rowKey={(r) => r.version_id} pageSize={10} expand={detail} empty={<EmptyState compact title="No version passed the development screens" />} columns={[
          { key: "ver", header: "Version", cell: (r) => <Link to={`/strategies/${r.version_id}`} className="font-mono text-xs hover:underline">{name(r)}</Link> },
          { key: "m", header: "Market", cell: (r) => `${r.instrument} ${r.timeframe}` },
          { key: "dev", header: "Development", cell: (r) => mark(t, r.research?.development) },
          { key: "rob", header: "Robustness", cell: (r) => mark(t, r.research?.robustness) },
          { key: "q", header: "Qualification", cell: (r) => <StateBadge state={r.state} /> },
          { key: "val", header: "Validation (hold-out)", cell: (r) => <span className="text-ink-3">{t(PASSED.indexOf(r.state) >= 2 ? "passed" : "sealed")}</span> },
        ]} />;
      }}</QueryView>
    </Card>
  );
}

// ------------------------------------------------------------------------------------------ backtests and datasets
/** One evidence record's cumulative trade net and the fall from its peak, in USD, trade by trade. Never a PAPER result. */
export function BacktestEquity({ id, height = 220 }: { id: string; height?: number }) {
  const t = useT();
  const query = useQuery({ queryKey: ["research-equity", id], queryFn: () => api.researchEquity(id), staleTime: Infinity });
  return (
    <QueryView query={query}>{(e) => (
      <div className="space-y-2">
        <p className="flex flex-wrap gap-x-4 text-[13px] text-ink-3"><span>{t("Net")} <b className={cx("num", e.net > 0 ? "text-emerald-400" : e.net < 0 ? "text-rose-400" : "text-ink")}>{formatSigned(e.net)} USD</b></span><span>{t("max drawdown")} <b className="num text-ink">{formatNumber(e.max_drawdown, 2)} USD</b></span><span>{t("{n} trades", { n: e.points.length })}</span></p>
        <Lines numbered legend={false} axis={false} height={height - 68} label={t("Backtest equity")} series={[{ name: t("Net"), color: "var(--ink)", zero: true, points: e.points.map((p) => ({ t: p.seq, v: p.equity })) }]} />
        <Lines numbered legend={false} height={68} label={t("Drawdown from the running peak")} series={[{ name: t("Drawdown from the running peak"), color: "var(--bad)", area: true, points: e.points.map((p) => ({ t: p.seq, v: -Math.abs(p.drawdown) })) }]} />
        <p className="text-xs text-ink-3"><T>Research-engine backtest of one version, x axis = trade number. Never combined with PAPER or broker results.</T></p>
      </div>
    )}</QueryView>
  );
}
/** Every evidence record with its version's name where it is registered. */
export function useBacktests() {
  const learning = useLearning();
  const names = useManagerList({ view: "active" }).data?.versions;
  const rows = (learning.data?.comparison.strategies ?? []).flatMap((s) => Object.entries(s.by_source).flatMap(([source, list]) => list.map((r) => ({ ...r, source, version: s.strategy_version, row: names?.find((v) => v.version_id === s.strategy_version) }))));
  return { learning, rows };
}
export function BacktestsView() {
  const t = useT();
  const { rows } = useBacktests();
  const datasets = useQuery({ queryKey: ["research-datasets"], queryFn: api.researchDatasets, staleTime: 60_000 });
  const [picked, setPicked] = useState<string | null>(null);
  const shown = rows.find((r) => r.evidence_id === picked) ?? rows[0];
  const label = (r: (typeof rows)[number]) => (r.row ? name(r.row) : `${r.version.slice(0, 12)}…`);
  return (
    <div className="space-y-4">
      <Card title="Backtest results" subtitle="metrics as stored by the research engine" padded={false}>
        <LearningGate>{() => <ToolTable id="backtests" rows={rows} rowKey={(r) => r.evidence_id} pageSize={8} search={(r) => `${label(r)} ${r.version} ${r.evidence_id}`} onRowClick={(r) => setPicked(r.evidence_id)} selected={shown?.evidence_id ?? null} empty={<EmptyState compact title="No accepted evidence yet" />} columns={[
          { key: "ver", header: "Version", cell: (r) => <span className="font-mono text-xs">{label(r)}</span> },
          { key: "win", header: "Window", cell: (r) => <span className="num text-xs text-ink-3">{r.window.start.slice(0, 10)} – {r.window.end.slice(0, 10)}</span> },
          { key: "tr", header: "Trades", align: "right", cell: (r) => <span className="num">{r.trades}</span> },
          { key: "wr", header: "Win rate", align: "right", cell: (r) => <span className="num">{formatPercent(r.win_rate, 1)}</span> },
          { key: "pf", header: "Profit factor", align: "right", cell: (r) => <span className={cx("num", r.profit_factor !== null && (r.profit_factor >= 1.2 ? "text-emerald-400" : r.profit_factor < 1 ? "text-rose-400" : ""))}>{formatNumber(r.profit_factor, 2)}</span> },
          { key: "ex", header: "Expectancy R", align: "right", cell: (r) => <span className="num">{formatSigned(r.mean_r)}</span> },
          { key: "dd", header: "Max drawdown USD", align: "right", cell: (r) => <span className="num">{formatNumber(r.max_drawdown, 2)}</span> },
          { key: "net", header: "Net USD", align: "right", cell: (r) => <span className="num">{formatSigned(r.net)}</span> },
        ]} />}</LearningGate>
      </Card>
      {shown && <Card title="Backtest equity and drawdown" subtitle={`${label(shown)} · ${t("cumulative trade net, USD")}`}><BacktestEquity id={shown.evidence_id} /></Card>}
      <Card title="Datasets" padded={false} actions={<Link to="/advanced?tab=data" className={LINK}><T>Details</T></Link>}>
        <QueryView query={datasets}>{(d) => <DataTable rows={d.datasets} rowKey={(r) => r.key} empty={<EmptyState compact title="No dataset registered" />} columns={[
          { key: "n", header: "Dataset", cell: (r) => [r.broker?.server ?? r.source, r.symbol, r.timeframe].filter(Boolean).join(" · ") },
          { key: "r", header: "Range", cell: (r) => <span className="num">{r.time?.first_utc?.slice(0, 10) ?? DASH} – {r.time?.last_utc?.slice(0, 10) ?? DASH}</span> },
          { key: "u", header: "Use", cell: (r) => (r.classification ? t("class {c}", { c: r.classification.proposed_class }) : DASH) },
        ]} />}</QueryView>
      </Card>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ history
const OUTCOMES: Array<{ label: string; fill: Fill; swatch: string; match: (c: CampaignRow) => boolean }> = [
  { label: "Candidates", fill: "ok", swatch: "bg-emerald-400", match: (c) => c.outcome === "CANDIDATES" },
  { label: "No qualified candidate", fill: "neutral", swatch: "bg-ink-3", match: (c) => c.outcome === "NO_QUALIFIED_CANDIDATE" },
  { label: "Inconclusive", fill: "warn", swatch: "bg-amber-400", match: (c) => c.outcome !== null && c.outcome !== "CANDIDATES" && c.outcome !== "NO_QUALIFIED_CANDIDATE" },
];
export function HistoryView() {
  const t = useT();
  const language = useLanguage();
  const query = useCampaigns();
  return (
    <QueryView query={query}>{(data) => {
      const ended = data.campaigns.filter((c) => c.outcome);
      const months = [...new Set(ended.map((c) => c.created_at.slice(0, 7)))].sort().slice(-6);
      return (
        <div className="grid items-start gap-4 2xl:grid-cols-12">
          <Card className="2xl:col-span-5" title="Campaigns per month" subtitle="by outcome">
            {months.length ? <><ColumnChart whole height={200} label={t("Campaigns per month")} bars={months.map((m) => ({ label: new Date(`${m}-15T00:00:00Z`).toLocaleString(language === "sq" ? "sq-AL" : "en-GB", { month: "short", timeZone: "UTC" }), parts: OUTCOMES.map((o) => ({ value: ended.filter((c) => c.created_at.startsWith(m) && o.match(c)).length, fill: o.fill, label: t(o.label) })) }))} />
              <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-3">{OUTCOMES.map((o) => <span key={o.label} className="inline-flex items-center gap-2"><i className={cx("h-1 w-3 rounded-sm", o.swatch)} aria-hidden />{t(o.label)}</span>)}</div></> : <EmptyState compact title="No completed campaign yet" />}
          </Card>
          <Card className="2xl:col-span-7" title="Research history" padded={false}>
            <ToolTable id="research-history" plain rows={ended} rowKey={(c) => c.key} pageSize={6} empty={<EmptyState compact title="No completed campaign yet" />} columns={[
              { key: "d", header: "Date", cell: (c) => <Timestamp iso={c.created_at} /> },
              { key: "c", header: "Campaign", cell: (c) => <Link to={`/research?view=campaigns&campaign=${encodeURIComponent(c.key)}`} className="hover:underline"><span className="font-mono text-xs">{c.key}</span> · {c.name}</Link> },
              { key: "r", header: "Result", wrap: true, cell: (c) => <span title={t(outcomeLabel(c))} className="font-mono text-xs">{c.outcome}</span> },
            ]} />
          </Card>
        </div>
      );
    }}</QueryView>
  );
}

/** The reason codes of an open slot (factory.generator_v9.OPEN_SLOT_REASONS). */
const SLOT_REASON: Record<string, string> = {
  no_evidence: "no evidence for it", cost: "the move does not pay the costs", already_tested: "already tested",
  not_expressible: "not expressible with the rules", too_few_trades: "too few trades", conflicts_with_objective: "conflicts with the objective",
  other: "other reason",
};

/** techi-generator/9: what was checked before the call and before a backtest, and why a slot stayed empty. */
export function IdeaChecks({ requests }: { requests: CampaignAiRequest[] }) {
  const t = useT();
  const st = useServerText();
  const rows = requests.flatMap((r) => [
    ...[...(r.objective_check?.refusals ?? []), ...(r.objective_check?.warnings ?? [])].map((n) => ({ what: t("Objective"), result: t("warning"), tone: "warn" as const, why: st(n.text, n.text_msg) })),
    ...(r.screen?.candidates ?? []).flatMap((c) => [
      ...c.refused.map((n) => ({ what: c.strategy_id, result: t("stopped before the backtest"), tone: "bad" as const, why: st(n.text, n.text_msg) })),
      ...c.warnings.map((n) => ({ what: c.strategy_id, result: t("warning"), tone: "warn" as const, why: st(n.text, n.text_msg) })),
    ]),
    ...(r.open_slots?.open ?? []).map((s) => ({ what: s.mechanism, result: t("not proposed"), tone: "neutral" as const, why: `${t(SLOT_REASON[s.reason] ?? s.reason)} · ${s.detail}` })),
    ...(r.open_slots?.unexplained ? [{ what: `${r.open_slots.unexplained} ${t("ideas")}`, result: t("not proposed"), tone: "neutral" as const, why: t("the model gave no reason") }] : []),
  ].map((x, i) => ({ ...x, id: `${r.id}-${i}` })));
  if (rows.length === 0) return null;
  return (
    <DataTable rows={rows} rowKey={(x) => x.id} dense columns={[
      { key: "what", header: "Idea", wrap: true, cell: (x) => x.what },
      { key: "result", header: "Check", cell: (x) => <Badge tone={x.tone}>{x.result}</Badge> },
      { key: "why", header: "Reason", wrap: true, cell: (x) => x.why },
    ]} />
  );
}

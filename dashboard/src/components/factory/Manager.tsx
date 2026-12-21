// v03.5.0 Strategy Manager: every registered version with its lifecycle state (GET /factory/manager), a separate
// archived view, research drafts, a 2–4 version comparison and the lifecycle panel of one version. Every action is
// a backend transition (POST /factory/lifecycle/{id}, reauth + confirmation); the panel shows only the actions the
// server lists and, for a blocked one, the server's reason. Nothing here backtests, evaluates the hold-out, starts
// PAPER execution or reaches a broker: a lifecycle state is a record behind the execution locks.
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Fragment, useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { managerApi } from "../../api/client";
import { useManagerCompare, useManagerList, useManagerVersion } from "../../api/hooks";
import type { DraftRow, LifecycleAction, LifecycleState, LifecycleView, ManagerFilters, ManagerRow } from "../../api/types";
import { DASH } from "../../lib/format";
import { T, useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import type { Tone } from "../../lib/status";
import { FIELD, useReauth, useWindowOpen, type Ask } from "../reauth";
import { Badge, Button, Card, cx, EmptyState, ErrorState, KeyValue, Loading, Modal, Notice, Timestamp } from "../ui";
import { ApprovalsPanel, PROMOTION_INVALIDATE, PromotionChainPanel, requestApproval } from "./Promotion";
import { dsrNum, short } from "./Research";
import { useSearchParam } from "./Tabs";

export const STATE_LABEL: Record<LifecycleState, string> = {
  draft: "Draft", registered: "Registered", backtested: "Backtested", qualification_failed: "Qualification failed",
  qualification_passed: "Qualification passed", holdout_pending: "Hold-out pending", holdout_validated: "Hold-out validated",
  experimental_paper: "Experimental PAPER", qualified_paper_eligible: "Qualified PAPER eligible", paper_active: "Qualified PAPER active",
  paper_paused: "Qualified PAPER paused", paper_completed: "Qualified PAPER completed", demo_eligible: "DEMO eligible",
  disabled: "Disabled", archived: "Archived",
};
const STATE_TONE: Partial<Record<LifecycleState, Tone>> = {
  qualification_failed: "bad", qualification_passed: "ok", holdout_validated: "ok", demo_eligible: "ok", paper_completed: "ok",
  holdout_pending: "warn", experimental_paper: "info", paper_active: "info", paper_paused: "warn", qualified_paper_eligible: "info",
};
export const ACTION_LABEL: Record<LifecycleAction, string> = {
  request_holdout: "Request hold-out", start_experimental_paper: "Start experimental PAPER",
  mark_paper_eligible: "Mark Qualified PAPER eligible", start_paper: "Start Qualified PAPER", pause_paper: "Pause PAPER",
  resume_paper: "Resume PAPER", complete_paper: "Complete Qualified PAPER", mark_demo_eligible: "Mark DEMO eligible",
  disable: "Disable", enable: "Enable", archive: "Archive", restore: "Restore",
};
const FILTERS = [
  { key: "state", label: "Filter by lifecycle state", all: "All states" },
  { key: "family", label: "Filter by family", all: "All families" },
  { key: "timeframe", label: "Filter by timeframe", all: "All timeframes" },
  { key: "campaign", label: "Filter by campaign", all: "All campaigns" },
  { key: "verdict", label: "Filter by verdict", all: "All verdicts" },
] as const;
const DRAFT_HEADERS = ["Draft", "Source", "Note", "Created", "Registered"];
const INVALIDATE = [...PROMOTION_INVALIDATE, ["factory-manager-compare"]];
const SELECT = "rounded-md border border-line bg-surface-2 px-2 py-1 text-xs text-ink focus:border-action focus:outline-none";

export function StateBadge({ state }: { state: LifecycleState | undefined | null }) {
  if (!state) return <span className="text-ink-3">{DASH}</span>;
  return <Badge tone={STATE_TONE[state] ?? "neutral"}>{STATE_LABEL[state]}</Badge>;
}

function verdictTone(v: string | null): Tone {
  return v === "PASS" ? "ok" : v === "FAIL" ? "bad" : v === "INCONCLUSIVE" ? "warn" : "neutral";
}

type SortKey = "strategy" | "state" | "verdict" | "timeframe" | "campaign" | "trials" | "dsr" | "registered";
const SORTERS: Record<SortKey, (r: ManagerRow) => string | number> = {
  strategy: (r) => `${r.strategy_id} ${r.version}`, state: (r) => r.state, verdict: (r) => r.verdict ?? "",
  timeframe: (r) => r.timeframe, campaign: (r) => r.campaign ?? "", trials: (r) => r.trials, dsr: (r) => r.dsr_max ?? -1,
  registered: (r) => r.registered_at,
};

// ------------------------------------------------------------------------------------------ the page
export function ManagerPanel() {
  const t = useT();
  const [viewParam, setView] = useSearchParam("mview");
  const view = viewParam === "archived" || viewParam === "drafts" || viewParam === "approvals" ? viewParam : "active";
  const [expanded, setExpanded] = useSearchParam("version");
  const [compareParam, setCompare] = useSearchParam("compare");
  const [filters, setFilters] = useState<ManagerFilters>({});
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: "registered", dir: -1 });
  const [selected, setSelected] = useState<string[]>([]);
  const [bulkReason, setBulkReason] = useState("");
  const [cloneOf, setCloneOf] = useState<ManagerRow | null>(null);
  const list = useManagerList({ ...filters, view: view === "archived" ? "archived" : "active" });
  const windowOpen = useWindowOpen(list.data?.reauth_expires_at ?? null);
  const reauth = useReauth(windowOpen, INVALIDATE);
  const rows = useMemo(() => {
    const data = [...(list.data?.versions ?? [])];
    const f = SORTERS[sort.key];
    return data.sort((a, b) => (f(a) < f(b) ? -1 : f(a) > f(b) ? 1 : 0) * sort.dir);
  }, [list.data, sort]);
  const compareIds = (compareParam ?? "").split(",").filter(Boolean);
  const visibleSelected = selected.filter((id) => rows.some((r) => r.version_id === id));
  const toggle = (id: string) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const bulk = (action: "archive" | "restore" | "disable") => reauth.ask({
    title: t("{action}: {n} version(s)", { action: t(ACTION_LABEL[action]), n: visibleSelected.length }),
    detail: <BulkSummary ids={visibleSelected} rows={rows} reason={bulkReason} />,
    confirmLabel: t(ACTION_LABEL[action]), danger: true,
    run: (r) => managerApi.bulk(visibleSelected, action, bulkReason.trim(), r),
    done: () => { setSelected([]); setBulkReason(""); },
  });
  const facets = list.data?.facets;
  const header = (key: SortKey, label: string, align?: "right") => (
    <th scope="col" aria-sort={sort.key === key ? (sort.dir === 1 ? "ascending" : "descending") : "none"}
      className={cx("sticky top-0 z-10 whitespace-nowrap border-b border-line bg-surface px-2 py-1.5 font-medium", align === "right" && "text-right")}>
      <button type="button" className="hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60"
        onClick={() => setSort((s) => ({ key, dir: s.key === key ? (s.dir === 1 ? -1 : 1) : 1 }))}>
        {t(label)}{sort.key === key ? (sort.dir === 1 ? " ↑" : " ↓") : ""}
      </button>
    </th>
  );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2" role="toolbar" aria-label={t("Strategy Manager filters")}>
        <div role="tablist" aria-label={t("Strategy Manager views")} className="flex overflow-hidden rounded-md border border-line text-xs">
          {([["active", "Active", list.data ? list.data.total - list.data.archived : null], ["archived", "Archived", list.data?.archived ?? null],
             ["drafts", "Drafts", list.data?.drafts.length ?? null], ["approvals", "Approvals", null]] as const).map(([id, label, n]) => (
            <button key={id} type="button" role="tab" aria-selected={view === id} onClick={() => { setView(id === "active" ? null : id); setSelected([]); }}
              className={cx("px-2.5 py-1 font-medium", view === id ? "bg-surface-2 text-ink" : "text-ink-3 hover:text-ink-2")}>
              {t(label)} {n !== null && <span className="tabular-nums text-ink-3">{n}</span>}
            </button>
          ))}
        </div>
        {view !== "drafts" && view !== "approvals" && (
          <>
            <input type="search" aria-label={t("Search strategies")} placeholder={t("Search id, version, family")} value={filters.q ?? ""}
              onChange={(e) => setFilters((f) => ({ ...f, q: e.target.value || undefined }))} className={cx(SELECT, "w-52")} />
            {FILTERS.map(({ key, label, all }) => (
              <select key={key} aria-label={t(label)} className={SELECT} value={filters[key] ?? ""}
                onChange={(e) => setFilters((f) => ({ ...f, [key]: e.target.value || undefined }))}>
                <option value="">{t(all)}</option>
                {(facets?.[key] ?? []).map((v) => <option key={v} value={v}>{key === "state" ? t(STATE_LABEL[v as LifecycleState] ?? v) : v}</option>)}
              </select>
            ))}
            {Object.values(filters).some(Boolean) && <Button onClick={() => setFilters({})}><T>Clear filters</T></Button>}
          </>
        )}
      </div>
      {view !== "drafts" && view !== "approvals" && visibleSelected.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-line bg-surface-2 px-2 py-1.5 text-xs" aria-label={t("Selection actions")}>
          <span className="tabular-nums text-ink-2">{t("{n} selected", { n: visibleSelected.length })}</span>
          <Button disabled={visibleSelected.length < 2 || visibleSelected.length > 4}
            title={visibleSelected.length < 2 || visibleSelected.length > 4 ? t("Select 2 to 4 versions to compare") : undefined}
            onClick={() => setCompare(visibleSelected.join(","))}><T>Compare</T></Button>
          <input aria-label={t("Reason for the bulk action")} placeholder={t("Reason (required)")} value={bulkReason} maxLength={500}
            onChange={(e) => setBulkReason(e.target.value)} className={cx(SELECT, "w-56")} />
          {(view === "archived" ? (["restore"] as const) : (["archive", "disable"] as const)).map((a) => (
            <Button key={a} disabled={bulkReason.trim().length < 3} onClick={() => bulk(a)}
              title={bulkReason.trim().length < 3 ? t("Give a reason of at least 3 characters") : undefined}>{t(ACTION_LABEL[a])}</Button>
          ))}
          <Button onClick={() => setSelected([])}><T>Clear selection</T></Button>
        </div>
      )}
      {compareIds.length >= 2 && <ComparePanel ids={compareIds} onClose={() => setCompare(null)} />}
      {view === "approvals" ? <ApprovalsPanel /> : list.isPending ? <Loading /> : list.isError ? <ErrorState error={list.error} onRetry={() => void list.refetch()} /> : view === "drafts"
        ? <DraftsTable drafts={list.data.drafts} ask={reauth.ask} />
        : (
          <div className="max-h-[70vh] overflow-auto rounded-md border border-line" role="region" aria-label={t("Strategy versions")} tabIndex={0}>
            {rows.length === 0 ? (
              <EmptyState compact title={view === "archived" ? "No archived version" : "No version matches the filters"} />
            ) : (
              <table className="w-full border-collapse text-xs">
                <thead className="text-left text-ink-3">
                  <tr>
                    <th scope="col" className="sticky top-0 z-10 w-8 border-b border-line bg-surface px-2 py-1.5">
                      <input type="checkbox" aria-label={t("Select all shown")} checked={visibleSelected.length === rows.length}
                        onChange={(e) => setSelected(e.target.checked ? rows.map((r) => r.version_id) : [])} />
                    </th>
                    {header("strategy", "Strategy")}
                    {header("state", "Lifecycle")}
                    {header("verdict", "Verdict")}
                    <th scope="col" className="sticky top-0 z-10 border-b border-line bg-surface px-2 py-1.5 font-medium">{t("Family")}</th>
                    {header("timeframe", "TF")}
                    {header("campaign", "Campaign")}
                    <th scope="col" className="sticky top-0 z-10 border-b border-line bg-surface px-2 py-1.5 font-medium">{t("Research stage")}</th>
                    <th scope="col" className="sticky top-0 z-10 border-b border-line bg-surface px-2 py-1.5 font-medium">{t("Eligibility")}</th>
                    {header("trials", "Trials", "right")}
                    {header("dsr", "Max DSR", "right")}
                    {header("registered", "Registered")}
                    <th scope="col" className="sticky top-0 z-10 border-b border-line bg-surface px-2 py-1.5 text-right font-medium">{t("Actions")}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {rows.map((r) => {
                    const open = expanded === r.version_id;
                    return (
                      <Fragment key={r.version_id}>
                        <tr className={cx("hover:bg-surface-2", open && "bg-surface-2")}>
                          <td className="px-2 py-1"><input type="checkbox" aria-label={t("Select {name}", { name: `${r.strategy_id} v${r.version}` })}
                            checked={selected.includes(r.version_id)} onChange={() => toggle(r.version_id)} /></td>
                          <td className="whitespace-nowrap px-2 py-1">
                            <button type="button" aria-expanded={open} onClick={() => setExpanded(open ? null : r.version_id)}
                              className="inline-flex items-center gap-1 font-medium text-ink hover:text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60">
                              {open ? <ChevronDown className="size-3.5" aria-hidden /> : <ChevronRight className="size-3.5" aria-hidden />}
                              {r.strategy_id} v{r.version}
                            </button>
                            <span className="ml-2 font-mono text-[10px] text-ink-3" title={r.version_id}>{r.version_id.slice(0, 8)}</span>
                          </td>
                          <td className="whitespace-nowrap px-2 py-1"><StateBadge state={r.state} /></td>
                          <td className="whitespace-nowrap px-2 py-1">{r.verdict ? <Badge tone={verdictTone(r.verdict)}>{r.verdict}</Badge> : <span className="text-ink-3"><T>no backtest</T></span>}</td>
                          <td className="whitespace-nowrap px-2 py-1 text-ink-2">{r.family ?? <span className="text-ink-3">{r.source === "bundled" ? t("template") : DASH}</span>}</td>
                          <td className="whitespace-nowrap px-2 py-1 text-ink-2">{r.timeframe}</td>
                          <td className="whitespace-nowrap px-2 py-1 text-ink-2">{r.campaign ?? r.research?.campaigns.join(", ") ?? DASH}</td>
                          <td className="whitespace-nowrap px-2 py-1">{r.research?.stage ? <Badge tone={r.research.development === "pass" ? "info" : r.research.development === "fail" ? "bad" : "neutral"}>{t(r.research.stage)}</Badge> : <span className="text-ink-3">{DASH}</span>}</td>
                          <td className="whitespace-nowrap px-2 py-1"><EligibilityCell row={r} /></td>
                          <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums text-ink-2">{r.trials}</td>
                          <td className="whitespace-nowrap px-2 py-1 text-right tabular-nums text-ink-2">{dsrNum(r.dsr_max)}</td>
                          <td className="whitespace-nowrap px-2 py-1 text-ink-3"><Timestamp iso={r.registered_at} relative={false} /></td>
                          <td className="whitespace-nowrap px-2 py-1 text-right">
                            <Button onClick={() => setCloneOf(r)} title={t("Clone into a new research draft (the version stays unchanged)")}><T>Clone</T></Button>
                          </td>
                        </tr>
                        {open && (
                          <tr><td colSpan={13} className="space-y-3 bg-canvas px-3 py-3">
                            <Link to={`/strategies/${encodeURIComponent(r.version_id)}`} className="inline-block text-xs text-ink underline decoration-field underline-offset-2 hover:decoration-ink">{t("Open strategy page")}</Link>
                            <LifecycleTrack row={r} />
                            {r.research && <ResearchResult res={r.research} state={r.state} />}
                            <VersionLifecycle id={r.version_id} ask={reauth.ask} />
                          </td></tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        )}
      {cloneOf && <CloneDialog source={cloneOf} ask={reauth.ask} onClose={() => setCloneOf(null)} />}
      {reauth.dialog}
    </div>
  );
}

/** The lifecycle track of one version, from existing fields only: a step is "reached", "blocked" (with the server's
 * reason), "pending" (not yet evaluated) or "unavailable" (the data is missing; never guessed). Eligibility only: it is
 * never permission to trade (execution stays disabled; DEMO is locked). */
function EligibilityCell({ row }: { row: ManagerRow }) {
  const t = useT();
  const steps = lifecycleTrack(row);
  const get = (id: string) => steps.find((x) => x.id === id)!;
  const paper = get("paper"), demo = get("demo");
  const word = (x: TrackStep) => (x.status === "reached" ? "eligible" : x.status === "unavailable" ? "unavailable" : x.status === "blocked" ? "blocked" : "not reached");
  return (
    <span className="flex flex-col gap-0.5" title={paper.reason}>
      <Badge tone={TRACK_TONE[paper.status]}>{`${t("PAPER")}: ${t(word(paper))}`}</Badge>
      <Badge tone={TRACK_TONE[demo.status]}>{`${t("DEMO")}: ${t(word(demo))}`}</Badge>
    </span>
  );
}
export type TrackStatus = "reached" | "blocked" | "pending" | "unavailable";
export interface TrackStep { id: string; label: string; status: TrackStatus; reason?: string }
const FORMAL: LifecycleState[] = ["qualified_paper_eligible", "paper_active", "paper_paused", "paper_completed", "demo_eligible"];
export function lifecycleTrack(row: Pick<ManagerRow, "state" | "research">): TrackStep[] {
  const res = row.research;
  const formal = FORMAL.includes(row.state);
  if (!res) {
    const na = (id: string, label: string): TrackStep => ({ id, label, status: "unavailable" });
    return [na("research", "Research"), na("development", "Development screen"), na("robustness", "Robustness"), na("candidate", "Candidate"),
      { id: "qualification", label: "Qualification", status: formal ? "reached" : row.state === "qualification_failed" ? "blocked" : "pending" },
      { id: "paper", label: "PAPER eligible", status: formal ? "reached" : "unavailable" },
      { id: "demo", label: "DEMO eligible", status: row.state === "demo_eligible" ? "reached" : "pending" }];
  }
  const reached = res.stage ?? "";
  const rank = ["research_eligible", "development_candidate", "robustness_candidate", "exploratory_paper_eligible", "formally_qualified_paper", "controlled_demo_eligible"].indexOf(reached);
  const dev: TrackStatus = res.development === "pass" ? "reached" : res.development === "fail" || res.development === "incomplete" ? "blocked" : "pending";
  const rob: TrackStatus = res.robustness === "pass" ? "reached" : res.robustness === "unavailable" ? "unavailable" : res.robustness === "fail" ? "blocked" : "pending";
  const why = res.next_blocked_by ?? undefined;
  return [
    { id: "research", label: "Research", status: rank >= 0 ? "reached" : "pending" },
    { id: "development", label: "Development screen", status: dev, reason: dev === "blocked" ? why : undefined },
    { id: "robustness", label: "Robustness", status: dev === "reached" ? rob : "pending", reason: dev === "reached" && rob !== "reached" ? why : undefined },
    { id: "candidate", label: "Candidate", status: rank >= 1 ? "reached" : dev === "blocked" ? "blocked" : "pending", reason: rank < 1 ? why : undefined },
    { id: "qualification", label: "Qualification", status: formal ? "reached" : row.state === "qualification_failed" ? "blocked" : "pending",
      reason: formal ? undefined : "formal qualification is a separate lifecycle step; a development candidate is not qualified" },
    { id: "paper", label: "PAPER eligible", status: formal || rank >= 3 ? "reached" : why ? "blocked" : "pending",
      reason: formal || rank >= 3 ? undefined : why ?? res.paper?.ea_compatible.reason ?? undefined },
    { id: "demo", label: "DEMO eligible", status: row.state === "demo_eligible" ? "reached" : "pending" },
  ];
}
const TRACK_TONE: Record<TrackStatus, "ok" | "bad" | "neutral" | "warn"> = { reached: "ok", blocked: "bad", pending: "neutral", unavailable: "warn" };
export function LifecycleTrack({ row }: { row: Pick<ManagerRow, "state" | "research"> }) {
  const t = useT();
  const steps = lifecycleTrack(row);
  const blocked = steps.find((x) => x.status === "blocked" && x.reason);
  return (
    <div data-testid="lifecycle-track" className="space-y-1">
      <div className="flex flex-wrap items-center gap-1">
        {steps.map((x) => <Badge key={x.id} tone={TRACK_TONE[x.status]} title={x.reason}>{`${t(x.label)}: ${t(x.status)}`}</Badge>)}
      </div>
      {blocked && <p className="text-ink-3">{t("Blocked at")} {t(blocked.label)}: {blocked.reason}</p>}
      <p className="text-ink-3">{t("PAPER and DEMO eligibility is eligibility only, never permission to trade: execution is disabled and DEMO is locked.")}</p>
    </div>
  );
}

/** C2: the research result of one version (computed on read; never a lifecycle transition or a qualification). */
export function ResearchResult({ res, state }: { res: NonNullable<ManagerRow["research"]>; state?: LifecycleState }) {
  const t = useT();
  const paper = res.paper;
  const qualified = paper?.ea.filter((a) => a.mode === "qualified_paper" && a.status === "active") ?? [];
  const experimental = paper?.ea.filter((a) => a.mode === "experimental_paper" && a.status === "active") ?? [];
  const path: Array<[string, string]> = [
    [t("Research candidate"), t(res.stage ?? "not evaluated")],
    [t("Exploratory PAPER (research replay)"), paper?.exploratory ? `${t(paper.exploratory.status)}${paper.exploratory.released ? "" : ` · ${t("not released")}`}`
      : t(paper?.exploratory_eligible ? "eligible, not enrolled" : "not eligible")],
    [t("EA PAPER"), paper?.ea_compatible.compatible
      ? `${experimental.length} ${t("experimental")} · ${qualified.length} ${t("formally qualified")}`
      : `${t("not compatible")}: ${paper?.ea_compatible.reason ?? DASH}`],
    [t("Formally qualified PAPER"), t(state === "qualified_paper_eligible" || state === "paper_active" || state === "paper_completed" ? state : "not reached")],
    [t("Controlled DEMO"), t(state === "demo_eligible" ? "eligible (locked: no order is possible)" : "not reached")],
  ];
  return (
    <div className="rounded border border-line p-2 text-xs">
      <div className="mb-1 flex flex-wrap items-center gap-2">
        <b>{t("Research result")}</b>
        {res.stage && <Badge tone="info">{t(res.stage)}</Badge>}
        <Badge tone="neutral">{t(res.qualification ? "Development candidate, not formally qualified" : "Not qualified")}</Badge>
      </div>
      <KeyValue items={[
        [t("Development screen (base + stress)"), t(res.development ?? "no evidence")],
        [t("Robustness"), t(res.robustness ?? "not run")],
        [t("Next stage blocked by"), res.next_blocked_by ?? DASH],
        [t("Research evidence"), String(res.evidence)],
        [t("Lineage"), res.lineage ? `${res.lineage.campaign}${res.lineage.parent ? ` · ${t("improves")} ${res.lineage.parent.slice(0, 8)}` : ` · ${t("generated")}`}${res.lineage.hypothesis ? ` · ${res.lineage.hypothesis}` : ""}${res.lineage.lessons ? ` · ${res.lineage.lessons} ${t("lessons")}` : ""}` : DASH],
      ]} />
      <p className="mt-2 font-medium">{t("Path to execution")}</p>
      <KeyValue items={path} />
      {res.preregistered.length > 0 && (
        <ul className="mt-1 space-y-0.5">{res.preregistered.map((p, i) => (
          <li key={i}>{t("Preregistered")} {p.metric} {p.direction} {p.size}: <Badge tone={p.result === "pass" ? "ok" : p.result === "fail" ? "bad" : "warn"}>{t(p.result)}</Badge> ({p.value ?? DASH})</li>
        ))}</ul>
      )}
      <p className="mt-1 text-ink-3">{t("Formal qualification, the hold-out and promotion stay with the lifecycle and the approval chain below.")}</p>
    </div>
  );
}

function BulkSummary({ ids, rows, reason }: { ids: string[]; rows: ManagerRow[]; reason: string }) {
  const t = useT();
  return (
    <div className="space-y-1 text-xs">
      <ul className="max-h-40 overflow-auto">
        {ids.map((id) => { const r = rows.find((x) => x.version_id === id); return <li key={id}>{r ? `${r.strategy_id} v${r.version}` : id.slice(0, 12)}</li>; })}
      </ul>
      <p className="text-ink-3">{t("Reason: {reason}", { reason })}</p>
      <p className="text-ink-3"><T>All or nothing: if one version is refused, nothing is recorded.</T></p>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ lifecycle panel
export function VersionLifecycle({ id, ask }: { id: string; ask: Ask }) {
  const t = useT();
  const st = useServerText();
  const detail = useManagerVersion(id);
  const [reason, setReason] = useState("");
  if (detail.isPending) return <Loading />;
  if (detail.isError) return <ErrorState error={detail.error} onRetry={() => void detail.refetch()} />;
  const d = detail.data;
  const lc = d.lifecycle;
  const name = `${d.strategy_id} v${d.version}`;
  const run = (action: LifecycleAction) => ask({
    title: t("{action}: {name}", { action: t(ACTION_LABEL[action]), name }),
    detail: <p className="text-xs">{t("Reason: {reason}", { reason: reason.trim() })}</p>,
    confirmLabel: t(ACTION_LABEL[action]), danger: true,
    run: (r) => managerApi.transition(id, action, reason.trim(), r),
    done: () => setReason(""),
  });
  const request = (action: LifecycleAction) => {
    if (action === "mark_paper_eligible" || action === "mark_demo_eligible") requestApproval(ask, t, id, name, action, reason.trim(), () => setReason(""));
  };
  return (
    <div className="space-y-4">
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.2fr)]" aria-label={t("Lifecycle of {name}", { name })} role="region">
      <div className="space-y-2 text-xs">
        <h3 className="text-[11px] font-semibold uppercase tracking-wide text-ink-3"><T>Lifecycle</T></h3>
        <div className="flex flex-wrap items-center gap-2">
          <StateBadge state={lc.state} />
          <span className="text-ink-3">{lc.source === "evidence" ? t("derived from the recorded evidence") : t("recorded transition")}</span>
        </div>
        <p className="text-ink-2">{st(lc.derived.basis, lc.derived.basis_msg)}</p>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
          <dt className="text-ink-3"><T>Evidence state</T></dt><dd><StateBadge state={lc.derived.state} /></dd>
          <dt className="text-ink-3"><T>Backtest trials</T></dt><dd className="tabular-nums">{lc.derived.trial_rows.length ? lc.derived.trial_rows.map((r) => `#${r}`).join(", ") : t("none recorded")}</dd>
          <dt className="text-ink-3"><T>Hold-out</T></dt>
          <dd>{lc.holdout.length ? lc.holdout.map((h) => [t(h.kind === "claimed" ? "claimed" : "completed"), h.outcome ?? "", h.synthetic ? t("(synthetic)") : ""].filter(Boolean).join(" ")).join(", ") : t("not used (one-time evaluation, operator-authorized)")}</dd>
          <dt className="text-ink-3"><T>Qualified PAPER</T></dt><dd><PaperProgress lc={lc} /></dd>
          <dt className="text-ink-3"><T>Runtime assignments</T></dt><dd className="tabular-nums">{lc.assignments.length || t("none")}</dd>
        </dl>
      </div>
      <div className="space-y-2 text-xs">
        <h3 className="text-[11px] font-semibold uppercase tracking-wide text-ink-3"><T>Transitions</T></h3>
        {lc.actions.length === 0 ? <p className="text-ink-3"><T>No transition exists from this state.</T></p> : (
          <>
            <label className="block text-ink-3"><T>Reason (required, recorded with the transition)</T>
              <input className={FIELD} value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} />
            </label>
            <ul className="space-y-1.5">
              {lc.actions.map((a) => (
                <li key={a.action} className="flex flex-wrap items-center gap-2">
                  <Button disabled={!a.allowed || reason.trim().length < 3} onClick={() => (a.approval ? request(a.action) : run(a.action))}
                    tone={a.action === "archive" || a.action === "disable" ? "neutral" : "primary"}
                    title={!a.allowed ? (a.blocked ? st(a.blocked, a.blocked_msg) : undefined) : reason.trim().length < 3 ? t("Give a reason of at least 3 characters") : undefined}>
                    {a.approval ? t("Request approval: {action}", { action: t(ACTION_LABEL[a.action]) }) : t(ACTION_LABEL[a.action])}
                  </Button>
                  {a.to && <span className="text-ink-3">→ {t(STATE_LABEL[a.to])}</span>}
                  {a.approval && <span className="text-ink-3"><T>(operator approval, then a decision in Approvals)</T></span>}
                  {!a.allowed && a.blocked && <span className="text-amber-500"><T>Blocked:</T> {st(a.blocked, a.blocked_msg)}</span>}
                </li>
              ))}
            </ul>
          </>
        )}
        <p className="text-ink-3"><T>A lifecycle state is a record: nothing runs or trades while the execution locks hold.</T></p>
      </div>
      <div className="min-w-0 space-y-2 text-xs">
        <h3 className="text-[11px] font-semibold uppercase tracking-wide text-ink-3"><T>Recorded transitions</T></h3>
        {lc.events.length === 0 ? <p className="text-ink-3"><T>None: the state is derived from the evidence.</T></p> : (
          <table className="w-full border-collapse">
            <thead className="text-left text-ink-3"><tr>
              <th className="py-1 pr-2 font-medium"><T>When</T></th><th className="py-1 pr-2 font-medium"><T>Change</T></th>
              <th className="py-1 pr-2 font-medium"><T>Reason</T></th><th className="py-1 font-medium text-right"><T>Audit</T></th>
            </tr></thead>
            <tbody className="divide-y divide-line">
              {lc.events.map((e) => (
                <tr key={e.id}>
                  <td className="whitespace-nowrap py-1 pr-2 text-ink-3"><Timestamp iso={e.at} relative={false} /></td>
                  <td className="py-1 pr-2">{t(STATE_LABEL[e.from])} → {t(STATE_LABEL[e.to])}</td>
                  <td className="py-1 pr-2 text-ink-2 [overflow-wrap:anywhere]">{e.reason}</td>
                  <td className="py-1 text-right font-mono text-[10px] text-ink-3" title={e.row_hash}>#{e.audit_event_id ?? DASH}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <h3 className="pt-1 text-[11px] font-semibold uppercase tracking-wide text-ink-3"><T>Backtests</T></h3>
        {d.backtests.length === 0 ? <p className="text-ink-3"><T>none recorded</T></p> : (
          <table className="w-full border-collapse">
            <thead className="text-left text-ink-3"><tr>
              <th className="py-1 pr-2 font-medium"><T>Trial row</T></th><th className="py-1 pr-2 font-medium"><T>Verdict</T></th>
              <th className="py-1 pr-2 font-medium"><T>Campaign</T></th><th className="py-1 pr-2 text-right font-medium">N</th>
              <th className="py-1 text-right font-medium"><T>Max DSR</T></th>
            </tr></thead>
            <tbody className="divide-y divide-line">
              {d.backtests.map((b) => (
                <tr key={b.row}>
                  <td className="py-1 pr-2 tabular-nums">#{b.row}</td>
                  <td className="py-1 pr-2"><Badge tone={verdictTone(b.verdict)}>{b.verdict}</Badge></td>
                  <td className="py-1 pr-2">{b.campaign ?? DASH}</td>
                  <td className="py-1 pr-2 text-right tabular-nums">{b.corrected_dsr_n ?? DASH}</td>
                  <td className="py-1 text-right tabular-nums">{dsrNum(b.corrected_dsr_max)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="font-mono text-[10px] text-ink-3" title={d.version_id}>{short(d.version_id)} · {d.instrument} {d.timeframe} · {d.family ?? DASH}</p>
      </div>
    </div>
    <PromotionChainPanel id={id} ask={ask} />
    </div>
  );
}

function PaperProgress({ lc }: { lc: LifecycleView }) {
  const t = useT();
  const p = lc.paper;
  if (!p.started_at) return <span className="text-ink-3">{t("not started (needs ≥ {w} active weeks and ≥ {n} closed trades)", { w: p.min_weeks, n: p.min_closed_trades })}</span>;
  return (
    <span className="tabular-nums">
      {t("{weeks} / {w} weeks · {trades} / {n} closed trades", { weeks: p.active_weeks.toFixed(1), w: p.min_weeks, trades: p.closed_trades ?? DASH, n: p.min_closed_trades })}
      {" · "}{p.met ? <span className="text-emerald-500"><T>requirement met</T></span> : <span className="text-amber-500"><T>not met</T></span>}
      {p.closed_trades === null && <span className="text-ink-3"> ({t("trade source unavailable: {source}", { source: p.trades_source })})</span>}
    </span>
  );
}

// ------------------------------------------------------------------------------------------ compare
function ComparePanel({ ids, onClose }: { ids: string[]; onClose: () => void }) {
  const t = useT();
  const cmp = useManagerCompare(ids);
  const rowsOf: Array<[string, (v: NonNullable<typeof cmp.data>["versions"][number]) => ReactNode, boolean?]> = [
    ["Lifecycle", (v) => <StateBadge state={v.state} />],
    ["Market", (v) => `${v.instrument} · ${v.timeframe}`],
    ["Indicators", (v) => <span className="[overflow-wrap:anywhere]">{v.indicators.join(", ")}</span>],
    ["Trials", (v) => v.trials, true],
    ["Latest verdict", (v) => v.latest ? <Badge tone={verdictTone(v.latest.verdict)}>{v.latest.verdict}</Badge> : DASH],
    ["OOS net, gate runs (USD)", (v) => v.latest?.net_min != null ? `${v.latest.net_min.toFixed(2)} … ${(v.latest.net_max ?? 0).toFixed(2)}` : DASH, true],
    ["Min OOS trades", (v) => v.latest?.trades_min ?? DASH, true],
    ["Max OOS drawdown", (v) => v.latest?.max_drawdown_max != null ? `${(v.latest.max_drawdown_max * 100).toFixed(2)} %` : DASH, true],
    ["Max DSR (corrected)", (v) => dsrNum(v.latest?.dsr_corrected_max), true],
    ["DSR basis N", (v) => v.latest?.dsr_n ?? DASH, true],
    ["Gate runs passing G1–G5", (v) => v.latest ? Object.values(v.latest.gates_passed).join(" / ") + ` (${v.latest.gate_runs})` : DASH, true],
  ];
  return (
    <section className="rounded-md border border-line" aria-label={t("Version comparison")}>
      <header className="flex items-center justify-between border-b border-line px-2 py-1.5 text-xs">
        <span className="font-semibold text-ink"><T>Comparison</T></span>
        <Button onClick={onClose}><T>Close comparison</T></Button>
      </header>
      {cmp.isPending ? <Loading /> : cmp.isError ? <ErrorState error={cmp.error} /> : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-xs">
            <thead><tr className="text-left text-ink-3">
              <th className="px-2 py-1.5 font-medium" scope="col"><T>Attribute</T></th>
              {cmp.data.versions.map((v) => <th key={v.version_id} scope="col" className="px-2 py-1.5 font-medium text-ink">{v.strategy_id} v{v.version}</th>)}
            </tr></thead>
            <tbody className="divide-y divide-line">
              {rowsOf.map(([label, cell, numeric]) => (
                <tr key={label}>
                  <th scope="row" className="whitespace-nowrap px-2 py-1 text-left font-normal text-ink-3">{t(label)}</th>
                  {cmp.data.versions.map((v) => <td key={v.version_id} className={cx("px-2 py-1 text-ink-2", numeric && "text-right tabular-nums")}>{cell(v)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// ------------------------------------------------------------------------------------------ drafts
function DraftsTable({ drafts, ask }: { drafts: DraftRow[]; ask: Ask }) {
  const t = useT();
  const [open, setOpen] = useState<string | null>(null);
  if (drafts.length === 0) {
    return <EmptyState compact title="No research draft"><T>Clone a version to start a draft; the version itself never changes.</T></EmptyState>;
  }
  return (
    <div className="max-h-[70vh] overflow-auto rounded-md border border-line" role="region" aria-label={t("Research drafts")} tabIndex={0}>
      <table className="w-full border-collapse text-xs">
        <thead className="text-left text-ink-3"><tr>
          {DRAFT_HEADERS.map((h) => (
            <th key={h} scope="col" className="sticky top-0 border-b border-line bg-surface px-2 py-1.5 font-medium">{t(h)}</th>
          ))}
          <th scope="col" className="sticky top-0 border-b border-line bg-surface px-2 py-1.5 text-right font-medium">{t("Actions")}</th>
        </tr></thead>
        <tbody className="divide-y divide-line">
          {drafts.map((d) => (
            <Fragment key={d.id}>
              <tr className="hover:bg-surface-2">
                <td className="whitespace-nowrap px-2 py-1">
                  <button type="button" aria-expanded={open === d.id} onClick={() => setOpen(open === d.id ? null : d.id)} className="inline-flex items-center gap-1 font-medium text-ink">
                    {open === d.id ? <ChevronDown className="size-3.5" aria-hidden /> : <ChevronRight className="size-3.5" aria-hidden />}{d.strategy_id} v{d.version}
                  </button>
                </td>
                <td className="px-2 py-1 font-mono text-[10px] text-ink-3">{short(d.source_version_id ?? d.source_draft_id)}</td>
                <td className="px-2 py-1 text-ink-2 [overflow-wrap:anywhere]">{d.note || DASH}</td>
                <td className="whitespace-nowrap px-2 py-1 text-ink-3"><Timestamp iso={d.created_at} relative={false} /></td>
                <td className="px-2 py-1">{d.registered ? <Badge tone="info">{t("registered")}</Badge> : <span className="text-ink-3"><T>no</T></span>}</td>
                <td className="px-2 py-1 text-right"><DraftDelete draft={d} ask={ask} /></td>
              </tr>
              {open === d.id && <tr><td colSpan={6} className="bg-canvas px-3 py-2"><DraftDetail id={d.id} /></td></tr>}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function useDraft(id: string) {
  return useQuery({ queryKey: ["factory-draft", id], queryFn: () => managerApi.draft(id) });
}

function DraftDelete({ draft, ask }: { draft: DraftRow; ask: Ask }) {
  const t = useT();
  const st = useServerText();
  const d = useDraft(draft.id);
  const elig = d.data?.deletion;
  const blocked = elig && !elig.eligible ? elig.reasons.map((r, i) => st(r, elig.reasons_msg?.[i])).join("; ") : null;
  return (
    <Button tone="danger" disabled={!elig?.eligible}
      title={blocked ?? (elig ? t("Delete this unregistered draft permanently") : t("Checking whether the draft may be deleted"))}
      onClick={() => ask({
        title: t("Delete draft {name}", { name: `${draft.strategy_id} v${draft.version}` }),
        detail: <p className="text-xs"><T>Only an unregistered draft without evidence or dependents can be deleted. Registered versions, trials and campaign history are never deleted.</T></p>,
        confirmLabel: t("Delete draft"), danger: true,
        run: (r) => managerApi.deleteDraft(draft.id, r),
      })}><T>Delete</T></Button>
  );
}

function DraftDetail({ id }: { id: string }) {
  const t = useT();
  const st = useServerText();
  const d = useDraft(id);
  if (d.isPending) return <Loading />;
  if (d.isError) return <ErrorState error={d.error} />;
  return (
    <div className="space-y-1 text-xs">
      <p className="font-mono text-[10px] text-ink-3" title={d.data.spec_sha256}>{t("Version id if registered: {id}", { id: short(d.data.spec_sha256) })}</p>
      {d.data.deletion.eligible ? <p className="text-ink-2"><T>Eligible for deletion.</T></p>
        : <p className="text-amber-500">{d.data.deletion.reasons.map((r, i) => st(r, d.data.deletion.reasons_msg?.[i])).join("; ")}</p>}
      <p className="text-ink-3"><T>A draft is registered only as a reviewed bundled file; it carries no evidence until then.</T></p>
    </div>
  );
}

function CloneDialog({ source, ask, onClose }: { source: ManagerRow; ask: Ask; onClose: () => void }) {
  const t = useT();
  const [version, setVersion] = useState("");
  const [note, setNote] = useState("");
  const valid = /^\d+\.\d+(\.\d+)?$/.test(version);
  return (
    <Modal title="Clone into a research draft" onClose={onClose} labelledBy="clone-title">
      <form className="space-y-3" onSubmit={(e) => {
        e.preventDefault();
        if (!valid) return;
        onClose();
        ask({ title: t("Clone {name} as v{version}", { name: `${source.strategy_id} v${source.version}`, version }),
              confirmLabel: t("Create draft"), run: (r) => managerApi.clone(source.version_id, version, note, r) });
      }}>
        <p className="text-xs text-ink-3"><T>The draft gets the same rules with a new version label (a new version id) and status RESEARCH. The source version is never changed.</T></p>
        <label className="block text-xs text-ink-3"><T>New version label</T>
          <input className={FIELD} value={version} onChange={(e) => setVersion(e.target.value)} placeholder="0.5" required />
        </label>
        {version && !valid && <p role="alert" className="text-xs text-rose-500"><T>A version label looks like 0.5 or 0.5.1.</T></p>}
        <label className="block text-xs text-ink-3"><T>Note</T>
          <input className={FIELD} value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}><T>Cancel</T></Button>
          <Button type="submit" tone="primary" disabled={!valid}><T>Continue</T></Button>
        </div>
      </form>
    </Modal>
  );
}

export function ManagerNotice() {
  return (
    <Notice tone="info" title="Strategy lifecycle">
      <T>States come from the recorded evidence and from audited operator transitions. A failed strategy is never promoted; Qualified PAPER needs a one-time hold-out validation, then at least 8 active weeks and 100 closed trades before DEMO eligibility.</T>{" "}
      <T>Qualified PAPER eligibility and DEMO eligibility each need an operator approval (request, then a decision with password and code).</T>
    </Notice>
  );
}

/** The lifecycle panel of one version inside the Strategies tab's version detail (same backend transitions). */
export function LifecycleCard({ id, registered }: { id: string; registered: boolean }) {
  const list = useManagerList({ view: "active" });
  const windowOpen = useWindowOpen(list.data?.reauth_expires_at ?? null);
  const reauth = useReauth(windowOpen, INVALIDATE);
  if (!registered) return null;
  return (
    <Card title="Lifecycle" subtitle="Validation (one-time hold-out), Qualified PAPER and DEMO eligibility: recorded, audited transitions">
      <VersionLifecycle id={id} ask={reauth.ask} />
      {reauth.dialog}
    </Card>
  );
}

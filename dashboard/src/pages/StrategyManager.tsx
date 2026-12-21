// Strategy Manager (C2, OD-45): the ONE strategy management interface. Reuses the Strategy Factory's manager (versions,
// lifecycle, approvals, drafts, comparison), its version registry and the research dossier and qualification views.
// Research results appear next to the lifecycle; they never move it (formal qualification and promotion stay with the
// lifecycle and the approval chain).
// F9: the Strategy lifecycle area, with the Learning monitor as a tab (/learning redirects here).
// F14: one strategy page per version (/strategies/:id) that reads ONLY the research dossier
// (GET /research/strategies/{version}) and the manager endpoints (GET /factory/manager/versions/{id}, the lifecycle,
// promotion and approvals). It never requests /factory/research (formerly polled every 60 s) or /factory/strategies;
// those stay in the Versions and registry tab and the Advanced Tools archive only.
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError, api } from "../api/client";
import { useManagerVersion } from "../api/hooks";
import type { ManagerVersionDetail, StrategyDossier } from "../api/types";
import { LifecycleCard, ManagerNotice, ManagerPanel, StateBadge } from "../components/factory/Manager";
import type { Go } from "../components/factory/Panels";
import { short } from "../components/factory/Research";
import { TechDetails } from "../components/kit";
import { ResultsTable, VersionsView } from "../components/strategyViews";
import { TabBar, TabPanels, useSearchParam, useTab, type TabDef } from "../components/factory/Tabs";
import { Card, DataTable, EmptyState, ErrorState, Grid, KeyValue, Loading, Notice, PageHeader, QueryView } from "../components/ui";
import { DASH, formatNumber } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { FACTORY_LEGACY_TABS, ReadyBadge, SpecView, StrategiesPanel } from "./Factory";
import { LearningPanel } from "./Learning";
import { DossierCard, LifecycleTraceView, QualificationCard } from "./Research";

const TABS = [
  { id: "manager", label: "Strategies" },
  { id: "versions", label: "Versions and registry" },
  { id: "research", label: "Research results" },
  { id: "learning", label: "Learning" },
] as const satisfies ReadonlyArray<TabDef<string>>;
type TabId = (typeof TABS)[number]["id"];
const MANAGER_TABS = TABS.filter((x) => x.id !== "research");

const VERSION_ID = /^[0-9a-f]{64}$/;

/** The page of one strategy version. */
export const strategyPath = (id: string) => `/strategies/${encodeURIComponent(id)}`;

/** Links between the reused factory panels resolve to the new homes of their former tabs. */
export function useLegacyGo(): Go {
  const navigate = useNavigate();
  return (tab, extra) => {
    const target = FACTORY_LEGACY_TABS[tab] ?? "/strategies";
    const [path = "/strategies", query = ""] = target.split("?");
    const params = new URLSearchParams(query);
    Object.entries(extra ?? {}).forEach(([k, v]) => { if (v !== null && v !== undefined) params.set(k, v); });
    navigate(`${path}?${params.toString()}`);
  };
}

/** Strategies: the versions first (Figma V3.1); the manager with its registry and learning tabs, and the research results, are views of their own. */
export function StrategyManagerPage() {
  const [raw] = useSearchParam("tab");
  const [tab, setTab] = useTab(TABS);
  const go = useLegacyGo();
  if (!raw) return <><PageHeader title="Versions" description="Every strategy version with its lifecycle state and stored backtests. A development candidate is never a formally qualified strategy." /><VersionsView /></>;
  if (tab === "research") return <><PageHeader title="Research results" /><ResearchResults /></>;
  return (
    <>
      <PageHeader title="Strategy manager" description="Every strategy version: lineage, research campaign, development, stress and robustness results, preregistered checks, learning history, lifecycle and qualification. A development candidate is never a formally qualified strategy." />
      <TabBar tabs={MANAGER_TABS} selected={tab} onSelect={(id) => setTab(id)} label="Strategy Manager sections" idPrefix="manager" />
      <TabPanels tabs={MANAGER_TABS} selected={tab} idPrefix="manager" render={(id: TabId) => {
        switch (id) {
          case "manager": return <div className="space-y-4"><ManagerPanel /><ManagerNotice /></div>;
          case "versions": return <div className="space-y-3"><OpenSelected /><StrategiesPanel go={go} /></div>;
          case "learning": return <LearningPanel />;
          case "research": return null;
        }
      }} />
    </>
  );
}

/** The registry tab keeps its inline version detail; the one strategy page is a link away. */
function OpenSelected() {
  const [selected] = useSearchParam("version");
  if (!selected || !VERSION_ID.test(selected)) return null;
  return (
    <p className="text-xs">
      <Link to={strategyPath(selected)} className="text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>Open strategy page</T></Link>
      <span className="ml-2 font-mono text-[11px] text-ink-3">{short(selected)}</span>
    </p>
  );
}

function ResearchResults() {
  const learning = useQuery({ queryKey: ["research-learning"], queryFn: api.researchLearning });
  return (
    <div className="space-y-4">
      <ResultsTable />
      <TechDetails lazy summary="Qualification stages and dossiers"><QueryView query={learning}>{(l) => (
        <div className="space-y-4">
          <QualificationCard l={l} />
          <DossierCard strategies={l.comparison.strategies.map((s) => s.strategy_version)} />
        </div>
      )}</QueryView></TechDetails>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ F14: one strategy page
export function StrategyDetailPage() {
  const t = useT();
  const { id = "" } = useParams();
  const valid = VERSION_ID.test(id);
  const detail = useManagerVersion(valid ? id : null);
  const back = <Link to="/strategies" className="inline-flex items-center gap-1 text-xs text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><ArrowLeft className="size-3.5" aria-hidden /><T>Back to Strategy Manager</T></Link>;
  if (!valid) {
    return (
      <>
        <PageHeader title="Strategy version" actions={back} />
        <EmptyState title="Unknown strategy version">{t("A strategy version id is the 64-character hash of its content.")}</EmptyState>
      </>
    );
  }
  const d = detail.data;
  const name = d ? `${d.strategy_id} v${d.version}` : short(id);
  return (
    <>
      <PageHeader title="Strategy version" description={name} actions={back} />
      <div className="space-y-4">
        {detail.isPending ? <Loading /> : detail.isError ? (
          detail.error instanceof ApiError && detail.error.status === 404
            ? <EmptyState title="Unknown strategy version">{t("No registered version has this id.")}</EmptyState>
            : <ErrorState error={detail.error} onRetry={() => void detail.refetch()} />
        ) : (
          <>
            <Grid className="xl:grid-cols-3">
              <div className="min-w-0 xl:col-span-1"><IdentityCard d={detail.data} /></div>
              <div className="min-w-0 xl:col-span-2"><DossierPanel id={id} /></div>
            </Grid>
            <LifecycleCard id={id} registered />
            <Card title="Rules and decisions" subtitle="Entry and exit rules, risk and open decisions of this version (GET /factory/manager/versions/:id)">
              {detail.data.spec?.entries
                ? <SpecView key={id} spec={detail.data.spec} versionId={id} satisfied={detail.data.satisfied ?? {}} defaultServer={detail.data.server ?? null} byServer={detail.data.by_server ?? {}} />
                : <EmptyState compact title="No specification in this record" />}
            </Card>
          </>
        )}
      </div>
    </>
  );
}

function IdentityCard({ d }: { d: ManagerVersionDetail }) {
  const t = useT();
  return (
    <Card title="Version" subtitle={`${d.strategy_id} v${d.version}`}>
      <KeyValue items={[
        ["Version id", <span key="id" className="font-mono text-[11px]" title={d.version_id}>{short(d.version_id)}</span>],
        ["Lifecycle", <StateBadge key="s" state={d.lifecycle?.state} />],
        ["Source", d.source_file?.startsWith("generated:") ? t("generated") : t("bundled")],
        ["Source campaign", d.campaign ?? DASH],
        ["Family", d.family ?? DASH],
        ["Market", d.instrument && d.timeframe ? `${d.instrument} · ${d.timeframe}` : DASH],
        ["Status", d.status ?? DASH],
        ["Backtest", d.readable === false
          ? t("newer format: not readable by this build")
          : <ReadyBadge key="r" ready={d.backtest_ready} open={d.open_conventions} evidence={d.evidence_needed} perServer={d.evidence_needed_by_server} readyServers={d.ready_servers} />],
        ["Backtest trials", d.backtests.length ? d.backtests.map((b) => `#${b.row} ${b.verdict}`).join(", ") : t("none recorded")],
      ]} />
    </Card>
  );
}

/** The research dossier of this version (GET /research/strategies/{version}); "no accepted evidence" is a 404. */
function DossierPanel({ id }: { id: string }) {
  const t = useT();
  const dossier = useQuery({ queryKey: ["research-dossier", id], queryFn: () => api.researchDossier(id) });
  return (
    <Card title="Strategy dossier (OD-19)" subtitle={t("Lineage, evidence, lessons, experiments, hypotheses, validation and the trial accounting of one version. Promotion stays with factory/promotion; nothing is activated here.")}>
      {dossier.isPending ? <Loading /> : dossier.isError ? (
        dossier.error instanceof ApiError && dossier.error.status === 404
          ? <Notice tone="info" title="No research dossier yet"><T>This version has no accepted research evidence.</T></Notice>
          : <ErrorState error={dossier.error} onRetry={() => void dossier.refetch()} />
      ) : <DossierBody d={dossier.data} />}
    </Card>
  );
}

function DossierBody({ d }: { d: StrategyDossier }) {
  const t = useT();
  return (
    <div className="space-y-2 text-xs">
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
      <DataTable rows={Object.entries(d.dsr).map(([eid, x]) => ({ id: eid, ...x }))} rowKey={(r) => r.id} dense columns={[
        { key: "id", header: "Evidence", cell: (r) => <code>{short(r.id)}</code> },
        { key: "dsr", header: "DSR at N_sel", align: "right", cell: (r) => (r.available ? formatNumber(r.dsr_n_sel ?? null, 3) : t(r.reason ?? "unavailable")) },
        { key: "raw", header: "DSR at N_raw", align: "right", cell: (r) => formatNumber(r.dsr_n_raw ?? null, 3) },
        { key: "eff", header: "DSR at N_eff", align: "right", cell: (r) => formatNumber(r.dsr_n_eff ?? null, 3) },
        { key: "g4", header: "G4 (report)", cell: (r) => r.g4_status ? t(r.g4_status) : DASH },
      ]} />
    </div>
  );
}

// Advanced Tools (C2, OD-45): the technical functions of the former Strategy Factory and Research pages, unchanged:
// manual backtest jobs and their diagnostics, evidence and comparison, datasets and cost profiles, market research
// snapshots, historical factory campaigns and backtests, experiments and hypotheses, native Windows tests.
// F9: under Diagnostics. The History archive (factory history and legacy evidence, read-only records) has its own
// navigation link and notice; every former ?tab= link still opens its tab.
import { Link } from "react-router";
import { CostProfilesPanel, LabCampaigns } from "../components/factory/Lab";
import { FactorDiscovery } from "../components/research/FactorDiscovery";
import { BacktestsPanel, CampaignsPanel, EvidencePanel as FactoryEvidencePanel, OverviewPanel as FactoryOverviewPanel, ResearchPanel } from "../components/factory/Panels";
import { TabBar, TabPanels, useSearchParam, useTab, type TabDef } from "../components/factory/Tabs";
import { Icon } from "../components/icons";
import { Card, Notice, PageHeader } from "../components/ui";
import { ADVANCED_ARCHIVE_TABS } from "../lib/advancedTabs";
import { T, useT } from "../lib/i18n";
import { MarketCostsPanel, WithResearch } from "./Factory";
import { ComparePanel, DataPanel, EvidencePanel, HypothesesPanel, JobsPanel, LegacyPanel, OverviewPanel, WindowsPanel, useResearchTools } from "./Research";
import { useLegacyGo } from "./StrategyManager";

export { ADVANCED_ARCHIVE_TABS };

const TABS = [
  { id: "jobs", label: "Backtest jobs" },
  { id: "evidence", label: "Evidence" },
  { id: "compare", label: "Compare" },
  { id: "data", label: "Datasets" },
  { id: "factor-studies", label: "Factor discovery" },
  { id: "cost-profiles", label: "Cost profiles" },
  { id: "market-costs", label: "Market costs" },
  { id: "market-research", label: "Market research" },
  { id: "hypotheses", label: "Experiments and hypotheses" },
  { id: "factory-campaigns", label: "Factory campaigns (history)" },
  { id: "factory-backtests", label: "Factory backtests (history)" },
  { id: "factory-evidence", label: "Factory evidence" },
  { id: "factory-overview", label: "Factory overview" },
  { id: "research-overview", label: "Research engine" },
  { id: "legacy", label: "Legacy evidence" },
  { id: "windows", label: "Native Windows tests" },
] as const satisfies ReadonlyArray<TabDef<string>>;
type TabId = (typeof TABS)[number]["id"];


const ABOUT: Partial<Record<TabId, string>> = {
  jobs: "queue, progress and logs of backtest runs", evidence: "stored evidence per version", compare: "versions side by side", data: "datasets and their use", "factor-studies": "factor studies and claims",
  "cost-profiles": "broker cost profiles", "market-costs": "measured spreads and commissions", "market-research": "market studies", hypotheses: "propose and follow a hypothesis",
  "research-overview": "engine status and configuration", windows: "native acceptance runs",
};
/** Every tool keeps a place here (Figma V3.1): what it is for, and its own address. */
function ToolList() {
  const t = useT();
  const row = (x: (typeof TABS)[number]) => (
    <li key={x.id}><Link to={`/advanced?tab=${x.id}`} className="grid min-h-12 items-center gap-x-3 gap-y-1 px-4 py-3 text-[13px] hover:bg-surface-2 sm:grid-cols-[200px_minmax(0,1fr)_auto]">
      <b className="font-medium text-ink">{t(x.label)}</b><span className="text-ink-3">{ABOUT[x.id] ? t(ABOUT[x.id]!) : ""}</span><span className="font-mono text-xs text-ink-3">{x.id}</span></Link></li>);
  return (
    <div className="grid items-start gap-4 xl:grid-cols-12">
      <Card className="xl:col-span-7" title="Research tools" subtitle="technical functions behind the campaigns" padded={false}><ul className="divide-y divide-line">{TABS.filter((x) => !ADVANCED_ARCHIVE_TABS.includes(x.id)).map(row)}</ul></Card>
      <Card className="xl:col-span-5" title="Archive" subtitle="read only" padded={false}><ul className="divide-y divide-line">{TABS.filter((x) => ADVANCED_ARCHIVE_TABS.includes(x.id)).map(row)}</ul></Card>
    </div>
  );
}

export function AdvancedToolsPage() {
  const [tab, setTab] = useTab(TABS);
  const tools = useResearchTools();
  const go = useLegacyGo();
  const caps = tools.overview.data?.capabilities;
  const archive = ADVANCED_ARCHIVE_TABS.includes(tab);
  const [raw] = useSearchParam("tab");
  if (!raw) return <><PageHeader title="Tools and archive" /><ToolList /></>;
  return (
    <>
      <PageHeader title="Tools and archive" description="Technical tools and historical records: manual backtests, evidence, datasets, cost profiles, market research, factory history, experiments and native Windows tests. Nothing here sends an order or promotes a strategy." />
      <Link to="/advanced" className="mb-3 inline-flex items-center gap-2 text-[13px] text-ink-3 hover:text-ink"><Icon name="back" /><T>All tools</T></Link>
      <TabBar tabs={TABS} selected={tab} onSelect={(id) => setTab(id)} label="Advanced Tools sections" idPrefix="advanced" />
      {archive && (
        <div className="mb-3"><Notice tone="info" title="History archive"><T>Historical records of the retired Strategy Factory workflow and the legacy evidence. Read only: new research runs as campaigns in Strategy Research.</T></Notice></div>
      )}
      <TabPanels tabs={TABS} selected={tab} idPrefix="advanced" render={(id: TabId) => {
        switch (id) {
          case "jobs": return <JobsPanel />;
          case "evidence": return <EvidencePanel ask={tools.reauth.ask} compare={tools.compare} toggle={tools.toggle} storeReady={Boolean(caps?.evidence_store)} />;
          case "compare": return <ComparePanel ids={tools.compare} clear={() => tools.setCompare([])} />;
          case "data": return <DataPanel />;
          case "factor-studies": return <FactorDiscovery ask={tools.reauth.ask} />;
          case "cost-profiles": return <CostProfilesPanel />;
          case "market-costs": return <MarketCostsPanel />;
          case "market-research": return <WithResearch>{(data) => <ResearchPanel data={data} go={go} />}</WithResearch>;
          case "hypotheses": return <HypothesesPanel ask={tools.reauth.ask} />;
          case "factory-campaigns": return <WithResearch>{(data) => <div className="space-y-4"><CampaignsPanel data={data} /><LabCampaigns data={data} /></div>}</WithResearch>;
          case "factory-backtests": return <WithResearch>{(data) => <BacktestsPanel data={data} />}</WithResearch>;
          case "factory-evidence": return <WithResearch>{(data) => <FactoryEvidencePanel data={data} />}</WithResearch>;
          case "factory-overview": return <WithResearch>{(data) => <FactoryOverviewPanel data={data} go={go} />}</WithResearch>;
          case "research-overview": return <OverviewPanel />;
          case "legacy": return <LegacyPanel />;
          case "windows": return <WindowsPanel ask={tools.reauth.ask} ready={Boolean(caps?.evidence_store && caps?.native_allowlist)} />;
        }
      }} />
      {tools.reauth.dialog}
    </>
  );
}

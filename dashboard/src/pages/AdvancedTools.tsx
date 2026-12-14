// Advanced Tools (C2, OD-45): the technical functions of the former Strategy Factory and Research pages, unchanged:
// manual backtest jobs and their diagnostics, evidence and comparison, datasets and cost profiles, market research
// snapshots, historical factory campaigns and backtests, experiments and hypotheses, native Windows tests.
// F9: under Diagnostics. The History archive (factory history and legacy evidence, read-only records) has its own
// navigation link and notice; every former ?tab= link still opens its tab.
import { CostProfilesPanel, LabCampaigns } from "../components/factory/Lab";
import { FactorStudiesPanel } from "../components/research/FactorStudies";
import { ConfirmatoryPanel } from "../components/research/Confirmatory";
import { BacktestsPanel, CampaignsPanel, EvidencePanel as FactoryEvidencePanel, OverviewPanel as FactoryOverviewPanel, ResearchPanel } from "../components/factory/Panels";
import { TabBar, TabPanels, useTab, type TabDef } from "../components/factory/Tabs";
import { Notice, PageHeader } from "../components/ui";
import { ADVANCED_ARCHIVE_TABS } from "../lib/advancedTabs";
import { T } from "../lib/i18n";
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


export function AdvancedToolsPage() {
  const [tab, setTab] = useTab(TABS);
  const tools = useResearchTools();
  const go = useLegacyGo();
  const caps = tools.overview.data?.capabilities;
  const archive = ADVANCED_ARCHIVE_TABS.includes(tab);
  return (
    <>
      <PageHeader title="Advanced Tools" description="Technical tools and historical records: manual backtests, evidence, datasets, cost profiles, market research, factory history, experiments and native Windows tests. Nothing here sends an order or promotes a strategy." />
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
          case "factor-studies": return <div className="space-y-6"><FactorStudiesPanel ask={tools.reauth.ask} /><ConfirmatoryPanel ask={tools.reauth.ask} /></div>;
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

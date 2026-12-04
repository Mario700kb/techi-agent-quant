// Strategy Manager (C2, OD-45): the ONE strategy management interface. Reuses the Strategy Factory's manager (versions,
// lifecycle, approvals, drafts, comparison), its version registry and the research dossier and qualification views.
// Research results appear next to the lifecycle; they never move it (formal qualification and promotion stay with the
// lifecycle and the approval chain).
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { api } from "../api/client";
import { ManagerNotice, ManagerPanel } from "../components/factory/Manager";
import type { Go } from "../components/factory/Panels";
import { TabBar, TabPanels, useTab, type TabDef } from "../components/factory/Tabs";
import { PageHeader, QueryView } from "../components/ui";
import { FACTORY_LEGACY_TABS, StrategiesPanel } from "./Factory";
import { DossierCard, QualificationCard } from "./Research";

const TABS = [
  { id: "manager", label: "Strategies" },
  { id: "versions", label: "Versions and registry" },
  { id: "research", label: "Research results" },
] as const satisfies ReadonlyArray<TabDef<string>>;
type TabId = (typeof TABS)[number]["id"];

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

export function StrategyManagerPage() {
  const [tab, setTab] = useTab(TABS);
  const go = useLegacyGo();
  return (
    <>
      <PageHeader title="Strategy Manager" description="Every strategy version: lineage, research campaign, development, stress and robustness results, preregistered checks, learning history, lifecycle and qualification. A development candidate is never a formally qualified strategy." />
      <TabBar tabs={TABS} selected={tab} onSelect={(id) => setTab(id)} label="Strategy Manager sections" idPrefix="manager" />
      <TabPanels tabs={TABS} selected={tab} idPrefix="manager" render={(id: TabId) => {
        switch (id) {
          case "manager": return <div className="space-y-3"><ManagerNotice /><ManagerPanel /></div>;
          case "versions": return <StrategiesPanel go={go} />;
          case "research": return <ResearchResults />;
        }
      }} />
    </>
  );
}

function ResearchResults() {
  const learning = useQuery({ queryKey: ["research-learning"], queryFn: api.researchLearning });
  return (
    <QueryView query={learning}>{(l) => (
      <div className="space-y-4">
        <QualificationCard l={l} />
        <DossierCard strategies={l.comparison.strategies.map((s) => s.strategy_version)} />
      </div>
    )}</QueryView>
  );
}

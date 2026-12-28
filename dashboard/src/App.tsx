import { Component, lazy, Suspense, type ReactNode } from "react";
import { Link, Navigate, Route, Routes, useLocation, useParams } from "react-router";
import { Layout, NAV_GROUPS } from "./components/Layout";
import { Button, Card, EmptyState, Loading, PageHeader } from "./components/ui";
import { T, useT } from "./lib/i18n";
import { AuthGate } from "./lib/auth";
import { PreferencesProvider } from "./lib/preferences";

// P2-04: route-level code splitting. Each page is its own chunk, loaded when its route is first opened; the shell
// (auth, preferences, layout, navigation) stays in the initial bundle. Old routes and redirects are unchanged.
const ActionsPage = lazy(() => import("./pages/Actions").then((m) => ({ default: m.ActionsPage })));
const AgentsPage = lazy(() => import("./pages/Agents").then((m) => ({ default: m.AgentsPage })));
const CampaignWizardPage = lazy(() => import("./pages/CampaignWizard").then((m) => ({ default: m.CampaignWizardPage })));
const DiagnosticsPage = lazy(() => import("./pages/Diagnostics").then((m) => ({ default: m.DiagnosticsPage })));
const AssistantSettingsPage = lazy(() => import("./pages/AssistantSettings").then((m) => ({ default: m.AssistantSettingsPage })));
const AiModelsPage = lazy(() => import("./pages/AiModels").then((m) => ({ default: m.AiModelsPage })));
const AiProfilesPage = lazy(() => import("./pages/AiProfiles").then((m) => ({ default: m.AiProfilesPage })));
const AiProvidersPage = lazy(() => import("./pages/AiProviders").then((m) => ({ default: m.AiProvidersPage })));
const ControlPage = lazy(() => import("./pages/Control").then((m) => ({ default: m.ControlPage })));
const ConfigHistoryPage = lazy(() => import("./pages/ConfigHistory").then((m) => ({ default: m.ConfigHistoryPage })));
const FactoryPage = lazy(() => import("./pages/Factory").then((m) => ({ default: m.FactoryPage })));
const ExecutionsPage = lazy(() => import("./pages/Executions").then((m) => ({ default: m.ExecutionsPage })));
const ResearchPage = lazy(() => import("./pages/Research").then((m) => ({ default: m.ResearchPage })));
const AdvancedToolsPage = lazy(() => import("./pages/AdvancedTools").then((m) => ({ default: m.AdvancedToolsPage })));
const LearningPage = lazy(() => import("./pages/Learning").then((m) => ({ default: m.LearningPage })));
const StrategyDetailPage = lazy(() => import("./pages/StrategyManager").then((m) => ({ default: m.StrategyDetailPage })));
const StrategyManagerPage = lazy(() => import("./pages/StrategyManager").then((m) => ({ default: m.StrategyManagerPage })));
const TerminalsPage = lazy(() => import("./pages/Terminals").then((m) => ({ default: m.TerminalsPage })));
const HealthPage = lazy(() => import("./pages/Health").then((m) => ({ default: m.HealthPage })));
const Mt5Page = lazy(() => import("./pages/Mt5").then((m) => ({ default: m.Mt5Page })));
const Mt5AccountsPage = lazy(() => import("./pages/Mt5Accounts").then((m) => ({ default: m.Mt5AccountsPage })));
const SecurityPage = lazy(() => import("./pages/Security").then((m) => ({ default: m.SecurityPage })));
const OverviewPage = lazy(() => import("./pages/Overview").then((m) => ({ default: m.OverviewPage })));
const RiskPage = lazy(() => import("./pages/Risk").then((m) => ({ default: m.RiskPage })));
const RouterPage = lazy(() => import("./pages/Router").then((m) => ({ default: m.RouterPage })));
const RunPage = lazy(() => import("./pages/Run").then((m) => ({ default: m.RunPage })));
const SchedulerPage = lazy(() => import("./pages/Scheduler").then((m) => ({ default: m.SchedulerPage })));
const AnalysisSchedulePage = lazy(() => import("./pages/AiProviders").then((m) => ({ default: m.AnalysisSchedulePage })));
const MaintenancePage = lazy(() => import("./pages/Settings").then((m) => ({ default: m.MaintenancePage })));
const ScalpingSettingsPage = lazy(() => import("./pages/ScalpingSettings").then((m) => ({ default: m.ScalpingSettingsPage })));
const SettingsPage = lazy(() => import("./pages/Settings").then((m) => ({ default: m.SettingsPage })));
const SignalsPage = lazy(() => import("./pages/Signals").then((m) => ({ default: m.SignalsPage })));
const TradingPage = lazy(() => import("./pages/Trading").then((m) => ({ default: m.TradingPage })));

/** A page chunk that cannot be loaded (typically: a new release replaced the files while this tab stayed open) shows
 * a reload notice instead of an empty dashboard; another route resets it. */
export class PageLoadBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <EmptyState title="Could not load this page" action={<Button onClick={() => window.location.reload()}><T>Reload the dashboard</T></Button>}>
        <T>The dashboard may have been updated. Reload to get the current version.</T>
      </EmptyState>
    );
  }
}

/** Older links to the trading charts open the same engine's workspace (query kept). */
function OldCharts() {
  const { portfolio } = useParams();
  const { search } = useLocation();
  return <Navigate to={`/trading/${portfolio}${search}`} replace />;
}

/** An address that is no page: the nine areas, so that nobody is left at a dead end. */
function NotFound() {
  const t = useT();
  const { pathname } = useLocation();
  return (
    <>
      <PageHeader title="Page not found" />
      <Card title="Page not found" subtitle={pathname}>
        <p className="mb-3 text-ink-3">{t("This address does not exist. Every earlier page has a place in one of the nine areas:")}</p>
        <div className="flex flex-wrap gap-2">
          {NAV_GROUPS.map((g) => <Link key={g.group} to={g.items[0]!.to} className="inline-flex h-8 items-center rounded-lg border border-field px-3 text-[13px] font-medium text-ink hover:bg-surface-2">{t(g.group)}</Link>)}
        </div>
      </Card>
    </>
  );
}

export function App() {
  const location = useLocation();
  return (
    <AuthGate>
    <PreferencesProvider>
      <Layout>
        <PageLoadBoundary key={location.pathname}>
        <Suspense fallback={<Loading />}>
        <Routes>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/actions" element={<ActionsPage />} />
          <Route path="/agents" element={<AgentsPage />} />
          <Route path="/agents/:agentId" element={<AgentsPage />} />
          <Route path="/diagnostics" element={<DiagnosticsPage />} />
          <Route path="/runs/:runId" element={<RunPage />} />
          <Route path="/factory" element={<FactoryPage />} />
          <Route path="/research" element={<ResearchPage />} />
          <Route path="/executions" element={<ExecutionsPage />} />
          <Route path="/research/new" element={<CampaignWizardPage />} />
          <Route path="/strategies" element={<StrategyManagerPage />} />
          <Route path="/strategies/:id" element={<StrategyDetailPage />} />
          {/* F9: the Learning tab of the Strategy Manager (redirect, query kept) */}
          <Route path="/learning" element={<LearningPage />} />
          <Route path="/advanced" element={<AdvancedToolsPage />} />
          {/* F8: Accounts and terminals (redirect to /terminals?tab=mt5, query kept) */}
          <Route path="/mt5" element={<Mt5Page />} />
          <Route path="/router" element={<RouterPage />} />
          <Route path="/terminals" element={<TerminalsPage />} />
          <Route path="/scheduler" element={<SchedulerPage />} />
          <Route path="/signals" element={<SignalsPage />} />
          <Route path="/signals/:signalId" element={<SignalsPage />} />
          <Route path="/risk" element={<RiskPage />} />
          <Route path="/trading" element={<TradingPage />} />
          <Route path="/trading/:workspace" element={<TradingPage />} />
          <Route path="/charts" element={<Navigate to="/trading" replace />} />
          <Route path="/charts/:portfolio" element={<OldCharts />} />
          <Route path="/control" element={<ControlPage />} />
          <Route path="/health" element={<HealthPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/settings/scalping" element={<ScalpingSettingsPage />} />
          <Route path="/settings/schedule" element={<AnalysisSchedulePage />} />
          <Route path="/settings/maintenance" element={<MaintenancePage />} />
          <Route path="/settings/assistant" element={<AssistantSettingsPage />} />
          <Route path="/settings/ai-providers" element={<AiProvidersPage />} />
          <Route path="/settings/ai-models" element={<AiModelsPage />} />
          <Route path="/settings/ai-profiles" element={<AiProfilesPage />} />
          <Route path="/settings/config-history" element={<ConfigHistoryPage />} />
          <Route path="/settings/mt5-accounts" element={<Mt5AccountsPage />} />
          <Route path="/settings/security" element={<SecurityPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
        </Suspense>
        </PageLoadBoundary>
      </Layout>
    </PreferencesProvider>
    </AuthGate>
  );
}

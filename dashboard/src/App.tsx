import { Route, Routes } from "react-router";
import { Layout } from "./components/Layout";
import { EmptyState } from "./components/ui";
import { AuthGate } from "./lib/auth";
import { PreferencesProvider } from "./lib/preferences";
import { ActionsPage } from "./pages/Actions";
import { AgentsPage } from "./pages/Agents";
import { DiagnosticsPage } from "./pages/Diagnostics";
import { AiModelsPage } from "./pages/AiModels";
import { AiProfilesPage } from "./pages/AiProfiles";
import { AiProvidersPage } from "./pages/AiProviders";
import { ControlPage } from "./pages/Control";
import { ConfigHistoryPage } from "./pages/ConfigHistory";
import { FactoryPage } from "./pages/Factory";
import { ResearchPage } from "./pages/Research";
import { AdvancedToolsPage } from "./pages/AdvancedTools";
import { LearningPage } from "./pages/Learning";
import { StrategyDetailPage, StrategyManagerPage } from "./pages/StrategyManager";
import { TerminalsPage } from "./pages/Terminals";
import { HealthPage } from "./pages/Health";
import { Mt5Page } from "./pages/Mt5";
import { Mt5AccountsPage } from "./pages/Mt5Accounts";
import { SecurityPage } from "./pages/Security";
import { OverviewPage } from "./pages/Overview";
import { RiskPage } from "./pages/Risk";
import { RouterPage } from "./pages/Router";
import { RunPage } from "./pages/Run";
import { SchedulerPage } from "./pages/Scheduler";
import { SettingsPage } from "./pages/Settings";
import { SignalsPage } from "./pages/Signals";
import { TradingPage } from "./pages/Trading";

export function App() {
  return (
    <AuthGate>
    <PreferencesProvider>
      <Layout>
        <Routes>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/actions" element={<ActionsPage />} />
          <Route path="/agents" element={<AgentsPage />} />
          <Route path="/agents/:agentId" element={<AgentsPage />} />
          <Route path="/diagnostics" element={<DiagnosticsPage />} />
          <Route path="/runs/:runId" element={<RunPage />} />
          <Route path="/factory" element={<FactoryPage />} />
          <Route path="/research" element={<ResearchPage />} />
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
          <Route path="/control" element={<ControlPage />} />
          <Route path="/health" element={<HealthPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/settings/ai-providers" element={<AiProvidersPage />} />
          <Route path="/settings/ai-models" element={<AiModelsPage />} />
          <Route path="/settings/ai-profiles" element={<AiProfilesPage />} />
          <Route path="/settings/config-history" element={<ConfigHistoryPage />} />
          <Route path="/settings/mt5-accounts" element={<Mt5AccountsPage />} />
          <Route path="/settings/security" element={<SecurityPage />} />
          <Route path="*" element={<EmptyState title="Page not found" />} />
        </Routes>
      </Layout>
    </PreferencesProvider>
    </AuthGate>
  );
}

import { useState } from "react";
import { AdvancedDiagnostics } from "../components/AdvancedDiagnostics";
import { SectionFold } from "../components/controlSections";
import { DecisionStatistics } from "../components/DecisionStatistics";
import { ActivationSection } from "../components/fusionActivation";
import { ExperimentalFunctions, LedgerExperiments, AgentOperationsSection } from "../components/fusion2";
import { FusionPerformance } from "../components/FusionPerformance";
import { ScorecardSection } from "../components/ScorecardSection";
import { ShadowExperiments } from "../components/ShadowExperiments";
import { Notice } from "../components/ui";
import { T } from "../lib/i18n";

/** Controls (Figma V3.1): what the operator can switch in the AI, how good its forecasts are, then the evidence, folded. A folded section reads nothing. */
export function DiagnosticsPage() {
  const [days, setDays] = useState(""); // one period for the two sections that read the PAPER outcomes
  return (
    <div className="space-y-4">
      <header>
        <h1 className="text-2xl font-semibold leading-9 text-ink 2xl:text-[30px]"><T>Controls</T></h1>
        <p className="text-sm text-ink-3 2xl:text-base"><T>Manage AI functions and review decision evidence · XAUUSD</T></p>
      </header>
      <div className="grid items-start gap-4 2xl:grid-cols-2"><ActivationSection /><ExperimentalFunctions /></div>
      <ScorecardSection />
      <SectionFold title="Agent analytics" description="Responses, BUY / SELL / HOLD, valid answers, confidence, latency, reliability and model versions · day / week / month / all" tag="Agent activity">
        <div className="space-y-4"><DecisionStatistics /><AgentOperationsSection /></div>
      </SectionFold>
      <SectionFold title="Fusion performance" description="PAPER outcomes, Fusion R, consensus / disagreement, HOLD and refusal reasons, entry and exit plans" tag="PAPER only">
        <FusionPerformance days={days} setDays={setDays} />
      </SectionFold>
      <SectionFold title="Shadow experiments" description="Experiment state, eligibility, pause / stop, virtual ledger and V1 / V2 / V3 comparisons" tag="Shadow only">
        <div className="space-y-4">
          <Notice tone="info" title="A shadow result is no permission to trade"><T>The experiments use a virtual ledger. Nothing here opens a position, changes a rule or lifts a lock.</T></Notice>
          <LedgerExperiments /><ShadowExperiments />
        </div>
      </SectionFold>
      <SectionFold title="Advanced diagnostics" description="Replay, evidence, pair agreement, epoch comparison and detailed technical traces · cost details in Usage and cost" tag="Replay & versions">
        <AdvancedDiagnostics days={days} setDays={setDays} />
      </SectionFold>
    </div>
  );
}

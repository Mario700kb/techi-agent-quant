// v03.22.0 (U2.4): Factor discovery organised in four sections (overview, exploratory studies, confirmatory research,
// execution history and results) instead of one long page. The panels are the existing ones; nothing new runs here.
import { useQuery } from "@tanstack/react-query";
import { api } from "../../api/client";
import { useSearchParam } from "../factory/Tabs";
import type { Ask } from "../reauth";
import { Badge, Card, KeyValue, Notice, QueryView } from "../ui";
import { T, useT } from "../../lib/i18n";
import { ConfirmatoryPanel } from "./Confirmatory";
import { FactorStudiesPanel } from "./FactorStudies";

const SECTIONS = [
  { id: "overview", label: "Overview" },
  { id: "exploratory", label: "Exploratory studies" },
  { id: "confirmatory", label: "Confirmatory research" },
  { id: "history", label: "Execution history and results" },
] as const;
type SectionId = (typeof SECTIONS)[number]["id"];

export function FactorDiscovery({ ask }: { ask: Ask }) {
  const t = useT();
  const [raw, setSection] = useSearchParam("section");
  const [claim] = useSearchParam("claim");
  const section: SectionId = SECTIONS.some((x) => x.id === raw) ? (raw as SectionId) : "overview";
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2" role="tablist" aria-label={t("Factor discovery sections")}>
        {SECTIONS.map((x) => (
          <button key={x.id} type="button" role="tab" aria-selected={section === x.id} onClick={() => setSection(x.id)}
            className={`rounded-md px-3 py-1.5 text-sm ${section === x.id ? "bg-surface-2 font-medium text-ink" : "text-ink-2 hover:bg-surface-2"}`}>{t(x.label)}</button>
        ))}
      </div>
      {section === "overview" && <Overview onOpen={setSection} />}
      {section === "exploratory" && <FactorStudiesPanel ask={ask} />}
      {section === "confirmatory" && <ConfirmatoryPanel ask={ask} section="confirmatory" />}
      {section === "history" && <ConfirmatoryPanel ask={ask} section="history" initialClaim={claim} />}
    </div>
  );
}

function Overview({ onOpen }: { onOpen: (id: string) => void }) {
  const t = useT();
  const studies = useQuery({ queryKey: ["factor-studies"], queryFn: api.factorStudies });
  const conf = useQuery({ queryKey: ["confirmatory"], queryFn: api.confirmatory });
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Exploratory studies (FS-1)">
        <QueryView query={studies}>{(v) => (
          <>
            <KeyValue items={[
              [t("Studies"), String(v.studies.length)],
              [t("Trial budget (N_sel looks)"), t("{used} of {cap} used · {left} left", { used: v.budget.used, cap: v.budget.cap, left: v.budget.left })],
              [t("State"), v.budget.left > 0 ? t("open") : <Badge key="d" tone="neutral">{t("complete (budget spent)")}</Badge>],
            ]} />
            <p className="mt-2 text-xs text-ink-3"><T>Exploratory results are never a strategy, a gate or a qualification.</T></p>
            <button type="button" className="mt-2 text-sm text-ink underline decoration-field underline-offset-2 hover:decoration-ink" onClick={() => onOpen("exploratory")}>{t("Open exploratory studies")}</button>
          </>
        )}</QueryView>
      </Card>
      <Card title="Confirmatory research (G4-C)">
        <QueryView query={conf}>{(v) => (
          <>
            <KeyValue items={[
              [t("G4-C"), v.binding_active ? t("active (binding)") : t("inactive (advisory)")],
              [t("N_conf (cumulative, never reset)"), String(v.ledger.n_conf)],
              [t("Alpha spent / lifetime"), `${v.ledger.alpha_spent.toFixed(4)} / ${v.ledger.lifetime_alpha}`],
              [t("Claims"), v.claims.map((c) => `${c.key} ${c.status}${c.verdict ? ` (${c.verdict})` : ""}`).join(" · ") || "–"],
              [t("Burned windows"), v.ledger.burned_windows.map((w) => `${w.start.slice(0, 10)} … ${w.end.slice(0, 10)} (${w.claim})`).join(" · ") || "–"],
            ]} />
            <div className="mt-2 flex gap-4 text-sm">
              <button type="button" className="text-ink underline decoration-field underline-offset-2 hover:decoration-ink" onClick={() => onOpen("confirmatory")}>{t("Open confirmatory research")}</button>
              <button type="button" className="text-ink underline decoration-field underline-offset-2 hover:decoration-ink" onClick={() => onOpen("history")}>{t("Open execution history and results")}</button>
            </div>
          </>
        )}</QueryView>
      </Card>
      <div className="lg:col-span-2">
        <Notice tone="info" title="How the sections relate">
          <T>Exploratory studies look for candidate mechanisms on development data (counted in N_sel). A confirmatory claim tests ONE pre-registered hypothesis once on unseen data (counted in N_conf); its execution is irreversible and its result is shown under Execution history and results.</T>
        </Notice>
      </div>
    </div>
  );
}

// Strategy Research (C2, OD-45): the ONE campaign workflow: list, creation (AI model, objective, strategy families, counts,
// improvement rounds, budget with the factory's own cost preview), detail (stage, AI requests and spending, results,
// technical failures, outcome). Generation runs only through the factory generator, and only when it is released.
// Configure once (reauth), start / pause / resume / cancel, follow progress, review candidates, failures, lessons,
// lineage and exploratory PAPER eligibility. Hashes are resolved by the server; the operator selects by name.
// v03.9.3-rc2: the outcome says whether the evaluation was complete; technical failures are listed apart from the
// financial reasons, and a finished campaign with technically failed jobs offers a linked recovery campaign.
// v03.9.4-rc3: AI generation asks only name, instrument, timeframe, model, objective, versions and budget; templates,
// datasets, costs and limits are resolved (server defaults, OD-42) and shown with the cost preview; technical overrides sit
// under Advanced Configuration. Existing-strategy evaluation is separate and groups versions by their recorded organisation.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ChangeEvent, type ReactNode } from "react";
import { useSearchParams } from "react-router";
import { aiConfig, api, researchApi } from "../api/client";
import { oneByOne, campaignRecord, useRefresh } from "../api/hooks";
import type { InformationLevel, MechanismDirection, MechanismFamily, MechanismSettings, LifecycleChild, LifecyclePolicy, DirectorSettings, EvolutionSettings, PopulationFinalist, PopulationLedgerCounter, ResearchMode, CampaignLifecycleView, CampaignValidation, ContinuationParents, EffectiveAllocation, EvaluationResolution, StyleAvailability, CapabilityView, CampaignActionName, CampaignNextAction, CampaignContinuationInput, CampaignDefaults, CampaignInput, CampaignModel, CampaignStage, CampaignSummary, CampaignVerdict, CampaignTemplate, CampaignsView, CampaignRow, QualificationStage, GapPolicy, LabPreview, ResearchInputs } from "../api/types";
import { KpiRow, KpiTile, TechDetails } from "../components/kit";
import { LifecycleNextText, LifecyclePipeline } from "../components/LifecyclePipeline";
import { FIELD, errorText, type Ask } from "../components/reauth";
import { Badge, Button, Card, DataTable, EmptyState, KeyValue, Notice, QueryView } from "../components/ui";
import { DASH, formatNumber } from "../lib/format";
import { T, translate, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { CampaignUsage, CampaignWhy, IdeaChecks, isActive } from "../components/researchViews";
import { ToolTable } from "../components/ToolTable";

const short = (sha: string) => `${sha.slice(0, 10)}…`;
const STATUS_TONE: Record<string, "ok" | "bad" | "info" | "warn"> = { running: "info", completed: "ok", cancelled: "warn", stopped_limit: "warn", paused: "warn", draft: "info" };
const EVALUATION_LABEL: Record<string, string> = {
  complete: "complete evaluation", completed_with_technical_errors: "completed with technical errors", incomplete: "incomplete evaluation",
};

function initialChoice(models: CampaignModel[], templates: CampaignTemplate[]): GenerationChoice {
  const instrument = templates[0]?.instrument ?? "XAUUSD";
  return {
    name: "", instrument, timeframe: templates.find((x) => (x.instrument ?? "XAUUSD") === instrument)?.timeframe ?? "",
    model: models.find((m) => m.default)?.id ?? models[0]?.id ?? "", objective: "", max_generated: 6, max_ai_usd: 5,
    effort: null, max_iterations: null, max_backtests: null, max_duration_hours: null, evaluation: null,
  };
}

function emptyForm(): CampaignInput {
  return {
    name: "", mode: "existing", strategies: [], roles: {}, generation: null,
    development: { dataset: "", cost_profile: "", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null },
    limits: { max_generated: 0, max_iterations: 0, max_backtests: 24, max_duration_hours: 72, max_ai_usd: 0 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null,
  };
}

/** v03.9.4-rc3: the roles sent are those of the SELECTED strategy versions only. The B3 preset carries a role per
 * preset version; a version deselected afterwards (for example for an AI-generation campaign) must not leave its role
 * behind. Nothing is invented: a variant whose parent was deselected keeps its role and the server still refuses it. */
export function selectedRoles(form: CampaignInput): CampaignInput["roles"] {
  return Object.fromEntries(Object.entries(form.roles ?? {}).filter(([version]) => form.strategies.includes(version)));
}

export function CampaignsCard({ ask }: { ask: Ask }) {
  const t = useT();
  const list = useQuery({ queryKey: ["research-campaigns"], queryFn: api.researchCampaigns, refetchInterval: useRefresh() });
  const inputs = useQuery({ queryKey: ["research-inputs"], queryFn: ({ signal }) => oneByOne(api.researchInputs, signal), staleTime: 60_000 });
  const [form, setForm] = useState<CampaignInput>(emptyForm);
  const [mode, setMode] = useState<"generate" | "existing" | null>(null);
  const [showCancelled, setShowCancelled] = useState(false);
  const [choice, setChoice] = useState<GenerationChoice | null>(null);
  // the open campaign stands in the address: a link switches it also while this view is open, and the assistant knows which one is meant
  const [params, setParams] = useSearchParams();
  const selected = params.get("campaign") ?? "";
  const own = useRef(false);
  const detail = useRef<HTMLDivElement>(null);
  const setSelected = (key: string) => {
    own.current = true;
    setParams((now) => {
      const next = new URLSearchParams(now);
      next.set("view", "campaigns"); // without it, closing a campaign opened by an earlier link would leave the list
      if (key) next.set("campaign", key); else next.delete("campaign");
      return next;
    }, { replace: true, preventScrollReset: true });
  };
  const listed = list.data !== undefined;
  useEffect(() => { // opened by a link: the campaign stands below the list
    if (selected && listed && !own.current) detail.current?.scrollIntoView?.({ block: "start" });
    own.current = false;
  }, [selected, listed]);
  const [message, setMessage] = useState<string | null>(null);
  const [automatic, setAutomatic] = useState<boolean | null>(null); // Workstream 3: null = the policy default
  const act = (key: string, action: CampaignActionName) => {
    if (action === "start" || action === "resume") {
      ask({ title: t("Start campaign"), detail: t("Backtests are queued for the research worker (sandbox, no broker). Financial results are recorded as research evidence."),
        confirmLabel: t(action === "start" ? "Start" : "Resume"), run: (reauth) => researchApi.campaignAction(key, action, reauth) });
    } else {
      researchApi.campaignAction(key, action).then(() => void list.refetch(), (e) => setMessage(errorText(e, t)));
    }
  };
  const create = (body: CampaignInput) => ask({
    title: t("Create campaign"), detail: t("The configuration is stored as an immutable version; nothing runs until you start it."),
    confirmLabel: t("Create"), run: (reauth) => researchApi.createCampaign(reauth, body),
  });
  return (
    <QueryView query={list}>{(data) => {
      const cancelled = data.campaigns.filter((c) => c.status === "cancelled").length;
      return (
        <div className="space-y-4">
          {!data.generation.available && (
            <Notice tone="warn" title={t("Paid AI generation is disabled")}>
              {t("Campaigns evaluate existing strategies only: no AI request is answered until the operator releases paid generation.")} <span className="text-ink-3">({data.generation.reason})</span>
            </Notice>
          )}
          {listActions(data.campaigns).length > 0 && (
            <Notice tone="warn" title={t("Needs your action")}>
              <ul className="space-y-1">
                {listActions(data.campaigns).map((x) => (
                  <li key={x.key} className="flex flex-wrap items-center gap-2">
                    <span>{x.name}: {t(x.why === "start" ? "draft, not started" : x.why === "resume" ? "paused" : "evaluation incomplete, review the failed jobs")}</span>
                    <button type="button" className="underline" aria-label={`${t("Open")} ${x.name}`} onClick={() => setSelected(x.key)}>{t("Open")}</button>
                  </li>
                ))}
              </ul>
            </Notice>
          )}
          <Card title="Campaigns" subtitle="progress, AI budget and outcome" padded={false}>
            <ToolTable id="campaigns" rows={data.campaigns.filter((c) => showCancelled || c.status !== "cancelled")} rowKey={(c) => c.key} pageSize={8} search={(c) => `${c.key} ${c.name} ${c.outcome ?? ""}`}
              selected={selected || null} empty={<EmptyState compact title="No campaigns" />}
              chips={[{ id: "all", label: "All", match: () => true }, { id: "active", label: "Active", match: isActive }, { id: "done", label: "Completed", match: (c) => c.status === "completed" }]}
              tools={cancelled > 0 && <label className="flex items-center gap-2 text-xs text-ink-3"><input type="checkbox" checked={showCancelled} onChange={(e) => setShowCancelled(e.target.checked)} />{`${t("Show cancelled")} (${cancelled})`}</label>}
              expand={(c) => <span><b className="text-ink">{t(c.status === "completed" ? "Outcome" : "Status")}</b> · <CampaignWhy c={c} /></span>}
              columns={[
                { key: "name", header: "Campaign", cell: (c) => <button type="button" className="text-left underline decoration-field underline-offset-2 hover:decoration-ink" onClick={() => setSelected(c.key)}>{c.name}</button> },
                { key: "key", header: "Key", hideBelow: "xl", cell: (c) => <span className="font-mono text-xs text-ink-3">{c.key}</span> },
                { key: "mode", header: "Family", cell: (c) => t(campaignModeLabel(c)) },
                { key: "status", header: "State", cell: (c) => (
                  <span className="flex items-center gap-1">
                    <Badge tone={STATUS_TONE[c.status] ?? "info"}>{t(c.status)}</Badge>
                    {c.lifecycle_automatic && <Badge tone="neutral" title={t("Automatic lifecycle")}>{t("auto")}</Badge>}
                  </span>
                ) },
                { key: "versions", header: "Versions evaluated", cell: (c) => <CampaignUsage c={c} what="versions" /> },
                { key: "spend", header: "AI spend USD", cell: (c) => <CampaignUsage c={c} what="spend" /> },
                { key: "outcome", header: "Result", cell: (c) => (c.outcome ? (
                  <span className="flex items-center gap-1">
                    {t(outcomeLabel(c))}
                    {c.evaluation && c.evaluation !== "complete" && <Badge tone="warn">{t(EVALUATION_LABEL[c.evaluation] ?? c.evaluation)}</Badge>}
                  </span>
                ) : c.recovery_of ? `${t("recovery of")} ${c.recovery_of}` : DASH) },
                { key: "actions", header: "", cell: (c) => (
                  <span className="flex gap-1">
                    {c.status === "draft" && <Button onClick={() => act(c.key, "start")}><T>Start</T></Button>}
                    {c.status === "running" && <Button onClick={() => act(c.key, "pause")}><T>Pause</T></Button>}
                    {c.status === "paused" && <Button onClick={() => act(c.key, "resume")}><T>Resume</T></Button>}
                    {isActive(c) && <Button onClick={() => act(c.key, "cancel")}><T>Cancel</T></Button>}
                  </span>
                ) },
              ]} />
          </Card>
          {message && <p role="status" className="text-xs text-rose-500">{message}</p>}
          {selected && <div ref={detail} className="scroll-mt-20"><Card title={data.campaigns.find((c) => c.key === selected)?.name ?? selected} subtitle={selected} actions={<Button onClick={() => setSelected("")}><T>Close</T></Button>}><CampaignDetail key={selected} campaignKey={selected} ask={ask} /></Card></div>}
          <TechDetails summary={t("Trial accounting and validation")}>
            <KpiRow>
              <KpiTile label="Selection trials (N_sel, binding)" value={data.trial_accounting.n_sel} />
              <KpiTile label="Backtest executions (N_raw)" value={data.trial_accounting.n_raw} />
              <KpiTile label="AI generation" value={data.generation.available ? t("available") : t("not released")} />
              {data.validation && (
                <KpiTile label="Independent validation" value={data.validation.available ? t("available") : t("not available")}
                  hint={data.validation.available ? data.validation.validation_spans.join(", ") : t("research results cannot be validated or promoted")} />
              )}
            </KpiRow>
          </TechDetails>
          <TechDetails summary={t("Advanced form")}>
            {(() => {
              const current = mode ?? (data.generation.available ? "generate" : "existing");
              const models = data.generation.models ?? [];
              const templates = data.generation.templates ?? [];
              const ch = choice ?? initialChoice(models, templates);
              const auto = automatic ?? data.lifecycle_policy?.default_automatic ?? true;
              const withLifecycle = (body: CampaignInput): CampaignInput => ({ ...body, lifecycle: { automatic: auto } });
              return (
                <div className="space-y-3">
                  <label className="flex items-start gap-2 text-xs">
                    <input type="checkbox" checked={auto} onChange={(e) => setAutomatic(e.target.checked)} aria-label={t("Automatic lifecycle")} />
                    <span><b>{t("Automatic lifecycle")}</b> · {t("authorized zero-AI research stages proceed automatically after the campaign (recovery of technical failures, robustness on a compatible registered dataset). Continuation (new AI budget), protected validation, promotion and trading activation always wait for you.")}</span>
                  </label>
                  <div className="flex flex-wrap gap-2" role="radiogroup" aria-label={t("Campaign type")}>
                    <Button tone={current === "generate" ? "primary" : undefined} disabled={!data.generation.available} onClick={() => setMode("generate")}>
                      {t("AI generation")}{data.generation.available ? "" : ` (${t("not released")})`}
                    </Button>
                    <Button tone={current === "existing" ? "primary" : undefined} onClick={() => setMode("existing")}><T>Evaluate existing strategies</T></Button>
                  </div>
                  {current === "generate" ? (
                    <GenerationCreate choice={ch} setChoice={setChoice} view={data} inputs={inputs.data} onCreate={(body) => create(withLifecycle(body))} />
                  ) : (
                    <>
                      <ExistingForm form={form} setForm={setForm} inputs={inputs.data} preset={data.preset} limitsMax={data.limits_max} />
                      <div className="flex items-center gap-3">
                        <Button tone="primary" onClick={() => create(withLifecycle({ ...form, mode: "existing", generation: null, roles: selectedRoles(form) }))}
                          disabled={!form.name || !form.development.dataset || !form.development.cost_profile || !form.strategies.length}><T>Create campaign</T></Button>
                        <span className="text-xs text-ink-3"><T>Exploratory PAPER enrollment is not released; eligible strategies are listed in the outcome.</T></span>
                      </div>
                    </>
                  )}
                </div>
              );
            })()}
          </TechDetails>
        </div>
      );
    }}</QueryView>
  );
}

/** Shared technical inputs (dataset labels, cost profiles, scenarios) of the registered research store. */
export function useStoreInputs(inputs: ResearchInputs | undefined, costProfile: string) {
  const datasets = inputs?.dataset_details ?? [];
  const costs = inputs?.cost_details ?? [];
  const profiles = [...new Map(costs.map((c) => [c.profile ?? "", c.name ?? c.profile ?? ""])).entries()].filter(([k]) => k);
  const scenarios = [...new Set(costs.filter((c) => c.profile === costProfile).map((c) => c.scenario ?? ""))].filter(Boolean);
  const dsLabel = (sha: string | null) => {
    if (!sha) return DASH;
    const d = datasets.find((x) => x.sha256 === sha);
    return d ? `${d.symbol ?? ""} ${(d.timeframe ?? "").replace("PERIOD_", "")} · ${d.source ?? ""} · ${(d.first_bar ?? "").slice(0, 10)} → ${(d.last_bar ?? "").slice(0, 10)} · ${d.span_class ?? "?"}` : short(sha);
  };
  const profileName = (key: string) => profiles.find(([k]) => k === key)?.[1] ?? key;
  return { datasets, profiles, scenarios, dsLabel, profileName };
}

/** The technical evaluation inputs (datasets, cost profile, stress) as editable selects. */
function EvaluationInputs({ value, onChange, inputs }: {
  value: Pick<CampaignInput, "development" | "robustness">; onChange: (v: Pick<CampaignInput, "development" | "robustness">) => void;
  inputs: ResearchInputs | undefined;
}) {
  const t = useT();
  const { datasets, profiles, scenarios, dsLabel } = useStoreInputs(inputs, value.development.cost_profile);
  const dev = value.development;
  return (
    <>
      <label className="text-xs text-ink-3"><T>Development dataset (screen)</T>
        <select className={FIELD} value={dev.dataset} onChange={(e) => onChange({ ...value, development: { ...dev, dataset: e.target.value } })}>
          <option value="">{t("Select…")}</option>
          {datasets.map((d) => <option key={d.sha256} value={d.sha256}>{dsLabel(d.sha256)}</option>)}
        </select>
      </label>
      <label className="text-xs text-ink-3"><T>Robustness dataset (second D source)</T>
        <select className={FIELD} value={value.robustness.dataset ?? ""} onChange={(e) => onChange({ ...value, robustness: { enabled: Boolean(e.target.value), dataset: e.target.value || null } })}>
          <option value="">{t("none")}</option>
          {datasets.filter((d) => d.sha256 !== dev.dataset).map((d) => <option key={d.sha256} value={d.sha256}>{dsLabel(d.sha256)}</option>)}
        </select>
      </label>
      <label className="text-xs text-ink-3"><T>Cost profile</T>
        <select className={FIELD} value={dev.cost_profile} onChange={(e) => onChange({ ...value, development: { ...dev, cost_profile: e.target.value } })}>
          <option value="">{t("Select…")}</option>
          {profiles.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select>
      </label>
      <label className="text-xs text-ink-3"><T>Mandatory stress scenarios</T>
        <select multiple className={FIELD} value={dev.stress_scenarios}
          onChange={(e) => onChange({ ...value, development: { ...dev, stress_scenarios: [...e.target.selectedOptions].map((o) => o.value) } })}>
          {scenarios.filter((s) => s !== dev.gating_scenario).map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </label>
    </>
  );
}

/** v03.9.4-rc3: the simple AI-generation inputs; everything else is resolved (server defaults, generator-ready templates). */
export interface GenerationChoice {
  name: string; instrument: string; timeframe: string; model: string; objective: string; max_generated: number; max_ai_usd: number;
  effort: string | null; max_iterations: number | null; max_backtests: number | null; max_duration_hours: number | null;
  evaluation: Pick<CampaignInput, "development" | "robustness"> | null; retry_on_truncation?: boolean;
  /** v03.9.6: null = derived (total - rounds, and the reserve split across the rounds) */
  initial_generated?: number | null; max_variants_per_round?: number | null;
  /** v03.9.9 (H6): hybrid research (Python parameter exploration before AI); null limits = the server defaults */
  hybrid?: boolean; optimization_variants_per_parent?: number | null; max_optimization_variants?: number | null;
  /** research style id (null = none) and the explicit robustness-unavailable acknowledgement */
  style?: string | null; acknowledge_unavailable?: boolean;
  /** SF2: the research mode (absent / "ai" = AI research, the earlier body), the evolution settings the operator set and,
   * for an evolution campaign, its ONE template (null = the first generator-ready template of the instrument/timeframe) */
  research_mode?: ResearchMode; evolution?: Partial<EvolutionSettings>; template?: string | null;
  /** SF2-10: the research director (null / absent = none) and learning-guided mutation (absent / false = off; SF2.1:
   * "search_window" = only earlier fitness /2 campaigns' 2024 search-window screening members) */
  director?: DirectorSettings | null; learning?: boolean | typeof SEARCH_LEARNING;
  /** SF2.1: the evolution fitness (absent / null = techi-sf2-fitness/1, Strategy Factory 2.0) */
  fitness?: typeof FITNESS_V2 | null;
  /** SF2.2: the structured research schema (absent / true = Strategy Factory 2.2, the default of a NEW evolution campaign;
   * false = 2.1 / 2.0 as before) and its mechanism controls (absent = every family, any direction, session ranges on) */
  sf22?: boolean; mechanisms?: MechanismChoice;
  /** MI: the SF2.2 market information level (absent / "price_only" = the earlier body, no key sent) */
  information?: InformationLevel | null;
  /** MI-02: the common eligibility floor (bars of loaded history before the first signal; absent = none) */
  eligibility_floor?: number | null;
  /** v03.19.3: the explicit pairing seed (absent = the campaign-key streams) and the frozen research protocol */
  pairing_seed?: number | null; protocol?: string | null;
}

/** v03.19.3: the list's generation kind (local and hybrid research are not AI generation; an older server sends no
 * research_mode, so a generate campaign without it keeps the earlier label) */
export function campaignModeLabel(c: Pick<CampaignRow, "mode" | "research_mode">): string {
  if (c.mode !== "generate") return "existing strategies";
  return c.research_mode === "local" ? "Local algorithmic research" : c.research_mode === "hybrid_evolution" ? "Hybrid evolution (AI seeds)" : "AI generation";
}
/** v03.19.3: the evidence stage of an outcome. CANDIDATES is a development-screen result, never a qualification. */
export const QUALIFICATION_STAGE_LABEL: Record<QualificationStage, string> = {
  no_qualified_candidate: "NO_QUALIFIED_CANDIDATE",
  development_passed_robustness_pending: "development passed · robustness pending · not qualified",
  development_passed_robustness_failed: "development passed · robustness failed · not qualified",
  robustness_passed_validation_pending: "robustness passed · independent validation pending · not qualified",
  qualified: "qualified (independent validation passed)",
};
export function outcomeLabel(c: Pick<CampaignRow, "outcome" | "qualification_stage">): string {
  if (c.qualification_stage) return QUALIFICATION_STAGE_LABEL[c.qualification_stage] ?? c.qualification_stage;
  return c.outcome === "CANDIDATES" ? "development candidates · not qualified" : c.outcome ?? "";
}

/** v03.19.3 (research.protocols): the frozen protocols the server enforces; the wizard only pre-checks them */
export const RESEARCH_PROTOCOLS: Array<{ id: string; label: string; seeds: number[]; floor: number }> = [
  { id: "techi-mi-r012/4", label: "Research 012 paired comparison (techi-mi-r012/4)", seeds: [12001, 12002, 12003], floor: 780 },
];
export const SEED_SEMANTICS = "Without a pairing seed every random stream of the search derives from the campaign key, so two campaigns never share random draws. With a pairing seed the streams derive from that seed and the common configuration only (never the campaign, its creation time or the information level), so the arms of a comparison start from the same random price structures; they still diverge as their fitness differs. The formal evaluation seed (the official G2 random strategies) stays 1 in every campaign.";
export const FORMAL_SEED = 1;
/** v03.19.3: the wizard's pre-check of the pairing seed and of a chosen protocol (the server checks every field again
 * and refuses; nothing is repaired or substituted) */
export function pairingProblems(choice: Pick<GenerationChoice, "pairing_seed" | "protocol" | "eligibility_floor" | "research_mode">): string[] {
  const out: string[] = [];
  const ps = choice.pairing_seed;
  if (ps != null && !(Number.isInteger(ps) && ps >= 1 && ps < 2 ** 31)) out.push("pairing seed: a whole number 1..2147483647");
  if (choice.protocol) {
    const p = RESEARCH_PROTOCOLS.find((x) => x.id === choice.protocol);
    if (!p) out.push(`unknown research protocol ${choice.protocol}`);
    else {
      if (choice.research_mode !== "local") out.push(`${p.id}: local algorithmic research only`);
      if (ps == null || !p.seeds.includes(ps)) out.push(`${p.id}: pairing seed required, one of ${p.seeds.join(", ")} (never substituted)`);
      if (choice.eligibility_floor !== p.floor) out.push(`${p.id}: common eligibility floor must be ${p.floor}`);
    }
  }
  return out;
}

/** SF2.2 (evolution.controller.MECHANISM_FAMILIES): the structured research controls; the server validates again */
export const SF22_SCHEMA = "techi-sf22-research/1" as const;
export const MECHANISM_FAMILIES: Array<{ id: MechanismFamily; label: string; hint: string }> = [
  { id: "trend_following", label: "Trend following", hint: "enters in the direction of a sustained trend (moving-average slope or alignment)" },
  { id: "momentum", label: "Momentum", hint: "enters when price has moved strongly in one direction recently" },
  { id: "mean_reversion", label: "Mean reversion", hint: "enters against a stretched move, expecting a return to the average" },
  { id: "pullback", label: "Pullback", hint: "enters a retracement inside an existing trend" },
  { id: "breakout", label: "Breakout", hint: "enters when price leaves a recent range" },
  { id: "volatility_filtered", label: "Volatility filtered", hint: "enters only when volatility is in a chosen band" },
];
export const MECHANISM_DIRECTIONS: Array<{ id: MechanismDirection; label: string }> = [
  { id: "any", label: "Any (the search decides)" }, { id: "two_sided", label: "Two-sided (buy and sell rules)" },
  { id: "long_only", label: "Long only" }, { id: "short_only", label: "Short only" },
];
export const PREFERENCE_BOUNDS = { lo: 0.1, hi: 10 } as const;
/** the wizard's mechanism choice: the families selected (the hard allow-list), optional soft weights, direction, session ranges */
export interface MechanismChoice { families: MechanismFamily[]; preferences: Partial<Record<MechanismFamily, number>>; direction: MechanismDirection; session_ranges: boolean }
export const MECHANISM_DEFAULTS: MechanismChoice = { families: MECHANISM_FAMILIES.map((f) => f.id), preferences: {}, direction: "any", session_ranges: true };
export const SF22_OPERATOR_TEXT = "Immigrant share: probability of a fresh random hypothesis. Crossover: probability a child combines two parents. Mutation: probability the child is then mutated. Neither = the parent simply survives (no new hypothesis).";
export const OBJECTIVE_NOTE: Record<"local" | "hybrid_evolution", string> = {
  local: "In Local mode the research objective is descriptive only; generation follows the structured mechanism settings.",
  hybrid_evolution: "In Hybrid mode the research objective is quoted to the AI only; local generation follows the structured mechanism settings.",
};
/** SF2.2: the engine a body of this choice opts into (NEW evolution campaigns default to it; it needs fitness /2) */
export const isSf22 = (choice: Pick<GenerationChoice, "sf22" | "fitness">): boolean => choice.sf22 !== false && choice.fitness === FITNESS_V2;
/** the ``mechanisms`` block of a body: families in the server's order, preferences of selected families only */
export function mechanismsBody(m: MechanismChoice | undefined): MechanismSettings {
  const c = m ?? MECHANISM_DEFAULTS;
  const families = MECHANISM_FAMILIES.map((f) => f.id).filter((id) => c.families.includes(id));
  const preferences = Object.fromEntries(families.filter((f) => typeof c.preferences[f] === "number" && c.preferences[f] !== 1).map((f) => [f, c.preferences[f] as number]));
  return { families, ...(Object.keys(preferences).length ? { preferences } : {}), direction: c.direction, session_ranges: c.session_ranges };
}
/** SF2.2: the client-side check of the structured settings (mirrors controller._validate_sf22) */
export function mechanismProblems(choice: Pick<GenerationChoice, "mechanisms" | "evolution">, tr: Tr = english): string[] {
  const out: string[] = [];
  const m = choice.mechanisms ?? MECHANISM_DEFAULTS;
  if (m.families.length < 1) out.push(tr("Select at least one mechanism family"));
  for (const [family, weight] of Object.entries(m.preferences)) {
    if (!m.families.includes(family as MechanismFamily)) continue;
    if (typeof weight !== "number" || !Number.isFinite(weight) || weight < PREFERENCE_BOUNDS.lo || weight > PREFERENCE_BOUNDS.hi)
      out.push(tr("{field}: a number from {lo} to {hi}", { field: `${tr("Preference")} ${tr(MECHANISM_FAMILIES.find((f) => f.id === family)?.label ?? family)}`, lo: PREFERENCE_BOUNDS.lo, hi: PREFERENCE_BOUNDS.hi }));
  }
  const evo = choice.evolution ?? {};
  if ((evo.mutation_rate ?? EVOLUTION_DEFAULTS.mutation_rate) + (evo.crossover_rate ?? EVOLUTION_DEFAULTS.crossover_rate) + (evo.immigrants ?? EVOLUTION_DEFAULTS.immigrants) <= 0)
    out.push(tr("Mutation rate, crossover rate and immigrants are all 0: no offspring can be produced"));
  return out;
}

/** SF2.1: the edge-aware fitness (evolution.fitness.FITNESS_FORMAT_V2) and the search-window learning source */
export const FITNESS_V2 = "techi-sf2-fitness/2" as const;
export const SEARCH_LEARNING = "search_window" as const;
export const FITNESS_NOTICE = "Strategy Factory 2.1 ranks candidates by their advantage over a matched random-entry null (the same random strategies G2 uses, with separate screening and confirmation seeds), by the worst calendar-quarter advantage, stressed expectancy, drawdown and simplicity. It is a search objective only: G1-G5, the official benchmark and the DSR are unchanged.";
export const SEARCH_LEARNING_NOTICE = "Search-window learning reads only the 2024 search-window screening results of earlier Strategy Factory 2.1 campaigns of the same template. It never reads a selection look, a formal result, robustness, validation or the hold-out, and it only biases sampling within bounds.";
/** MI-W8: the Strategy Factory 2.2 wording (evolution.controller.search_learning_priors with the SF2.2 learning cohort) */
export const SF22_LEARNING_NOTICE = "Strategy Factory 2.2 learns from the 2024 search window only, or not at all (off by default): only earlier campaigns of the same template with an equal research cohort (schema, fitness, costs, style, mechanism settings) contribute. It never reads a selection look, a formal result, robustness, validation or the hold-out, and it only biases sampling within bounds.";

/** SF2-10: the research director defaults and bounds (evolution.director.DEFAULTS / BOUNDS; the server validates again) */
export const DIRECTOR_DEFAULTS: DirectorSettings = { every: 2, ai_rounds: 0, candidates: 6 };
export const DIRECTOR_BOUNDS: Record<keyof DirectorSettings, { lo: number; hi: number; label: string }> = {
  every: { lo: 1, hi: 10, label: "Director every N generations" },
  ai_rounds: { lo: 0, hi: 4, label: "AI director rounds" },
  candidates: { lo: 1, hi: 10, label: "Candidates per AI round" },
};
/** SF2-10: why learning-guided mutation is off by default (shown wherever it can be enabled) */
export const LEARNING_WARNING = "Learning-guided mutation reads what earlier campaigns observed on the whole development span, including 2025, the period of the one-time finalist selection. It only biases sampling within bounds and is never evidence, but the selection look is then no longer blind to it and is recorded as historical learning. Keep it off unless you accept this.";

export function directorProblems(d: DirectorSettings, mode: ResearchMode, tr: Tr = english): string[] {
  const out: string[] = [];
  for (const key of Object.keys(DIRECTOR_BOUNDS) as Array<keyof DirectorSettings>) {
    const b = DIRECTOR_BOUNDS[key];
    const v = d[key];
    if (typeof v !== "number" || !Number.isInteger(v) || v < b.lo || v > b.hi)
      out.push(tr("{field}: an integer from {lo} to {hi}", { field: tr(b.label), lo: b.lo, hi: b.hi }));
  }
  if (mode !== "hybrid_evolution" && d.ai_rounds > 0) out.push(tr("AI director rounds need hybrid evolution: local algorithmic research makes no AI request"));
  return out;
}

/** SF2: the evolution defaults and bounds (evolution.controller.DEFAULTS / BOUNDS / INTEGERS; the server validates again) */
export const EVOLUTION_DEFAULTS: EvolutionSettings = { population: 60, generations: 8, max_evaluations: 1000, max_hours: 6, finalists: 5,
  mutation_rate: 0.6, crossover_rate: 0.3, immigrants: 0.15, niche_cap: 0.25, batch_size: 100, min_trades: 40, patience: 3 };
export const EVOLUTION_BOUNDS: Record<keyof EvolutionSettings, { lo: number; hi: number; integer: boolean; label: string; step?: number }> = {
  population: { lo: 10, hi: 400, integer: true, label: "Population size" },
  generations: { lo: 1, hi: 50, integer: true, label: "Generation limit" },
  max_evaluations: { lo: 20, hi: 20000, integer: true, label: "Maximum unique evaluations" },
  max_hours: { lo: 1, hi: 12, integer: true, label: "Runtime limit (hours)" },
  finalists: { lo: 1, hi: 10, integer: true, label: "Finalists" },
  mutation_rate: { lo: 0, hi: 1, integer: false, label: "Mutation rate", step: 0.05 },
  crossover_rate: { lo: 0, hi: 1, integer: false, label: "Crossover rate", step: 0.05 },
  immigrants: { lo: 0, hi: 0.5, integer: false, label: "Random immigrants share", step: 0.05 },
  niche_cap: { lo: 0.1, hi: 0.5, integer: false, label: "Niche cap", step: 0.05 },
  batch_size: { lo: 10, hi: 300, integer: true, label: "Screening batch size" },
  min_trades: { lo: 1, hi: 1000, integer: true, label: "Minimum trades (feasibility)" },
  patience: { lo: 1, hi: 20, integer: true, label: "Stagnation patience (generations)" },
};
export const EVOLUTION_BASIC: Array<keyof EvolutionSettings> = ["population", "generations", "max_evaluations", "max_hours", "finalists"];
export const EVOLUTION_ADVANCED: Array<keyof EvolutionSettings> = ["mutation_rate", "crossover_rate", "immigrants", "niche_cap", "batch_size", "min_trades", "patience"];
/** MI-W1: the AI budget a local campaign records: 0 (it makes no AI request; the server records 0 for a NEW Local campaign
 * and reads an earlier record's 0.01 as "not applicable") */
export const LOCAL_AI_USD = 0;
type Tr = (text: string, vars?: Record<string, string | number>) => string;
const english: Tr = (text, vars) => translate(undefined, text, vars);
/** SF2: the client-side check of the evolution settings (mirrors evolution.controller.validate_config's bounds). */
export function evolutionProblems(evo: Partial<EvolutionSettings>, tr: Tr = english): string[] {
  const out: string[] = [];
  for (const key of Object.keys(evo) as Array<keyof EvolutionSettings>) {
    const b = EVOLUTION_BOUNDS[key];
    const v = evo[key];
    if (!b) continue;
    if (typeof v !== "number" || !Number.isFinite(v) || v < b.lo || v > b.hi || (b.integer && !Number.isInteger(v)))
      out.push(tr(b.integer ? "{field}: an integer from {lo} to {hi}" : "{field}: a number from {lo} to {hi}", { field: tr(b.label), lo: b.lo, hi: b.hi }));
  }
  const m = evo.mutation_rate ?? EVOLUTION_DEFAULTS.mutation_rate, c = evo.crossover_rate ?? EVOLUTION_DEFAULTS.crossover_rate;
  if (m + c > 1 + 1e-9) out.push(tr("Mutation rate + crossover rate: at most 1"));
  return out;
}

/** v03.9.9 (H6): the server defaults and bounds of Python exploration (research.campaigns.OPTIMIZATION_DEFAULTS) */
export const OPTIMIZATION_DEFAULTS = { per_parent: 4, per_parent_max: 6, campaign: 16, campaign_max: 24 };

/** v03.9.9 (H6): the versions a hybrid campaign leaves for Python exploration (research.campaigns.hybrid_capacity). */
export function hybridCapacity(total: number, initial: number, rounds: number, perRound: number, cap: number): number {
  return Math.max(Math.min(total - initial - rounds * perRound, cap), 0);
}

/** v03.9.6: the version allocation the server enforces (the initial generation never uses the improvement reserve).
 * SF2.1 (campaigns.allocation with the generation): an evolution campaign also reserves capacity for its finalists,
 * min(requested, total - initial - rounds x per round), so initial + finalists + reserved <= total; local research makes
 * no AI request (0 initial AI versions, no improvement reserve). ``limitInitial`` = the limits' initial_generated. */
export function allocationOf(choice: GenerationChoice, rounds: number): {
  initial: number; reserved: number; perRound: number; finalists: number; requestedFinalists: number; limitInitial: number } {
  const total = choice.max_generated;
  const evo = choice.research_mode === "local" || choice.research_mode === "hybrid_evolution" ? choice.research_mode : null;
  const requested = evo ? choice.evolution?.finalists ?? EVOLUTION_DEFAULTS.finalists : 0;
  const initial = choice.initial_generated ?? Math.max(1, total - rounds - (evo === "hybrid_evolution" ? requested : 0));
  const reserved = total - initial - (evo === "hybrid_evolution" ? requested : 0);
  const perRound = choice.max_variants_per_round ?? Math.max(1, rounds > 0 ? Math.floor(reserved / rounds) || 1 : 1);
  if (!evo) return { initial, reserved, perRound, finalists: 0, requestedFinalists: 0, limitInitial: initial };
  if (evo === "local") return { initial: 0, reserved: 0, perRound, finalists: Math.max(Math.min(requested, total), 0), requestedFinalists: requested, limitInitial: initial };
  const finalists = Math.max(Math.min(requested, total - initial - rounds * perRound), 0);
  return { initial, reserved: total - initial - finalists, perRound, finalists, requestedFinalists: requested, limitInitial: initial };
}

/** v03.9.9 (H2): the rounds a version reserve allows: guaranteed (every round creates its full per-round versions)
 * and possible (each round creates at least one version); the server refuses a new campaign whose rounds exceed it. */
export function roundCapacity(rounds: number, reserved: number, perRound: number): { guaranteed: number; possible: number } {
  return { guaranteed: reserved > 0 && perRound > 0 ? Math.min(rounds, Math.ceil(reserved / perRound)) : 0, possible: Math.min(rounds, Math.max(reserved, 0)) };
}

/** v03.9.5-rc2: the output-token budget of one call at an effort (registry policy; the earlier fixed 12 000 without it). */
export function outputLimit(model: CampaignModel | undefined, effort: string | null): number {
  if (!model) return 12_000;
  const level = effort ?? model.default_effort ?? "";
  return model.output_tokens_by_effort?.[level] ?? Math.min(12_000, model.max_output_tokens);
}

/** WS-A: what the server's validation said about a configuration (POST /research/campaigns/validate), kept so the form
 * can use it: the style-aware evaluation resolution (keyed by its own ``style``) and the effective allocation of a body
 * (keyed by ``allocationKey``: a value is never applied to another configuration). */
export interface ServerFacts {
  resolution: EvaluationResolution | null;
  allocation: { key: string; value: EffectiveAllocation } | null;
}
export const NO_SERVER_FACTS: ServerFacts = { resolution: null, allocation: null };

/** The inputs ``campaigns.effective_allocation`` reads besides ``max_backtests`` (its default never depends on it). */
export function allocationKey(body: CampaignInput): string {
  const { max_backtests: _max, ...limits } = body.limits;
  return JSON.stringify({ limits, mode: body.mode, strategies: body.strategies.length, hybrid: body.generation?.hybrid === true,
    templates: (body.generation?.templates ?? []).length > 0, gating: body.development.gating_scenario,
    stress: body.development.stress_scenarios, robustness: body.robustness.enabled });
}

/** Keep what a validation answer adds (an answer without a field keeps the earlier value). */
export function learnFacts(prev: ServerFacts, result: CampaignValidation, probe: CampaignInput): ServerFacts {
  return {
    resolution: result.evaluation ?? prev.resolution,
    allocation: result.effective_allocation ? { key: allocationKey(probe), value: result.effective_allocation } : prev.allocation,
  };
}

/** The resolution of ``style`` when the server gave one for exactly that style (never another style's). */
export function resolutionFor(facts: ServerFacts, style: string | null | undefined): EvaluationResolution | null {
  const r = facts.resolution;
  return r && (r.style ?? null) === (style ?? null) ? r : null;
}

/** WS-A D-1: the development evaluation of a body: the operator's explicit one, else the server's style-aware
 * resolution (a style), else the resolved defaults (OD-42). Never another style's resolution. */
export function styleDevelopment(defaults: CampaignDefaults, style: string | null | undefined, facts: ServerFacts): CampaignInput["development"] {
  const base = { ...defaults.development, dataset: defaults.development.dataset ?? "" };
  const r = style ? resolutionFor(facts, style) : null;
  return r?.status === "resolved" && r.development ? { ...base, ...r.development, stress_scenarios: [...r.development.stress_scenarios] } : base;
}

/** Why a body is not final yet: a value the server must give first (never a client guess). */
export type PendingFact = "style_resolution" | "max_backtests";

/** Resolve an AI-generation campaign from the simple choice: the generator-ready templates of the instrument and timeframe,
 * the server-resolved evaluation inputs (OD-42 policy; WS-A D-1: the style-aware resolution of a style) and the existing
 * limits (WS-A D-2: ``max_backtests`` defaults to the server's ``default_max_backtests``, never a fixed multiplication).
 * Fails closed with the reasons. ``pending`` lists the values still waiting for the server: until then the body is a
 * probe for the validation only (its ``max_backtests`` is the hard limit) and cannot be created. */
export function resolveGeneration(choice: GenerationChoice, defaults: CampaignDefaults | undefined, templates: CampaignTemplate[],
  models: CampaignModel[], limitsMax: CampaignInput["limits"], facts: ServerFacts = NO_SERVER_FACTS, tr: Tr = english,
): { body: CampaignInput | null; templates: CampaignTemplate[]; problems: string[]; pending: PendingFact[] } {
  const problems: string[] = [];
  const pending: PendingFact[] = [];
  // SF2: local / hybrid evolution evolve exactly ONE template (the chosen one, else the first that matches)
  const evoMode = choice.research_mode === "local" || choice.research_mode === "hybrid_evolution" ? choice.research_mode : null;
  const local = evoMode === "local";
  const all = templates.filter((x) => (x.instrument ?? "XAUUSD") === choice.instrument && x.timeframe === choice.timeframe);
  const one = all.find((x) => x.template === choice.template) ?? all[0];
  const matching = evoMode ? (one ? [one] : []) : all;
  if (!defaults) problems.push("the server did not resolve the evaluation inputs");
  else if (!choice.evaluation) problems.push(...defaults.problems);
  if (!matching.length) problems.push(`no generator-ready template for ${choice.instrument} ${choice.timeframe || "?"} (genuine evidence and a research snapshot are required)`);
  if (!local && !models.some((m) => m.id === choice.model)) problems.push("no verified research model is selected");
  if (!(choice.max_generated >= 1 && choice.max_generated <= limitsMax.max_generated)) problems.push(`maximum strategy versions: 1..${limitsMax.max_generated}`);
  if (!local && !(choice.max_ai_usd > 0 && choice.max_ai_usd <= limitsMax.max_ai_usd)) problems.push(`maximum AI budget: more than 0 and at most ${limitsMax.max_ai_usd} USD`);
  if (evoMode) problems.push(...evolutionProblems(choice.evolution ?? {}, tr));
  problems.push(...pairingProblems(choice));
  const sf22 = Boolean(evoMode) && isSf22(choice);
  if (sf22) problems.push(...mechanismProblems(choice, tr));
  if (evoMode && choice.director) problems.push(...directorProblems(choice.director, evoMode, tr));
  const rounds = local ? 0 : choice.max_iterations ?? defaults?.limits.max_iterations ?? 0;
  const alloc = allocationOf(choice, rounds);
  // MI-W5: local research has no initial AI versions: a hidden initial_generated (another mode's) is neither checked nor sent
  if (!local && (alloc.limitInitial < 1 || alloc.limitInitial > choice.max_generated)) problems.push(`initial strategies: 1..${choice.max_generated}`);
  if (alloc.finalists < alloc.requestedFinalists) problems.push(`the evolution's ${alloc.requestedFinalists} finalist(s) do not fit: ${choice.max_generated} maximum versions - ${alloc.initial} initial - ${rounds} improvement round(s) x ${alloc.perRound} leave ${Math.max(choice.max_generated - alloc.initial - rounds * alloc.perRound, 0)}; lower the initial strategies, the finalists or the rounds, or raise the maximum versions`);
  if (rounds > 0 && alloc.reserved < 1) problems.push("improvement rounds need reserved capacity: maximum versions above the initial strategies");
  else if (rounds > alloc.reserved) problems.push(`${rounds} improvement rounds cannot all run: only ${alloc.reserved} version(s) are reserved for improvement (each round creates at least one); lower the rounds or raise the maximum versions`);
  const optCap = choice.max_optimization_variants ?? OPTIMIZATION_DEFAULTS.campaign;
  if (choice.hybrid && !evoMode && hybridCapacity(choice.max_generated, alloc.initial, rounds, alloc.perRound, optCap) < 1)
    problems.push("a hybrid campaign needs at least one version for Python exploration beyond the initial strategies and the AI rounds; raise the maximum versions");
  const evaluation = choice.evaluation ?? (defaults ? { development: styleDevelopment(defaults, choice.style, facts), robustness: defaults.robustness } : null);
  if (problems.length || !defaults || !evaluation) return { body: null, templates: matching, problems, pending };
  // WS-A D-1: a style's evaluation comes from the server's resolution (the operator's explicit evaluation stays his own)
  if (choice.style && !choice.evaluation && resolutionFor(facts, choice.style) === null) pending.push("style_resolution");
  const body: CampaignInput = {
    name: choice.name.trim(), mode: "generate", strategies: [], roles: {},
    generation: evoMode ? {
      // SF2: local research sends no model, effort or hybrid optimization (it makes no AI request); hybrid evolution keeps
      // the AI agent that seeds the population
      research_mode: evoMode, ...(local ? {} : { model: choice.model, effort: choice.effort }), objective: choice.objective.trim() || null,
      templates: matching.map((x) => x.template), ...(!local && choice.retry_on_truncation ? { retry_on_truncation: true } : {}),
      ...(choice.style ? { style: choice.style } : {}), evolution: { ...(choice.evolution ?? {}),
        ...(choice.director ? { director: { ...choice.director, ai_rounds: local ? 0 : choice.director.ai_rounds } } : {}),
        ...(choice.learning === SEARCH_LEARNING && choice.fitness === FITNESS_V2 ? { learning: SEARCH_LEARNING }
          : choice.learning === true && !sf22 ? { learning: true } : {}), // SF2.2 refuses whole-span learning
        ...(choice.fitness === FITNESS_V2 ? { fitness: FITNESS_V2 } : {}),
        ...(sf22 ? { research_schema: SF22_SCHEMA, mechanisms: mechanismsBody(choice.mechanisms) } : {}),
        // MI: price_only (the default) sends no key, so the earlier bodies stay byte-identical
        ...(sf22 && choice.information && choice.information !== "price_only" ? { information: choice.information } : {}),
        // MI-02: the same floor in every arm of a comparison (absent = each strategy's own warm-up, the earlier body)
        ...(sf22 && choice.eligibility_floor ? { eligibility_floor: choice.eligibility_floor } : {}),
        // v03.19.3: paired randomness and the frozen protocol (absent = the earlier body, byte-identical)
        ...(sf22 && choice.pairing_seed ? { pairing_seed: choice.pairing_seed } : {}),
        ...(sf22 && choice.protocol ? { protocol: choice.protocol } : {}) } }
      : { model: choice.model, effort: choice.effort, objective: choice.objective.trim() || null, templates: matching.map((x) => x.template),
        ...(choice.retry_on_truncation ? { retry_on_truncation: true } : {}), ...(choice.hybrid ? { hybrid: true } : {}), ...(choice.style ? { style: choice.style } : {}) },
    development: evaluation.development,
    robustness: choice.acknowledge_unavailable ? { ...evaluation.robustness, acknowledge_unavailable: true } : evaluation.robustness,
    limits: { max_generated: choice.max_generated,
      // MI-W5: local research sends no AI allocation fields (no initial AI versions, no improvement rounds)
      ...(local ? {} : { initial_generated: alloc.limitInitial, max_variants_per_round: alloc.perRound }),
      max_iterations: local ? 0 : choice.max_iterations ?? defaults.limits.max_iterations,
      max_backtests: choice.max_backtests ?? limitsMax.max_backtests,
      max_duration_hours: choice.max_duration_hours ?? defaults.limits.max_duration_hours, max_ai_usd: local ? LOCAL_AI_USD : choice.max_ai_usd,
      ...(choice.hybrid && !evoMode ? { optimization_variants_per_parent: choice.optimization_variants_per_parent ?? OPTIMIZATION_DEFAULTS.per_parent,
        max_optimization_variants: optCap } : {}) },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: FORMAL_SEED, note: null,
  };
  if (choice.max_backtests == null) { // WS-A D-2: the server's default for exactly this configuration, else still pending
    const known = facts.allocation && facts.allocation.key === allocationKey(body) ? facts.allocation.value : null;
    if (known) body.limits = { ...body.limits, max_backtests: known.default_max_backtests };
    else pending.push("max_backtests");
  }
  return { body, templates: matching, problems, pending };
}

/** WS-A: the debounced server check of a creation body (POST /research/campaigns/validate, never recorded). A newer body
 * cancels the older check; a busy server is re-checked. ``onResult`` receives every answer with the body it is for
 * (the form keeps the server's facts); ``current`` is true only while the answer is for the body shown. */
export type CampaignCheck = { state: "idle" } | { state: "checking" } | { state: "busy" }
  | { state: "done"; result: CampaignValidation; key: string } | { state: "error"; message: string };
export function useCampaignValidation(probe: CampaignInput | null, opts: { suggest: boolean; onResult: (r: CampaignValidation, probe: CampaignInput) => void }) {
  const t = useT();
  const key = probe ? JSON.stringify(probe) : "";
  const [check, setCheck] = useState<CampaignCheck>({ state: "idle" });
  useEffect(() => {
    if (!probe) { setCheck({ state: "idle" }); return; }
    const controller = new AbortController();
    let retry: number | undefined;
    const run = () => {
      researchApi.validateCampaign(probe, { signal: controller.signal, suggest: opts.suggest }).then((result) => {
        if (controller.signal.aborted) return;
        if (result.busy) { setCheck({ state: "busy" }); retry = window.setTimeout(run, 2000); return; }
        opts.onResult(result, probe);
        setCheck({ state: "done", result, key });
      }, (e: unknown) => { if (!controller.signal.aborted) setCheck({ state: "error", message: errorText(e, t) }); });
    };
    setCheck({ state: "checking" });
    const timer = window.setTimeout(run, 300);
    return () => { controller.abort(); window.clearTimeout(timer); window.clearTimeout(retry); };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  const current = check.state === "done" && check.key === key;
  // an answer for an earlier body is never shown as the verdict of this one: it is being checked again
  const shown: CampaignCheck = check.state === "done" && !current ? { state: "checking" } : check;
  return { check: shown, current, result: current && check.state === "done" ? check.result : null };
}

/** WS-A D-2: why the Python room at the first opportunity is what it is (``python_room_limited_by``). */
export const PYTHON_LIMIT_LABEL: Record<string, string> = {
  optimization_cap: "limited by the campaign's maximum optimization variants",
  versions: "limited by the versions left after the AI reserve",
  backtests: "limited by the backtests left after the AI reserve",
};

/** WS-A D-2: the backend-authoritative allocation of a configuration (validate) or a campaign (summary). */
/** F21: the mode label of the server's effective allocation (``ea.mode`` follows generation.research_mode). */
export const ALLOCATION_MODE_LABEL: Record<EffectiveAllocation["mode"], string> = {
  local: "Local Algorithmic Research", hybrid_evolution: "Hybrid Evolution",
  hybrid: "Hybrid (AI structure + Python parameter exploration)", ai_only: "AI only",
};

/** MI-W6: the server's allocation of exactly the body sent (``POST /research/campaigns/validate`` ``capacity`` =
 * campaigns.allocation with the generation), in words: the ONE source the wizard and the advanced form show. */
export function serverAllocationText(cap: NonNullable<CampaignValidation["capacity"]>, local: boolean, t: Tr): string {
  if (local) return t("{finalists} evolution finalists · {unallocated} unallocated · {total} versions at most (no AI versions: local research makes no AI request)",
    { finalists: cap.finalists ?? 0, unallocated: cap.unallocated ?? 0, total: cap.total });
  return `${cap.initial} ${t("initial")} · ${cap.reserved_for_improvement} ${t("reserved for improvement")} · ${cap.rounds} ${t("improvement rounds")} · ${cap.per_round} ${t("per round")}`
    + (cap.python_exploration != null ? ` · ${cap.python_exploration} ${t("for Python exploration")}` : "")
    + (cap.finalists != null ? ` · ${t("{n} evolution finalists", { n: cap.finalists })}` : "")
    + ` · ${t("{n} versions at most", { n: cap.total })}`;
}

/** WS-A D-2 / MI-W3: the backtest counts are capacity ("at most": every allocated version runs its full plan); the
 * planned and executed counts of a campaign (``executed``: summary.progress) are shown apart from them. */
export function EffectiveAllocationPanel({ ea, local: localProp = false, executed }: { ea: EffectiveAllocation; local?: boolean;
  executed?: { planned: number; done: number } }) {
  const t = useT();
  const local = localProp || ea.mode === "local";
  const hybrid = ea.python_exploration ?? ea.mode === "hybrid";
  return (
    <div className="rounded border border-line p-3 text-xs" data-testid="effective-allocation">
      <p className="mb-2 font-medium"><T>Effective allocation (server)</T></p>
      <KeyValue items={[
        [t("Research mode"), t(ALLOCATION_MODE_LABEL[ea.mode] ?? ea.mode)],
        ...(ea.uses_ai === undefined ? [] : [[t("External AI budget"), !ea.uses_ai ? t("none (local algorithmic research makes no AI request)")
          : `${ea.max_ai_usd ?? DASH} USD`] as [string, string]]),
        // local research makes no AI request: no initial / improvement AI versions, the evolution's finalists take the slots
        ...(local ? [[t("Evolution finalists"), ea.finalist_versions ?? DASH] as [string, string | number]] : [
          [t("Initial AI versions"), ea.initial_versions] as [string, string | number],
          [t("AI improvement versions"), `${ea.ai_improvement_versions} (${ea.ai_rounds} ${t("improvement rounds")} × ${ea.ai_versions_per_round})`] as [string, string | number]]),
        ...(hybrid ? [[t("Python variants at the first opportunity"), `${ea.python_variants_first_opportunity}`
          + (ea.python_room_limited_by ? ` · ${t(PYTHON_LIMIT_LABEL[ea.python_room_limited_by] ?? ea.python_room_limited_by)}` : "")] as [string, string]] : []),
        [t("Backtests per version"), `${ea.backtests_per_version} (${ea.development_backtests_per_version} ${t("development")}${ea.robustness_enabled ? ` × 2 ${t("with robustness")}` : ""})`],
        [t("Development backtests (at most)"), ea.development_backtests],
        [t("Robustness backtests (at most)"), ea.robustness_backtests],
        ...(local ? [] : [[t("Backtests reserved for the AI rounds"), ea.reserved_backtests] as [string, number]]),
        ...(executed ? [[t("Backtests planned / executed"), `${executed.planned} / ${executed.done} · ${t("only registered versions run: fewer than the allocation when fewer finalists pass the selection rule")}`] as [string, string]] : []),
        [t("Maximum backtests"), `${ea.max_backtests ?? DASH} · ${t("minimum")} ${ea.min_max_backtests} · ${t("default")} ${ea.default_max_backtests}`],
      ]} />
    </div>
  );
}

const RELATION_LABEL: Record<string, string> = {
  default: "the default profile", financing_derivative: "the default profile with a documented financing (swap)", other: "another registered profile",
};

/** WS-A D-1: the server's style-aware evaluation resolution: the profile, its scenarios, why, the financing assumptions
 * and the limitations; a refusal names what every registered profile lacks. Shown, never substituted silently. */
export function EvaluationResolutionPanel({ res, profileName }: { res: EvaluationResolution; profileName: (key: string) => string }) {
  const t = useT();
  const st = useServerText();
  if (res.status !== "resolved" || !res.development) {
    return (
      <div data-testid="evaluation-resolution">
        <Notice tone="bad" title={t("No registered cost profile can evaluate this style")}>
          <p>{st(res.reason)}</p>
          {res.candidates.length > 0 && (
            <ul className="mt-1 list-disc pl-4">{res.candidates.map((c) => <li key={c.profile}>{`${profileName(c.profile)}: ${c.missing.join("; ") || t("satisfies")}`}</li>)}</ul>
          )}
        </Notice>
      </div>
    );
  }
  const dev = res.development;
  const relation = res.candidates.find((c) => c.profile === dev.cost_profile)?.relation;
  const f = res.financing;
  return (
    <div className="rounded border border-line p-3 text-xs" data-testid="evaluation-resolution">
      <p className="mb-2 font-medium">{res.style ? t("Evaluation resolved for the {style} style", { style: res.style }) : t("Evaluation (no style: the default)")}</p>
      <KeyValue items={[
        [t("Cost profile"), `${profileName(dev.cost_profile)}${relation ? ` · ${t(RELATION_LABEL[relation] ?? relation)}` : ""}`],
        [t("Scenarios"), `${dev.gating_scenario} + ${dev.stress_scenarios.join(", ")}`],
        [t("Why"), st(res.reason)],
        ...(f ? [[t("Financing (swap)"), f.swap_modelled
          ? `${t("modelled")} · ${f.swap_basis ?? DASH} · ${f.swap_application ? t(f.swap_application.replace(/_/g, " ")) : DASH} · ${t("historical rates")}: ${t(f.swap_historical_rates ?? "unavailable")}`
            + ((f.swap_stress_scenarios ?? []).length ? ` · ${t("stress")}: ${(f.swap_stress_scenarios ?? []).join(", ")}` : "")
          : t("not modelled")] as [string, string]] : []),
      ]} />
      {res.limitations.length > 0 && (
        <ul className="mt-2 space-y-0.5">{res.limitations.map((l, i) => <li key={i} className="text-amber-500">{`${t("Limitation")} (${l.cost_profile}): ${st(l.detail)}`}</li>)}</ul>
      )}
      {res.problems.length > 0 && <ul className="mt-2 list-disc pl-4 text-rose-500">{res.problems.map((p) => <li key={p}>{st(p)}</li>)}</ul>}
    </div>
  );
}

/** WS-A D-2: the server refused a hybrid configuration that cannot run its workflow: the coded reason and the minimum. */
export function HybridBacktestsNotice({ result, onUseMinimum }: { result: CampaignValidation; onUseMinimum?: (n: number) => void }) {
  const t = useT();
  const st = useServerText();
  const problem = result.problems.find((p) => p.error === "hybrid_backtests_insufficient");
  if (!problem) return null;
  const ea = result.effective_allocation;
  return (
    <div data-testid="hybrid-backtests-insufficient">
      <Notice tone="bad" title={t("The hybrid workflow cannot run with these backtests")}>
        <p>{st(problem.message)}</p>
        {ea && (
          <div className="mt-1 flex flex-wrap items-center gap-2">
            <span>{t("Minimum maximum backtests: {n}", { n: ea.min_max_backtests })}</span>
            {onUseMinimum && <Button onClick={() => onUseMinimum(ea.min_max_backtests)}>{t("Use {n} backtests", { n: ea.min_max_backtests })}</Button>}
          </div>
        )}
      </Notice>
    </div>
  );
}

/** WS-A: the values still waiting for the server, in words (creation stays blocked until they arrive). */
export const PENDING_TEXT: Record<PendingFact, string> = {
  style_resolution: "waiting for the server's evaluation resolution of the style",
  max_backtests: "waiting for the server's default maximum backtests",
};

/** v03.9.9 (H6): the two Python exploration limits (advanced; server-validated, never extra capacity). */
function OptimizationFields({ perParent, perCampaign, onChange }: { perParent: number; perCampaign: number;
  onChange: (perParent: number, perCampaign: number) => void }) {
  return (
    <>
      <label><T>Optimization variants per parent</T><input type="number" min={1} max={OPTIMIZATION_DEFAULTS.per_parent_max} className={FIELD} value={perParent}
        onChange={(e) => onChange(Number(e.target.value), perCampaign)} /></label>
      <label><T>Maximum optimization variants (campaign)</T><input type="number" min={1} max={OPTIMIZATION_DEFAULTS.campaign_max} className={FIELD} value={perCampaign}
        onChange={(e) => onChange(perParent, Number(e.target.value))} /></label>
    </>
  );
}

/** The advanced AI-generation form with the server's check (WS-A: the style-aware evaluation, the effective allocation
 * and its default maximum backtests); creation waits for every value the server must give. */
function GenerationCreate({ choice, setChoice, view, inputs, onCreate }: {
  choice: GenerationChoice; setChoice: (c: GenerationChoice) => void; view: CampaignsView; inputs: ResearchInputs | undefined;
  onCreate: (body: CampaignInput) => void;
}) {
  const t = useT();
  const st = useServerText();
  const [facts, setFacts] = useState<ServerFacts>(NO_SERVER_FACTS);
  const resolved = resolveGeneration(choice, view.defaults, view.generation.templates ?? [], view.generation.models ?? [], view.limits_max, facts);
  // checked once a name is typed: the list page never posts a check for every viewer that opens it
  const probe = resolved.body && choice.name.trim() ? resolved.body : null;
  const { check, result } = useCampaignValidation(probe, { suggest: false, onResult: (r, p) => setFacts((f) => learnFacts(f, r, p)) });
  const blocked = result?.valid === false;
  return (
    <>
      <GenerationForm choice={choice} setChoice={setChoice} view={view} inputs={inputs} resolved={resolved} facts={facts} result={result} />
      <div className="space-y-1 text-xs" data-testid="advanced-check">
        {check.state === "checking" && <Badge tone="neutral">{t("Checking…")}</Badge>}
        {check.state === "error" && <span className="text-rose-500">{`${t("Check failed")}: ${check.message}`}</span>}
        {result && (result.valid ? <Badge tone="ok">{t("Valid: the server would accept this campaign")}</Badge>
          : result.valid === false && <span className="text-rose-500">{result.problems.map((p) => st(p.message)).join("; ")}</span>)}
        {resolved.pending.length > 0 && probe && <p className="text-ink-3">{resolved.pending.map((x) => t(PENDING_TEXT[x])).join(" · ")}</p>}
      </div>
      <Button tone="primary" onClick={() => resolved.body && onCreate(resolved.body)}
        disabled={!resolved.body || !choice.name.trim() || resolved.pending.length > 0 || blocked}><T>Create campaign</T></Button>
    </>
  );
}

function GenerationForm({ choice, setChoice, view, inputs, resolved, facts, result }: {
  choice: GenerationChoice; setChoice: (c: GenerationChoice) => void; view: CampaignsView; inputs: ResearchInputs | undefined;
  resolved: ReturnType<typeof resolveGeneration>; facts: ServerFacts; result: CampaignValidation | null;
}) {
  const t = useT();
  const models = view.generation.models ?? [];
  const templates = view.generation.templates ?? [];
  const instruments = [...new Set(templates.map((x) => x.instrument ?? "XAUUSD"))];
  const timeframes = [...new Set(templates.filter((x) => (x.instrument ?? "XAUUSD") === choice.instrument).map((x) => x.timeframe))];
  const model = models.find((m) => m.id === choice.model);
  const set = (next: Partial<GenerationChoice>) => setChoice({ ...choice, ...next });
  const { dsLabel, profileName } = useStoreInputs(inputs, resolved.body?.development.cost_profile ?? "");
  const [pv, setPv] = useState<LabPreview | null>(null);
  const [pvError, setPvError] = useState<string | null>(null);
  const tpl = resolved.templates[0];
  const limit = outputLimit(model, choice.effort);
  const previewKey = tpl && model ? `${tpl.template}|${model.id}|${choice.effort ?? ""}|${choice.max_generated}|${limit}` : "";
  useEffect(() => {
    if (!previewKey || !tpl || !model) { setPv(null); return; }
    let live = true;
    setPvError(null);
    aiConfig.labPreview({ name: `preview-${Date.now()}`, template_version_id: tpl.template, server: tpl.server,
      research_snapshot_sha256: tpl.snapshot, model: model.id, effort: choice.effort ?? model.default_effort, objective: null,
      cost_profile: "standard", max_candidates: Math.max(1, Math.min(10, choice.max_generated)), max_calls: 1,
      // the worst case of one call at the campaign's output budget (the server checks it again before any call)
      max_usd: 8, max_output_tokens: limit, override_reason: "campaign configuration preview (no call)" })
      .then((r) => { if (live) setPv(r); }, (e: unknown) => { if (live) { setPv(null); setPvError(errorText(e, t)); } });
    return () => { live = false; };
  }, [previewKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const b = resolved.body;
  const calls = b ? resolved.templates.length + b.limits.max_iterations : 0;
  const styleRes = resolutionFor(facts, choice.style);
  return (
    <div className="space-y-3">
      <div className="grid gap-3 md:grid-cols-2">
        <label className="text-xs text-ink-3"><T>Campaign name</T><input className={FIELD} value={choice.name} onChange={(e) => set({ name: e.target.value })} /></label>
        <label className="text-xs text-ink-3"><T>Instrument</T>
          <select className={FIELD} value={choice.instrument} onChange={(e) => set({ instrument: e.target.value })}>
            {(instruments.length ? instruments : ["XAUUSD"]).map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3"><T>Timeframe</T>
          <select className={FIELD} value={choice.timeframe} onChange={(e) => set({ timeframe: e.target.value })}>
            {!timeframes.length && <option value="">{t("none available")}</option>}
            {timeframes.map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3"><T>AI model</T>
          <select className={FIELD} value={choice.model} onChange={(e) => set({ model: e.target.value, effort: null })}>
            {models.map((m) => <option key={m.id} value={m.id}>{`${m.display_name} · ${m.input_per_mtok} / ${m.output_per_mtok} USD ${t("per million tokens")}`}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3"><T>Research mode</T>
          <select className={FIELD} value={choice.hybrid ? "hybrid" : "ai"} onChange={(e) => set({ hybrid: e.target.value === "hybrid" })}>
            <option value="ai">{t("AI only")}</option>
            <option value="hybrid">{t("Hybrid (AI structure + Python parameter exploration)")}</option>
          </select>
        </label>
        <label className="text-xs text-ink-3 md:col-span-2"><T>Research objective</T>
          <textarea className={FIELD} rows={2} value={choice.objective} onChange={(e) => set({ objective: e.target.value })} />
        </label>
        <label className="text-xs text-ink-3"><T>Initial strategies</T>
          <input type="number" min={1} max={choice.max_generated} className={FIELD}
            value={choice.initial_generated ?? allocationOf(choice, choice.max_iterations ?? view.defaults?.limits.max_iterations ?? 0).initial}
            onChange={(e) => set({ initial_generated: Number(e.target.value) })} />
        </label>
        <label className="text-xs text-ink-3"><T>Maximum strategy versions</T>
          <input type="number" min={1} max={view.limits_max.max_generated} className={FIELD} value={choice.max_generated} onChange={(e) => set({ max_generated: Number(e.target.value) })} />
        </label>
        <label className="text-xs text-ink-3"><T>Maximum AI budget (USD)</T>
          <input type="number" min={0.5} max={view.limits_max.max_ai_usd} step="0.5" className={FIELD} value={choice.max_ai_usd} onChange={(e) => set({ max_ai_usd: Number(e.target.value) })} />
        </label>
      </div>
      {resolved.problems.length > 0 ? (
        <Notice tone="warn" title={t("No eligible configuration")}>
          <ul className="list-disc pl-4">{resolved.problems.map((x) => <li key={x}>{t(x)}</li>)}</ul>
        </Notice>
      ) : b && (
        <div className="rounded border border-line p-3 text-xs" aria-label={t("Resolved configuration")}>
          <p className="mb-2 font-medium"><T>Resolved configuration</T></p>
          <KeyValue items={[
            [t("Strategy families (generator-ready templates)"), resolved.templates.map((x) => `${x.strategy_id} · ${x.timeframe} · ${x.server}`).join(", ")],
            [t("Development dataset (screen)"), dsLabel(b.development.dataset)],
            [t("Robustness dataset (second D source)"), b.robustness.enabled ? dsLabel(b.robustness.dataset) : t("none")],
            [t("Cost profile"), `${profileName(b.development.cost_profile)} · ${b.development.gating_scenario} + ${b.development.stress_scenarios.join(", ")}`],
            [t("Effort"), choice.effort ?? `${t("model default")} (${model?.default_effort ?? DASH})`],
            [t("Limits"), `${b.limits.max_generated} ${t("versions")} · ${b.limits.max_iterations} ${t("improvement rounds")} · ${b.limits.max_backtests} ${t("backtests")} · ${b.limits.max_duration_hours} h · ${b.limits.max_ai_usd} USD`],
            // MI-W6: the server's allocation of exactly this body once it answered (the wizard shows the same), else the body's limits
            [t("Allocation"), result?.capacity ? serverAllocationText(result.capacity, false, t)
              : `${b.limits.initial_generated ?? b.limits.max_generated} ${t("initial")} · ${b.limits.max_generated - (b.limits.initial_generated ?? b.limits.max_generated)} ${t("reserved for improvement")} · ${b.limits.max_variants_per_round ?? 10} ${t("per round")}`],
            ...(choice.hybrid ? [[t("Python exploration"), `${hybridCapacity(b.limits.max_generated, b.limits.initial_generated ?? 0, b.limits.max_iterations, b.limits.max_variants_per_round ?? 10, b.limits.max_optimization_variants ?? OPTIMIZATION_DEFAULTS.campaign)} ${t("versions at most")} · ${b.limits.optimization_variants_per_parent} ${t("per parent")} · ${t("no API cost; AI only when exploration cannot continue")}`] as [string, string]] : []),
            [t("Output limit per call"), `${limit.toLocaleString("en-US")} ${t("tokens (thinking included)")}`],
            [t("Cost preview"), pv ? `${t("Worst case per call")}: ${formatNumber(pv.cost.first_call_worst_case_usd, 4)} USD · ${t("at most {n} calls", { n: String(calls) })} · ${t("hard budget")}: ${b.limits.max_ai_usd} USD` : (pvError ?? t("calculating…"))],
          ]} />
          <p className="mt-2 text-ink-3"><T>The budget is a hard limit: every call is reserved before it is sent and refused above the remaining budget. Improvement calls can cost more than the first call.</T></p>
          {pv && pv.cost.first_call_worst_case_usd > b.limits.max_ai_usd && (
            <p role="status" className="mt-1 text-rose-500">{t("The AI budget is below the worst case of one call: raise it to at least {usd} USD or choose a lower effort.", { usd: formatNumber(pv.cost.first_call_worst_case_usd, 2) })}</p>
          )}
          <div className="mt-2 space-y-2">
            {choice.style && styleRes && !choice.evaluation && <EvaluationResolutionPanel res={styleRes} profileName={profileName} />}
            {result?.effective_allocation && <EffectiveAllocationPanel ea={result.effective_allocation} />}
            {result && <HybridBacktestsNotice result={result} onUseMinimum={(n) => set({ max_backtests: n })} />}
          </div>
        </div>
      )}
      <details className="rounded border border-line p-3 text-xs text-ink-3">
        <summary className="cursor-pointer"><T>Advanced Configuration</T></summary>
        <div className="mt-3 grid gap-3 md:grid-cols-2">
          <label><T>Effort</T>
            <select className={FIELD} value={choice.effort ?? ""} onChange={(e) => set({ effort: e.target.value || null })}>
              <option value="">{t("model default")}{model?.default_effort ? ` (${model.default_effort})` : ""}</option>
              {(model?.effort_levels ?? []).map((x) => <option key={x} value={x}>{x}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-2 md:col-span-2"><input type="checkbox" checked={Boolean(choice.retry_on_truncation)} onChange={(e) => set({ retry_on_truncation: e.target.checked })} />
            <T>One retry with twice the output limit if an answer is cut off (within the budget)</T></label>
          <label><T>Maximum improvement iterations</T><input type="number" min={0} max={view.limits_max.max_iterations} className={FIELD} value={b?.limits.max_iterations ?? choice.max_iterations ?? 0} onChange={(e) => set({ max_iterations: Number(e.target.value) })} /></label>
          <label><T>Maximum new variants per improvement round</T><input type="number" min={1} max={10} className={FIELD} value={b?.limits.max_variants_per_round ?? choice.max_variants_per_round ?? 1} onChange={(e) => set({ max_variants_per_round: Number(e.target.value) })} /></label>
          <div>
            <label><T>Maximum backtests</T><input type="number" min={1} max={view.limits_max.max_backtests} className={FIELD} value={b?.limits.max_backtests ?? choice.max_backtests ?? 1} onChange={(e) => set({ max_backtests: Number(e.target.value) })} /></label>
            {choice.max_backtests != null && (
              <button type="button" className="mt-1 underline" onClick={() => set({ max_backtests: null })}>{t("Use the server default")}</button>
            )}
          </div>
          <label><T>Maximum duration (hours)</T><input type="number" min={1} max={view.limits_max.max_duration_hours} className={FIELD} value={b?.limits.max_duration_hours ?? choice.max_duration_hours ?? 72} onChange={(e) => set({ max_duration_hours: Number(e.target.value) })} /></label>
          {choice.hybrid && <OptimizationFields perParent={choice.optimization_variants_per_parent ?? OPTIMIZATION_DEFAULTS.per_parent}
            perCampaign={choice.max_optimization_variants ?? OPTIMIZATION_DEFAULTS.campaign}
            onChange={(perParent, perCampaign) => set({ optimization_variants_per_parent: perParent, max_optimization_variants: perCampaign })} />}
          {b && <EvaluationInputs value={choice.evaluation ?? { development: b.development, robustness: b.robustness }} onChange={(v) => set({ evaluation: v })} inputs={inputs} />}
          <StyleSelect styles={view.styles} value={choice.style} onChange={(v) => set({ style: v })} />
          <AcknowledgeUnavailable checked={Boolean(choice.acknowledge_unavailable)} onChange={(v) => set({ acknowledge_unavailable: v })} />
        </div>
      </details>
    </div>
  );
}

const CATEGORY_ORDER: Array<{ key: string; label: string; open: boolean }> = [
  { key: "template", label: "Templates", open: true }, { key: "hypothesis", label: "Research hypotheses", open: true },
  { key: "variant", label: "Variants", open: true }, { key: "generated", label: "Generated strategies", open: true },
  { key: "failed", label: "Failed candidates", open: false }, { key: "archived", label: "Archived strategies", open: false },
];

/** Existing-strategy evaluation (separate from AI generation): the registered versions grouped by their recorded organisation. */
function ExistingForm({ form, setForm, inputs, preset, limitsMax }: {
  form: CampaignInput; setForm: (f: CampaignInput) => void; inputs: ResearchInputs | undefined; preset: CampaignInput | null;
  limitsMax: CampaignInput["limits"];
}) {
  const t = useT();
  const set = <K extends keyof CampaignInput>(key: K, value: CampaignInput[K]) => setForm({ ...form, [key]: value });
  const toggleStrategy = (sha: string) => set("strategies", form.strategies.includes(sha) ? form.strategies.filter((s) => s !== sha) : [...form.strategies, sha]);
  const limit = (key: keyof CampaignInput["limits"]) => (e: ChangeEvent<HTMLInputElement>) => set("limits", { ...form.limits, [key]: Number(e.target.value) });
  const all = inputs?.strategies ?? [];
  const groupOf = (s: (typeof all)[number]) =>
    s.category === "archived" ? "archived" : s.failed ? "failed" : s.category && s.category !== "unregistered" ? s.category : "hypothesis";
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {preset && <div className="md:col-span-2"><Button onClick={() => setForm({ ...preset, mode: "existing" })}><T>Use the prepared B3 wave 1 campaign</T></Button></div>}
      <label className="text-xs text-ink-3"><T>Campaign name</T><input className={FIELD} value={form.name} onChange={(e) => set("name", e.target.value)} /></label>
      <div className="md:col-span-2 space-y-1 text-xs text-ink-3"><T>Strategies</T>
        {CATEGORY_ORDER.map((g) => {
          const items = all.filter((s) => groupOf(s) === g.key);
          if (!items.length) return null;
          return (
            <details key={g.key} open={g.open || items.some((s) => form.strategies.includes(s.sha256))} className="rounded border border-line p-2">
              <summary className="cursor-pointer">{`${t(g.label)} (${items.length})`}</summary>
              <div className="mt-1 grid max-h-48 gap-1 overflow-y-auto md:grid-cols-2">
                {items.map((s) => (
                  <label key={s.sha256} className="flex items-center gap-2">
                    <input type="checkbox" checked={form.strategies.includes(s.sha256)} onChange={() => toggleStrategy(s.sha256)} />
                    {`${s.strategy_id ?? short(s.sha256)} · v${s.version ?? s.label ?? ""} · ${s.timeframe ?? ""}`}
                  </label>
                ))}
              </div>
            </details>
          );
        })}
      </div>
      <EvaluationInputs value={form} onChange={(v) => setForm({ ...form, ...v, robustness: { ...v.robustness, ...(form.robustness.acknowledge_unavailable ? { acknowledge_unavailable: true } : {}) } })} inputs={inputs} />
      <AcknowledgeUnavailable checked={Boolean(form.robustness.acknowledge_unavailable)}
        onChange={(v) => setForm({ ...form, robustness: v ? { ...form.robustness, acknowledge_unavailable: true } : { enabled: form.robustness.enabled, dataset: form.robustness.dataset } })} />
      <label className="text-xs text-ink-3"><T>Maximum backtests</T><input type="number" min={1} max={limitsMax.max_backtests} className={FIELD} value={form.limits.max_backtests} onChange={limit("max_backtests")} /></label>
      <label className="text-xs text-ink-3"><T>Maximum duration (hours)</T><input type="number" min={1} max={limitsMax.max_duration_hours} className={FIELD} value={form.limits.max_duration_hours} onChange={limit("max_duration_hours")} /></label>
    </div>
  );
}

/** WS-A D-3: why a version cannot start a continuation, in words (the evolution class of the first round). */
export function parentRefusal(kind: string | null, t: (s: string) => string): string {
  if (kind === "ineligible") return t("sample below the parent requirement");
  if (kind === "elite_exhausted" || kind === "pareto_exhausted") return t("attempts exhausted");
  if (kind === "improved_already") return t("already improved");
  if (kind === "inferior_variant") return t("an inferior variant (did not beat its parent)");
  return t(PARENT_KIND[kind ?? ""] ?? kind ?? "not selectable");
}

/** The parent a continuation starts with: by merit when the first round can select one, else the first eligible version. */
export function initialParent(parents: ContinuationParents | undefined): string | null {
  if (!parents?.continuable || parents.merit?.eligible) return null;
  return parents.versions.find((v) => v.eligible)?.version ?? null;
}

/** v03.9.6: a linked continuation of a finished campaign (draft; reauth). The earlier campaign is never changed.
 * WS-A D-3 / D-4: the parents come from the server's eligibility (continuation-parents): an ineligible version is
 * disabled with its reason, "by merit" only when the first round could select a parent; the style is the parent
 * campaign's (sent equal, or omitted without one); nothing continuable = no submission. */
function ContinueResearch({ c, ask, name }: { c: CampaignSummary; ask: Ask; name: (v: string) => string }) {
  const t = useT();
  const st = useServerText();
  const view = useQuery({ queryKey: ["research-campaigns"], queryFn: api.researchCampaigns, staleTime: 60_000 });
  const parents = useQuery({ queryKey: ["research-continuation-parents", c.key], queryFn: () => api.researchContinuationParents(c.key), staleTime: 30_000 });
  const models = view.data?.generation.models ?? [];
  const ceiling = c.budget?.ceiling_usd ?? view.data?.limits_max.max_ai_usd ?? 8;
  const style = c.generation?.style ?? null; // D-4: locked to the parent campaign's style
  const [f, setF] = useState<CampaignContinuationInput>({ parent: null, model: c.generation?.model ?? "", effort: c.generation?.effort ?? null,
    max_ai_usd: Math.min(ceiling, c.limits.max_ai_usd), max_generated: 3, max_iterations: 3, max_variants_per_round: 1, retry_on_truncation: false });
  const [parentTouched, setParentTouched] = useState(false);
  const set = (next: Partial<CampaignContinuationInput>) => setF({ ...f, ...next });
  const p = parents.data;
  const parent = parentTouched ? f.parent : initialParent(p);
  const model = models.find((m) => m.id === f.model);
  const limit = outputLimit(model, f.effort);
  const floor = model ? (limit * model.output_per_mtok) / 1_000_000 : null;
  const cap = roundCapacity(f.max_iterations, f.max_generated, f.max_variants_per_round);
  const tooManyRounds = f.max_iterations > f.max_generated;
  const pythonRoom = f.hybrid ? hybridCapacity(f.max_generated, 0, f.max_iterations, f.max_variants_per_round, f.max_optimization_variants ?? OPTIMIZATION_DEFAULTS.campaign) : null;
  const meritOk = p?.merit?.eligible === true;
  const eligible = (p?.versions ?? []).filter((v) => v.eligible);
  const chosenOk = parent === null ? meritOk : eligible.some((v) => v.version === parent);
  // why nothing can be submitted (null: it can)
  const why = parents.isPending ? t("Loading the eligible parents…")
    : parents.isError ? `${t("The eligible parents could not be loaded")}: ${errorText(parents.error, t)}`
    : !p?.continuable ? `${t("This campaign cannot be continued")}: ${p?.refusal ? st(p.refusal.message) : DASH}`
    : !meritOk && eligible.length === 0 ? t("Nothing is continuable: no evaluated version may start a continuation and none can be selected by merit. Start a new campaign instead.")
    : !chosenOk ? t("The chosen parent cannot start a continuation.")
    : !f.hybrid && p?.ai_only_refusal ? `${t("An AI-only continuation is not possible; choose Hybrid")}: ${st(p.ai_only_refusal.message)}` : null;
  const send = (): CampaignContinuationInput => {
    const base = { ...f, parent, ...(style ? { style } : {}) };
    return f.hybrid ? { ...base, optimization_variants_per_parent: f.optimization_variants_per_parent ?? OPTIMIZATION_DEFAULTS.per_parent,
      max_optimization_variants: f.max_optimization_variants ?? OPTIMIZATION_DEFAULTS.campaign }
      : (({ hybrid: _h, optimization_variants_per_parent: _p, max_optimization_variants: _m, ...rest }) => rest)(base);
  };
  const go = () => ask({
    title: t("Continue Research"),
    detail: `${t("A linked draft campaign continues")} ${c.key} (${parent ? name(parent) : t("parents chosen by merit")}); ${t("the earlier campaign is never changed and its evidence is reused, never re-run. Nothing runs until you start it.")}`,
    confirmLabel: t("Prepare"), run: (reauth) => researchApi.campaignContinuation(c.key, send(), reauth),
  });
  return (
    <div className="grid gap-3 text-xs text-ink-3 md:grid-cols-2">
      <p data-testid="continuation-style"><b>{t("Research style")}</b>: {style ? `${style} · ${t("locked to the parent campaign's style")}` : t("none (as the parent campaign)")}</p>
      <label><T>Starting parent</T>
        <select className={FIELD} value={parent ?? ""} disabled={!p?.continuable} onChange={(e) => { setParentTouched(true); set({ parent: e.target.value || null }); }}>
          <option value="" disabled={!meritOk}>{`${t("automatic (merit-based)")}${meritOk ? "" : ` (${t("unavailable")})`}`}</option>
          {(p?.versions ?? []).map((v) => <option key={v.version} value={v.version} disabled={!v.eligible}>{`${name(v.version)}${v.eligible ? "" : ` (${parentRefusal(v.kind, t)})`}`}</option>)}
        </select>
      </label>
      {p?.continuable && (
        <div className="md:col-span-2 space-y-1" data-testid="continuation-parents">
          <p>{p.merit?.eligible ? `${t("By merit")}: ${st(p.merit.reason)}` : `${t("By merit unavailable")}: ${p.merit ? st(p.merit.reason) : DASH}`}</p>
          {p.versions.some((v) => !v.eligible) && (
            <ul className="list-disc pl-4">
              {p.versions.filter((v) => !v.eligible).map((v) => (
                <li key={v.version}>{`${name(v.version)}: ${parentRefusal(v.kind, t)}${v.trades_min != null ? ` · ${v.trades_min} ${t("trades")} (${t("parent sample")} ${p.parent_sample})` : ""}${v.reason ? ` · ${st(v.reason)}` : ""}`}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      <label><T>AI model</T>
        <select className={FIELD} value={f.model} onChange={(e) => set({ model: e.target.value, effort: null })}>
          {models.map((m) => <option key={m.id} value={m.id}>{m.display_name}</option>)}
        </select>
      </label>
      <label><T>Effort</T>
        <select className={FIELD} value={f.effort ?? ""} onChange={(e) => set({ effort: e.target.value || null })}>
          <option value="">{t("model default")}{model?.default_effort ? ` (${model.default_effort})` : ""}</option>
          {(model?.effort_levels ?? []).map((x) => <option key={x} value={x}>{x}</option>)}
        </select>
      </label>
      <label><T>Research mode</T>
        <select className={FIELD} value={f.hybrid ? "hybrid" : "ai"} onChange={(e) => set({ hybrid: e.target.value === "hybrid" })}>
          <option value="ai">{t("AI only")}</option>
          <option value="hybrid">{t("Hybrid (AI structure + Python parameter exploration)")}</option>
        </select>
      </label>
      <label><T>Additional AI budget (USD)</T><input type="number" min={0.5} max={ceiling} step="0.5" className={FIELD} value={f.max_ai_usd} onChange={(e) => set({ max_ai_usd: Number(e.target.value) })} /></label>
      <label><T>Maximum new versions</T><input type="number" min={1} max={20} className={FIELD} value={f.max_generated} onChange={(e) => set({ max_generated: Number(e.target.value) })} /></label>
      <label><T>Maximum improvement iterations</T><input type="number" min={1} max={5} className={FIELD} value={f.max_iterations} onChange={(e) => set({ max_iterations: Number(e.target.value) })} /></label>
      <label><T>Maximum new variants per improvement round</T><input type="number" min={1} max={10} className={FIELD} value={f.max_variants_per_round} onChange={(e) => set({ max_variants_per_round: Number(e.target.value) })} /></label>
      <label className="flex items-center gap-2"><input type="checkbox" checked={f.retry_on_truncation} onChange={(e) => set({ retry_on_truncation: e.target.checked })} />
        <T>One retry with twice the output limit if an answer is cut off (within the budget)</T></label>
      <p className="md:col-span-2">{`${t("Effective improvement rounds")}: ${cap.guaranteed} ${t("guaranteed")} · ${t("at most")} ${cap.possible} ${t("possible")} (${t("configured")} ${f.max_iterations})`}</p>
      {f.hybrid && (
        <details className="md:col-span-2 rounded border border-line p-2"><summary className="cursor-pointer"><T>Python exploration limits</T></summary>
          <div className="mt-2 grid gap-3 md:grid-cols-2">
            <OptimizationFields perParent={f.optimization_variants_per_parent ?? OPTIMIZATION_DEFAULTS.per_parent} perCampaign={f.max_optimization_variants ?? OPTIMIZATION_DEFAULTS.campaign}
              onChange={(perParent, perCampaign) => set({ optimization_variants_per_parent: perParent, max_optimization_variants: perCampaign })} />
          </div>
          <p className="mt-1">{`${t("Python exploration")}: ${pythonRoom} ${t("versions at most")} · ${t("versions without a parameter space are first improved by AI (techi-generator/7)")}`}</p>
        </details>
      )}
      {pythonRoom === 0 && <div className="md:col-span-2"><Notice tone="warn" title={t("No room for Python exploration")}>{t("Raise the maximum new versions above the AI rounds' versions.")}</Notice></div>}
      {tooManyRounds && <div className="md:col-span-2"><Notice tone="warn" title={t("Rounds exceed the version reserve")}>{t("Each round creates at least one version: lower the improvement rounds to at most the maximum new versions.")}</Notice></div>}
      <p className="md:col-span-2">{`${t("Output limit per call")}: ${limit.toLocaleString("en-US")} ${t("tokens (thinking included)")}`
        + (floor != null ? ` · ${t("output alone")} ${formatNumber(floor, 2)} USD` : "")
        + ` · ${t("server ceiling")} ${formatNumber(ceiling, 2)} USD`}</p>
      {why && <div className="md:col-span-2" data-testid="continuation-blocked"><Notice tone="warn" title={t("Cannot continue yet")}>{why}</Notice></div>}
      <div className="md:col-span-2"><Button onClick={go} disabled={!!why || !f.model || f.max_ai_usd <= 0 || f.max_ai_usd > ceiling || tooManyRounds || pythonRoom === 0}><T>Continue Research</T></Button></div>
    </div>
  );
}

/** v03.9.7 (D1-D3): the evolution classes and mechanism variations, as shown */
const PARENT_KIND: Record<string, string> = {
  manual: "starting parent", elite: "elite", improved_child: "improved child", elite_retry: "elite (bounded retry)",
  root: "root version", exploration: "exploration (new mechanism)", ineligible: "below the parent sample",
  inferior_variant: "inferior variant", improved_already: "already improved", elite_exhausted: "elite (attempts used)",
  pareto: "Pareto research candidate", pareto_exhausted: "Pareto (rounds used)",
};
const VARIATION: Record<string, string> = {
  root: "root", new_mechanism: "new mechanism", filter_variant: "filter variant", parameter_variant: "parameter variant",
};

/** H9: the dataset capabilities a strategy may need (``resolution.CAPABILITIES``). */
const CAPABILITY: Record<string, string> = { broker_bar_spread: "broker bar spread (MT5 export)" };
const dsShort = (sha: string) => sha.slice(0, 12);

function stageText(t: (s: string) => string, stage: CampaignStage | undefined, none: string): string {
  if (!stage) return t(none);
  if (stage.status === "unavailable" && stage.unavailable) return `${t("unavailable")}: ${t("needs")} ${t(CAPABILITY[stage.unavailable.capability] ?? stage.unavailable.capability)}`;
  return t(stage.status);
}

/** H9: development candidates whose robustness stage the dataset could not run, and the resumption on a compatible
 * registered dataset (the same immutable versions; development evidence reused; no AI). */
export function RobustnessResumption({ c, ask, name }: { c: CampaignSummary; ask: Ask; name: (v: string) => string }) {
  const t = useT();
  const r = c.robustness_resumption!;
  const [dataset, setDataset] = useState<string>(r.datasets[0]?.sha256 ?? "");
  const prepare = () => ask({
    title: t("Prepare robustness campaign"),
    detail: `${t("A linked draft campaign runs only the missing robustness stage of")} ${r.versions.length} ${t("development candidate(s) on the chosen dataset; the substitution is recorded. No strategy is generated, no AI is called and the development backtests are reused, never re-run.")}`,
    confirmLabel: t("Prepare"), run: (reauth) => researchApi.campaignRobustness(c.key, dataset, reauth),
  });
  const missing = r.missing_capabilities.map((m) => t(CAPABILITY[m] ?? m)).join(", ");
  return (
    <Notice tone="warn" title={t("Robustness unavailable: missing dataset capability")}>
      <p>{`${r.versions.map(name).join(", ")}: ${missing ? `${t("the robustness dataset lacks")} ${missing}. ${t("A third-party dataset never supplies a broker spread.")}` : t("the robustness stage produced no evidence.")}`}</p>
      {r.open ? <p className="mt-1">{t("Robustness resumption")}: {r.open}</p>
        : r.datasets.length === 0 ? <p className="mt-1">{t("No compatible registered dataset: a broker MT5 export of an authorized development span is needed.")}</p>
        : (
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <select className={FIELD} aria-label={t("Robustness dataset")} value={dataset} onChange={(e) => setDataset(e.target.value)}>
              {r.datasets.map((d) => <option key={d.sha256} value={d.sha256}>{`${d.source} · ${d.first_utc.slice(0, 10)} – ${d.last_utc.slice(0, 10)} · ${dsShort(d.sha256)}`}</option>)}
            </select>
            <Button onClick={prepare} disabled={!dataset}><T>Prepare robustness campaign</T></Button>
          </div>
        )}
    </Notice>
  );
}

/** The campaign phase, derived only from fields the server already returns. */
export type CampaignPhase = "generation" | "python" | "backtesting" | "robustness" | "evaluating" | "completed";
export const PHASES: CampaignPhase[] = ["generation", "python", "backtesting", "robustness", "evaluating", "completed"];
const PHASE_LABEL: Record<CampaignPhase, string> = { generation: "AI generation", python: "Python exploration", backtesting: "Backtesting", robustness: "Robustness", evaluating: "Evaluating", completed: "Completed" };
export function campaignPhase(c: CampaignSummary): CampaignPhase | null {
  if (["completed", "stopped_limit"].includes(c.status)) return "completed";
  if (c.status !== "running") return null;
  if ((c.ai ?? []).some((r) => r.status === "pending" || r.status === "running")) return "generation";
  const evals = Object.values(c.evaluations);
  const open = (j: string) => j === "queued" || j === "leased" || j === "running";
  if (evals.some((e) => (e.stages.robustness?.runs ?? []).some((r) => open(r.job_state)))) return "robustness";
  const pending = (c.progress.by_state.queued ?? 0) + (c.progress.by_state.leased ?? 0) > 0;
  if (pending && c.optimization?.mode === "hybrid"
    && c.generated.some((g) => g.origin === "python_optimizer" && !c.evaluations[g.version]?.stages.development?.runs.some((r) => !open(r.job_state)))) return "python";
  return pending ? "backtesting" : "evaluating";
}

/** MI-W1: Local research has no AI budget (the server's ``budget.applicable`` false; an older server: the research mode). */
export const noAiBudget = (c: Pick<CampaignSummary, "budget" | "generation">): boolean =>
  c.budget?.applicable === false || c.generation?.research_mode === "local";

/** MI-W7: "completed" is the technical run only; the financial qualification is a separate statement. */
export function completionNote(c: Pick<CampaignSummary, "outcome_view" | "outcome">): string {
  const v = c.outcome_view;
  if (!v) return "technical completion; financial qualification: not yet recorded";
  if (v.evaluation !== "complete") return "technical run incomplete; financial qualification: no conclusion";
  const n = c.outcome?.candidates.length ?? 0;
  return n > 0 ? "technical run complete; financially qualified candidates: exploratory, not independently validated"
    : "technical run complete; financially qualified: none";
}

/** Phase, backtest progress, actual AI cost against the budget, and the candidates so far. */
export function CampaignProgressHeader({ c }: { c: CampaignSummary }) {
  const t = useT();
  const phase = campaignPhase(c);
  const spent = c.budget?.spent_usd ?? (c.ai ?? []).reduce((sum, r) => sum + (r.cost_usd ?? 0), 0);
  const done = (c.progress.by_state.succeeded ?? 0) + (c.progress.by_state.failed ?? 0);
  const out = c.outcome;
  const opt = c.optimization;
  return (
    <div className="space-y-2" data-testid="campaign-progress">
      <div className="flex flex-wrap items-center gap-1 text-xs">
        {phase ? PHASES.map((p) => <Badge key={p} tone={p === phase ? (p === "completed" ? "ok" : "info") : "neutral"}>{t(PHASE_LABEL[p])}</Badge>)
          : <Badge tone="warn">{t(c.status)}</Badge>}
        {phase === "completed" && <span className="text-ink-3" data-testid="completion-note">{t(completionNote(c))}</span>}
      </div>
      <KpiRow>
        <KpiTile label="Backtests done" value={`${done} / ${c.progress.planned}`} />
        {noAiBudget(c) ? <KpiTile label="AI cost / budget (USD)" value={t("not applicable")} hint={t("local research makes no AI request (0 USD)")} />
        : <KpiTile label="AI cost / budget (USD)" value={`${formatNumber(spent, 4)} / ${formatNumber(c.limits.max_ai_usd, 2)}`}
          hint={c.budget ? `${t("AI budget left")}: ${formatNumber(c.budget.remaining_usd, 2)}`
            + (c.budget.unconfirmed_usd ? ` · ${formatNumber(c.budget.unconfirmed_usd, 4)} ${t("USD reserved, billing unconfirmed")}` : "") : undefined} />}
        <KpiTile label="Python exploration" value={opt && opt.mode === "hybrid" ? `${opt.versions.python} ${t("versions")}` : DASH} hint={opt && opt.mode === "hybrid" ? `0 USD ${t("API cost")}` : undefined} />
        <KpiTile label="Candidates" value={out ? out.candidates.length : DASH} hint={out ? `${out.rejected.length} ${t("rejected")} · ${out.incomplete.length} ${t("incomplete")}` : undefined} />
      </KpiRow>
    </div>
  );
}

/** Workstream 3: the automatic lifecycle of one campaign (opt-in, the linked steps, the next step, automatic events). */
export function CampaignLifecycle({ view }: { view: CampaignLifecycleView }) {
  const t = useT();
  const auto = view.events.filter((e) => e.event === "lifecycle_automatic");
  return (
    <div className="space-y-1 rounded border border-line p-2 text-xs" data-testid="campaign-lifecycle">
      <div className="flex flex-wrap items-center gap-2">
        <b>{t("Automatic lifecycle")}</b>
        <Badge tone={view.automatic ? "ok" : "neutral"}>{t(view.automatic ? "on" : view.recorded ? "off" : "not recorded (earlier campaign)")}</Badge>
        {view.inherited_from && <span className="text-ink-3">{t("inherited from the parent campaign")} {view.inherited_from}</span>}
        <LifecycleNextText next={view.next} />
      </div>
      <LifecyclePipeline steps={view.steps} current={view.next.step} />
      {view.children && view.children.length > 0 && <LifecycleChildren children={view.children} />}
      {auto.length > 0 && (
        <ul className="list-disc pl-4 text-ink-3">
          {auto.map((e) => <li key={`${e.at}-${String(e.created)}`}>{`${e.at.slice(0, 16).replace("T", " ")} · ${t(String(e.step) === "recovery" ? "recovery created and started" : "robustness resumption created and started")}: ${String(e.created)}`}</li>)}
        </ul>
      )}
    </div>
  );
}

/** F25: what the automatic lifecycle may create and start under a campaign BEFORE it starts: the linked zero-AI children,
 * their ceilings, and what is never automatic. ``maxBacktests`` = the campaign's limit (a recovery re-runs only
 * technically failed jobs, so it is bounded by it); ``robustnessBacktests`` = the server's upper bound of robustness runs. */
export function LifecycleEnvelope({ automatic, policy, maxBacktests, robustnessBacktests }: {
  automatic: boolean; policy?: LifecyclePolicy; maxBacktests: number | null; robustnessBacktests: number | null;
}) {
  const t = useT();
  const recoveries = policy?.max_automatic_recoveries ?? 2;
  return (
    <div className="rounded border border-line p-3" data-testid="lifecycle-envelope">
      <p className="mb-1 font-medium">
        <T>Linked jobs after this campaign</T>{": "}
        <Badge tone={automatic ? "ok" : "neutral"}>{t(automatic ? "automatic lifecycle ON" : "automatic lifecycle OFF")}</Badge>
      </p>
      {automatic ? (
        <ul className="list-disc space-y-0.5 pl-4">
          <li>{t("Recovery: up to {n} linked recovery campaign(s) of technically failed jobs, created and started without asking you; zero-AI (0 USD), each at most {max} backtests (only the failed jobs re-run).", { n: recoveries, max: maxBacktests ?? DASH })}</li>
          <li>{t("Robustness resumption: one linked campaign on a compatible registered dataset, created and started without asking you; zero-AI (0 USD), at most {max} backtests (robustness runs only).", { max: robustnessBacktests ?? maxBacktests ?? DASH })}</li>
        </ul>
      ) : (
        <p><T>Off: no linked campaign is created or started automatically; recovery and robustness resumption stay operator buttons.</T></p>
      )}
      <p className="mt-1 text-ink-3"><T>Never automatic: continuation (new AI budget), protected validation, promotion and PAPER / DEMO trading activation always wait for you.</T></p>
    </div>
  );
}

const CHILD_RELATION_LABEL: Record<string, string> = { recovery: "Recovery", continuation: "Continuation", robustness: "Robustness resumption" };

/** F25: the campaigns linked under this one with their stage and cost ceilings (zero-AI = no external AI budget). */
export function LifecycleChildren({ children }: { children: LifecycleChild[] }) {
  const t = useT();
  return (
    <div data-testid="lifecycle-children">
      <p className="font-medium"><T>Linked campaigns</T></p>
      <ul className="list-disc pl-4 text-ink-3">
        {children.map((c) => (
          <li key={c.key}>
            {`${c.key} · ${t(CHILD_RELATION_LABEL[c.relation] ?? c.relation)} · ${t("stage")}: ${t(c.status)}${c.result ? ` (${c.result})` : ""} · `}
            {c.zero_ai ? t("zero-AI (0 USD)") : `${t("AI budget")} ${c.max_ai_usd ?? DASH} USD`}
            {` · ${t("at most")} ${c.max_backtests ?? DASH} ${t("backtests")} · ${t(c.automatic ? "created automatically" : "created by the operator")}`}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** the server's lifecycle says nothing can follow (e.g. no strategy version was evaluated: a new campaign is needed):
 * no continuation is offered or recommended */
export const noFurtherStep = (c: Pick<CampaignSummary, "lifecycle_view">): boolean => c.lifecycle_view?.next?.kind === "none";

export interface OperatorAction { id: string; text: string }
/** What the operator must do next, from the fields the server already returns. */
export function operatorActions(c: CampaignSummary, t: (s: string) => string): OperatorAction[] {
  const a: OperatorAction[] = [];
  if (c.status === "draft") a.push({ id: "start", text: t("This campaign is a draft: start it from the campaign list; nothing runs until you do.") });
  if (c.status === "paused") a.push({ id: "resume", text: t("This campaign is paused: resume it from the campaign list.") });
  const auto = c.lifecycle_view?.automatic === true; // Workstream 3: the orchestrator recovers / resumes by itself
  if (c.recoverable > 0 && !c.recovered_by && !auto) a.push({ id: "recover", text: `${c.recoverable} ${t("technically failed jobs can be retried: prepare a recovery campaign.")}` });
  const r = c.robustness_resumption;
  if (r && !r.open && !(auto && r.datasets.length > 0)) a.push(r.datasets.length > 0
    ? { id: "robustness", text: `${t("Robustness can resume on a compatible registered dataset for")} ${r.versions.length} ${t("development candidate(s): prepare the robustness campaign.")}` }
    : { id: "capability", text: t("Dataset capability missing: register a broker MT5 export of an authorized development span to run robustness.") });
  if (r?.open) a.push({ id: "open", text: `${t("A robustness resumption is already open")}: ${r.open}` });
  // v03.14.1 (rc-0035): only with an evaluated version (the server's continuation rule): never after a generation that produced none
  if (["completed", "stopped_limit"].includes(c.status) && !c.continued_by && c.generation && !(c.outcome_view && c.outcome_view.runs === 0) && !noFurtherStep(c)) a.push({ id: "continue", text: t("Research can be continued from this campaign (Continue Research).") });
  if (c.outcome_view && c.outcome_view.evaluation !== "complete") a.push({ id: "incomplete", text: t("The evaluation is incomplete: there is no financial conclusion until the failed jobs are resolved.") });
  return a;
}

/** F5: the label and the explanation of the server's one recommended action (campaigns.next_action). */
export const NEXT_ACTION_LABEL: Record<CampaignNextAction["action"], string> = {
  start: "Start campaign", resume: "Resume campaign", recovery: "Prepare recovery campaign",
  robustness: "Prepare robustness campaign", continuation: "Continue Research", dataset_admission: "Register a compatible dataset",
};
const NEXT_ACTION_TEXT: Record<CampaignNextAction["action"], string> = {
  start: "This campaign is a draft: nothing runs until you start it.",
  resume: "This campaign is paused.",
  recovery: "Technically failed jobs can be retried in a linked recovery campaign; successful jobs are reused, never re-run.",
  robustness: "Robustness can resume on a compatible registered dataset; development evidence is reused, never re-run.",
  continuation: "Research can be continued with a new AI model and budget (Continue Research).",
  dataset_admission: "No compatible registered dataset: register a broker MT5 export of an authorized development span (host command) to run robustness.",
};

/** F5: at most ONE primary action per campaign, the server's recommendation. The linked-campaign panels below stay
 * available as secondary actions (methodology change, another robustness dataset, continuation settings). */
export function NextAction({ action, onRun }: { action: CampaignNextAction | null | undefined; onRun: (a: CampaignNextAction) => void }) {
  const t = useT();
  const st = useServerText();
  if (!action) return null;
  const label = t(NEXT_ACTION_LABEL[action.action] ?? action.action);
  return (
    <Notice tone="warn" title={t("Next action")}>
      <div className="mt-1 flex flex-wrap items-center gap-2" data-testid="campaign-next-action">
        {action.performed_by === "host_command" ? <b>{`${label} (${t("host command")})`}</b>
          : <Button tone="primary" onClick={() => onRun(action)} disabled={!!action.blocked} title={action.blocked ? st(action.blocked) : undefined}>{label}</Button>}
        <span>{t(NEXT_ACTION_TEXT[action.action] ?? "")}</span>
      </div>
      {action.blocked && <p className="mt-1 text-ink-3">{st(action.blocked)}</p>}
    </Notice>
  );
}

/** F5: the informational lines NeedsAction showed (incomplete evaluation, an open robustness resumption): no button. */
export function NextActionInfo({ items }: { items: OperatorAction[] }) {
  const t = useT();
  if (items.length === 0) return null;
  return (
    <Notice tone="info" title={t("Note")}>
      <ul className="list-disc space-y-1 pl-4" data-testid="campaign-next-info">{items.map((i) => <li key={i.id}>{i.text}</li>)}</ul>
    </Notice>
  );
}

export function NeedsAction({ items }: { items: OperatorAction[] }) {
  const t = useT();
  if (items.length === 0) return null;
  return (
    <Notice tone="warn" title={t("Needs your action")}>
      <ul className="list-disc space-y-1 pl-4">{items.map((i) => <li key={i.id}>{i.text}</li>)}</ul>
    </Notice>
  );
}

/** Across the campaign list: drafts to start, paused to resume, incomplete evaluations to review. */
export function listActions(rows: CampaignsView["campaigns"]): Array<{ key: string; name: string; why: string }> {
  return rows.flatMap((c) => c.status === "draft" ? [{ key: c.key, name: c.name, why: "start" }]
    : c.status === "paused" ? [{ key: c.key, name: c.name, why: "resume" }]
    : c.evaluation && c.evaluation !== "complete" && c.status !== "cancelled" ? [{ key: c.key, name: c.name, why: "review" }] : []);
}

/** P0-06: plain-language label and tone per verdict. Green only for a formally qualified version. */
export const VERDICT_LABEL: Record<CampaignVerdict, string> = {
  qualified: "Qualified",
  robust_candidate: "Robust candidate (not qualified)",
  development_candidate_robustness_pending: "Development candidate: robustness not run",
  development_candidate_robustness_incomplete: "Development candidate: robustness incomplete",
  robustness_failed: "Robustness failed",
};
export const VERDICT_TONE: Record<CampaignVerdict, "ok" | "info" | "warn" | "bad"> = {
  qualified: "ok", robust_candidate: "info", development_candidate_robustness_pending: "warn",
  development_candidate_robustness_incomplete: "warn", robustness_failed: "bad",
};
export const verdictLabel = (q: string): string => (VERDICT_LABEL as Record<string, string>)[q] ?? q;
export const verdictTone = (q: string): "ok" | "info" | "warn" | "bad" => (VERDICT_TONE as Record<string, "ok" | "info" | "warn" | "bad">)[q] ?? "info";
/** The server verdict of a development candidate; an older server without one never yields "qualified". */
export function verdictOf(c: CampaignSummary, v: string): CampaignVerdict | null {
  const cand = c.outcome?.candidates.find((x) => x.strategy_version === v);
  if (!cand) return null; // only a version of the RECORDED outcome has a verdict (a recorded outcome is never contradicted)
  const given = c.verdicts?.[v];
  if (given) return given;
  return cand.robustness === "pass" ? "robust_candidate" : cand.robustness === "fail" ? "robustness_failed"
    : cand.robustness === "incomplete" ? "development_candidate_robustness_incomplete" : "development_candidate_robustness_pending";
}
/** Result of one strategy in the campaign outcome (a development candidate is shown by its verdict, never as "qualified" on its own). */
export function qualification(c: CampaignSummary, v: string): CampaignVerdict | "rejected" | "incomplete" | "pending" {
  const o = c.outcome;
  if (!o) return "pending";
  const verdict = verdictOf(c, v);
  if (verdict) return verdict;
  if (o.rejected.some((x) => x.strategy_version === v)) return "rejected";
  return o.incomplete.some((x) => x.strategy_version === v) ? "incomplete" : "pending";
}
export function failedGates(c: CampaignSummary, v: string): string[] {
  const gates = Object.entries(c.evaluations[v]?.stages.development?.runs.find((r) => r.role === "gating")?.gates ?? {}).filter(([, val]) => !/^(pass|ok|passed)/i.test(String(val))).map(([k]) => k);
  const o = c.outcome;
  const rej = o?.rejected.find((x) => x.strategy_version === v);
  return gates.length ? gates : rej ? rej.reasons.filter((r) => !r.includes(": job ")).slice(0, 2) : [];
}

export const ACK_LABEL = "Accept: robustness unavailable for strategies that read the bar spread (development-only research)";
/** Explicit, never silent: the server refuses a campaign whose strategies cannot run a planned stage unless this is accepted. */
export function AcknowledgeUnavailable({ checked, onChange }: { checked: boolean; onChange: (v: boolean) => void }) {
  const t = useT();
  return (
    <label className="flex items-start gap-2 text-xs text-ink-2">
      <input type="checkbox" className="mt-0.5" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>{t(ACK_LABEL)}</span>
    </label>
  );
}

/** Optional research style (scalping / intraday / swing); an unavailable profile is disabled with the server's reasons. */
export function StyleSelect({ styles, value, onChange }: { styles: StyleAvailability | null | undefined; value: string | null | undefined; onChange: (v: string | null) => void }) {
  const t = useT();
  if (!styles || styles.profiles.length === 0) return null;
  const chosen = styles.profiles.find((x) => x.id === value);
  return (
    <div className="text-xs text-ink-3">
      <label><T>Research style</T>
        <select className={FIELD} value={value ?? ""} onChange={(e) => onChange(e.target.value || null)}>
          <option value="">{t("none")}</option>
          {styles.profiles.map((x) => <option key={x.id} value={x.id} disabled={x.status !== "available"}>{`${x.label}${x.status !== "available" ? ` (${t("unavailable")})` : ""}`}</option>)}
        </select>
      </label>
      <ul className="mt-1 space-y-0.5">
        {styles.profiles.filter((x) => x.status !== "available").map((x) => (
          <li key={x.id}>{x.label}: {t("unavailable")} · {x.reasons.map((r) => `${r.code}${r.detail ? ` (${r.detail})` : ""}`).join("; ")}</li>
        ))}
        {chosen && <li>{chosen.description} · {chosen.timeframes.join(", ")} · {chosen.holding.min_minutes}–{chosen.holding.max_minutes} {t("minutes")}</li>}
        {(chosen?.limitations ?? []).map((l, i) => <li key={`lim-${i}`} className="text-amber-500">{t("Limitation")} ({l.cost_profile}): {l.detail}</li>)}
      </ul>
    </div>
  );
}

/** The datasets, the cost model and what each strategy can run, as the server resolved them at creation. */
export function CapabilitiesPanel({ c, name }: { c: CampaignSummary; name: (v: string) => string }) {
  const t = useT();
  const cv: CapabilityView | null | undefined = c.capability_view;
  const un = c.dataset_capabilities?.unavailable ?? [];
  const style = c.style;
  if (!cv && un.length === 0 && !style) return null;
  const stageText = (x: CapabilityView["strategies"][number]["stages"][string] | undefined) => (x == null ? DASH : typeof x === "string" ? t(x) : `${t("unavailable")}: ${x.capability ? t(CAPABILITY[x.capability] ?? x.capability) : x.code}`);
  return (
    <TechDetails summary={`${t("Datasets & capabilities")}${un.length ? ` · ${un.length} ${t("unavailable")}` : ""}${style ? ` · ${style.label}` : ""}`}>
      <div className="space-y-2 text-xs">
        {style && <p><b>{t("Research style")}</b>: {style.label} · {style.timeframes.join(", ")} · {style.holding.min_minutes}–{style.holding.max_minutes} {t("minutes")}
          {(style.unmet ?? []).length > 0 && ` · ${t("unmet")}: ${(style.unmet ?? []).join("; ")}`}</p>}
        {cv && <DataTable rows={cv.datasets} rowKey={(d) => `${d.stage}-${d.dataset}`} dense columns={[
          { key: "stage", header: "Stage", cell: (d) => t(d.stage) },
          { key: "source", header: "Dataset", wrap: true, cell: (d) => `${d.source ?? dsShort(d.dataset)}${d.registered ? "" : ` (${t("not registered")})`}` },
          { key: "tf", header: "TF", cell: (d) => d.timeframe ?? DASH },
          { key: "caps", header: "Capabilities", wrap: true, cell: (d) => d.capabilities.map((x) => t(CAPABILITY[x] ?? x)).join(", ") || DASH },
          { key: "ack", header: "Accepted unavailable", cell: (d) => (d.acknowledged_unavailable ? t(d.acknowledged_unavailable === "operator" ? "by the operator" : "inherited from the parent campaign") : DASH) },
        ]} />}
        {cv?.cost_model && <p>{t("Cost model")}: {cv.cost_model.profile} · {t("spread")} {cv.cost_model.spread_model ?? DASH} · {t("swap modelled")}: {t(cv.cost_model.swap_modelled ? "yes" : "no")} · {t("latency simulated")}: {t(cv.cost_model.latency_simulated ? "yes" : "no")}</p>}
        {cv && cv.strategies.length > 0 && <DataTable rows={cv.strategies} rowKey={(x) => x.version} dense columns={[
          { key: "s", header: "Strategy", cell: (x) => name(x.version) },
          { key: "tf", header: "TF", cell: (x) => x.timeframe },
          { key: "spread", header: "Reads bar spread", cell: (x) => t(x.reads_bar_spread ? "yes" : "no") },
          { key: "dev", header: "Development screen", cell: (x) => stageText(x.stages.development) },
          { key: "rob", header: "Robustness", wrap: true, cell: (x) => stageText(x.stages.robustness) },
        ]} />}
        {un.length > 0 && <ul className="list-disc pl-4">{un.map((x, i) => <li key={`${x.version}-${i}`}>{`${x.strategy_id} · ${t(x.stage)}: ${x.detail}${x.acknowledged ? ` (${t("accepted by the operator")})` : ""}`}</li>)}</ul>}
      </div>
    </TechDetails>
  );
}

/** WS-F: why the improvement loop stopped (``outcome.stop.reason``, campaigns.STOP_RULES and the outcome's own reasons). */
export const STOP_REASON_TEXT: Record<string, string> = {
  generation_unavailable: "AI generation is not available for this campaign.",
  iteration_limit: "Every configured improvement round was used.",
  version_limit: "The maximum number of strategy versions was reached.",
  budget_exhausted: "The AI budget left cannot pay for one more call.",
  development_candidate: "A version passed the development screen: qualification and robustness take over.",
  technical_failures: "Repeated technical AI failures stopped the improvement loop.",
  duplicates: "The last improvement rounds produced no new executable version.",
  stagnation: "The last improvement rounds produced no child that beats its parent.",
  no_eligible_parent: "No evaluated version may be a parent: below the sample requirement, already improved, an inferior variant or its attempts are used.",
  limit_reached: "A backtest or duration limit was reached.",
  evaluation_complete: "Every planned evaluation finished.",
};

/** WS-F: why Python exploration cannot continue (``optimization.next.none``, campaigns.optimization_plan), in words. */
export function explorationStopText(none: string, t: (s: string) => string): string {
  if (none.startsWith("no parent shows promise")) return t("No parent shows promise for parameter exploration: the next step is a structural AI round.");
  if (none === "the backtest limit is reached") return t("The backtest limit is reached: no full version plan fits in the backtests left.");
  if (none === "the versions left are reserved for the configured AI rounds") return t("The versions left are reserved for the configured AI rounds.");
  if (none === "the campaign's version limit is reached") return t("The campaign's version limit is reached.");
  if (none === "the campaign's optimization variants are used") return t("Every optimization variant of the campaign is used.");
  if (/exploration cycles without improvement/.test(none)) return t("Exploration cycles brought no improvement: structural AI improvement takes over.");
  if (none === "no parent-eligible version has an untried parameter space") return t("No parent-eligible version has an untried parameter space.");
  if (none === "not a hybrid campaign") return t("Not a hybrid campaign.");
  return none;
}

const PHASE_STAGE: Record<string, string> = { generation: "AI generation", python: "Python exploration", backtesting: "Backtesting",
  robustness: "Robustness", evaluating: "Evaluating", completed: "Completed" };

/** WS-F: the compact research workflow of one campaign: where it is, who acts, what was used of the allocation, why it
 * stopped and what the operator must do. The statistical diagnostics stay in the collapsible sections below. */
export function ResearchWorkflowPanel({ c, name }: { c: CampaignSummary; name: (v: string) => string }) {
  const t = useT();
  const st = useServerText();
  const ai = c.ai ?? [];
  const spent = c.budget?.spent_usd ?? ai.reduce((sum, r) => sum + (r.cost_usd ?? 0), 0);
  const phase = campaignPhase(c);
  const stage = phase ? t(PHASE_STAGE[phase] ?? phase) : t(c.status);
  const mechanisms = [...new Set((c.lineage ?? []).map((x) => x.mechanism).filter((m): m is string => !!m))];
  const ea = c.effective_allocation;
  const opt = c.optimization;
  const python = opt?.versions.python ?? c.generated.filter((g) => g.origin === "python_optimizer").length;
  const aiVersions = c.generated.filter((g) => g.origin !== "python_optimizer" && g.origin !== "local_evolution").length;
  const localMode = c.generation?.research_mode === "local"; // no AI versions: the evolution's finalists take the version slots
  const evoVersions = c.generated.filter((g) => g.origin === "local_evolution").length;
  const done = (c.progress.by_state.succeeded ?? 0) + (c.progress.by_state.failed ?? 0);
  const evo = c.evolution;
  const selectable = evo ? evo.candidates.filter((r) => r.selectable).length : null;
  const sr = c.style_resolution;
  const items: Array<[string, ReactNode]> = [
    [t("Current stage"), stage],
    ...(c.generation ? [[t("AI agent"), c.generation.model ? `${c.generation.model}${c.generation.effort ? ` · ${c.generation.effort}` : ""}` : t("none (local algorithmic research makes no AI request)")] as [string, string]] : []),
    ...(c.generation?.objective ? [[t("Objective"), c.generation.objective] as [string, string]] : []),
    ...(mechanisms.length ? [[t("Strategy mechanisms"), `${mechanisms.slice(0, 3).join(", ")}${mechanisms.length > 3 ? ` · +${mechanisms.length - 3}` : ""}`] as [string, string]] : []),
    [t("AI spending"), noAiBudget(c) ? t("not applicable: local research makes no AI request (0 USD)") : `${formatNumber(spent, 4)} / ${formatNumber(c.limits.max_ai_usd, 2)} USD`
      + (c.budget ? ` · ${t("remaining")} ${formatNumber(c.budget.remaining_usd, 4)} USD` : "")
      + (c.budget?.unconfirmed_usd ? ` · ${formatNumber(c.budget.unconfirmed_usd, 4)} ${t("USD reserved, billing unconfirmed")}` : "")],
    ...(sr ? [[t("Evaluation"), `${sr.style} · ${sr.chosen.cost_profile} · ${sr.chosen.gating_scenario} + ${sr.chosen.stress_scenarios.join(", ")}`
      + ` · ${t(sr.matches ? "the style's resolution" : "chosen explicitly (differs from the style's resolution)")}`] as [string, string]] : []),
    ...(ea && !localMode ? [[t("AI versions (used / allocated)"), `${aiVersions} / ${ea.initial_versions + ea.ai_improvement_versions}`] as [string, string]] : []),
    ...(localMode && c.allocation?.finalists != null ? [[t("Evolution finalists (used / allocated)"), `${evoVersions} / ${c.allocation.finalists}`] as [string, string]] : []),
    ...(ea && ea.mode === "hybrid" ? [[t("Python variants (used / first opportunity)"), `${python} / ${ea.python_variants_first_opportunity}`
      + (opt ? ` · ${t("campaign cap")} ${opt.limits.max_optimization_variants}` : "")
      + (ea.python_room_limited_by ? ` · ${t(PYTHON_LIMIT_LABEL[ea.python_room_limited_by] ?? ea.python_room_limited_by)}` : "")] as [string, string]] : []),
    [t("Backtests (planned / maximum)"), `${c.progress.planned} / ${c.limits.max_backtests} · ${done} ${t("done")}`
      + (ea ? ` · ${ea.backtests_per_version} ${t("per version")}` : "")
      // MI-W3: the allocation is capacity; only registered versions run (e.g. the finalists that passed the selection rule)
      + (ea ? ` · ${t("allocated at most")} ${ea.development_backtests + ea.robustness_backtests}` : "")],
    ...(evo && selectable != null && (c.generation || evo.improvement.rounds > 0) ? [[t("Parent eligibility"), `${selectable} ${t("of")} ${evo.candidates.length} ${t("eligible")} · ${t("parent sample")} ${evo.parent_sample} ${t("trades")}`
      + (evo.elite ? ` · ${t("elite")} ${name(evo.elite.version)}` : "")] as [string, string]] : []),
  ];
  const none = opt?.mode === "hybrid" ? opt.next?.none : undefined;
  return (
    <div className="space-y-2 rounded border border-line p-3 text-xs" data-testid="research-workflow">
      <p className="font-medium"><T>Research workflow</T></p>
      <KeyValue items={items} />
      {c.stop && (
        <p data-testid="workflow-stop"><b>{t("Why it stopped")}</b>: {t(STOP_REASON_TEXT[c.stop.reason] ?? c.stop.reason)} <span className="text-ink-3">({st(c.stop.detail)})</span></p>
      )}
      {none && <p data-testid="workflow-exploration"><b>{t("Python exploration")}</b>: {explorationStopText(none, t)}{explorationStopText(none, t) !== none && <span className="text-ink-3"> ({st(none)})</span>}</p>}
      {c.lifecycle_view && <p data-testid="workflow-next"><b>{t("Required operator action")}</b>: <LifecycleNextText next={c.lifecycle_view.next} />
        {c.next_action && !(noFurtherStep(c) && c.next_action.action === "continuation") && ` · ${t(NEXT_ACTION_LABEL[c.next_action.action] ?? c.next_action.action)}`}</p>}
    </div>
  );
}

/** WA-1 design R (AQ #29): the current gap policy an operator may apply to the recovery of a legacy campaign. */
/** SF2: the research mode of a campaign in words (absent = AI research). */
export const RESEARCH_MODE_LABEL: Record<ResearchMode, string> = {
  ai: "AI Research", local: "Local Algorithmic Research", hybrid_evolution: "Hybrid Evolution",
};
/** SF2: who made a generated version (the campaign's ``generated`` origin). */
export function originLabel(origin: string | undefined): string {
  return origin === "python_optimizer" ? "Python" : origin === "local_evolution" ? "Local evolution" : "AI";
}
const POPULATION_PHASE: Record<string, { label: string; tone: "ok" | "info" | "warn" | "neutral" }> = {
  waiting: { label: "Waiting for the first generation", tone: "neutral" }, screening: { label: "Screening", tone: "info" },
  finalists: { label: "Finalists frozen", tone: "info" }, selection: { label: "Selection look", tone: "info" },
  complete: { label: "Complete", tone: "ok" }, stopped: { label: "Stopped", tone: "warn" },
};
/** SF2: why the evolution stopped (evolution.controller stop reasons), in words */
export const POPULATION_STOP_TEXT: Record<string, string> = {
  generation_limit: "The generation limit was reached.",
  evaluation_limit: "The maximum number of unique evaluations was reached.",
  time_limit: "The runtime limit was reached.",
  stagnation: "The first front did not improve for the configured patience (stagnation).",
  no_new_candidates: "No new candidate could be built (duplicates or the evaluation budget).",
  refused: "The evolution step was refused by the server.",
};
/** SF2.2: the campaign's technical run and its financial qualification are two different statements; a finished campaign
 * is never presented as successful: "complete" says only that every backtest ran. */
export function OutcomeSeparation({ view, outcome }: { view: NonNullable<CampaignSummary["outcome_view"]>; outcome: CampaignSummary["outcome"] }) {
  const t = useT();
  const complete = view.evaluation === "complete";
  const candidates = outcome?.candidates.length ?? 0;
  const none = view.result === "NO_QUALIFIED_CANDIDATE" || (complete && candidates === 0);
  return (
    <div data-testid="outcome-separation">
      <Notice tone={complete && candidates > 0 ? "info" : "warn"} title={t("Technical run and financial qualification are separate")}>
        <ul className="list-disc pl-4">
          <li data-testid="outcome-technical">{complete ? t("Technical run complete") : t("Technical run incomplete")}{": "}
            {t("{n} of {m} runs with evidence", { n: view.runs_with_evidence, m: view.runs })}</li>
          <li data-testid="outcome-financial">{!complete ? t("Financially qualified: no conclusion (incomplete evaluation)")
            : candidates > 0 ? t("Financially qualified: {n} candidate(s), exploratory and not independently validated", { n: candidates })
            : none ? t("Financially qualified: none (NO_QUALIFIED_CANDIDATE)") : t("Financially qualified: {result}", { result: view.result })}</li>
        </ul>
      </Notice>
    </div>
  );
}

const SF22_REFUSAL_LABEL: Record<string, string> = {
  identical_buy_sell_rules: "identical buy and sell rules", no_recognised_entry_trigger: "no recognised entry trigger",
  family_outside_selection: "family outside the selection", direction_policy: "direction policy", conflict_spec: "conflicting entry specification",
};
const SF22_OPERATOR_LABEL: Record<string, string> = {
  reproduction: "reproduction (parent survives)", crossover: "crossover", mutation: "mutation", immigrant: "immigrant", immigrants: "immigrants",
};
const draws = (rec: Record<string, number> | undefined, labels: Record<string, string>, tr: Tr): string =>
  Object.entries(rec ?? {}).map(([k, n]) => `${tr(labels[k] ?? k)} ${n}`).join(" · ");

/** SF2.2: the recorded rules, mechanisms and classified families of a Strategy Factory 2.2 campaign (every field optional). */
export function PopulationSf22({ p }: { p: NonNullable<CampaignSummary["population"]> }) {
  const t = useT();
  const sf = p.sf22;
  const mech = p.mechanisms;
  const classified = Object.entries(p.classified_families ?? {});
  return (
    <div className="space-y-1 rounded border border-line p-2 text-xs text-ink-2" data-testid="population-sf22">
      {sf && (
        <KeyValue items={[
          ...(sf.classifier ? [[t("Family classifier"), sf.classifier] as [string, string]] : []),
          ...(sf.operators ? [[t("Operator policy"), sf.operators] as [string, string]] : []),
          ...(sf.entry_conflict ? [[t("Entry conflict"), sf.entry_conflict === "abstain" ? t("simultaneous buy/sell signals: no entry") : sf.entry_conflict] as [string, string]] : []),
          ...(sf.benchmark_financing ? [[t("Benchmark financing"), sf.benchmark_financing] as [string, string]] : []),
        ]} />
      )}
      {mech && (
        <p data-testid="population-mechanisms">{`${t("Mechanisms")}: ${mech.families.map((f) => t(MECHANISM_FAMILIES.find((x) => x.id === f)?.label ?? f)).join(", ")}`
          + ` · ${t("direction")}: ${t(MECHANISM_DIRECTIONS.find((d) => d.id === (mech.direction ?? "any"))?.label ?? String(mech.direction))}`
          + ` · ${t("London and New York opening ranges")}: ${t(mech.session_ranges === false ? "off" : "on")}`}</p>
      )}
      {classified.length > 0 && (
        <p data-testid="population-classified">{`${t("Families classified from the rules")}: ${classified.map(([k, n]) => `${t(MECHANISM_FAMILIES.find((x) => x.id === k)?.label ?? k)} ${n}`).join(" · ")}`}</p>
      )}
      {typeof p.behaviour?.archived === "number" && (
        <p data-testid="population-archived">{`${t("structurally different alternatives archived")}: ${p.behaviour.archived}`}</p>
      )}
    </div>
  );
}

export const POPULATION_OUTCOME_TEXT: Record<string, string> = {
  finalists_registered: "Selected finalists were registered as strategy versions; they continue in the existing formal evaluation.",
  no_finalist_selected: "No finalist passed the one selection look; nothing was registered.",
  no_feasible_finalist: "No screened candidate met the feasibility floor; there are no finalists.",
  no_eligible_finalist: "No screened candidate passed the finalist eligibility rule; there are no finalists.",
};
const LEDGER_LABEL: Array<[PopulationLedgerCounter, string]> = [
  ["generated", "Candidates generated"], ["invalid", "Invalid (refused by validation)"], ["duplicate", "Duplicates (not screened again)"],
  ["screened", "Screened"], ["screen_errors", "Screening errors"], ["mutations", "Mutations"], ["crossovers", "Crossovers"],
  ["immigrants", "Random immigrants"], ["ai_generated", "AI candidates (seeds and director)"], ["parameter_variants", "Parameter variants"],
  ["finalists", "Finalists"], ["selection_evaluated", "Selection looks"], ["formally_evaluated", "Formally evaluated"],
  ["formally_qualified", "Formally qualified"],
];
const MEMBER_ORIGIN: Record<string, string> = { random: "random", immigrant: "immigrant", mutation: "mutation", crossover: "crossover", ai_seed: "AI seed",
  director_seed: "director seed" };
/** the initial random draws have no counter of their own: generated minus every other origin (never negative) */
export function ledgerRows(counters: Partial<Record<PopulationLedgerCounter, number>>): Array<{ k: string; label: string; value: number }> {
  const rows = LEDGER_LABEL.map(([k, label]) => ({ k: k as string, label, value: counters[k] ?? 0 }));
  const other = (counters.mutations ?? 0) + (counters.crossovers ?? 0) + (counters.immigrants ?? 0) + (counters.ai_generated ?? 0);
  const at = rows.findIndex((r) => r.k === "immigrants");
  rows.splice(at, 0, { k: "random_initial", label: "Random initial candidates (generated minus the other origins)",
    value: Math.max(0, (counters.generated ?? 0) - other) });
  return rows;
}
const isoDay = (s: string | undefined) => (s ? s.slice(0, 10) : DASH);

/** SF2: the population panel of a local / hybrid evolution campaign: phase, generations, screening, niches, trial
 * accounting, the partition windows, the frozen finalists and the one selection look. Screening is exploratory: never
 * qualification evidence; the selected finalists continue in the existing formal evaluation. */
export function PopulationPanel({ c, name }: { c: CampaignSummary; name: (v: string) => string }) {
  const t = useT();
  const st = useServerText();
  const p = c.population;
  const [membersOpen, setMembersOpen] = useState(false);
  const members = useQuery({ queryKey: ["research-campaign-population", c.key, p?.generation ?? null], enabled: membersOpen && p != null,
    queryFn: () => api.campaignPopulation(c.key, p?.generation ?? undefined) });
  if (!p) return null;
  const phase = POPULATION_PHASE[p.phase ?? "waiting"] ?? { label: p.phase ?? "waiting", tone: "neutral" as const };
  const cfg = p.config;
  const counters: Partial<Record<PopulationLedgerCounter, number>> = { ...(p.ledger ?? {}), ...(p.ledger?.counters ?? {}) };
  const screened = (counters.screened ?? 0) + (counters.screen_errors ?? 0);
  const niches = Object.entries(p.niches ?? {}).slice(0, 5);
  const finalists = p.finalists?.members ?? [];
  const looks = (p.selection?.looks ?? []).filter((l) => l.version_id);
  const registered = p.selection?.registered ?? [];
  // the recorded fitness: a campaign that has not started its first generation reports none, so the body's choice decides
  const v2 = (p.fitness ?? c.generation?.evolution?.fitness) === FITNESS_V2;
  // SF2.2: recorded rules (population.sf22) or, before the first generation, the body's schema
  const sf22 = Boolean(p.sf22) || ((p.config as { research_schema?: string } | null | undefined)?.research_schema ?? c.generation?.evolution?.research_schema) === SF22_SCHEMA;
  const tele = p.edge?.telemetry;
  const lastHistory = (p.history ?? []).at(-1);
  return (
    <section className="space-y-3 rounded-lg border border-line p-3" aria-label={t("Population")} data-testid="population-panel">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold text-ink-1"><T>Population</T></h3>
        <Badge tone={phase.tone}>{t(phase.label)}</Badge>
        <span className="text-xs text-ink-3">{t(RESEARCH_MODE_LABEL[p.mode] ?? p.mode)}</span>
        <Badge tone={v2 ? "ok" : "neutral"}>{t(sf22 ? "Strategy Factory 2.2 · structured" : v2 ? "Strategy Factory 2.1 · edge-aware" : "Strategy Factory 2.0")}</Badge>
      </div>
      {sf22 && <PopulationSf22 p={p} />}
      {p.randomness && (
        <p className="text-xs text-ink-2" data-testid="population-randomness">
          {p.randomness.semantics === "paired"
            ? t("Randomness: paired ({f}) · pairing seed {ps} · stream seed {ss}{proto} · eligibility floor {fl} bars · formal evaluation seed {fs}", {
                f: p.randomness.format ?? "", ps: p.randomness.pairing_seed ?? DASH, ss: p.randomness.stream_seed ?? t("set at the first generation"),
                proto: p.randomness.protocol ? ` · ${t("protocol")} ${p.randomness.protocol}` : "", fl: p.randomness.eligibility_floor ?? t("none"), fs: c.seed })
            : t("Randomness: campaign-key streams (not paired) · stream seed {ss} · eligibility floor {fl} · formal evaluation seed {fs}", {
                ss: p.randomness.stream_seed ?? t("set at the first generation"), fl: p.randomness.eligibility_floor ?? t("none"), fs: c.seed })}
        </p>
      )}
      <KpiRow>
        <KpiTile label="Generation" value={cfg ? `${(p.generation ?? 0) + 1} / ${cfg.generations}` : DASH} hint={p.pending_jobs ? `${p.pending_jobs} ${t("screening jobs pending")}` : undefined} />
        <KpiTile label="Screening" value={cfg ? `${screened} / ${cfg.max_evaluations}` : DASH} hint={t("unique evaluations (search window)")} />
        <KpiTile label="Niche diversity" value={p.niche_count ?? DASH} hint={p.members != null ? `${p.members} ${t("members")} · ${p.feasible ?? 0} ${t("feasible")}` : undefined} />
        <KpiTile label="Finalists" value={p.finalists ? `${finalists.length} / ${cfg?.finalists ?? DASH}` : DASH} hint={p.selection ? `${p.selection.selected} ${t("selected")}` : undefined} />
      </KpiRow>
      <Notice tone="info" title={t("Exploratory screening")}>
        {t("Screening results are never qualification evidence: they never reach the gates. Only the selected finalists continue in the existing formal evaluation.")}
      </Notice>
      {v2 && (
        <p className="text-xs text-ink-2" data-testid="population-edge">
          {t("Progressive screening: {l1} stopped at the trade floor, {l2} benchmarked ({l2s} screening seeds), {l3} confirmed ({l3s} confirmation seeds); {sims} random-strategy simulations in {sec} s (never counted as hypotheses).", {
            l1: tele?.level1_only ?? 0, l2: tele?.level2 ?? 0, l3: tele?.level3 ?? 0, l2s: p.edge?.l2_seeds ?? DASH, l3s: p.edge?.l3_seeds ?? DASH,
            sims: tele?.benchmark_simulations ?? 0, sec: formatNumber(tele?.benchmark_seconds ?? 0, 1) })}
          {lastHistory && typeof lastHistory.best_edge === "number" && ` · ${t("best edge")} ${formatNumber(lastHistory.best_edge as number, 2)} z · ${t("first front")} ${lastHistory.front_size}${typeof lastHistory.front_share === "number" ? ` (${formatNumber((lastHistory.front_share as number) * 100, 0)} %)` : ""} · ${t("niches in front")} ${String(lastHistory.front_niches ?? DASH)}`}
        </p>
      )}
      {p.behaviour && (
        <p className="text-xs text-ink-2" data-testid="population-behaviour">
          {t("Behavioural duplicates: {n} (in {g} groups), no-trade: {z}", { n: p.behaviour.duplicates, g: p.behaviour.groups, z: p.behaviour.no_trade })}
        </p>
      )}
      {p.director && (
        <p className="text-xs text-ink-2" data-testid="population-director">
          {t("Research director: {n} round(s), {ai} with an AI request", { n: p.director.rounds.length, ai: p.director.rounds.filter((r) => r.request).length })}
          {p.director.rounds.length > 0 && ` · ${t("latest directions")}: ${(p.director.rounds.at(-1)?.directions ?? []).map((d) => d.family).join(", ") || t("none")}`}
        </p>
      )}
      {p.learning && p.learning.source === SEARCH_LEARNING && (
        <Notice tone="info" title={t("Search-window learning")}>
          <span data-testid="population-search-learning">{t(SEARCH_LEARNING_NOTICE)}{" "}
            {t(p.learning.status === "applied" ? "Sources: {c}." : "No earlier Strategy Factory 2.1 campaign of this template exists yet: the draws were not biased.", { c: (p.learning.campaigns ?? []).join(", ") })}</span>
        </Notice>
      )}
      {p.learning && p.learning.source !== SEARCH_LEARNING && (
        <Notice tone={p.learning.status === "applied" ? "warn" : "info"} title={t("Learning-guided mutation")}>
          <span data-testid="population-learning">{t(p.learning.status === "applied" ? LEARNING_WARNING : "Learning-guided mutation was enabled but found no usable mechanism memory; the draws were not biased.")}</span>
        </Notice>
      )}
      {p.stop && (
        <Notice tone={p.stop.reason === "refused" ? "bad" : "info"} title={t("Evolution stopped")}>
          {t(POPULATION_STOP_TEXT[p.stop.reason] ?? p.stop.reason)}
          {p.stop.generation != null && ` ${t("Generation")} ${p.stop.generation + 1}.`}
          {p.stop.detail && <> {st(p.stop.detail)}</>}
        </Notice>
      )}
      {p.outcome && (
        <Notice tone={p.outcome.result === "finalists_registered" ? "ok" : "warn"} title={t("Evolution outcome")}>
          {t(POPULATION_OUTCOME_TEXT[p.outcome.result] ?? p.outcome.result)}
          {p.outcome.result === "no_eligible_finalist" && typeof p.outcome.ineligible === "number" && ` ${t("Ineligible candidates")}: ${p.outcome.ineligible}.`}
          {p.outcome.detail && <> {st(String(p.outcome.detail))}</>}
        </Notice>
      )}
      {registered.length > 0 && (
        <p className="text-xs text-ink-2" data-testid="population-formal">
          {t("{n} selected finalist(s) continue in the existing formal evaluation (development, robustness, G1–G5); see the evaluation table below.", { n: registered.length })}{" "}
          {registered.map(name).join(", ")}
        </p>
      )}
      {niches.length > 0 && (
        <p className="text-xs text-ink-3">{`${t("Top niches")}: `}{niches.map(([k, v]) => `${k} (${v})`).join(" · ")}</p>
      )}
      {finalists.length > 0 && (
        <div className="space-y-1">
          <p className="text-xs text-ink-3">{`${t("Finalists (frozen before the selection look)")} · sha256 ${short(p.finalists?.frozen_sha256 ?? "")}`}</p>
          <DataTable rows={finalists} rowKey={(f) => f.id} dense columns={[
            { key: "id", header: "Member", cell: (f) => short(f.id) },
            { key: "origin", header: "Origin", cell: (f) => t(MEMBER_ORIGIN[f.origin] ?? f.origin) },
            { key: "front", header: "Front", align: "right", cell: (f) => (f.front == null ? DASH : f.front + 1) },
            { key: "niche", header: "Niche", wrap: true, cell: (f) => f.niche },
            ...(v2 ? [
              { key: "edge", header: "Edge z (search, worst scenario)", align: "right" as const, cell: (f: PopulationFinalist) => formatNumber(f.objectives?.edge ?? null, 2) },
              { key: "period", header: "Worst quarter edge z", align: "right" as const, cell: (f: PopulationFinalist) => formatNumber(f.objectives?.period_edge ?? null, 2) },
            ] : [
              { key: "net", header: "Stress net (search)", align: "right" as const, cell: (f: PopulationFinalist) => formatNumber(f.objectives?.stress_net ?? null, 2) },
            ]),
            { key: "r", header: "Stress expectancy R (search)", align: "right", cell: (f) => formatNumber(f.objectives?.expectancy_r ?? null, 3) },
          ]} />
        </div>
      )}
      {p.selection && (
        <div className="space-y-1">
          <p className="text-xs text-ink-3">{`${t("Selection look (one look, recorded)")} · ${t("minimum trades")} ${p.selection.floor}`}</p>
          <DataTable rows={looks} rowKey={(l) => l.id} dense columns={[
            { key: "id", header: "Member", cell: (l) => short(l.id) },
            { key: "selected", header: "Selection", cell: (l) => <Badge tone={l.selected ? "ok" : "neutral"}>{t(l.selected ? "selected" : "not selected")}</Badge> },
            { key: "status", header: "Status", cell: (l) => t(l.status ?? DASH) },
            { key: "trades", header: "Trades", align: "right", cell: (l) => l.stress?.trades ?? DASH },
            { key: "net", header: "Stress net", align: "right", cell: (l) => formatNumber(l.stress?.net ?? null, 2) },
            { key: "r", header: "Stress expectancy R", align: "right", cell: (l) => formatNumber(l.stress?.expectancy_r ?? null, 3) },
            { key: "pf", header: "Profit factor", align: "right", cell: (l) => formatNumber(l.stress?.profit_factor ?? null, 2) },
            { key: "dd", header: "Stress drawdown", align: "right", cell: (l) => formatNumber(l.stress?.max_drawdown ?? null, 2) },
          ]} />
        </div>
      )}
      <TechDetails summary={`${t("Trial accounting")} · ${t("selection burden")} ${p.burden ?? DASH}`}>
        <DataTable rows={ledgerRows(counters)} rowKey={(r) => r.k} dense columns={[
          { key: "label", header: "Counter", cell: (r) => t(r.label) },
          { key: "value", header: "Count", align: "right", cell: (r) => r.value },
        ]} />
        <p className="mt-1 text-xs text-ink-3">{t("The selection burden (every screened hypothesis) is added to N for the finalists' DSR; it is never reduced.")}</p>
      </TechDetails>
      {(p.partition || cfg || p.finalist_rule) && (
        <TechDetails summary={t("Partition and settings")}>
          <KeyValue items={[
            ...(p.partition ? [
              [t("Search window (screening)"), `${isoDay(p.partition.search.start)} → ${isoDay(p.partition.search.end)}`] as [string, string],
              [t("Selection window (one finalist look)"), `${isoDay(p.partition.selection.start)} → ${isoDay(p.partition.selection.end)}`] as [string, string],
              [t("Development dataset"), dsShort(p.partition.dataset)] as [string, string],
            ] : []),
            ...(p.selection_rule ? [[t("Selection rule"), p.selection_rule] as [string, string]] : []),
            ...(p.finalist_rule ? [[t("Finalist rule"), p.finalist_rule] as [string, string]] : []),
            ...(cfg ? [[t("Evolution settings"), (Object.keys(EVOLUTION_BOUNDS) as Array<keyof EvolutionSettings>).map((k) => `${t(EVOLUTION_BOUNDS[k].label)} ${cfg[k]}`).join(" · ")] as [string, string]] : []),
          ]} />
        </TechDetails>
      )}
      {(p.history ?? []).length > 0 && (
        <TechDetails summary={`${t("Generation history")} · ${(p.history ?? []).length}`}>
          <DataTable rows={p.history ?? []} rowKey={(h) => String(h.generation)} dense columns={[
            { key: "gen", header: "Generation", align: "right", cell: (h) => h.generation + 1 },
            { key: "net", header: "Best stress net", align: "right", cell: (h) => formatNumber(h.best_stress_net != null && h.best_stress_net > -1e17 ? h.best_stress_net : null, 2) },
            { key: "r", header: "Best stress expectancy R", align: "right", cell: (h) => formatNumber(h.best_expectancy_r != null && h.best_expectancy_r > -1e17 ? h.best_expectancy_r : null, 3) },
            { key: "front", header: "First front size", align: "right", cell: (h) => h.front_size },
            ...((p.history ?? []).some((h) => h.draws) ? [
              { key: "ops", header: "Operators", wrap: true, cell: (h: NonNullable<typeof p.history>[number]) => draws(h.draws?.operators, SF22_OPERATOR_LABEL, t) || DASH },
              { key: "refused", header: "Refused draws", wrap: true, cell: (h: NonNullable<typeof p.history>[number]) => draws(h.draws?.refused, SF22_REFUSAL_LABEL, t) || DASH },
            ] : []),
          ]} />
        </TechDetails>
      )}
      {p.members != null && p.members > 0 && (
        membersOpen ? (
          <QueryView query={members}>{(view) => (
            <DataTable rows={view.members} rowKey={(m) => m.id} dense columns={[
              { key: "id", header: "Member", cell: (m) => short(m.id) },
              { key: "gen", header: "Generation", align: "right", cell: (m) => m.generation + 1 },
              { key: "origin", header: "Origin", cell: (m) => t(MEMBER_ORIGIN[m.origin] ?? m.origin) },
              { key: "niche", header: "Niche", wrap: true, cell: (m) => m.niche },
              { key: "status", header: "Status", cell: (m) => t(m.status) },
              { key: "feasible", header: "Feasible", cell: (m) => t(m.feasible ? "yes" : "no") },
              { key: "net", header: "Stress net (search)", align: "right", cell: (m) => formatNumber(m.objectives?.stress_net ?? null, 2) },
            ]} />
          )}</QueryView>
        ) : <Button onClick={() => setMembersOpen(true)}><T>Show the members of the current generation</T></Button>
      )}
    </section>
  );
}

export const CURRENT_GAP_POLICY: GapPolicy = "source_minutes/1";

function CampaignDetail({ campaignKey, ask }: { campaignKey: string; ask: Ask }) {
  const t = useT();
  const st = useServerText();
  const [reevaluate, setReevaluate] = useState(false);
  const [continueOpen, setContinueOpen] = useState(false);
  const recover = (key: string, count: number, gapPolicy?: GapPolicy) => ask({
    title: t("Prepare recovery campaign"),
    detail: gapPolicy
      ? `${t("A linked draft campaign is created for the versions with technically failed jobs")} (${count}). ${t("Development is re-run under the new rule before robustness; old evidence is kept.")}`
      : `${t("A linked draft campaign is created for the technically failed jobs only")} (${count}). ${t("Successful jobs and their evidence are kept and never re-run; nothing runs until you start the recovery campaign.")}`,
    confirmLabel: t("Prepare"), run: (reauth) => researchApi.campaignRecovery(key, reauth, gapPolicy),
  });
  const detail = useQuery({ ...campaignRecord(campaignKey, true), staleTime: 0, refetchInterval: (q) => (q.state.data && !isActive(q.state.data) ? false : 60_000) });
  /** F5: run the recommended action through the same confirmations and routes as the panels (reauth where needed). */
  const runNext = (c: CampaignSummary, a: CampaignNextAction) => {
    if (a.action === "start" || a.action === "resume") {
      const action: CampaignActionName = a.action;
      ask({ title: t("Start campaign"), detail: t("Backtests are queued for the research worker (sandbox, no broker). Financial results are recorded as research evidence."),
        confirmLabel: t(action === "start" ? "Start" : "Resume"), run: (reauth) => researchApi.campaignAction(c.key, action, reauth) });
    } else if (a.action === "recovery") {
      recover(c.key, a.params.jobs ?? c.recoverable);
    } else if (a.action === "robustness" && a.params.dataset) {
      const dataset = a.params.dataset;
      const d = c.robustness_resumption?.datasets.find((x) => x.sha256 === dataset);
      const label = d ? `${d.key} · ${d.source} · ${d.first_utc.slice(0, 10)} – ${d.last_utc.slice(0, 10)} · ${dsShort(dataset)}` : dsShort(dataset);
      ask({ title: t("Prepare robustness campaign"),
        detail: `${t("A linked draft campaign runs only the missing robustness stage of")} ${a.params.versions ?? 0} ${t("development candidate(s) on the chosen dataset; the substitution is recorded. No strategy is generated, no AI is called and the development backtests are reused, never re-run.")} ${t("Robustness dataset")}: ${label}.`,
        confirmLabel: t("Prepare"), run: (reauth) => researchApi.campaignRobustness(c.key, dataset, reauth) });
    } else if (a.action === "continuation") {
      setContinueOpen(true); // the continuation needs the operator's model and budget: open its form
      document.getElementById(`continue-${c.key}`)?.scrollIntoView?.({ behavior: "smooth", block: "start" });
    }
  };
  return (
    <QueryView query={detail}>{(c: CampaignSummary) => {
      const name = (v: string) => (c.names[v] ? `${c.names[v].strategy_id} v${c.names[v].version}` : short(v));
      const outcome = c.outcome;
      const view = c.outcome_view;
      const ai = c.ai ?? [];
      const technical = view?.technical_failures ?? [];
      const evo = c.evolution;
      const opt = c.optimization;
      const gs = c.generation_summary;
      const tok = (n: number | null | undefined) => (n == null ? DASH : n.toLocaleString("en-US"));
      const genOf = (v: string) => c.generated.find((g) => g.version === v);
      const runsV2 = Object.values(c.evaluations).flatMap((e) => (e.stages.development?.runs ?? [])
        .filter((r) => r.benchmark_v2).map((r) => ({ version: e.strategy_version, run: r })));
      const runsDev = Object.values(c.evaluations).flatMap((e) => (e.stages.development?.runs ?? [])
        .filter((r) => r.development_diagnostics).map((r) => ({ version: e.strategy_version, run: r })));
      return (
        <div className="space-y-3 rounded border border-line p-3" data-testid="campaign-detail">
          {"next_action" in c ? (
            <>
              <NextAction action={noFurtherStep(c) && c.next_action?.action === "continuation" ? null : c.next_action} onRun={(a) => runNext(c, a)} />
              <NextActionInfo items={operatorActions(c, t).filter((i) => i.id === "incomplete" || i.id === "open")} />
            </>
          ) : <NeedsAction items={operatorActions(c, t)} />}
          <CampaignProgressHeader c={c} />
          <ResearchWorkflowPanel c={c} name={name} />
          {c.population && <PopulationPanel c={c} name={name} />}
          {c.lifecycle_view && <CampaignLifecycle view={c.lifecycle_view} />}
          <KeyValue items={[
            [t("Campaign"), `${c.key} · ${c.name}`],
            [t("Status"), ["completed", "stopped_limit"].includes(c.status) ? `${t(c.status)} · ${t(completionNote(c))}` : t(c.status)],
            ...(c.campaign_lineage ? [[t("Campaign lineage"), `${c.campaign_lineage.map((x) => x.key).join(" → ")} · ${t("root campaign")}: ${c.root_name ?? DASH}`] as [string, string]] : []),
            ...(c.generation ? [[t("Research mode"), c.generation.research_mode && c.generation.research_mode !== "ai" ? t(RESEARCH_MODE_LABEL[c.generation.research_mode])
              : c.generation.hybrid ? t("Hybrid (AI structure + Python parameter exploration)") : t("AI only")] as [string, string]] : []),
            ...(c.budget?.next_call ? [[t("Next AI request"), `${c.budget.next_call.model} · ${c.budget.next_call.effort} · ${c.budget.next_call.output_tokens.toLocaleString("en-US")} ${t("output tokens")}`
              + (c.budget.next_call.output_usd != null ? ` · ${t("output alone")} ${formatNumber(c.budget.next_call.output_usd, 2)} USD` : "")
              + (c.budget.next_call.last_reserved_usd != null ? ` · ${t("last reserved worst case")} ${formatNumber(c.budget.next_call.last_reserved_usd, 4)} USD` : "")] as [string, string]] : []),
            ...(c.allocation && (c.generation || c.allocation.rounds > 0) ? [[t("Allocation"),
              // local research: no AI versions (initial 0, no improvement reserve); the evolution finalists take the version slots
              c.generation?.research_mode === "local" && c.allocation.finalists != null
                ? `${c.allocation.total} ${t("versions")} · ${t("Evolution finalists")}: ${c.allocation.finalists}`
                  + (c.allocation.unallocated != null ? ` · ${c.allocation.unallocated} ${t("unallocated")}` : "")
                : `${c.allocation.initial} ${t("initial")} · ${c.allocation.reserved_for_improvement} ${t("reserved for improvement")} · ${c.allocation.rounds} ${t("improvement rounds")} · ${c.allocation.per_round} ${t("per round")}`
                  + (c.allocation.finalists != null ? ` · ${t("Finalists")}: ${c.allocation.finalists}` : "")] as [string, string]] : []),
            // SF2.1: reserved capacity, never a promise that a round runs (that needs an eligible parent: the stop rules);
            // the rounds that ran are the generation summary's
            ...(c.allocation && c.allocation.rounds > 0 && c.allocation.rounds_possible != null ? [[t("Effective improvement rounds"), `${c.allocation.reserved_for_improvement} ${t("versions reserved for the configured AI rounds")} · ${t("at most")} ${c.allocation.rounds_possible} ${t("possible")} (${t("configured")} ${c.allocation.rounds})`
              + (c.generation_summary ? ` · ${c.generation_summary.improvement_rounds} ${t("done")}` : "")
              + (c.allocation.rounds_possible < c.allocation.rounds ? ` · ${t("the version reserve ends the loop first")}` : "")] as [string, string]] : []),
            ...(c.continuation ? [[t("Continuation of"), `${c.continuation.of} · ${c.continuation.parent ? `${t("starting parent")} ${name(c.continuation.parent)}` : t("parents chosen by merit")}`] as [string, string]] : []),
            ...(c.continued_by ? [[t("Continued by"), c.continued_by] as [string, string]] : []),
            ...(evo && (c.generation || evo.improvement.rounds > 0) ? [
              [t("Elite candidate"), evo.elite ? `${name(evo.elite.version)} · ${t("stress net")} ${formatNumber(evo.elite.merit?.stress_net ?? null, 2)} · ${evo.elite.merit?.trades_min ?? DASH} ${t("trades")}` : t("none (no version meets the parent sample)")] as [string, string],
              [t("Parent selection"), evo.last_selection?.kind ? `${t(PARENT_KIND[evo.last_selection.kind] ?? evo.last_selection.kind)} · ${evo.last_selection.version ? name(evo.last_selection.version) : DASH} · ${evo.last_selection.reason ?? ""}` : DASH] as [string, string],
              [t("Improvement status"), `${evo.improvement.rounds} ${t("improvement rounds")} · ${evo.improvement.rounds_without_improvement} ${t("without an improved child")} (${t("stagnation stop at")} ${evo.improvement.stagnation_limit})`] as [string, string],
              [t("Trade-count evolution"), evo.trade_series.length ? evo.trade_series.map((x) => x.trades_min ?? DASH).join(" → ") : DASH] as [string, string],
              [t("Backtests"), `${evo.evidence.inherited} ${t("inherited (reused, never re-run)")} · ${evo.evidence.new} ${t("newly executed")}`] as [string, string],
            ] : []),
            [t("Planned backtests"), c.progress.planned],
            [t("Progress"), Object.entries(c.progress.by_state).map(([k, v]) => `${t(k)} ${v}`).join(" · ") || DASH],
            [t("Outcome"), view ? `${t(view.result)} · ${t(EVALUATION_LABEL[view.evaluation] ?? view.evaluation)}` : t("not finished")],
            ...(view?.backtests ? [[t("Backtest evidence"), `${view.backtests.with_evidence} ${t("of")} ${view.backtests.runs} ${t("runs with evidence")} · ${view.backtests.technical_failures} ${t("backtest failures")}`] as [string, string]] : []),
            ...(gs?.tokens && gs.requests > 0 ? [[t("AI usage (measured, provider-reported)"), `${tok(gs.tokens.input_tokens)} ${t("input")} · ${tok(gs.tokens.output_tokens)} ${t("output")} · ${tok(gs.tokens.thinking_tokens)} ${t("thinking")} · ${t("cache")} ${tok(gs.tokens.cache_creation_input_tokens)} ${t("written")} / ${tok(gs.tokens.cache_read_input_tokens)} ${t("read")} · ${formatNumber(gs.cost_usd ?? 0, 4)} USD ${t("recorded")}`] as [string, string]] : []),
            ...(opt && opt.mode === "hybrid" ? [[t("Python optimization"), `${opt.versions.python} ${t("versions")} · 0 USD ${t("API cost")} · ${opt.used} ${t("of")} ${opt.limits.max_optimization_variants} ${t("optimization variants used")}`] as [string, string]] : []),
            ...(opt?.capacity ? [[t("Remaining capacity"), `${opt.capacity.versions_left} ${t("versions")} · ${opt.capacity.backtests_left} ${t("backtests")}` + (opt.capacity.ai_reserve != null ? ` · ${opt.capacity.ai_reserve} ${t("versions reserved for the configured AI rounds")}` : "")] as [string, string]] : []),
            ...(c.generation_summary && c.generation_summary.requests > 0 ? [[t("AI requests"), `${c.generation_summary.requests} · ${c.generation_summary.failed} ${t("failed")} · ${c.generation_summary.recovered} ${t("recovered")}`
              + ` · ${t("failed calls cost")} ${formatNumber(c.generation_summary.failed_cost_usd, 4)} USD · ${c.generation_summary.improvement_rounds} ${t("improvement rounds")} · ${c.generation_summary.technical_attempts} ${t("technical attempts")}`] as [string, string]] : []),
            ...(c.recovery ? [[t("Recovery of"), `${c.recovery.of} · ${t("attempt")} ${c.recovery.attempt} · ${c.recovery.failed.length} ${t("failed jobs")}`] as [string, string]] : []),
            ...(c.recovered_by ? [[t("Recovered by"), c.recovered_by] as [string, string]] : []),
            ...(c.methodology_change ? [[t("Methodology change"), `${t("gap policy")} ${c.methodology_change.gap_policy.from ?? t("legacy")} → ${c.methodology_change.gap_policy.to} · ${c.methodology_change.reason}`] as [string, string]] : []),
          ]} />
          {view && view.runs > 0 && <OutcomeSeparation view={view} outcome={outcome} />}
          {view && view.evaluation !== "complete" && (
            <Notice tone="warn" title={t("No financial conclusion")}>
              {st(view.summary)}
              {view.derived_at_read && ` ${t("Recorded as")} ${t(view.recorded_result)}; ${t("read with the rc2 rule (the record is unchanged).")}`}
            </Notice>
          )}
          {ai.length > 0 && (
            <DataTable rows={ai} rowKey={(r) => r.id} dense columns={[
              { key: "kind", header: "AI request", cell: (r) => t(r.kind === "generate" ? "generation" : "improvement") },
              { key: "source", header: "Improves", cell: (r) => (r.source ? name(r.source) : DASH) },
              { key: "status", header: "Status", cell: (r) => <Badge tone={r.status === "done" ? "ok" : ["refused", "failed", "interrupted"].includes(r.status) ? "warn" : "info"}>{t(r.status)}</Badge> },
              { key: "versions", header: "New versions", align: "right", cell: (r) => (r.versions ?? []).length },
              { key: "refused", header: "Refused proposals", align: "right", cell: (r) => (r.refused_candidates ?? 0) + (r.refusals?.feasibility ?? 0) },
              { key: "cost", header: "Cost (USD)", align: "right", cell: (r) => formatNumber(r.cost_usd ?? 0, 4) },
              { key: "tokens", header: "Tokens in / out / thinking", align: "right", cell: (r) => (r.usage ? `${tok(r.usage.input_tokens)} / ${tok(r.usage.output_tokens)} / ${tok(r.usage.thinking_tokens)}` : DASH) },
              { key: "cache", header: "Cache written / read", align: "right", cell: (r) => (r.usage ? `${tok(r.usage.cache_creation_input_tokens)} / ${tok(r.usage.cache_read_input_tokens)}${r.usage.prompt_cache ? "" : ` (${t("no cache")})`}` : DASH) },
              { key: "context", header: "Context (lessons, bytes)", align: "right", cell: (r) => (r.context ? `${r.context.lessons[0]} → ${r.context.lessons[1]} · ${tok(r.context.lesson_bytes[0])} → ${tok(r.context.lesson_bytes[1])}` : DASH) },
              { key: "recovery", header: "Recovery", wrap: true, cell: (r) => (r.recovery ? `${t("compact retry")} · ${t("effort")} ${r.recovery.effort[0]} → ${r.recovery.effort[1]} · ${t("versions")} ${r.recovery.candidates[0]} → ${r.recovery.candidates[1]}`
                : r.retry?.queued ? t("retry queued") : r.retry?.reason ? st(r.retry.reason) : DASH) },
              { key: "error", header: "Reason", wrap: true, cell: (r) => (r.error ? st(r.error) : DASH) },
            ]} />
          )}
          <IdeaChecks requests={ai} />
          {c.effective_allocation && (
            <TechDetails summary={`${t("Effective allocation (server)")} · ${c.effective_allocation.backtests_per_version} ${t("backtests per version")}`}>
              <EffectiveAllocationPanel ea={c.effective_allocation} local={c.generation?.research_mode === "local"}
                executed={{ planned: c.progress.planned, done: (c.progress.by_state.succeeded ?? 0) + (c.progress.by_state.failed ?? 0) }} />
            </TechDetails>
          )}
          {(c.lineage ?? []).length > 0 && (
            <TechDetails summary={`${t("Improvement history")} · ${(c.lineage ?? []).length} · ${new Set((c.lineage ?? []).map((x) => x.mechanism)).size} ${t("mechanisms")}`}>
              <DataTable rows={c.lineage ?? []} rowKey={(x) => x.version} dense columns={[
                { key: "gen", header: "Generation", align: "right", cell: (x) => x.generation },
                { key: "origin", header: "Origin", cell: (x) => t(originLabel(genOf(x.version)?.origin)) },
                { key: "changes", header: "Parameter changes", wrap: true, cell: (x) => { const ch = genOf(x.version)?.optimization?.changes; return ch?.length ? ch.map((d) => `${d.path.replace(/^exits\./, "")} ${d.from} → ${d.to}`).join(", ") : DASH; } },
                { key: "child", header: "Version", cell: (x) => name(x.version) },
                { key: "parent", header: "Parent", cell: (x) => (x.parent ? name(x.parent) : DASH) },
                { key: "base", header: "Base net (parent → child)", align: "right", cell: (x) => `${formatNumber(x.parent_merit?.base_net ?? null, 2)} → ${formatNumber(x.child_merit?.base_net ?? null, 2)}` },
                { key: "stress", header: "Stress net (parent → child)", align: "right", cell: (x) => `${formatNumber(x.parent_merit?.stress_net ?? null, 2)} → ${formatNumber(x.child_merit?.stress_net ?? null, 2)}` },
                { key: "trades", header: "Trades (parent → child)", align: "right", cell: (x) => `${x.parent_merit?.trades_min ?? DASH} → ${x.child_merit?.trades_min ?? DASH}` },
                { key: "improved", header: "Improved", cell: (x) => (x.improved == null ? DASH : <Badge tone={x.improved ? "ok" : "warn"}>{t(x.improved ? "yes" : "no")}</Badge>) },
                { key: "lineage", header: "Mechanism", cell: (x) => { const v = x.variation ?? x.lineage; return t(v ? (VARIATION[v] ?? v) : DASH); } },
                { key: "exec", header: "Execution", cell: (x) => t(x.execution === "mql5_verified" ? "MQL5 verified" : x.execution === "research_engine_only" ? "research engine only" : DASH) },
              ]} />
            </TechDetails>
          )}
          {evo && evo.candidates.length > 0 && (c.generation || evo.improvement.rounds > 0) && (
            <TechDetails summary={`${t("Parent selection")} · ${evo.candidates.filter((r) => r.selectable).length} ${t("eligible")} · ${t("parent sample")} ${evo.parent_sample} ${t("trades")}`}>
              <DataTable rows={evo.candidates} rowKey={(r) => r.version} dense columns={[
                { key: "rank", header: "Rank", align: "right", cell: (r) => r.rank },
                { key: "version", header: "Version", cell: (r) => <>{name(r.version)}{r.elite && <> <Badge tone="ok">{t("elite")}</Badge></>}</> },
                { key: "kind", header: "Class", cell: (r) => <Badge tone={r.selectable ? "info" : "neutral"}>{t(PARENT_KIND[r.kind] ?? r.kind)}</Badge> },
                { key: "trades", header: "Trades (min)", align: "right", cell: (r) => r.trades_min },
                { key: "attempts", header: "Attempts", align: "right", cell: (r) => `${r.attempts}${r.technical_attempts ? ` (+${r.technical_attempts} ${t("technical")})` : ""}` },
                { key: "stress", header: "Stress net", align: "right", cell: (r) => formatNumber(r.stress_net, 2) },
                { key: "reason", header: "Reason", wrap: true, cell: (r) => r.reason },
              ]} />
              {evo.pareto && evo.pareto.front.length > 0 && (
                <div className="mt-2 space-y-1">
                  <p className="text-xs text-ink-3">{`${t("Pareto front")} · ${evo.pareto.rounds_used} ${t("of")} ${evo.pareto.limit} ${t("Pareto rounds used")} · ${t("research-parent eligibility only, never a qualification")}`}</p>
                  <DataTable rows={evo.pareto.front} rowKey={(r) => r.version} dense columns={[
                    { key: "rank", header: "Rank", align: "right", cell: (r) => r.rank },
                    { key: "version", header: "Version", cell: (r) => <>{name(r.version)}{evo.elite?.version === r.version && <> <Badge tone="ok">{t("elite")}</Badge></>}</> },
                    { key: "stress", header: "Stress net", align: "right", cell: (r) => formatNumber(r.stress_net, 2) },
                    { key: "excess", header: "Random-median excess", align: "right", cell: (r) => formatNumber(r.random_median_excess, 3) },
                    { key: "r", header: "Stress expectancy R", align: "right", cell: (r) => formatNumber(r.stress_expectancy_r, 3) },
                    { key: "dd", header: "Stress drawdown", align: "right", cell: (r) => formatNumber(r.max_drawdown, 2) },
                  ]} />
                </div>
              )}
            </TechDetails>
          )}
          {runsV2.length > 0 && (
            <TechDetails summary={`${t("Advanced")} · ${t("Benchmark v2 diagnostics (non-gating)")}`}>
              <Notice tone="info" title={t("Diagnostic only")}>{t("G2 and every qualification decision use benchmark v1. Benchmark v2 matches the strategy's entry windows and risk sizing; it never changes a gate and never reaches the AI generator.")}</Notice>
              <DataTable rows={runsV2} rowKey={(x) => `${x.version}-${x.run.scenario}`} dense columns={[
                { key: "strategy", header: "Strategy", cell: (x) => `${name(x.version)} · ${x.run.scenario}` },
                { key: "net", header: "Net", align: "right", cell: (x) => formatNumber(x.run.net ?? null, 2) },
                { key: "v1", header: "v1 median / p95", align: "right", cell: (x) => `${formatNumber(x.run.benchmark_median ?? null, 0)} / ${formatNumber(x.run.benchmark_p95 ?? null, 0)}` },
                { key: "v2", header: "v2 risk-matched median / p95", align: "right", cell: (x) => `${formatNumber(x.run.benchmark_v2?.risk_matched?.median ?? null, 0)} / ${formatNumber(x.run.benchmark_v2?.risk_matched?.p95 ?? null, 0)}` },
                { key: "ind", header: "v2 independent side/hold p95", align: "right", cell: (x) => formatNumber(x.run.benchmark_v2?.independent_side_hold?.p95 ?? null, 0) },
                { key: "br", header: "v2 with bracket p95", align: "right", cell: (x) => formatNumber(x.run.benchmark_v2?.bracketed?.p95 ?? null, 0) },
                { key: "above", header: "Above v2 risk-matched p95 (diagnostic)", cell: (x) => { const a = x.run.benchmark_v2?.risk_matched?.strategy_above_p95; return a == null ? DASH : t(a ? "yes" : "no"); } },
              ]} />
            </TechDetails>
          )}
          {runsDev.length > 0 && (
            <TechDetails summary={`${t("Advanced")} · ${t("Development diagnostics (non-gating)")}`}>
              <Notice tone="info" title={t("Diagnostic only")}>{t("Four chronological development blocks with purge and embargo, the empirical rank among the 200 G2 random strategies, concentration and the conditional minimum detectable effect. Reused development data: descriptive only, never a gate and never independent evidence.")}</Notice>
              <DataTable rows={runsDev} rowKey={(x) => `${x.version}-${x.run.scenario}`} dense columns={[
                { key: "strategy", header: "Strategy", cell: (x) => `${name(x.version)} · ${x.run.scenario}` },
                { key: "folds", header: "Block nets", align: "right", cell: (x) => (x.run.development_diagnostics?.fold_nets ?? []).map((n) => formatNumber(n ?? null, 0)).join(" / ") },
                { key: "pos", header: "Positive blocks", align: "right", cell: (x) => `${x.run.development_diagnostics?.positive_folds ?? DASH} / ${(x.run.development_diagnostics?.fold_nets ?? []).length}` },
                { key: "rank", header: "Empirical rank (G2 random)", align: "right", cell: (x) => formatNumber(x.run.development_diagnostics?.empirical_rank ?? null, 3) },
                { key: "day", header: "Best-day share", align: "right", cell: (x) => formatNumber(x.run.development_diagnostics?.top1_day_share ?? null, 2) },
                { key: "mde", header: "MDE (R, conditional)", align: "right", cell: (x) => formatNumber(x.run.development_diagnostics?.mde_r ?? null, 3) },
              ]} />
            </TechDetails>
          )}
          {opt && opt.mode === "hybrid" && (
            <TechDetails summary={`${t("Python parameter exploration")} · ${opt.cycles.length} ${t("cycles")} · ${opt.versions.python} ${t("Python")} / ${opt.versions.ai} ${t("AI")} ${t("versions")}`}>
              <KeyValue items={[
                [t("Limits"), `${opt.limits.optimization_variants_per_parent} ${t("per parent")} · ${opt.limits.max_optimization_variants} ${t("per campaign")} · ${t("AI after")} ${opt.limits.stagnation_cycles} ${t("cycles without progress")}`],
                [t("Cycles without progress"), `${opt.stagnation} / ${opt.limits.stagnation_cycles}`],
                [t("Next exploration"), opt.next?.parent ? `${name(opt.next.parent)} · ${opt.next.k} ${t("variants")}` : (opt.next?.none ?? DASH)],
              ]} />
              {opt.cycles.length > 0 && (
                <DataTable rows={opt.cycles} rowKey={(x) => `${x.at}-${x.parent}`} dense columns={[
                  { key: "tech", header: "Technical", cell: (x) => ((x.technical ?? []).length ? <Badge tone="warn">{`${(x.technical ?? []).length} ${t("technical failures")}`}</Badge> : DASH) },
                  { key: "at", header: "Time", cell: (x) => x.at.slice(0, 16) },
                  { key: "parent", header: "Parent", cell: (x) => name(x.parent) },
                  { key: "variants", header: "Variants", align: "right", cell: (x) => `${x.versions.length} / ${x.requested ?? x.points.length}` },
                  { key: "skipped", header: "Skipped", align: "right", cell: (x) => (x.skipped ?? []).length },
                  { key: "progress", header: "Progress", cell: (x) => (x.progress == null ? t("evaluating")
                    : x.improved ? t("improved (D2)") : (x.pareto ?? []).length ? t("Pareto candidate") : t("no progress")) },
                ]} />
              )}
              {opt.escalations.length > 0 && (
                <ul className="mt-2 space-y-1 text-xs">
                  {opt.escalations.map((e) => <li key={e.request}>{e.at.slice(0, 16)} · {t("AI asked")}: {e.reason} ({name(e.parent)})</li>)}
                </ul>
              )}
              <p className="mt-1 text-xs text-ink-3">{t("Python variants are research versions like any other: base and combined stress, counted in N_sel and N_raw; research-parent eligibility is never a qualification.")}</p>
            </TechDetails>
          )}
          {["completed", "stopped_limit"].includes(c.status) && !c.continued_by && c.generation && c.generation.research_mode !== "local" && !noFurtherStep(c) && (
            <div id={`continue-${c.key}`}><TechDetails key={continueOpen ? "open" : "closed"} defaultOpen={continueOpen} summary={t("Continue Research")}><ContinueResearch c={c} ask={ask} name={name} /></TechDetails></div>
          )}
          {c.recoverable > 0 && (
            <div className="space-y-2">
              <div className="flex items-center gap-3">
                <Button onClick={() => recover(c.key, c.recoverable, !c.evaluation?.gap_policy && reevaluate ? CURRENT_GAP_POLICY : undefined)}><T>Prepare recovery campaign</T></Button>
                <span className="text-xs text-ink-3">{c.recoverable} {t("technically failed jobs can be retried after the correction.")}</span>
              </div>
              {!c.evaluation?.gap_policy && (
                <label className="flex items-start gap-2 text-xs">
                  <input type="checkbox" checked={reevaluate} onChange={(e) => setReevaluate(e.target.checked)} aria-label={t("Re-evaluate under the current gap policy (WA-1, source_minutes/1)")} />
                  <span><b>{t("Re-evaluate under the current gap policy (WA-1, source_minutes/1)")}</b> · {t("Development is re-run under the new rule before robustness; old evidence is kept.")}</span>
                </label>
              )}
            </div>
          )}
          <CapabilitiesPanel c={c} name={name} />
          {c.robustness_resumption && <RobustnessResumption c={c} ask={ask} name={name} />}
          {c.robustness.substitution && (
            <Notice tone="info" title={t("Robustness dataset substituted")}>
              {`${t("Robustness resumption of")} ${c.robustness.substitution.of}: ${dsShort(c.robustness.substitution.from)} → ${dsShort(c.robustness.substitution.to)} (${c.robustness.substitution.dataset.source}, ${c.robustness.substitution.dataset.first_utc.slice(0, 10)} – ${c.robustness.substitution.dataset.last_utc.slice(0, 10)}). ${t("Reason")}: ${c.robustness.substitution.reason.map((r) => t(CAPABILITY[r] ?? r)).join(", ")}. ${t("The same immutable versions; development evidence reused, never re-run.")}`}
            </Notice>
          )}
          {c.progress.problems.length > 0 && <Notice tone="warn" title={t("Inputs not resolved")}>{c.progress.problems.map((p) => Object.values(p).join(" · ")).join("; ")}</Notice>}
          {outcome?.reason && <Notice tone="warn" title={t("Outcome")}>{outcome.reason}</Notice>}
          <DataTable rows={Object.values(c.evaluations)} rowKey={(e) => e.strategy_version} dense columns={[
            { key: "strategy", header: "Strategy", cell: (e) => name(e.strategy_version) },
            { key: "dev", header: "Development screen", cell: (e) => stageText(t, e.stages.development, "not planned") },
            { key: "rob", header: "Robustness", cell: (e) => stageText(t, e.stages.robustness, "not run") },
            { key: "trades", header: "Trades (gating)", align: "right", cell: (e) => e.stages.development?.runs.find((r) => r.role === "gating")?.trades ?? DASH },
            { key: "r", header: "Expectancy R (gating)", align: "right", cell: (e) => formatNumber(e.stages.development?.runs.find((r) => r.role === "gating")?.expectancy_r ?? null, 3) },
            { key: "qual", header: "Qualification", cell: (e) => { const q = qualification(c, e.strategy_version); return <Badge tone={q in VERDICT_TONE ? verdictTone(q) : q === "rejected" ? "bad" : q === "incomplete" ? "warn" : "info"}>{t(verdictLabel(q))}</Badge>; } },
            { key: "gates", header: "Failed gates", wrap: true, cell: (e) => failedGates(c, e.strategy_version).join("; ") || DASH },
            { key: "g2", header: "G2", cell: (e) => { const g = e.stages.development?.runs.find((r) => r.role === "gating")?.g2_pass; return g == null ? DASH : t(g ? "pass" : "fail"); } },
          ]} />
          {outcome && (
            <>
              <DataTable rows={outcome.candidates} rowKey={(x) => x.strategy_version} dense empty={<EmptyState compact title="No candidate" />} columns={[
                { key: "rank", header: "Rank", cell: (x) => outcome.candidates.indexOf(x) + 1 },
                { key: "strategy", header: "Candidate", cell: (x) => name(x.strategy_version) },
                { key: "verdict", header: "Verdict", cell: (x) => { const q = verdictOf(c, x.strategy_version); return q ? <Badge tone={verdictTone(q)}>{t(verdictLabel(q))}</Badge> : DASH; } },
                { key: "robust", header: "Robustness", cell: (x) => t(x.robustness ?? "not run") },
                { key: "r", header: "Worst expectancy R", align: "right", cell: (x) => formatNumber(x.worst_expectancy_r, 3) },
                { key: "pf", header: "Worst profit factor", align: "right", cell: (x) => formatNumber(x.worst_profit_factor, 2) },
              ]} />
              <TechDetails summary={t("Financial failure reasons")}>
                <ul className="space-y-1 text-xs">
                  {[...outcome.rejected, ...outcome.incomplete].filter((x) => x.reasons.some((r) => !r.includes(": job "))).map((x) => (
                    <li key={x.strategy_version}><b>{name(x.strategy_version)}</b>: {x.reasons.filter((r) => !r.includes(": job ")).join("; ")}</li>
                  ))}
                  {![...outcome.rejected, ...outcome.incomplete].some((x) => x.reasons.some((r) => !r.includes(": job "))) && <li>{DASH}</li>}
                </ul>
              </TechDetails>
              {technical.length > 0 && (
                <TechDetails summary={`${t("Technical failures (no evidence, not a strategy result)")} · ${technical.filter((x) => x.stage === "generation").length} ${t("AI requests")} · ${technical.filter((x) => x.stage !== "generation").length} ${t("backtests")}`}>
                  <ul className="space-y-1 text-xs">
                    {technical.map((x, i) => (
                      <li key={`${x.strategy_version}-${x.scenario}-${i}`}>
                        <b>{x.strategy_version ? name(x.strategy_version) : DASH}</b> · {x.scenario}: {st(x.reason)} <span className="text-ink-3">({x.code}{x.detail ? `: ${x.detail}` : ""})</span>
                      </li>
                    ))}
                  </ul>
                </TechDetails>
              )}
              <TechDetails summary={t("Exploratory PAPER eligibility")}>
                <ul className="space-y-1 text-xs">
                  {(outcome.exploratory_paper ?? []).map((p) => <li key={p.strategy_version}>{name(p.strategy_version)}: {p.eligible ? t("eligible (operator approval, non-executing)") : t("not eligible")} · {p.reason}</li>)}
                </ul>
                <p className="mt-1 text-xs text-ink-3">{outcome.exploratory_paper?.[0]?.label}</p>
              </TechDetails>
            </>
          )}
          <TechDetails summary={t("Lineage and improvement iterations")}>
            <ul className="space-y-1 text-xs">
              {c.generated.map((g) => <li key={g.version}>{name(g.version)} ← {g.parent ? name(g.parent) : g.origin === "local_evolution" ? t("Local evolution") : t("generated")} {g.hypothesis ? `· ${g.hypothesis}` : ""}</li>)}
              {c.iterations.map((i) => <li key={i.at}>{i.at.slice(0, 16)} · {name(i.source)} → {i.version ? name(i.version) : (i.result ?? DASH)} {i.hypothesis ? `(${i.hypothesis})` : ""}</li>)}
              {!c.generated.length && !c.iterations.length && <li>{DASH}</li>}
            </ul>
          </TechDetails>
          <TechDetails summary={t("Run details and events")}>
            <pre className="overflow-x-auto whitespace-pre-wrap text-[11px] text-ink-3">{JSON.stringify({ events: c.events, evaluations: c.evaluations }, null, 1)}</pre>
          </TechDetails>
        </div>
      );
    }}</QueryView>
  );
}

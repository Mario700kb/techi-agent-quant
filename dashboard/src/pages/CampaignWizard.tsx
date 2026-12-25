// P2-02: the campaign creation wizard (/research/new). Three steps over the existing AI-generation form logic
// (resolveGeneration): 1 objective, instrument, timeframe and style; 2 AI agent, research mode, allocation and budget;
// 3 datasets, costs and the resolved configuration. A live chip asks the server whether create would accept the body
// (POST /research/campaigns/validate: the same problems, never recorded). Creating still needs the reauth and the
// explicit budget the operator typed; nothing here raises a limit or starts anything.
import { oneByOne } from "../api/hooks";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { aiConfig, api, researchApi } from "../api/client";
import type { CampaignConfigView, CampaignInput, CampaignLimits, CampaignValidation, DirectorSettings, EvolutionSettings, InformationLevel, LabPreview, MarketIntelligenceView, ResearchMode, StyleAvailability } from "../api/types";
import { TechDetails } from "../components/kit";
import { KeyValue, Notice, PageHeader, QueryView, Badge, Button, Card } from "../components/ui";
import { FIELD, errorText, useReauth, useWindowOpen } from "../components/reauth";
import { DASH, formatNumber } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import {
  AcknowledgeUnavailable, DIRECTOR_BOUNDS, DIRECTOR_DEFAULTS, FITNESS_NOTICE, FITNESS_V2, LEARNING_WARNING, SEARCH_LEARNING, SEARCH_LEARNING_NOTICE, directorProblems, EVOLUTION_ADVANCED, EVOLUTION_BASIC, EVOLUTION_BOUNDS, EVOLUTION_DEFAULTS, EffectiveAllocationPanel, LifecycleEnvelope, RESEARCH_MODE_LABEL, MECHANISM_DEFAULTS, MECHANISM_DIRECTIONS, MECHANISM_FAMILIES, OBJECTIVE_NOTE, PREFERENCE_BOUNDS, SF22_OPERATOR_TEXT, isSf22, mechanismProblems, evolutionProblems, EvaluationResolutionPanel, HybridBacktestsNotice, NO_SERVER_FACTS, OPTIMIZATION_DEFAULTS,
  PENDING_TEXT, SF22_LEARNING_NOTICE, StyleSelect, learnFacts, outputLimit, resolutionFor, resolveGeneration, serverAllocationText, styleDevelopment, useCampaignValidation, useStoreInputs,
  type CampaignCheck, type GenerationChoice, type PendingFact, type ServerFacts,
  RESEARCH_PROTOCOLS, SEED_SEMANTICS, FORMAL_SEED,
} from "./ResearchCampaigns";

/** The wizard's presets: a starting point only; every value stays editable and the server validates the result. */
export const WIZARD_PRESETS = [
  { id: "hybrid_default", label: "Hybrid default", hybrid: true, max_generated: 8, max_iterations: 2, max_ai_usd: 5 },
  { id: "ai_small", label: "AI only small", hybrid: false, max_generated: 4, max_iterations: 1, max_ai_usd: 2 },
  { id: "hybrid_wide", label: "Hybrid wide exploration", hybrid: true, max_generated: 12, max_iterations: 3, max_ai_usd: 10 },
] as const;
export type WizardPreset = (typeof WIZARD_PRESETS)[number];

/** The allocation the creation rules accept (mirrors campaign_wizard.auto_allocation; the server validates it):
 * one reserved version per AI round, about half of the rest for Python exploration in Hybrid (at least one), the
 * initial generation takes the remainder (at least one); the size is raised to the smallest valid one if needed. */
export function autoAllocation(maxGenerated: number, maxIterations: number, hybrid: boolean,
  optCap = OPTIMIZATION_DEFAULTS.campaign, hardTotal = 20, hardRounds = 5, finalists = 0, local = false, requestedFinalists = finalists) {
  const rounds = Math.max(0, Math.min(Math.trunc(maxIterations), hardRounds));
  let total = Math.max(1, Math.min(Math.trunc(maxGenerated), hardTotal));
  // SF2.1: an evolution's finalists need their own capacity. MI-W4: in Local mode too (the server's auto_allocation counts
  // the requested finalists of every evolution mode), so the maximum versions never fall below the requested finalists
  const held = local ? requestedFinalists : finalists;
  // Local research has no initial AI generation: no initial slot is reserved (5 finalists = 5 versions; server rule)
  const need = Math.max(1, (local ? 0 : 1) + rounds + (hybrid ? 1 : 0) + held);
  const raised = total < need;
  if (raised) total = Math.min(need, hardTotal);
  const python = hybrid ? Math.min(Math.max(1, Math.floor((total - rounds - held) / 2)), optCap) : 0;
  const initial = Math.max(total - rounds - python - held, 1);
  // the server's own report for this configuration (campaigns.allocation with the generation): local research makes no AI
  // request, so it has no initial AI versions and no improvement reserve, and the finalists take the version slots.
  // ``initial_generated`` stays the limits value the body carries (the server ignores it for local research).
  const preview = local
    ? { total, initial: 0, reserved_for_improvement: 0, rounds: 0, per_round: 1, finalists: Math.min(requestedFinalists, total),
      finalists_requested: requestedFinalists, unallocated: total - Math.min(requestedFinalists, total) }
    : { total, initial, reserved_for_improvement: total - initial - finalists, rounds, per_round: 1,
      ...(finalists > 0 ? { finalists, finalists_requested: requestedFinalists, unallocated: 0 } : {}) };
  return { max_generated: total, max_iterations: rounds, initial_generated: initial, max_variants_per_round: 1, python, raised, preview };
}

const STEPS = ["Objective and market", "AI agent and budget", "Datasets, costs and review"] as const;

/** SF2: the research modes the wizard offers, each with its one-line explanation */
export const RESEARCH_MODES: Array<{ id: ResearchMode; hint: string }> = [
  { id: "ai", hint: "The AI agent proposes strategies and improves them in rounds (the existing workflow)." },
  { id: "local", hint: "A local genetic search over one template's structured mechanism families (Strategy Factory 2.2): makes no AI request and has no AI cost." },
  { id: "hybrid_evolution", hint: "AI-generated strategies seed the local genetic search over structured mechanism families (Strategy Factory 2.2); the AI budget applies." },
];
const EVOLUTION_NOTICE = "Exploratory screening on 2024 data; at most ten finalists get one look at 2025 and then the existing formal evaluation. Screening results are never qualification evidence.";
const LOCAL_NO_AI = "Local algorithmic research makes no AI request";
/** MI-W8: what Strategy Factory 2.2 is (evolution.controller: structured mechanism families, search-window learning or none) */
const SF22_NOTICE = "Strategy Factory 2.2 builds every rule set from the structured mechanism families you check below and classifies it by its mechanism; learning uses the 2024 search window only, or is off.";
/** MI: the information levels of SF2.2 research (features.registry.INFORMATION_LEVELS) */
export const INFORMATION_LABEL: Record<InformationLevel, string> = {
  price_only: "Price only", price_regimes: "Price and market regimes", price_regimes_external: "Price, regimes and external data",
};
const MI_TEXT = "Optional: the market information the structured research may use (default: price only). Availability, feature provenance, coverage and warnings come from the server.";

/** MI: the operator's information level if the server offers it as available, else price_only (never an unavailable level) */
export function informationLevel(mi: MarketIntelligenceView | null | undefined, wanted: InformationLevel | null | undefined): InformationLevel {
  return wanted && mi?.options.some((o) => o.id === wanted && o.available) ? wanted : "price_only";
}
const show = (v: unknown): string => (v == null ? DASH : typeof v === "string" || typeof v === "number" ? String(v) : JSON.stringify(v));

/** MI: the Market Intelligence section of SF2.2 evolution research: the server's options (an unavailable one is disabled
 * with its reason) and feature sets (status, provenance, coverage, stale / missing warnings). */
export function MarketIntelligenceSection({ mi, value, onChange }: { mi: MarketIntelligenceView; value: InformationLevel; onChange: (v: InformationLevel) => void }) {
  const t = useT();
  const st = useServerText();
  return (
    <div className="space-y-2 rounded border border-line p-2" data-testid="wizard-market-intelligence">
      <span className="text-xs text-ink-2"><b><T>Market Intelligence</T></b> · {t(MI_TEXT)}</span>
      <div className="space-y-1" role="radiogroup" aria-label={t("Information level")}>
        {mi.options.map((o) => (
          <label key={o.id} className="flex items-start gap-2 text-xs text-ink-2">
            <input type="radio" name="information-level" value={o.id} checked={value === o.id} disabled={!o.available}
              aria-label={t(INFORMATION_LABEL[o.id] ?? o.id)} onChange={() => onChange(o.id)} />
            <span><b>{t(INFORMATION_LABEL[o.id] ?? o.id)}</b>{o.feature_sets.length > 0 && ` · ${o.feature_sets.join(", ")}`}
              {!o.available && <span className="text-ink-3" data-testid={`information-unavailable-${o.id}`}>{` · ${t("unavailable")}: ${o.reason ? st(o.reason) : DASH}`}</span>}</span>
          </label>
        ))}
      </div>
      {mi.feature_sets.length > 0 && (
        <ul className="list-disc space-y-1 pl-4 text-xs text-ink-3" data-testid="wizard-feature-sets">
          {mi.feature_sets.map((f) => (
            <li key={f.id}>
              <Badge tone={f.status === "available" || f.status === "accepted" ? "ok" : "warn"}>{t(f.status)}</Badge>{` ${f.id}`}
              {f.description && ` · ${st(f.description)}`}
              {` · ${t("provenance")}: ${show(f.provenance)} · ${t("coverage")}: ${show(f.coverage)}`}
              {(f.warnings ?? []).map((w) => <span key={w} className="block text-amber-600">{st(w)}</span>)}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** MI-W6: the request a server allocation suggestion answers (the operator's inputs, never the body it produced) */
type ServerSuggestion = { key: string; limits: Partial<CampaignLimits> };

type RobustnessSuggestion = NonNullable<CampaignValidation["suggestions"]["robustness"]>;

/** WS-F: a style's timeframe for the chosen instrument: the current one when the style allows it, else the first
 * timeframe of the style that a generator-ready template offers (shown in the select, never applied silently). */
export function styleTimeframe(styles: StyleAvailability | null | undefined, style: string | null, timeframes: string[], current: string): string {
  const profile = styles?.profiles.find((x) => x.id === style);
  if (!profile || profile.timeframes.includes(current)) return current;
  const usable = (tf: string) => profile.timeframes.includes(tf) && profile.timeframe_status?.[tf]?.available !== false;
  return timeframes.find(usable) ?? current;
}

export function CampaignWizardPage() {
  const config = useQuery({ queryKey: ["research-campaign-config"], queryFn: api.researchCampaignConfig, staleTime: 60_000 });
  return (
    <>
      <PageHeader title="New research campaign" description="Three steps: what to research, which AI agent and budget, then the datasets and costs. The server checks the configuration as you go; nothing is recorded until you create it (with your password and code)." />
      <QueryView query={config}>{(data) => <Wizard config={data} />}</QueryView>
    </>
  );
}

function Wizard({ config }: { config: CampaignConfigView }) {
  const t = useT();
  const st = useServerText();
  const navigate = useNavigate();
  const models = config.generation.models ?? [];
  const templates = config.generation.templates ?? [];
  const instruments = [...new Set(templates.map((x) => x.instrument ?? "XAUUSD"))];
  const inputs = useQuery({ queryKey: ["research-inputs"], queryFn: ({ signal }) => oneByOne(api.researchInputs, signal), staleTime: 60_000 });
  const overview = useQuery({ queryKey: ["research-overview"], queryFn: api.researchOverview, staleTime: 30_000 });
  const reauth = useReauth(useWindowOpen(overview.data?.reauth_expires_at ?? null), [["research-campaigns"]]);
  const [step, setStep] = useState(0);
  const [preset, setPreset] = useState<string>(WIZARD_PRESETS[0].id);
  const [auto, setAuto] = useState(true);
  const [automatic, setAutomatic] = useState<boolean | null>(null);
  const [choice, setChoice] = useState<GenerationChoice>(() => {
    const instrument = instruments[0] ?? "XAUUSD";
    const p = WIZARD_PRESETS[0];
    return { name: "", instrument, timeframe: templates.find((x) => (x.instrument ?? "XAUUSD") === instrument)?.timeframe ?? "",
      model: models.find((m) => m.default)?.id ?? models[0]?.id ?? "", objective: "", max_generated: p.max_generated, max_ai_usd: p.max_ai_usd,
      effort: null, max_iterations: p.max_iterations, max_backtests: null, max_duration_hours: null, evaluation: null, hybrid: p.hybrid, style: null,
      research_mode: "ai", template: null, evolution: Object.fromEntries(EVOLUTION_BASIC.map((k) => [k, EVOLUTION_DEFAULTS[k]])),
      fitness: FITNESS_V2, sf22: true, mechanisms: { ...MECHANISM_DEFAULTS, families: [...MECHANISM_DEFAULTS.families] } };
  });
  // the server's robustness suggestion for one (templates, development dataset): asked once per key, then reused
  const [suggestion, setSuggestion] = useState<{ key: string; value: RobustnessSuggestion } | null>(null);
  const set = (next: Partial<GenerationChoice>) => setChoice((c) => ({ ...c, ...next }));
  const applyPreset = (p: WizardPreset) => { setPreset(p.id); setAuto(true); set({ hybrid: p.hybrid, max_generated: p.max_generated, max_iterations: p.max_iterations, max_ai_usd: Math.min(p.max_ai_usd, config.limits_max.max_ai_usd) }); };

  // SF2: local / hybrid evolution (absent / "ai" = AI research, the earlier body); local makes no AI request
  const mode: ResearchMode = choice.research_mode ?? "ai";
  const evoMode = mode !== "ai";
  const local = mode === "local";
  const rounds = local ? 0 : choice.max_iterations ?? config.defaults?.limits.max_iterations ?? 0;
  const allocation = autoAllocation(choice.max_generated, rounds, Boolean(choice.hybrid) && !evoMode, choice.max_optimization_variants ?? OPTIMIZATION_DEFAULTS.campaign,
    config.limits_max.max_generated, config.limits_max.max_iterations, mode === "hybrid_evolution" ? choice.evolution?.finalists ?? EVOLUTION_DEFAULTS.finalists : 0,
    local, evoMode ? choice.evolution?.finalists ?? EVOLUTION_DEFAULTS.finalists : 0);
  // MI-W6: the server's allocation (campaign_wizard.auto_allocation) for exactly the operator's request is what is sent and
  // shown; the client value above is only the probe until the server answered (they agree: the same rule)
  const finalistsWanted = evoMode ? choice.evolution?.finalists ?? EVOLUTION_DEFAULTS.finalists : 0;
  const requestKey = JSON.stringify([mode, choice.max_generated, rounds, Boolean(choice.hybrid) && !evoMode, finalistsWanted, choice.max_optimization_variants ?? null]);
  const requestRef = useRef(requestKey);
  requestRef.current = requestKey;
  const [serverSuggestion, setServerSuggestion] = useState<ServerSuggestion | null>(null);
  const suggested = auto && serverSuggestion?.key === requestKey ? serverSuggestion.limits : null;
  const mi = config.market_intelligence ?? null;
  const information = informationLevel(mi, choice.information);
  const allMatching = templates.filter((x) => (x.instrument ?? "XAUUSD") === choice.instrument && x.timeframe === choice.timeframe);
  // an evolution campaign evolves exactly ONE template
  const evoTemplate = allMatching.find((x) => x.template === choice.template) ?? allMatching[0];
  const matching = evoMode ? (evoTemplate ? [evoTemplate] : []) : allMatching;
  const evolution = choice.evolution ?? {};
  const sf22 = evoMode && isSf22(choice);
  const mech = choice.mechanisms ?? MECHANISM_DEFAULTS;
  const setMech = (next: Partial<typeof MECHANISM_DEFAULTS>) => set({ mechanisms: { ...mech, ...next } });
  const evoProblems = evoMode ? [...evolutionProblems(evolution, t), ...(sf22 ? mechanismProblems(choice, t) : []), ...(choice.director ? directorProblems(choice.director, mode, t) : [])] : [];
  const setEvolution = (key: keyof EvolutionSettings, raw: string) => set({ evolution: { ...evolution, [key]: raw === "" ? Number.NaN : Number(raw) } });
  const evolutionField = (key: keyof EvolutionSettings) => {
    const b = EVOLUTION_BOUNDS[key];
    return (
      <label key={key} className="text-xs text-ink-3">{t(b.label)}
        <input type="number" min={b.lo} max={b.hi} step={b.step ?? 1} className={FIELD}
          value={Number.isNaN(evolution[key]) ? "" : evolution[key] ?? EVOLUTION_DEFAULTS[key]} onChange={(e) => setEvolution(key, e.target.value)} />
      </label>
    );
  };
  // SF2-10: the research director (off unless enabled; AI rounds only in hybrid evolution) and learning (off by default)
  const director = choice.director ?? null;
  const directorField = (key: keyof DirectorSettings) => {
    const b = DIRECTOR_BOUNDS[key];
    return (
      <label key={key} className="text-xs text-ink-3">{t(b.label)}
        <input type="number" min={b.lo} max={b.hi} className={FIELD} aria-label={t(b.label)} value={director ? director[key] : DIRECTOR_DEFAULTS[key]}
          disabled={!director || (key === "ai_rounds" && local)} onChange={(e) => director && set({ director: { ...director, [key]: Number(e.target.value) } })} />
      </label>
    );
  };
  const robustnessKey = `${matching.map((x) => x.template).join(",")}|${config.defaults?.development.dataset ?? ""}`;
  const known = suggestion?.key === robustnessKey ? suggestion.value : null;
  // WS-A: what the server said (the style-aware evaluation of the chosen style, the effective allocation and its default
  // maximum backtests); the body uses it only for exactly the configuration it was given for
  const [facts, setFacts] = useState<ServerFacts>(NO_SERVER_FACTS);
  // the operator's robustness dataset (step 3), else the compatible one the server suggested for these templates, else the
  // fixed default; the development evaluation is the style's resolution (D-1) or the default, never an older choice
  const [pick, setPick] = useState<{ key: string; dataset: string } | null>(null);
  const robustnessPick = pick?.key === robustnessKey ? pick.dataset : null; // a pick for other templates is never reused
  let effective: GenerationChoice = auto ? { ...choice, max_generated: suggested?.max_generated ?? allocation.max_generated,
    max_iterations: suggested?.max_iterations ?? allocation.max_iterations,
    initial_generated: suggested?.initial_generated ?? allocation.initial_generated,
    max_variants_per_round: suggested?.max_variants_per_round ?? allocation.max_variants_per_round } : choice;
  effective = { ...effective, information }; // MI: never an unavailable level
  const robustnessDataset = robustnessPick ?? known?.dataset?.sha256 ?? null;
  if (config.defaults && robustnessDataset) {
    effective = { ...effective, evaluation: { development: styleDevelopment(config.defaults, choice.style, facts),
      robustness: { enabled: true, dataset: robustnessDataset } } };
  }
  const resolved = resolveGeneration({ ...effective, name: effective.name.trim() || "wizard-draft" }, config.defaults, templates, models, config.limits_max, facts, t);
  // the evaluation set for the robustness choice is the wizard's own resolution, not an operator override of the style
  const pending: PendingFact[] = [...resolved.pending];
  if (robustnessDataset && choice.style && resolutionFor(facts, choice.style) === null && !pending.includes("style_resolution")) pending.unshift("style_resolution");
  const lifecycle = { automatic: automatic ?? config.lifecycle_policy?.default_automatic ?? true };
  const body: CampaignInput | null = resolved.body ? { ...resolved.body, name: choice.name.trim(), lifecycle } : null;
  // the check runs before a name is typed (a placeholder name; the name itself is only required, never validated further)
  const probe: CampaignInput | null = body ? { ...body, name: body.name || "wizard draft" } : null;
  const { check, result } = useCampaignValidation(probe, { suggest: !known, onResult: (r, p) => {
    setFacts((f) => learnFacts(f, r, p));
    const s = r.suggestions.allocation;
    if (s?.valid) setServerSuggestion({ key: requestRef.current, limits: s.limits });
    const sug = r.suggestions.robustness;
    if (sug) setSuggestion({ key: robustnessKey, value: sug });
  } });
  const resolution = resolutionFor(facts, choice.style);
  const ea = result?.effective_allocation ?? null;

  // the worst case of one paid call at the campaign's output budget (a free preview: nothing is recorded or sent)
  const model = models.find((m) => m.id === choice.model);
  const limit = outputLimit(model, choice.effort);
  const tpl = matching[0];
  const [pv, setPv] = useState<LabPreview | null>(null);
  const [pvError, setPvError] = useState<string | null>(null);
  const previewKey = tpl && model && !local ? `${tpl.template}|${model.id}|${choice.effort ?? ""}|${effective.max_generated}|${limit}` : "";
  useEffect(() => {
    if (!previewKey || !tpl || !model) { setPv(null); return; }
    let live = true;
    setPvError(null);
    aiConfig.labPreview({ name: `preview-${Date.now()}`, template_version_id: tpl.template, server: tpl.server,
      research_snapshot_sha256: tpl.snapshot, model: model.id, effort: choice.effort ?? model.default_effort, objective: null,
      cost_profile: "standard", max_candidates: Math.max(1, Math.min(10, effective.max_generated)), max_calls: 1,
      max_usd: 8, max_output_tokens: limit, override_reason: "campaign configuration preview (no call)" })
      .then((r) => { if (live) setPv(r); }, (e: unknown) => { if (live) { setPv(null); setPvError(errorText(e, t)); } });
    return () => { live = false; };
  }, [previewKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const calls = body ? resolved.templates.length + body.limits.max_iterations : 0;
  const costPreview = (
    <div className="mt-2 text-xs text-ink-3" data-testid="wizard-cost-preview">
      {pv ? `${t("Worst case per call")}: ${formatNumber(pv.cost.first_call_worst_case_usd, 4)} USD · ${t("at most {n} calls", { n: String(calls) })} · ${t("hard budget")}: ${choice.max_ai_usd} USD`
        : `${t("Cost preview")}: ${pvError ?? t("calculating…")}`}
      {pv && pv.cost.first_call_worst_case_usd > choice.max_ai_usd && (
        <p role="status" className="mt-1 text-rose-500">{t("The AI budget is below the worst case of one call: raise it to at least {usd} USD or choose a lower effort.", { usd: formatNumber(pv.cost.first_call_worst_case_usd, 2) })}</p>
      )}
    </div>
  );

  const { dsLabel, profileName } = useStoreInputs(inputs.data, body?.development.cost_profile ?? "");
  // creation needs the server's verdict on exactly this body, and every value the server must give (WS-A)
  const valid = result?.valid === true && pending.length === 0;
  const create = () => body && reauth.ask({
    title: t("Create campaign"), confirmLabel: t("Create"),
    detail: `${t("The configuration is stored as an immutable version; nothing runs until you start it.")} ${local ? `${t(LOCAL_NO_AI)}.`
      : t("AI budget: {usd} USD (a hard limit; every call is reserved before it is sent).", { usd: body.limits.max_ai_usd })}`,
    run: async (r) => { const out = await researchApi.createCampaign(r, body); navigate(`/research?campaign=${encodeURIComponent(out.key)}`); },
  });
  const robustness = known;

  if (!config.generation.available) {
    return (
      <Notice tone="warn" title={t("Paid AI generation is disabled")}>
        {t("Campaigns evaluate existing strategies only: no AI request is answered until the operator releases paid generation.")}{" "}
        <Link className="underline" to="/research"><T>Advanced form</T></Link>
      </Notice>
    );
  }
  return (
    <div className="space-y-4">
      {reauth.dialog}
      <ol className="flex flex-wrap gap-2 text-xs" aria-label={t("Steps")}>
        {STEPS.map((label, i) => (
          <li key={label}>
            <button type="button" aria-current={i === step ? "step" : undefined} onClick={() => setStep(i)}
              className={i === step ? "rounded-md bg-action px-3 py-1.5 font-medium text-on-action" : "rounded-md border border-line px-3 py-1.5 text-ink-2"}>
              {`${i + 1}. ${t(label)}`}
            </button>
          </li>
        ))}
      </ol>
      <ValidationChip check={check} clientProblems={resolved.problems} pending={pending} />
      {step === 0 && (
        <Card title="Objective and market">
          <div className="grid gap-3 md:grid-cols-2">
            <label className="text-xs text-ink-3"><T>Campaign name</T><input className={FIELD} value={choice.name} onChange={(e) => set({ name: e.target.value })} /></label>
            <label className="text-xs text-ink-3"><T>Instrument</T>
              <select className={FIELD} value={choice.instrument} onChange={(e) => set({ instrument: e.target.value, timeframe: templates.find((x) => (x.instrument ?? "XAUUSD") === e.target.value)?.timeframe ?? "" })}>
                {(instruments.length ? instruments : ["XAUUSD"]).map((x) => <option key={x} value={x}>{x}</option>)}
              </select>
            </label>
            <label className="text-xs text-ink-3"><T>Timeframe</T>
              <select className={FIELD} value={choice.timeframe} onChange={(e) => set({ timeframe: e.target.value })}>
                {![...new Set(templates.filter((x) => (x.instrument ?? "XAUUSD") === choice.instrument).map((x) => x.timeframe))].length && <option value="">{t("none available")}</option>}
                {[...new Set(templates.filter((x) => (x.instrument ?? "XAUUSD") === choice.instrument).map((x) => x.timeframe))].map((x) => <option key={x} value={x}>{x}</option>)}
              </select>
            </label>
            <StyleSelect styles={config.styles} value={choice.style} onChange={(v) => set({ style: v,
              timeframe: styleTimeframe(config.styles, v, [...new Set(templates.filter((x) => (x.instrument ?? "XAUUSD") === choice.instrument).map((x) => x.timeframe))], choice.timeframe) })} />
            {choice.style && (
              <p className="text-xs text-ink-3 md:col-span-2" data-testid="wizard-style-evaluation">
                {resolution?.status === "resolved" && resolution.development
                  ? t("Evaluation for the {style} style: cost profile {profile} · {gating} + {stress} (resolved by the server; shown in step 3)", { style: choice.style,
                    profile: profileName(resolution.development.cost_profile), gating: resolution.development.gating_scenario, stress: resolution.development.stress_scenarios.join(", ") })
                  : resolution ? t("No registered cost profile can evaluate this style") : t(PENDING_TEXT.style_resolution)}
              </p>
            )}
            <label className="text-xs text-ink-3 md:col-span-2"><T>Research objective</T>
              <textarea className={FIELD} rows={2} value={choice.objective} onChange={(e) => set({ objective: e.target.value })} />
            </label>
            {evoMode && <p className="text-xs text-ink-3 md:col-span-2" data-testid="wizard-objective-note">{t(OBJECTIVE_NOTE[mode as "local" | "hybrid_evolution"])}</p>}
          </div>
        </Card>
      )}
      {step === 0 && (
        <Card title="Research mode">
          <div className="space-y-2" role="radiogroup" aria-label={t("Research mode")}>
            {RESEARCH_MODES.map((m) => (
              <label key={m.id} className="flex items-start gap-2 text-xs">
                <input type="radio" name="research-mode" value={m.id} checked={mode === m.id} onChange={() => set({ research_mode: m.id })} aria-label={t(RESEARCH_MODE_LABEL[m.id])} />
                <span><b>{t(RESEARCH_MODE_LABEL[m.id])}</b> · {t(m.hint)}</span>
              </label>
            ))}
          </div>
          {evoMode && (
            <div className="mt-3 space-y-3" data-testid="wizard-evolution">
              <Notice tone="info" title={t(sf22 ? "Strategy Factory 2.2 · structured" : choice.fitness === FITNESS_V2 ? "Strategy Factory 2.1 · edge-aware" : "Strategy Factory 2.0")}>{t(EVOLUTION_NOTICE)}
                {sf22 && <span className="mt-1 block" data-testid="wizard-sf22-notice">{t(SF22_NOTICE)}</span>}
                {local && <span className="mt-1 block">{`${t(LOCAL_NO_AI)} (0 USD).`}</span>}</Notice>
              <label className="block text-xs text-ink-3"><T>Template (exactly one)</T>
                <select className={FIELD} value={matching[0]?.template ?? ""} disabled={allMatching.length < 2} onChange={(e) => set({ template: e.target.value })}>
                  {!allMatching.length && <option value="">{t("none available")}</option>}
                  {allMatching.map((x) => <option key={x.template} value={x.template}>{`${x.strategy_id} · ${x.timeframe} · ${x.server}`}</option>)}
                </select>
              </label>
              <div className="grid gap-3 md:grid-cols-3">{EVOLUTION_BASIC.map(evolutionField)}</div>
              <TechDetails summary={t("Advanced evolution settings")}>
                <div className="grid gap-3 md:grid-cols-3">{EVOLUTION_ADVANCED.map(evolutionField)}</div>
                <p className="mt-2 text-xs text-ink-3"><T>Mutation rate + crossover rate must not exceed 1; the rest of each generation is copied from the survivors.</T></p>
                {sf22 && <p className="mt-1 text-xs text-ink-3" data-testid="wizard-sf22-operators">{t(SF22_OPERATOR_TEXT)}</p>}
              </TechDetails>
              <div className="space-y-2 rounded border border-line p-2" data-testid="wizard-director">
                <label className="flex items-center gap-2 text-xs text-ink-2">
                  <input type="checkbox" checked={director != null} onChange={(e) => set({ director: e.target.checked ? { ...DIRECTOR_DEFAULTS } : null })} />
                  <span><b><T>Research director</T></b> · {t(local
                    ? "Every N generations: diagnoses stagnation and low mechanism diversity on the 2024 screening results and steers the next draws (no AI request in local mode)."
                    : "Every N generations: diagnoses stagnation and low mechanism diversity on the 2024 screening results, steers the next draws and, with AI rounds, asks the AI agent for candidates within the campaign's AI budget.")}</span>
                </label>
                {director && <div className="grid gap-3 md:grid-cols-3">{(Object.keys(DIRECTOR_BOUNDS) as Array<keyof DirectorSettings>).map(directorField)}</div>}
              </div>
              <div className="space-y-2 rounded border border-line p-2" data-testid="wizard-fitness">
                <span className="text-xs text-ink-2"><b><T>Fitness engine</T></b></span>
                {([["sf22", "Strategy Factory 2.2 · structured (recommended)"], ["sf21", "Strategy Factory 2.1 · edge-aware"], ["sf20", "Strategy Factory 2.0 (previous objectives)"]] as const).map(([engine, label]) => (
                  <label key={engine} className="flex items-center gap-2 text-xs text-ink-2">
                    <input type="radio" name="fitness-engine" checked={engine === "sf22" ? sf22 : engine === "sf21" ? !sf22 && choice.fitness === FITNESS_V2 : (choice.fitness ?? null) === null} aria-label={t(label)}
                      onChange={() => set(engine === "sf20" ? { sf22: false, fitness: null, ...(choice.learning === SEARCH_LEARNING ? { learning: false } : {}) }
                        : { sf22: engine === "sf22", fitness: FITNESS_V2, ...(engine === "sf22" && choice.learning === true ? { learning: false } : {}) })} />
                    <span>{t(label)}</span>
                  </label>
                ))}
                {choice.fitness === FITNESS_V2 && <p className="text-xs text-ink-3" data-testid="wizard-fitness-notice">{t(FITNESS_NOTICE)}</p>}
              </div>
              {sf22 && (
                <div className="space-y-2 rounded border border-line p-2" data-testid="wizard-mechanisms">
                  <span className="text-xs text-ink-2"><b><T>Mechanism families</T></b> · {t("only the checked families are generated (a hard allow-list); the server refuses a template that cannot generate any of them on its timeframe.")}</span>
                  <div className="grid gap-1 md:grid-cols-2">
                    {MECHANISM_FAMILIES.map((f) => (
                      <label key={f.id} className="flex items-start gap-2 text-xs text-ink-2">
                        <input type="checkbox" checked={mech.families.includes(f.id)} aria-label={t(f.label)}
                          onChange={(e) => setMech({ families: e.target.checked ? [...mech.families, f.id] : mech.families.filter((x) => x !== f.id) })} />
                        <span><b>{t(f.label)}</b> · {t(f.hint)}</span>
                      </label>
                    ))}
                  </div>
                  <label className="block text-xs text-ink-3"><T>Direction policy</T>
                    <select className={FIELD} aria-label={t("Direction policy")} value={mech.direction} onChange={(e) => setMech({ direction: e.target.value as typeof mech.direction })}>
                      {MECHANISM_DIRECTIONS.map((d) => <option key={d.id} value={d.id}>{t(d.label)}</option>)}
                    </select>
                  </label>
                  <label className="flex items-start gap-2 text-xs text-ink-2">
                    <input type="checkbox" checked={mech.session_ranges} aria-label={t("London and New York opening ranges")} onChange={(e) => setMech({ session_ranges: e.target.checked })} />
                    <span><b><T>London and New York opening ranges</T></b> · {t("London 07:00-10:00 London time and New York 08:00-11:00 New York time, daylight-saving aware; used by the research engine only.")}</span>
                  </label>
                  <TechDetails summary={t("Advanced: family preference weights")}>
                    <p className="mb-2 text-xs text-ink-3"><T>A soft sampling preference (default 1; higher draws the family more often). It never adds a family that is not checked.</T></p>
                    <div className="grid gap-3 md:grid-cols-3">
                      {MECHANISM_FAMILIES.filter((f) => mech.families.includes(f.id)).map((f) => (
                        <label key={f.id} className="text-xs text-ink-3">{`${t("Preference")} · ${t(f.label)}`}
                          <input type="number" min={PREFERENCE_BOUNDS.lo} max={PREFERENCE_BOUNDS.hi} step={0.1} className={FIELD} aria-label={`${t("Preference")} ${t(f.label)}`}
                            value={mech.preferences[f.id] ?? 1} onChange={(e) => setMech({ preferences: { ...mech.preferences, [f.id]: e.target.value === "" ? Number.NaN : Number(e.target.value) } })} />
                        </label>
                      ))}
                    </div>
                  </TechDetails>
                </div>
              )}
              {sf22 && mi && <MarketIntelligenceSection mi={mi} value={information} onChange={(v) => set({ information: v })} />}
              {sf22 && mi && (
                <label className="text-xs text-ink-3"><T>Common eligibility floor (bars, optional)</T>
                  <input type="number" min={1} max={5000} className={FIELD} data-testid="wizard-eligibility-floor"
                    value={choice.eligibility_floor ?? ""} placeholder="780"
                    onChange={(e) => set({ eligibility_floor: e.target.value === "" ? null : Number(e.target.value) })} />
                  <span className="mt-1 block">{t("Set the same value in every arm of a comparison (780 = the regime warm-up): no strategy signals before that many bars of loaded history.")}</span>
                </label>
              )}
              {sf22 && mi && (
                <div className="space-y-2 rounded border border-line p-2" data-testid="wizard-randomness">
                  <p className="text-xs font-semibold text-ink-2"><T>Randomness and research protocol</T></p>
                  <label className="block text-xs text-ink-3"><T>Research protocol</T>
                    <select className={FIELD} aria-label={t("Research protocol")} data-testid="wizard-protocol" value={choice.protocol ?? ""}
                      onChange={(e) => set({ protocol: e.target.value || null })}>
                      <option value="">{t("None (free research)")}</option>
                      {RESEARCH_PROTOCOLS.map((p) => <option key={p.id} value={p.id}>{t(p.label)}</option>)}
                    </select>
                  </label>
                  <label className="block text-xs text-ink-3"><T>Pairing seed (optional; required by a protocol)</T>
                    <input type="number" min={1} step={1} className={FIELD} aria-label={t("Pairing seed")} data-testid="wizard-pairing-seed"
                      value={choice.pairing_seed ?? ""} placeholder={RESEARCH_PROTOCOLS.find((p) => p.id === choice.protocol)?.seeds.join(" / ") ?? ""}
                      onChange={(e) => set({ pairing_seed: e.target.value === "" ? null : Number(e.target.value) })} />
                  </label>
                  <p className="text-xs text-ink-3" data-testid="wizard-seed-semantics">{t(SEED_SEMANTICS)}</p>
                  <p className="text-xs text-ink-2" data-testid="wizard-effective-seeds">
                    {t("Effective: pairing seed {ps} · eligibility floor {fl} · information {inf} · formal evaluation seed {fs}", {
                      ps: choice.pairing_seed ?? t("none (campaign-key streams)"), fl: choice.eligibility_floor ?? t("none"),
                      inf: choice.information ?? "price_only", fs: FORMAL_SEED })}
                  </p>
                </div>
              )}
              {!sf22 && (
              <div className="space-y-2 rounded border border-line p-2" data-testid="wizard-learning">
                <label className="flex items-center gap-2 text-xs text-ink-2">
                  <input type="checkbox" checked={choice.learning === true} onChange={(e) => set({ learning: e.target.checked })} />
                  <span><b><T>Learning-guided mutation</T></b> · {t("off by default")}</span>
                </label>
                {choice.learning === true && <Notice tone="warn" title={t("Learning-guided mutation")}><span data-testid="wizard-learning-warning">{t(LEARNING_WARNING)}</span></Notice>}
              </div>
              )}
              {choice.fitness === FITNESS_V2 && (
                <div className="space-y-2 rounded border border-line p-2" data-testid="wizard-search-learning-box">
                  <label className="flex items-center gap-2 text-xs text-ink-2">
                    <input type="checkbox" checked={choice.learning === SEARCH_LEARNING} data-testid="wizard-search-learning"
                      onChange={(e) => set({ learning: e.target.checked ? SEARCH_LEARNING : false })} />
                    <span><b><T>Search-window learning</T></b> · {t(sf22 ? SF22_LEARNING_NOTICE : SEARCH_LEARNING_NOTICE)}</span>
                  </label>
                </div>
              )}
              {evoProblems.length > 0 && (
                <ul role="alert" className="list-disc pl-4 text-xs text-rose-500" data-testid="wizard-evolution-problems">
                  {evoProblems.map((x) => <li key={x}>{x}</li>)}
                </ul>
              )}
            </div>
          )}
        </Card>
      )}
      {step === 1 && (
        <Card title="AI agent and budget">
          {local && (
            <Notice tone="info" title={t(LOCAL_NO_AI)}>
              <span data-testid="wizard-local-no-ai">{t("No AI agent and no AI budget apply: the population comes from the local strategy grammar of the chosen template (0 USD).")}</span>
            </Notice>
          )}
          {!evoMode && (
            <div className="mb-3 flex flex-wrap gap-2" role="radiogroup" aria-label={t("Presets")}>
              {WIZARD_PRESETS.map((p) => (
                <Button key={p.id} tone={preset === p.id ? "primary" : undefined} onClick={() => applyPreset(p)}>{t(p.label)}</Button>
              ))}
            </div>
          )}
          <div className="mt-3 grid gap-3 md:grid-cols-2">
            {!local && (
              <label className="text-xs text-ink-3"><T>AI model</T>
                <select className={FIELD} value={choice.model} onChange={(e) => set({ model: e.target.value, effort: null })}>
                  {models.map((m) => <option key={m.id} value={m.id}>{`${m.display_name} · ${m.input_per_mtok} / ${m.output_per_mtok} USD ${t("per million tokens")}`}</option>)}
                </select>
              </label>
            )}
            {!evoMode && (
              <label className="text-xs text-ink-3"><T>AI generation mode</T>
                <select className={FIELD} value={choice.hybrid ? "hybrid" : "ai"} onChange={(e) => set({ hybrid: e.target.value === "hybrid" })}>
                  <option value="ai">{t("AI only")}</option>
                  <option value="hybrid">{t("Hybrid (AI structure + Python parameter exploration)")}</option>
                </select>
              </label>
            )}
            <label className="text-xs text-ink-3"><T>Maximum strategy versions</T>
              <input type="number" min={1} max={config.limits_max.max_generated} className={FIELD} value={choice.max_generated} onChange={(e) => set({ max_generated: Number(e.target.value) })} />
            </label>
            {!local && (
              <label className="text-xs text-ink-3"><T>Maximum improvement iterations</T>
                <input type="number" min={0} max={config.limits_max.max_iterations} className={FIELD} value={rounds} onChange={(e) => set({ max_iterations: Number(e.target.value) })} />
              </label>
            )}
            {!local && (
              <label className="text-xs text-ink-3"><T>Maximum AI budget (USD)</T>
                <input type="number" min={0.5} max={config.limits_max.max_ai_usd} step="0.5" className={FIELD} value={choice.max_ai_usd} onChange={(e) => set({ max_ai_usd: Number(e.target.value) })} />
              </label>
            )}
            <label className="flex items-center gap-2 text-xs text-ink-2">
              <input type="checkbox" checked={auto} onChange={(e) => {
                // manual starts from the automatic values, so what is shown is what is sent
                if (!e.target.checked) set({ max_generated: allocation.max_generated, max_iterations: allocation.max_iterations,
                  initial_generated: allocation.initial_generated, max_variants_per_round: allocation.max_variants_per_round });
                setAuto(e.target.checked);
              }} />
              <T>Automatic allocation (always valid for the chosen mode)</T>
            </label>
            <div className="text-xs text-ink-3">
              <label><T>Maximum backtests</T>
                <input type="number" min={1} max={config.limits_max.max_backtests} className={FIELD} value={body?.limits.max_backtests ?? choice.max_backtests ?? ""}
                  onChange={(e) => set({ max_backtests: e.target.value === "" ? null : Number(e.target.value) })} />
              </label>
              <span className="mt-1 block" data-testid="wizard-max-backtests">{choice.max_backtests == null
                ? (pending.includes("max_backtests") ? t(PENDING_TEXT.max_backtests) : t("the server's default: every version's full plan"))
                : <button type="button" className="underline" onClick={() => set({ max_backtests: null })}>{t("Use the server default")}</button>}</span>
            </div>
            {!auto && !local && (
              <>
                <label className="text-xs text-ink-3"><T>Initial strategies</T>
                  <input type="number" min={1} max={choice.max_generated} className={FIELD} value={body?.limits.initial_generated ?? choice.initial_generated ?? allocation.initial_generated} onChange={(e) => set({ initial_generated: Number(e.target.value) })} />
                </label>
                <label className="text-xs text-ink-3"><T>Maximum new variants per improvement round</T>
                  <input type="number" min={1} max={10} className={FIELD} value={body?.limits.max_variants_per_round ?? choice.max_variants_per_round ?? 1} onChange={(e) => set({ max_variants_per_round: Number(e.target.value) })} />
                </label>
              </>
            )}
          </div>
          <p className="mt-3 text-xs text-ink-3" data-testid="wizard-allocation">
            {`${t("Requested versions")}: `}
            {result?.capacity ? serverAllocationText(result.capacity, local, t)
              : auto && local
              ? t("{finalists} evolution finalists · {unallocated} unallocated · {total} versions at most (no AI versions: local research makes no AI request)", { finalists: allocation.preview.finalists ?? 0, unallocated: allocation.preview.unallocated ?? 0, total: allocation.max_generated })
              : auto
              ? t("{initial} initial · {rounds} improvement rounds × 1 · {python} for Python exploration · {total} versions at most", { initial: allocation.initial_generated, rounds: allocation.max_iterations, python: allocation.python, total: allocation.max_generated })
                + (mode === "hybrid_evolution" ? ` · ${t("{n} evolution finalists", { n: allocation.preview.finalists ?? 0 })}` : "")
              : t("Manual allocation: the server checks it")}
            {auto && allocation.raised && ` · ${evoMode ? t("maximum versions raised to fit the rounds and the requested finalists") : t("maximum versions raised to fit the rounds")}`}
          </p>
          {ea && <div className="mt-3"><EffectiveAllocationPanel ea={ea} local={local} /></div>}
          {result && <div className="mt-2"><HybridBacktestsNotice result={result} onUseMinimum={(n) => set({ max_backtests: n })} /></div>}
          {!local && costPreview}
          {!local && <p className="mt-1 text-xs text-ink-3"><T>The budget is a hard limit: every call is reserved before it is sent and refused above the remaining budget. Improvement calls can cost more than the first call.</T></p>}
        </Card>
      )}
      {step === 2 && (
        <Card title="Datasets, costs and review">
          {body ? (
            <div className="space-y-3 text-xs" aria-label={t("Resolved configuration")}>
              <KeyValue items={[
                [t("Research mode"), t(RESEARCH_MODE_LABEL[mode])],
                ...(evoMode && body.generation?.evolution ? [[t("Evolution settings"), (Object.keys(body.generation.evolution) as Array<keyof EvolutionSettings>)
                  .filter((k) => k in EVOLUTION_BOUNDS) // director / learning / fitness are listed on their own lines
                  .map((k) => `${t(EVOLUTION_BOUNDS[k].label)} ${body.generation?.evolution?.[k]}`).join(" · ")] as [string, string],
                  [t("Fitness engine"), t(sf22 ? "Strategy Factory 2.2 · structured (techi-sf22-research/1, fitness techi-sf2-fitness/2)" : choice.fitness === FITNESS_V2 ? "Strategy Factory 2.1 · edge-aware (techi-sf2-fitness/2)" : "Strategy Factory 2.0 (techi-sf2-fitness/1)")] as [string, string],
                  ...(sf22 ? [
                    [t("Mechanism families"), mech.families.map((f) => t(MECHANISM_FAMILIES.find((x) => x.id === f)?.label ?? f)).join(", ")] as [string, string],
                    [t("Direction policy"), t(MECHANISM_DIRECTIONS.find((d) => d.id === mech.direction)?.label ?? mech.direction)] as [string, string],
                    [t("London and New York opening ranges"), t(mech.session_ranges ? "on" : "off")] as [string, string],
                    ...(Object.keys(body.generation?.evolution?.mechanisms?.preferences ?? {}).length ? [[t("Family preference weights"),
                      Object.entries(body.generation?.evolution?.mechanisms?.preferences ?? {}).map(([k, v]) => `${t(MECHANISM_FAMILIES.find((x) => x.id === k)?.label ?? k)} ${v}`).join(" · ")] as [string, string]] : [])] : []),
                  ...(sf22 && mi ? [[t("Market Intelligence"), t(INFORMATION_LABEL[information])] as [string, string]] : []),
                  ...(sf22 ? [[t("Randomness"), body.generation?.evolution?.pairing_seed
                    ? `${t("paired")} · ${t("pairing seed")} ${body.generation.evolution.pairing_seed}${body.generation.evolution.protocol ? ` · ${t("protocol")} ${body.generation.evolution.protocol}` : ""}`
                    : t("campaign-key streams (not paired)")] as [string, string],
                    [t("Common eligibility floor"), body.generation?.evolution?.eligibility_floor ? `${body.generation.evolution.eligibility_floor} ${t("bars")}` : t("none")] as [string, string],
                    [t("Formal evaluation seed"), String(body.seed)] as [string, string]] : []),
                  [t("Learning-guided mutation"), t(choice.learning === SEARCH_LEARNING && choice.fitness === FITNESS_V2 ? "search window only" : choice.learning === true ? "whole development span (historical)" : "off")] as [string, string]] : []),
                [t("Strategy families (generator-ready templates)"), resolved.templates.map((x) => `${x.strategy_id} · ${x.timeframe} · ${x.server}`).join(", ")],
                [t("Development dataset (screen)"), dsLabel(body.development.dataset)],
                [t("Robustness dataset (second D source)"), body.robustness.enabled ? dsLabel(body.robustness.dataset) : t("none")],
                [t("Cost profile"), `${profileName(body.development.cost_profile)} · ${body.development.gating_scenario} + ${body.development.stress_scenarios.join(", ")}`],
                [t("Limits"), `${body.limits.max_generated} ${t("versions")} · ${body.limits.max_iterations} ${t("improvement rounds")} · ${body.limits.max_backtests} ${t("backtests")} · ${body.limits.max_duration_hours} h · ${local ? t("no AI budget") : `${body.limits.max_ai_usd} USD`}`],
                [t("Automatic lifecycle"), t(lifecycle.automatic ? "on: zero-AI recovery and robustness campaigns may be created and started automatically (see below)" : "off: no linked campaign is created automatically")],
                [t("Allocation"), result?.capacity ? serverAllocationText(result.capacity, local, t) : local
                  ? t("{finalists} evolution finalists · {unallocated} unallocated · {total} versions at most (no AI versions: local research makes no AI request)", { finalists: allocation.preview.finalists ?? 0, unallocated: allocation.preview.unallocated ?? 0, total: allocation.max_generated })
                  : `${body.limits.initial_generated ?? body.limits.max_generated} ${t("initial")} · ${body.limits.max_variants_per_round ?? DASH} ${t("per round")}`],
              ]} />
              {resolution && choice.style && <EvaluationResolutionPanel res={resolution} profileName={profileName} />}
              {ea && <EffectiveAllocationPanel ea={ea} local={local} />}
              {result && <HybridBacktestsNotice result={result} onUseMinimum={(n) => set({ max_backtests: n })} />}
              {!local && costPreview}
              {robustness && robustness.options.length > 0 && (
                <label className="block text-ink-3"><T>Robustness dataset</T>
                  <select className={FIELD} value={body.robustness.dataset ?? ""} aria-label={t("Robustness dataset")}
                    onChange={(e) => setPick({ key: robustnessKey, dataset: e.target.value })}>
                    {robustness.options.map((o) => (
                      <option key={o.sha256} value={o.sha256}>{`${o.key} · ${o.source_kind === "mt5_export" ? t("MT5 export (broker bar spread)") : t("third-party feed")} · ${o.first_utc.slice(0, 10)} → ${o.last_utc.slice(0, 10)}`}</option>
                    ))}
                  </select>
                </label>
              )}
              {robustness && robustness.options.length === 0 && (
                <Notice tone="warn" title={t("No compatible robustness dataset is registered")}>
                  <T>Register a broker MT5 export of an authorized development span, or accept that robustness is unavailable for these templates.</T>
                  <AcknowledgeUnavailable checked={Boolean(choice.acknowledge_unavailable)} onChange={(v) => set({ acknowledge_unavailable: v })} />
                </Notice>
              )}
              <label className="flex items-start gap-2">
                <input type="checkbox" checked={automatic ?? config.lifecycle_policy?.default_automatic ?? true} onChange={(e) => setAutomatic(e.target.checked)} aria-label={t("Automatic lifecycle")} />
                <span><b>{t("Automatic lifecycle")}</b> · {t("authorized zero-AI research stages proceed automatically after the campaign (recovery of technical failures, robustness on a compatible registered dataset). Continuation (new AI budget), protected validation, promotion and trading activation always wait for you.")}</span>
              </label>
              <LifecycleEnvelope automatic={lifecycle.automatic} policy={config.lifecycle_policy} maxBacktests={body.limits.max_backtests ?? null}
                robustnessBacktests={body.robustness.enabled ? ea?.robustness_backtests ?? null : 0} />
            </div>
          ) : (
            <Notice tone="warn" title={t("No eligible configuration")}>
              <ul className="list-disc pl-4">{resolved.problems.map((x) => <li key={x}>{t(x)}</li>)}</ul>
            </Notice>
          )}
        </Card>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {step > 0 && <Button onClick={() => setStep(step - 1)}><T>Back</T></Button>}
        {step < STEPS.length - 1 && <Button tone="primary" onClick={() => setStep(step + 1)}><T>Next</T></Button>}
        {step === STEPS.length - 1 && <Button tone="primary" disabled={!valid || !choice.name.trim()} onClick={create}><T>Create campaign</T></Button>}
        {step === STEPS.length - 1 && !choice.name.trim() && <span className="text-xs text-ink-3"><T>Enter a campaign name (step 1).</T></span>}
        <Link className="text-xs underline" to="/research"><T>Advanced form</T></Link>
      </div>
      {result && result.checks.length > 0 && (
        <ul className="list-disc pl-4 text-xs text-ink-3">{result.checks.map((c) => <li key={c.check}>{st(c.message, c.message_msg)}</li>)}</ul>
      )}
    </div>
  );
}

/** The live server check: create would accept the configuration, or why not (the server's exact first refusal). */
export function ValidationChip({ check, clientProblems, pending = [] }: { check: CampaignCheck; clientProblems: string[]; pending?: PendingFact[] }) {
  const t = useT();
  const st = useServerText();
  if (check.state === "idle") {
    return <div data-testid="validation-chip"><Badge tone="warn">{t("Incomplete")}</Badge>{clientProblems[0] && <span className="ml-2 text-xs text-ink-3">{t(clientProblems[0])}</span>}</div>;
  }
  if (check.state === "checking") return <div data-testid="validation-chip"><Badge tone="neutral">{t("Checking…")}</Badge></div>;
  if (check.state === "busy") return <div data-testid="validation-chip"><Badge tone="neutral">{t("The server is busy; checking again shortly")}</Badge></div>;
  if (check.state === "error") return <div data-testid="validation-chip"><Badge tone="bad">{t("Check failed")}</Badge><span className="ml-2 text-xs text-ink-3">{check.message}</span></div>;
  const r = check.result;
  return (
    <div data-testid="validation-chip" className="flex flex-wrap items-center gap-2 text-xs">
      {r.valid && pending.length === 0 ? <Badge tone="ok">{t("Valid: the server would accept this campaign")}</Badge>
        : r.valid ? <Badge tone="neutral">{t("Checking…")}</Badge> : <Badge tone="bad">{t("Not valid")}</Badge>}
      {pending.map((p) => <span key={p} className="text-ink-3">{t(PENDING_TEXT[p])}</span>)}
      {r.problems.map((p, i) => <span key={i} className="text-rose-500">{st(p.message)}</span>)}
    </div>
  );
}

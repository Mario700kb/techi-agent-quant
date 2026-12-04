// Strategy Research (C2, OD-45): the ONE campaign workflow: list, creation (AI model, objective, strategy families, counts,
// improvement rounds, budget with the factory's own cost preview), detail (stage, AI requests and spending, results,
// technical failures, outcome). Generation runs only through the factory generator, and only when it is released.
// Configure once (reauth), start / pause / resume / cancel, follow progress, review candidates, failures, lessons,
// lineage and exploratory PAPER eligibility. Hashes are resolved by the server; the operator selects by name.
// v03.9.3-rc2: the outcome says whether the evaluation was complete; technical failures are listed apart from the
// financial reasons, and a finished campaign with technically failed jobs offers a linked recovery campaign.
import { useQuery } from "@tanstack/react-query";
import { useState, type ChangeEvent } from "react";
import { aiConfig, api, researchApi } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { CampaignActionName, CampaignInput, CampaignModel, CampaignSummary, CampaignTemplate, LabPreview, ResearchInputs } from "../api/types";
import { KpiRow, KpiTile, TechDetails } from "../components/kit";
import { FIELD, errorText, type Ask } from "../components/reauth";
import { Badge, Button, Card, DataTable, EmptyState, KeyValue, Notice, QueryView } from "../components/ui";
import { DASH, formatNumber } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";

const short = (sha: string) => `${sha.slice(0, 10)}…`;
const STATUS_TONE: Record<string, "ok" | "bad" | "info" | "warn"> = { running: "info", completed: "ok", cancelled: "warn", stopped_limit: "warn", paused: "warn", draft: "info" };
const EVALUATION_LABEL: Record<string, string> = {
  complete: "complete evaluation", completed_with_technical_errors: "completed with technical errors", incomplete: "incomplete evaluation",
};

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
  const inputs = useQuery({ queryKey: ["research-inputs"], queryFn: api.researchInputs, staleTime: 60_000 });
  const [form, setForm] = useState<CampaignInput>(emptyForm);
  const [selected, setSelected] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const act = (key: string, action: CampaignActionName) => {
    if (action === "start" || action === "resume") {
      ask({ title: t("Start campaign"), detail: t("Backtests are queued for the research worker (sandbox, no broker). Financial results are recorded as research evidence."),
        confirmLabel: t(action === "start" ? "Start" : "Resume"), run: (reauth) => researchApi.campaignAction(key, action, reauth) });
    } else {
      researchApi.campaignAction(key, action).then(() => void list.refetch(), (e) => setMessage(errorText(e, t)));
    }
  };
  const create = () => ask({
    title: t("Create campaign"), detail: t("The configuration is stored as an immutable version; nothing runs until you start it."),
    confirmLabel: t("Create"), run: (reauth) => researchApi.createCampaign(reauth, { ...form, roles: selectedRoles(form) }),
  });
  return (
    <Card title="Automated campaigns" subtitle={t("Configure once; the research worker runs the screen, the G2 benchmark, the mandatory cost stress, robustness, ranking and learning. A legitimate outcome is no qualified candidate.")}>
      <QueryView query={list}>{(data) => (
        <div className="space-y-4">
          <KpiRow>
            <KpiTile label="Selection trials (N_sel, binding)" value={data.trial_accounting.n_sel} />
            <KpiTile label="Backtest executions (N_raw)" value={data.trial_accounting.n_raw} />
            <KpiTile label="AI generation" value={data.generation.available ? t("available") : t("not released")} />
          </KpiRow>
          {!data.generation.available && (
            <Notice tone="warn" title={t("Paid AI generation is disabled")}>
              {t("Campaigns evaluate existing strategies only: no AI request is answered until the operator releases paid generation.")} <span className="text-ink-3">({data.generation.reason})</span>
            </Notice>
          )}
          <DataTable rows={data.campaigns} rowKey={(c) => c.key} dense empty={<EmptyState compact title="No campaigns" />} columns={[
            { key: "name", header: "Campaign", cell: (c) => <button type="button" className="text-left underline" onClick={() => setSelected(c.key)}>{c.name}</button> },
            { key: "mode", header: "Mode", cell: (c) => t(c.mode === "generate" ? "AI generation" : "existing strategies") },
            { key: "status", header: "Status", cell: (c) => <Badge tone={STATUS_TONE[c.status] ?? "info"}>{t(c.status)}</Badge> },
            { key: "strategies", header: "Strategies", align: "right", cell: (c) => c.strategies },
            { key: "outcome", header: "Outcome", cell: (c) => (c.outcome ? (
              <span className="flex flex-wrap items-center gap-1">
                {t(c.outcome)}
                {c.evaluation && c.evaluation !== "complete" && <Badge tone="warn">{t(EVALUATION_LABEL[c.evaluation] ?? c.evaluation)}</Badge>}
              </span>
            ) : c.recovery_of ? `${t("recovery of")} ${c.recovery_of}` : DASH) },
            { key: "actions", header: "", cell: (c) => (
              <span className="flex gap-1">
                {c.status === "draft" && <Button onClick={() => act(c.key, "start")}><T>Start</T></Button>}
                {c.status === "running" && <Button onClick={() => act(c.key, "pause")}><T>Pause</T></Button>}
                {c.status === "paused" && <Button onClick={() => act(c.key, "resume")}><T>Resume</T></Button>}
                {["draft", "running", "paused"].includes(c.status) && <Button tone="danger" onClick={() => act(c.key, "cancel")}><T>Cancel</T></Button>}
              </span>
            ) },
          ]} />
          {message && <p role="status" className="text-xs text-rose-500">{message}</p>}
          {selected && <CampaignDetail campaignKey={selected} ask={ask} />}
          <TechDetails summary={t("New campaign")}>
            <CampaignForm form={form} setForm={setForm} inputs={inputs.data} preset={data.preset} generation={data.generation} limitsMax={data.limits_max} />
            <div className="mt-3 flex items-center gap-3">
              <Button tone="primary" onClick={create} disabled={!form.name || !form.development.dataset || !form.development.cost_profile || (form.mode === "existing" && !form.strategies.length)}><T>Create campaign</T></Button>
              <span className="text-xs text-ink-3"><T>Exploratory PAPER enrollment is not released; eligible strategies are listed in the outcome.</T></span>
            </div>
          </TechDetails>
        </div>
      )}</QueryView>
    </Card>
  );
}

function CampaignForm({ form, setForm, inputs, preset, generation, limitsMax }: {
  form: CampaignInput; setForm: (f: CampaignInput) => void; inputs: ResearchInputs | undefined; preset: CampaignInput | null;
  generation: { available: boolean; reason: string; models?: CampaignModel[]; templates?: CampaignTemplate[] }; limitsMax: CampaignInput["limits"];
}) {
  const t = useT();
  const datasets = inputs?.dataset_details ?? [];
  const costs = inputs?.cost_details ?? [];
  const profiles = [...new Map(costs.map((c) => [c.profile ?? "", c.name ?? c.profile ?? ""])).entries()].filter(([k]) => k);
  const scenarios = [...new Set(costs.filter((c) => c.profile === form.development.cost_profile).map((c) => c.scenario ?? ""))].filter(Boolean);
  const dsLabel = (sha: string) => {
    const d = datasets.find((x) => x.sha256 === sha);
    return d ? `${d.symbol ?? ""} ${(d.timeframe ?? "").replace("PERIOD_", "")} · ${d.source ?? ""} · ${(d.first_bar ?? "").slice(0, 10)} → ${(d.last_bar ?? "").slice(0, 10)} · ${d.span_class ?? "?"}` : short(sha);
  };
  const set = <K extends keyof CampaignInput>(key: K, value: CampaignInput[K]) => setForm({ ...form, [key]: value });
  const toggleStrategy = (sha: string) => set("strategies", form.strategies.includes(sha) ? form.strategies.filter((s) => s !== sha) : [...form.strategies, sha]);
  const limit = (key: keyof CampaignInput["limits"]) => (e: ChangeEvent<HTMLInputElement>) => set("limits", { ...form.limits, [key]: Number(e.target.value) });
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {preset && <div className="md:col-span-2"><Button onClick={() => setForm(preset)}><T>Use the prepared B3 wave 1 campaign</T></Button></div>}
      <label className="text-xs text-ink-3"><T>Name</T><input className={FIELD} value={form.name} onChange={(e) => set("name", e.target.value)} /></label>
      <label className="text-xs text-ink-3"><T>Mode</T>
        <select className={FIELD} value={form.mode} onChange={(e) => set("mode", e.target.value as CampaignInput["mode"])}>
          <option value="existing">{t("Evaluate existing strategies (no AI calls)")}</option>
          <option value="generate" disabled={!generation.available}>{t("Generate new strategies with the AI factory")}{generation.available ? "" : ` (${t("not released")})`}</option>
        </select>
      </label>
      <fieldset className="md:col-span-2 text-xs text-ink-3"><legend><T>Strategies</T></legend>
        <div className="mt-1 grid max-h-48 gap-1 overflow-y-auto md:grid-cols-2">
          {(inputs?.strategies ?? []).map((s) => (
            <label key={s.sha256} className="flex items-center gap-2">
              <input type="checkbox" checked={form.strategies.includes(s.sha256)} onChange={() => toggleStrategy(s.sha256)} />
              {`${s.strategy_id ?? short(s.sha256)} · v${s.version ?? s.label ?? ""} · ${s.timeframe ?? ""}`}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="text-xs text-ink-3"><T>Development dataset (screen)</T>
        <select className={FIELD} value={form.development.dataset} onChange={(e) => set("development", { ...form.development, dataset: e.target.value })}>
          <option value="">{t("Select…")}</option>
          {datasets.map((d) => <option key={d.sha256} value={d.sha256}>{dsLabel(d.sha256)}</option>)}
        </select>
      </label>
      <label className="text-xs text-ink-3"><T>Robustness dataset (second D source)</T>
        <select className={FIELD} value={form.robustness.dataset ?? ""} onChange={(e) => set("robustness", { enabled: Boolean(e.target.value), dataset: e.target.value || null })}>
          <option value="">{t("none")}</option>
          {datasets.filter((d) => d.sha256 !== form.development.dataset).map((d) => <option key={d.sha256} value={d.sha256}>{dsLabel(d.sha256)}</option>)}
        </select>
      </label>
      <label className="text-xs text-ink-3"><T>Cost profile</T>
        <select className={FIELD} value={form.development.cost_profile} onChange={(e) => set("development", { ...form.development, cost_profile: e.target.value })}>
          <option value="">{t("Select…")}</option>
          {profiles.map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select>
      </label>
      <label className="text-xs text-ink-3"><T>Mandatory stress scenarios</T>
        <select multiple className={FIELD} value={form.development.stress_scenarios}
          onChange={(e) => set("development", { ...form.development, stress_scenarios: [...e.target.selectedOptions].map((o) => o.value) })}>
          {scenarios.filter((s) => s !== form.development.gating_scenario).map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
      </label>
      <label className="text-xs text-ink-3"><T>Maximum backtests</T><input type="number" min={1} max={limitsMax.max_backtests} className={FIELD} value={form.limits.max_backtests} onChange={limit("max_backtests")} /></label>
      <label className="text-xs text-ink-3"><T>Maximum duration (hours)</T><input type="number" min={1} max={limitsMax.max_duration_hours} className={FIELD} value={form.limits.max_duration_hours} onChange={limit("max_duration_hours")} /></label>
      <label className="text-xs text-ink-3"><T>Maximum generated strategies</T><input type="number" min={0} max={limitsMax.max_generated} className={FIELD} value={form.limits.max_generated} onChange={limit("max_generated")} /></label>
      <label className="text-xs text-ink-3"><T>Maximum improvement iterations</T><input type="number" min={0} max={limitsMax.max_iterations} className={FIELD} value={form.limits.max_iterations} onChange={limit("max_iterations")} /></label>
      <label className="text-xs text-ink-3"><T>Maximum AI spending (USD)</T><input type="number" min={0} max={limitsMax.max_ai_usd} step="0.5" className={FIELD} value={form.limits.max_ai_usd} onChange={limit("max_ai_usd")} /></label>
      <AiSection form={form} setForm={setForm} generation={generation} />
    </div>
  );
}

/** The AI configuration of a campaign: a verified research model (its registry price), an objective, the strategy
 * families (generator-ready factory templates) and the worst-case cost of one call from the factory's own preview. */
function AiSection({ form, setForm, generation }: {
  form: CampaignInput; setForm: (f: CampaignInput) => void;
  generation: { available: boolean; models?: CampaignModel[]; templates?: CampaignTemplate[] };
}) {
  const t = useT();
  const models = generation.models ?? [];
  const templates = generation.templates ?? [];
  const g = form.generation ?? { model: models.find((m) => m.default)?.id ?? models[0]?.id ?? "", templates: [] };
  const setGen = (next: Partial<NonNullable<CampaignInput["generation"]>>) => {
    const merged = { ...g, ...next };
    setForm({ ...form, generation: merged.templates.length ? merged : null });
  };
  const model = models.find((m) => m.id === g.model);
  const [pv, setPv] = useState<LabPreview | null>(null);
  const [pvError, setPvError] = useState<string | null>(null);
  const preview = () => {
    const tpl = templates.find((x) => g.templates.includes(x.template));
    if (!tpl || !model) return;
    setPvError(null);
    aiConfig.labPreview({ name: `preview-${Date.now()}`, template_version_id: tpl.template, server: tpl.server,
      research_snapshot_sha256: tpl.snapshot, model: model.id, effort: g.effort ?? model.default_effort, objective: g.objective ?? null,
      cost_profile: "standard", max_candidates: Math.max(1, Math.min(10, form.limits.max_generated || 1)), max_calls: 1,
      max_usd: 2, max_output_tokens: Math.min(12_000, model.max_output_tokens) }).then(setPv, (e: unknown) => setPvError(errorText(e, t)));
  };
  const perCall = pv?.cost.first_call_worst_case_usd ?? null;
  return (
    <fieldset className="md:col-span-2 space-y-2 rounded border border-line p-3 text-xs text-ink-3">
      <legend className="px-1"><T>AI research</T></legend>
      {!generation.available && <p><T>Paid AI generation is disabled: the AI settings are stored with the campaign and used only once generation is released.</T></p>}
      <div className="grid gap-3 md:grid-cols-2">
        <label><T>AI model</T>
          <select className={FIELD} value={g.model} onChange={(e) => setGen({ model: e.target.value, effort: null })}>
            {models.map((m) => <option key={m.id} value={m.id}>{`${m.display_name} · ${m.input_per_mtok} / ${m.output_per_mtok} USD ${t("per million tokens")}`}</option>)}
          </select>
        </label>
        <label><T>Effort</T>
          <select className={FIELD} value={g.effort ?? ""} onChange={(e) => setGen({ effort: e.target.value || null })}>
            <option value="">{t("model default")}{model?.default_effort ? ` (${model.default_effort})` : ""}</option>
            {(model?.effort_levels ?? []).map((x) => <option key={x} value={x}>{x}</option>)}
          </select>
        </label>
        <label className="md:col-span-2"><T>Research objective</T>
          <textarea className={FIELD} rows={2} value={g.objective ?? ""} onChange={(e) => setGen({ objective: e.target.value || null })} />
        </label>
      </div>
      <div><T>Strategy families (generator-ready templates)</T>
        <div className="mt-1 grid gap-1 md:grid-cols-2">
          {templates.length === 0 && <span>{t("No template has genuine evidence and a research snapshot.")}</span>}
          {templates.map((x) => (
            <label key={x.template} className="flex items-center gap-2">
              <input type="checkbox" checked={g.templates.includes(x.template)}
                onChange={() => setGen({ templates: g.templates.includes(x.template) ? g.templates.filter((y) => y !== x.template) : [...g.templates, x.template] })} />
              {`${x.strategy_id} · ${x.timeframe} · ${x.server}`}
            </label>
          ))}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={preview} disabled={!model || !g.templates.length}><T>Preview the cost of one AI call</T></Button>
        {perCall !== null && (
          <span>{`${t("Worst case per call")}: ${formatNumber(perCall, 4)} USD · ${t("calls covered by the budget")}: ${Math.floor((form.limits.max_ai_usd || 0) / perCall)}`}</span>
        )}
        {pvError && <span role="status" className="text-rose-500">{pvError}</span>}
      </div>
    </fieldset>
  );
}

function CampaignDetail({ campaignKey, ask }: { campaignKey: string; ask: Ask }) {
  const t = useT();
  const st = useServerText();
  const recover = (key: string, count: number) => ask({
    title: t("Prepare recovery campaign"),
    detail: `${t("A linked draft campaign is created for the technically failed jobs only")} (${count}). ${t("Successful jobs and their evidence are kept and never re-run; nothing runs until you start the recovery campaign.")}`,
    confirmLabel: t("Prepare"), run: (reauth) => researchApi.campaignRecovery(key, reauth),
  });
  const detail = useQuery({ queryKey: ["research-campaign", campaignKey], queryFn: () => api.researchCampaign(campaignKey), refetchInterval: useRefresh() });
  return (
    <QueryView query={detail}>{(c: CampaignSummary) => {
      const name = (v: string) => (c.names[v] ? `${c.names[v].strategy_id} v${c.names[v].version}` : short(v));
      const outcome = c.outcome;
      const view = c.outcome_view;
      const ai = c.ai ?? [];
      const aiOpen = ai.some((r) => r.status === "pending" || r.status === "running");
      const spent = ai.reduce((sum, r) => sum + (r.cost_usd ?? 0), 0);
      const stage = c.status !== "running" ? t(c.status) : aiOpen ? t("waiting for the AI generator")
        : (c.progress.by_state.queued || c.progress.by_state.leased) ? t("backtesting") : t("evaluating");
      const technical = view?.technical_failures ?? [];
      return (
        <div className="space-y-3 rounded border border-line p-3">
          <KeyValue items={[
            [t("Campaign"), `${c.key} · ${c.name}`], [t("Status"), t(c.status)],
            [t("Current stage"), stage],
            [t("AI spending"), `${formatNumber(spent, 4)} / ${formatNumber(c.limits.max_ai_usd, 2)} USD`],
            [t("Planned backtests"), c.progress.planned],
            [t("Progress"), Object.entries(c.progress.by_state).map(([k, v]) => `${t(k)} ${v}`).join(" · ") || DASH],
            [t("Outcome"), view ? `${t(view.result)} · ${t(EVALUATION_LABEL[view.evaluation] ?? view.evaluation)}` : t("not finished")],
            ...(c.recovery ? [[t("Recovery of"), `${c.recovery.of} · ${t("attempt")} ${c.recovery.attempt} · ${c.recovery.failed.length} ${t("failed jobs")}`] as [string, string]] : []),
            ...(c.recovered_by ? [[t("Recovered by"), c.recovered_by] as [string, string]] : []),
          ]} />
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
              { key: "refused", header: "Refused proposals", align: "right", cell: (r) => r.refused_candidates ?? 0 },
              { key: "cost", header: "Cost (USD)", align: "right", cell: (r) => formatNumber(r.cost_usd ?? 0, 4) },
              { key: "error", header: "Reason", wrap: true, cell: (r) => (r.error ? st(r.error) : DASH) },
            ]} />
          )}
          {c.recoverable > 0 && (
            <div className="flex items-center gap-3">
              <Button tone="primary" onClick={() => recover(c.key, c.recoverable)}><T>Prepare recovery campaign</T></Button>
              <span className="text-xs text-ink-3">{c.recoverable} {t("technically failed jobs can be retried after the correction.")}</span>
            </div>
          )}
          {c.progress.problems.length > 0 && <Notice tone="warn" title={t("Inputs not resolved")}>{c.progress.problems.map((p) => Object.values(p).join(" · ")).join("; ")}</Notice>}
          {outcome?.reason && <Notice tone="warn" title={t("Outcome")}>{outcome.reason}</Notice>}
          <DataTable rows={Object.values(c.evaluations)} rowKey={(e) => e.strategy_version} dense columns={[
            { key: "strategy", header: "Strategy", cell: (e) => name(e.strategy_version) },
            { key: "dev", header: "Development screen", cell: (e) => t(e.stages.development?.status ?? "not planned") },
            { key: "rob", header: "Robustness", cell: (e) => t(e.stages.robustness?.status ?? "not run") },
            { key: "trades", header: "Trades (gating)", align: "right", cell: (e) => e.stages.development?.runs.find((r) => r.role === "gating")?.trades ?? DASH },
            { key: "r", header: "Expectancy R (gating)", align: "right", cell: (e) => formatNumber(e.stages.development?.runs.find((r) => r.role === "gating")?.expectancy_r ?? null, 3) },
            { key: "g2", header: "G2", cell: (e) => { const g = e.stages.development?.runs.find((r) => r.role === "gating")?.g2_pass; return g == null ? DASH : t(g ? "pass" : "fail"); } },
          ]} />
          {outcome && (
            <>
              <DataTable rows={outcome.candidates} rowKey={(x) => x.strategy_version} dense empty={<EmptyState compact title="No qualified candidate" />} columns={[
                { key: "rank", header: "Rank", cell: (x) => outcome.candidates.indexOf(x) + 1 },
                { key: "strategy", header: "Candidate", cell: (x) => name(x.strategy_version) },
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
                <TechDetails summary={`${t("Technical failures (no evidence, not a strategy result)")} · ${technical.length}`}>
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
              {c.generated.map((g) => <li key={g.version}>{name(g.version)} ← {g.parent ? name(g.parent) : t("generated")} {g.hypothesis ? `· ${g.hypothesis}` : ""}</li>)}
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

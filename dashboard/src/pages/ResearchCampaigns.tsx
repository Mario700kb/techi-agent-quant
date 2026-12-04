// Automated research campaigns (2026-12-04): functional controls only, inside Research > Backtest jobs.
// Configure once (reauth), start / pause / resume / cancel, follow progress, review candidates, failures, lessons,
// lineage and exploratory PAPER eligibility. Hashes are resolved by the server; the operator selects by name.
import { useQuery } from "@tanstack/react-query";
import { useState, type ChangeEvent } from "react";
import { api, researchApi } from "../api/client";
import { useRefresh } from "../api/hooks";
import type { CampaignActionName, CampaignInput, CampaignSummary, ResearchInputs } from "../api/types";
import { KpiRow, KpiTile, TechDetails } from "../components/kit";
import { FIELD, errorText, type Ask } from "../components/reauth";
import { Badge, Button, Card, DataTable, EmptyState, KeyValue, Notice, QueryView } from "../components/ui";
import { DASH, formatNumber } from "../lib/format";
import { T, useT } from "../lib/i18n";

const short = (sha: string) => `${sha.slice(0, 10)}…`;
const STATUS_TONE: Record<string, "ok" | "bad" | "info" | "warn"> = { running: "info", completed: "ok", cancelled: "warn", stopped_limit: "warn", paused: "warn", draft: "info" };

function emptyForm(): CampaignInput {
  return {
    name: "", mode: "existing", strategies: [], roles: {}, generation: null,
    development: { dataset: "", cost_profile: "", gating_scenario: "base", stress_scenarios: ["combined_stress"] },
    robustness: { enabled: false, dataset: null },
    limits: { max_generated: 0, max_iterations: 0, max_backtests: 24, max_duration_hours: 72, max_ai_usd: 0 },
    exploratory_paper: { auto_enroll: false, max_strategies: 0 }, seed: 1, note: null,
  };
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
    confirmLabel: t("Create"), run: (reauth) => researchApi.createCampaign(reauth, form),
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
          {!data.generation.available && <p className="text-xs text-ink-3">{data.generation.reason}</p>}
          <DataTable rows={data.campaigns} rowKey={(c) => c.key} dense empty={<EmptyState compact title="No campaigns" />} columns={[
            { key: "name", header: "Campaign", cell: (c) => <button type="button" className="text-left underline" onClick={() => setSelected(c.key)}>{c.name}</button> },
            { key: "mode", header: "Mode", cell: (c) => t(c.mode === "generate" ? "AI generation" : "existing strategies") },
            { key: "status", header: "Status", cell: (c) => <Badge tone={STATUS_TONE[c.status] ?? "info"}>{t(c.status)}</Badge> },
            { key: "strategies", header: "Strategies", align: "right", cell: (c) => c.strategies },
            { key: "outcome", header: "Outcome", cell: (c) => (c.outcome ? t(c.outcome) : DASH) },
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
          {selected && <CampaignDetail campaignKey={selected} />}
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
  generation: { available: boolean; reason: string }; limitsMax: CampaignInput["limits"];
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
    </div>
  );
}

function CampaignDetail({ campaignKey }: { campaignKey: string }) {
  const t = useT();
  const detail = useQuery({ queryKey: ["research-campaign", campaignKey], queryFn: () => api.researchCampaign(campaignKey), refetchInterval: useRefresh() });
  return (
    <QueryView query={detail}>{(c: CampaignSummary) => {
      const name = (v: string) => (c.names[v] ? `${c.names[v].strategy_id} v${c.names[v].version}` : short(v));
      const outcome = c.outcome;
      return (
        <div className="space-y-3 rounded border border-line p-3">
          <KeyValue items={[
            [t("Campaign"), `${c.key} · ${c.name}`], [t("Status"), t(c.status)],
            [t("Planned backtests"), c.progress.planned],
            [t("Progress"), Object.entries(c.progress.by_state).map(([k, v]) => `${t(k)} ${v}`).join(" · ") || DASH],
            [t("Outcome"), outcome ? t(outcome.result) : t("not finished")],
          ]} />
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
              <TechDetails summary={t("Failure reasons")}>
                <ul className="space-y-1 text-xs">
                  {[...outcome.rejected, ...outcome.incomplete].map((x) => <li key={x.strategy_version}><b>{name(x.strategy_version)}</b>: {x.reasons.join("; ") || DASH}</li>)}
                </ul>
              </TechDetails>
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

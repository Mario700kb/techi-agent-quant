// Settings → AI Models (v03.5.0): the AI model registry for LIVE analysis.
//
// Every save is a new version on the server (audited; Configuration history shows the diff and
// can roll it back). An entry changes production only when an AI profile selects it, or through
// its price / budget / enabled flag. No key passes through this page: keys stay in Settings → AI
// Providers. The connection test is the FREE one (models list, no prompt); billed tests are not
// offered from the dashboard.

import { ShieldCheck } from "lucide-react";
import { useMemo, useState, type FormEvent } from "react";
import { aiRegistry } from "../api/client";
import { useAiModels, useResearchExport } from "../api/hooks";
import type { AiModelEntry, AiModelView, AiModelsView, AiSlot } from "../api/types";
import { Drawer, SettingsTabs, TechDetails } from "../components/kit";
import { FIELD, useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { Badge, Button, Card, DataTable, Notice, PageHeader, QueryView, Timestamp, type Column } from "../components/ui";
import { DASH } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";

const PROVIDER_LABEL: Record<string, string> = { claude: "Claude", gpt: "GPT", gemini: "Gemini", deepseek: "DeepSeek", nvidia: "NVIDIA" };
const INVALIDATE = [["ai-models"], ["ai-profiles"], ["config-versions"], ["ai-costs"]];

export const usd = (value: number | null | undefined, digits = 2) =>
  value === null || value === undefined || !Number.isFinite(value) ? DASH : value.toFixed(digits);

export function AiModelsPage() {
  const models = useAiModels();
  const until = models.data?.reauth_expires_at ?? null;
  const windowOpen = useWindowOpen(until);
  const reauth = useReauth(windowOpen, INVALIDATE);
  return (
    <>
      <PageHeader title="AI Models" description="The model registry for live analysis: capabilities, prices, USD budgets and roles. Every save is a new version." />
      <SettingsTabs />
      <QueryView query={models}>{(data) => <ModelsBody data={data} ask={reauth.ask} windowOpen={windowOpen} until={until} />}</QueryView>
      {reauth.dialog}
    </>
  );
}

function ModelsBody({ data, ask, windowOpen, until }: { data: AiModelsView; ask: Ask; windowOpen: boolean; until: string | null }) {
  const t = useT();
  const st = useServerText();
  const [provider, setProvider] = useState("");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<AiModelView | "new" | null>(null);
  const [exporting, setExporting] = useState<string | null>(null);
  const rows = useMemo(() => data.models.filter((m) => (!provider || m.provider === provider)
    && (!search || `${m.model_id} ${m.display_name}`.toLowerCase().includes(search.toLowerCase()))), [data.models, provider, search]);

  const toggle = (m: AiModelView) => ask({
    title: m.enabled ? "Disable model entry" : "Enable model entry",
    detail: t(m.enabled
      ? "A disabled entry blocks every agent slot that would use this model, also through the AI account's model."
      : "The entry becomes usable again by the AI profiles that select it."),
    confirmLabel: m.enabled ? "Disable" : "Enable",
    run: (r) => aiRegistry.updateModel(m.key, m.version, r, { ...entryOf(m), enabled: !m.enabled }),
  });
  const test = (m: AiModelView) => ask({
    title: "Free connection test",
    detail: t("Lists the provider's models with the key of the enabled AI account. No prompt is sent and nothing is charged."),
    confirmLabel: "Run free test",
    run: (r) => aiRegistry.testModel(m.key, r),
  });

  const columns: Column<AiModelView>[] = [
    { key: "model", header: "Model", cell: (m) => (
      <div className="min-w-0">
        <div className="flex items-center gap-1.5 text-ink">{m.display_name}
          {m.account_default && <Badge tone="info" title={t("The enabled AI account of this provider uses this model")}>{t("ACCOUNT MODEL")}</Badge>}
        </div>
        <div className="font-mono text-[11px] text-ink-3">{m.model_id}</div>
        {m.research_capable && (
          <button type="button" className="mt-0.5 text-[11px] text-ink underline decoration-field underline-offset-2 hover:decoration-ink-offset-2 hover:underline" onClick={() => setExporting(m.key)}><T>Research export</T></button>
        )}
      </div>
    ) },
    { key: "provider", header: "Provider", cell: (m) => PROVIDER_LABEL[m.provider] ?? m.provider },
    { key: "state", header: "State", cell: (m) => (
      <div>
        <Badge tone={m.enabled ? "ok" : "neutral"}>{t(m.enabled ? "ENABLED@ai-model" : "DISABLED@ai-model")}</Badge>
        <div className="mt-0.5 text-[11px] text-ink-3" title={m.last_test ? st(m.last_test.model_accessible?.detail ?? m.last_test.detail) : undefined}>
          {m.last_test ? <>{t("model listed: {state}", { state: t(m.last_test.model_accessible?.state ?? m.last_test.state) })} · <Timestamp iso={m.last_test.at} /></> : t("never tested")}
        </div>
      </div>
    ) },
    { key: "roles", header: "Roles", hideBelow: "lg", cell: (m) => <span className="text-xs">{m.roles.map(roleLabel).join(", ") || DASH}</span> },
    { key: "price", header: "In / out USD per MTok", align: "right", cell: (m) => m.effective_price ? (
      <div>
        <span className="num text-ink">{usd(m.effective_price.input_per_mtok)} / {usd(m.effective_price.output_per_mtok)}</span>
        <div className="text-[11px] text-ink-3">{t(SOURCE_LABEL[m.effective_price.source] ?? m.effective_price.source)} · {t(m.pricing?.verified ? "verified" : "not verified")}</div>
      </div>
    ) : <Badge tone="warn" title={t("An unknown price is never guessed: the model stays unpriced and a USD budget is refused")}>{t("NO PRICE")}</Badge> },
    { key: "daily", header: "Today (UTC)", align: "right", cell: (m) => <BudgetCell period={m.budget.daily} /> },
    { key: "monthly", header: "This month", align: "right", hideBelow: "md", cell: (m) => <BudgetCell period={m.budget.monthly} /> },
    { key: "actions", header: "", align: "right", cell: (m) => (
      <div className="flex justify-end gap-1.5">
        <Button onClick={() => setEditing(m)}><T>Edit</T></Button>
        <Button onClick={() => toggle(m)}>{t(m.enabled ? "Disable" : "Enable")}</Button>
        <Button onClick={() => test(m)}><T>Free test</T></Button>
      </div>
    ) },
  ];

  return (
    <div className="space-y-4">
      <p className="flex flex-wrap items-center gap-1.5 text-xs text-ink-3">
        <ShieldCheck className="size-3.5" aria-hidden />
        {t("Changes need your password and an authenticator code; after that, 5 minutes without a code in this session.")}
        {windowOpen && until && <Badge tone="ok">{t("CONFIRMED UNTIL {time}", { time: new Date(until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) })}</Badge>}
      </p>
      <Card title="Registry" subtitle="Live analysis uses an entry only when the active AI profile selects it; the imported profile uses each AI account's model."
        actions={<Button tone="primary" onClick={() => setEditing("new")}><T>Add model</T></Button>} padded={false}>
        <div className="flex flex-wrap items-end gap-3 border-b border-line px-3 py-2 sm:px-4">
          <label className="text-xs text-ink-3">{t("Provider")}
            <select className={FIELD} value={provider} onChange={(e) => setProvider(e.target.value)}>
              <option value="">{t("All providers")}</option>
              {data.providers.map((p) => <option key={p} value={p}>{PROVIDER_LABEL[p] ?? p}</option>)}
            </select>
          </label>
          <label className="text-xs text-ink-3">{t("Search")}
            <input className={FIELD} value={search} placeholder={t("model id or name")} onChange={(e) => setSearch(e.target.value)} />
          </label>
          <span className="ml-auto text-xs text-ink-3">{t("{n} of {total} entries", { n: rows.length, total: data.models.length })}</span>
        </div>
        <DataTable rows={rows} columns={columns} rowKey={(m) => m.key} dense sticky />
        <p className="border-t border-line px-3 py-2 text-xs text-ink-3 sm:px-4">
          {t("Budgets are checked before each paid run, next to the daily call limits; one run can overshoot a budget by its own calls. Billed connection tests are not offered here.")}
        </p>
      </Card>
      <ResearchOptions data={data} />
      {editing !== null && <ModelEditor data={data} model={editing === "new" ? null : editing} ask={ask} onClose={() => setEditing(null)} />}
      {exporting !== null && <ResearchExport modelKey={exporting} onClose={() => setExporting(null)} />}
    </div>
  );
}

const SOURCE_LABEL: Record<string, string> = { default: "default table", registry: "registry", operator: "operator override" };

function roleLabel(role: string): string {
  return role === "research_generator" ? "research generator" : role.replace("analysis:", "analysis · ");
}

function BudgetCell({ period }: { period: AiModelView["budget"]["daily"] }) {
  const t = useT();
  return (
    <div>
      <span className="num text-ink">{usd(period.spent_usd, 4)}</span>
      <span className="num text-ink-3"> / {period.limit_usd === null ? t("no budget") : usd(period.limit_usd)}</span>
      {period.reached && <div><Badge tone="bad">{t("BUDGET REACHED")}</Badge></div>}
      {period.unpriced_calls > 0 && <div className="text-[11px] text-amber-500">{t("{n} call(s) without a cost estimate", { n: period.unpriced_calls })}</div>}
    </div>
  );
}

function ResearchOptions({ data }: { data: AiModelsView }) {
  const t = useT();
  const columns: Column<AiModelsView["research_options"][number]>[] = [
    { key: "model", header: "Model", cell: (o) => <span className="font-mono text-xs">{o.model_id}</span> },
    { key: "price", header: "In / out USD per MTok", align: "right", cell: (o) => <span className="num">{usd(o.pricing.input_per_mtok)} / {usd(o.pricing.output_per_mtok)}</span> },
    { key: "review", header: "Reviewed research entry", cell: (o) => <Badge tone={o.preregistrable ? "ok" : "warn"}>{t(REVIEW_LABEL[o.review_state] ?? o.review_state)}</Badge> },
  ];
  return (
    <TechDetails summary={t("Research generator options ({n})", { n: data.research_options.length })}>
      <p className="mb-2 text-xs text-ink-3">
        {t("New Strategy Factory campaigns may offer these entries. A pre-registration still needs a verified entry in the reviewed factory/research_models.yaml; export an entry, review it and commit it there. Pre-registered campaigns never change.")}
      </p>
      <DataTable rows={data.research_options} columns={columns} rowKey={(o) => o.key} dense empty={<p className="text-xs text-ink-3">{t("No research-capable entry with a verified price.")}</p>} />
    </TechDetails>
  );
}

const REVIEW_LABEL: Record<string, string> = {
  reviewed: "REVIEWED",
  needs_review: "NEEDS REVIEW",
  price_differs: "PRICE DIFFERS",
  reviewed_unverified: "REVIEWED: UNVERIFIED",
  reviewed_retired: "REVIEWED: RETIRED",
};

function ResearchExport({ modelKey, onClose }: { modelKey: string; onClose: () => void }) {
  const t = useT();
  const st = useServerText();
  const query = useResearchExport(modelKey);
  return (
    <Drawer title={t("Research export")} subtitle={modelKey} label="Research export" onClose={onClose}>
      <QueryView query={query}>
        {(data) => data.exportable && data.yaml ? (
          <div className="space-y-2">
            <Notice tone="warn" title="Review required">
              {t("This is a status: unverified entry. Check every value against the official pages, then commit it to factory/research_models.yaml as a reviewed code change. Nothing is written by this export.")}
            </Notice>
            <pre className="max-h-[60vh] overflow-auto rounded-md border border-line bg-surface-2 p-3 font-mono text-[11px] leading-relaxed text-ink-2" aria-label={t("Research entry YAML")}>{data.yaml}</pre>
          </div>
        ) : (
          <Notice tone="neutral" title="Not exportable">
            <ul className="list-disc pl-4">{data.issues.map((issue) => <li key={issue}>{st(issue)}</li>)}</ul>
          </Notice>
        )}
      </QueryView>
    </Drawer>
  );
}

// ---------------------------------------------------------------- editor
function entryOf(m: AiModelView): AiModelEntry {
  return {
    provider: m.provider, model_id: m.model_id, display_name: m.display_name, aliases: m.aliases, enabled: m.enabled,
    capabilities: m.capabilities, request: m.request, pricing: m.pricing, budgets: m.budgets, roles: m.roles,
    research_capable: m.research_capable, notes: m.notes,
  };
}

const EMPTY: AiModelEntry = {
  provider: "claude", model_id: "", display_name: "", aliases: [], enabled: true,
  capabilities: { structured_output: null, reasoning_effort_levels: [], thinking_mode: "unknown", max_input_tokens: null, max_output_tokens: null },
  request: { timeout_seconds: null, max_retries: 0 }, pricing: null, budgets: { daily_usd: null, monthly_usd: null },
  roles: ["analysis:claude"], research_capable: false, notes: "",
};

const numberOrNull = (text: string): number | null => (text.trim() === "" || !Number.isFinite(Number(text)) ? null : Number(text));
const field = (value: number | null | undefined) => (value === null || value === undefined ? "" : String(value));

function ModelEditor({ data, model, ask, onClose }: { data: AiModelsView; model: AiModelView | null; ask: Ask; onClose: () => void }) {
  const t = useT();
  const st = useServerText();
  const [draft, setDraft] = useState<AiModelEntry>(model ? entryOf(model) : EMPTY);
  const [priceIn, setPriceIn] = useState(field(draft.pricing?.input_per_mtok));
  const [priceOut, setPriceOut] = useState(field(draft.pricing?.output_per_mtok));
  const [aliases, setAliases] = useState(draft.aliases.join(", "));
  const [note, setNote] = useState("");
  const set = (patch: Partial<AiModelEntry>) => setDraft({ ...draft, ...patch });
  const slotRole = `analysis:${draft.provider}`;
  const toggleRole = (role: string) => set({ roles: draft.roles.includes(role) ? draft.roles.filter((r) => r !== role) : [...draft.roles, role] });
  const pricing = draft.pricing ?? { currency: "USD" as const, input_per_mtok: 0, output_per_mtok: 0, cache_read_per_mtok: null, cache_write_per_mtok: null, source: null, verified_on: null, verified: false };
  const setPricing = (patch: Partial<typeof pricing>) => set({ pricing: { ...pricing, ...patch } });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const pin = numberOrNull(priceIn);
    const pout = numberOrNull(priceOut);
    const entry: AiModelEntry = {
      ...draft,
      aliases: aliases.split(",").map((a) => a.trim()).filter(Boolean),
      pricing: pin === null && pout === null ? null : { ...pricing, input_per_mtok: pin ?? 0, output_per_mtok: pout ?? 0 },
    };
    ask({
      title: model ? "Save a new version of this entry" : "Add a model entry",
      detail: t("The version is saved and applied at once. Configuration history keeps the previous one and can roll it back."),
      confirmLabel: "Save version",
      run: (r) => (model ? aiRegistry.updateModel(model.key, model.version, r, entry, note || undefined) : aiRegistry.createModel(r, entry, note || undefined)),
      done: onClose,
    });
  };

  return (
    <Drawer title={t(model ? "Edit model entry" : "Add model entry")} subtitle={model ? `${model.key} · v${model.version ?? "?"}` : undefined} label="Model entry" onClose={onClose}>
      <form onSubmit={submit} aria-label={t("Model entry")} className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-xs text-ink-3">{t("Provider")}
            <select className={FIELD} value={draft.provider} disabled={model !== null}
              onChange={(e) => { const p = e.target.value as AiSlot; set({ provider: p, roles: [`analysis:${p}`], research_capable: false }); }}>
              {data.providers.map((p) => <option key={p} value={p}>{PROVIDER_LABEL[p] ?? p}</option>)}
            </select>
          </label>
          <label className="text-xs text-ink-3">{t("Model id")}
            <input className={`${FIELD} font-mono`} required maxLength={64} value={draft.model_id} disabled={model !== null}
              onChange={(e) => set({ model_id: e.target.value })} />
          </label>
          <label className="text-xs text-ink-3">{t("Display name")}
            <input className={FIELD} required maxLength={80} value={draft.display_name} onChange={(e) => set({ display_name: e.target.value })} />
          </label>
          <label className="flex items-center gap-2 self-end text-sm text-ink">
            <input type="checkbox" checked={draft.enabled} onChange={(e) => set({ enabled: e.target.checked })} />{t("Enabled")}
          </label>
        </div>
        <fieldset className="text-xs text-ink-3">
          <legend>{t("Roles")}</legend>
          <div className="mt-1 flex flex-wrap gap-3 text-sm text-ink">
            <label className="flex items-center gap-1.5"><input type="checkbox" checked={draft.roles.includes(slotRole)} onChange={() => toggleRole(slotRole)} />{roleLabel(slotRole)}</label>
            {draft.provider === "claude" && (
              <>
                <label className="flex items-center gap-1.5"><input type="checkbox" checked={draft.research_capable}
                  onChange={(e) => set({ research_capable: e.target.checked, roles: e.target.checked ? draft.roles : draft.roles.filter((r) => r !== "research_generator") })} />{t("research-capable")}</label>
                <label className="flex items-center gap-1.5"><input type="checkbox" disabled={!draft.research_capable} checked={draft.roles.includes("research_generator")} onChange={() => toggleRole("research_generator")} />{t("research generator")}</label>
              </>
            )}
          </div>
        </fieldset>
        <div className="grid gap-3 sm:grid-cols-4">
          <label className="text-xs text-ink-3">{t("Input USD / MTok")}
            <input inputMode="decimal" className={`${FIELD} num text-right`} value={priceIn} placeholder={t("unknown")} onChange={(e) => setPriceIn(e.target.value)} />
          </label>
          <label className="text-xs text-ink-3">{t("Output USD / MTok")}
            <input inputMode="decimal" className={`${FIELD} num text-right`} value={priceOut} placeholder={t("unknown")} onChange={(e) => setPriceOut(e.target.value)} />
          </label>
          <label className="text-xs text-ink-3">{t("Daily budget USD")}
            <input inputMode="decimal" className={`${FIELD} num text-right`} value={field(draft.budgets.daily_usd)} placeholder={t("none")}
              onChange={(e) => set({ budgets: { ...draft.budgets, daily_usd: numberOrNull(e.target.value) } })} />
          </label>
          <label className="text-xs text-ink-3">{t("Monthly budget USD")}
            <input inputMode="decimal" className={`${FIELD} num text-right`} value={field(draft.budgets.monthly_usd)} placeholder={t("none")}
              onChange={(e) => set({ budgets: { ...draft.budgets, monthly_usd: numberOrNull(e.target.value) } })} />
          </label>
        </div>
        <p className="text-xs text-ink-3">{t("A USD budget needs a price: an unknown price is never used for budget math. Leave both prices empty when the price is not known.")}</p>

        <TechDetails summary={t("Pricing details")}>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-xs text-ink-3">{t("Cache read USD / MTok")}
              <input inputMode="decimal" className={`${FIELD} num text-right`} value={field(pricing.cache_read_per_mtok)} onChange={(e) => setPricing({ cache_read_per_mtok: numberOrNull(e.target.value) })} />
            </label>
            <label className="text-xs text-ink-3">{t("Cache write USD / MTok")}
              <input inputMode="decimal" className={`${FIELD} num text-right`} value={field(pricing.cache_write_per_mtok)} onChange={(e) => setPricing({ cache_write_per_mtok: numberOrNull(e.target.value) })} />
            </label>
            <label className="text-xs text-ink-3 sm:col-span-2">{t("Price source (https URL for a verified price)")}
              <input className={FIELD} maxLength={255} value={pricing.source ?? ""} onChange={(e) => setPricing({ source: e.target.value || null })} />
            </label>
            <label className="text-xs text-ink-3">{t("Verified on")}
              <input type="date" className={FIELD} value={pricing.verified_on ?? ""} onChange={(e) => setPricing({ verified_on: e.target.value || null })} />
            </label>
            <label className="flex items-center gap-2 self-end text-sm text-ink">
              <input type="checkbox" checked={pricing.verified} onChange={(e) => setPricing({ verified: e.target.checked })} />{t("Price verified")}
            </label>
          </div>
        </TechDetails>

        <TechDetails summary={t("Capabilities")}>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-xs text-ink-3">{t("Structured output")}
              <select className={FIELD} value={draft.capabilities.structured_output === null ? "" : String(draft.capabilities.structured_output)}
                onChange={(e) => set({ capabilities: { ...draft.capabilities, structured_output: e.target.value === "" ? null : e.target.value === "true" } })}>
                <option value="">{t("unknown")}</option><option value="true">{t("yes")}</option><option value="false">{t("no")}</option>
              </select>
            </label>
            <label className="text-xs text-ink-3">{t("Thinking mode")}
              <select className={FIELD} value={draft.capabilities.thinking_mode} onChange={(e) => set({ capabilities: { ...draft.capabilities, thinking_mode: e.target.value } })}>
                {data.thinking_modes.map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
            </label>
            <label className="text-xs text-ink-3">{t("Max input tokens")}
              <input inputMode="numeric" className={`${FIELD} num text-right`} value={field(draft.capabilities.max_input_tokens)}
                onChange={(e) => set({ capabilities: { ...draft.capabilities, max_input_tokens: numberOrNull(e.target.value) } })} />
            </label>
            <label className="text-xs text-ink-3">{t("Max output tokens")}
              <input inputMode="numeric" className={`${FIELD} num text-right`} value={field(draft.capabilities.max_output_tokens)}
                onChange={(e) => set({ capabilities: { ...draft.capabilities, max_output_tokens: numberOrNull(e.target.value) } })} />
            </label>
            <fieldset className="text-xs text-ink-3 sm:col-span-2">
              <legend>{t("Reasoning effort levels")}</legend>
              <div className="mt-1 flex flex-wrap gap-3 text-sm text-ink">
                {data.effort_levels.map((level) => (
                  <label key={level} className="flex items-center gap-1.5">
                    <input type="checkbox" checked={draft.capabilities.reasoning_effort_levels.includes(level)}
                      onChange={() => {
                        const levels = draft.capabilities.reasoning_effort_levels;
                        set({ capabilities: { ...draft.capabilities, reasoning_effort_levels: levels.includes(level) ? levels.filter((l) => l !== level) : data.effort_levels.filter((l) => l === level || levels.includes(l)) } });
                      }} />{level}
                  </label>
                ))}
              </div>
            </fieldset>
          </div>
          <p className="mt-2 text-xs text-ink-3">{t("Descriptive: the live analysis requests do not change with the capabilities.")}</p>
        </TechDetails>

        <TechDetails summary={t("Request, aliases and notes")}>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="text-xs text-ink-3">{t("Timeout (seconds)")}
              <input inputMode="numeric" className={`${FIELD} num text-right`} value={field(draft.request.timeout_seconds)} placeholder={t("the AI account's")}
                onChange={(e) => set({ request: { ...draft.request, timeout_seconds: numberOrNull(e.target.value) } })} />
            </label>
            <label className="text-xs text-ink-3">{t("Max retries (recorded only)")}
              <input type="number" min={0} max={data.max_retries_bound} className={`${FIELD} num text-right`} value={draft.request.max_retries}
                onChange={(e) => set({ request: { ...draft.request, max_retries: Number(e.target.value) } })} />
            </label>
            <p className="text-xs text-amber-500 sm:col-span-2">{st(data.retry_policy)}</p>
            <label className="text-xs text-ink-3 sm:col-span-2">{t("Aliases (served model names, comma separated)")}
              <input className={`${FIELD} font-mono`} value={aliases} onChange={(e) => setAliases(e.target.value)} />
            </label>
            <label className="text-xs text-ink-3 sm:col-span-2">{t("Notes")}
              <textarea className={FIELD} rows={2} maxLength={500} value={draft.notes} onChange={(e) => set({ notes: e.target.value })} />
            </label>
          </div>
        </TechDetails>

        <label className="block text-xs text-ink-3">{t("Change note (history)")}
          <input className={FIELD} maxLength={255} value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        <div className="flex gap-2">
          <Button type="submit" tone="primary" disabled={!draft.model_id.trim() || !draft.display_name.trim()}><T>Save version</T></Button>
          <Button onClick={onClose}><T>Cancel</T></Button>
        </div>
      </form>
    </Drawer>
  );
}

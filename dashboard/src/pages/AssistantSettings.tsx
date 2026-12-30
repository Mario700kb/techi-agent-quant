// Settings → AI → AI Assistant (Figma V3.1): the connection, the defaults, the permissions and the limits of the global assistant, as one
// versioned document. The choices and the locks come from the server, which checks every one of them again. The five Intraday agents, their
// accounts, models, profiles and schedule are not part of it.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useState, type ReactNode } from "react";
import { assistantApi } from "../api/client";
import { useAssistantAudit, useAssistantSettings, useAssistantTools } from "../api/hooks";
import type { AssistantCheck, AssistantProfile, AssistantQuota, AssistantSettings, AssistantSettingsView } from "../api/types";
import { CHECK, CHECK_CODE, CHOICE, codeOf, CONNECTION, LANGUAGE, METHOD, PERMISSION, PLAN, PROFILE, REASON, REASONING, refusal, SCOPE, SIGN_IN, SIGN_OUT, withReason } from "../components/assistant/text";
import { Icon } from "../components/icons";
import { Drawer, Meter, TechDetails } from "../components/kit";
import { errorText, useReauth, useWindowOpen } from "../components/reauth";
import { Badge, Button, Card, cx, DataTable, EmptyState, Notice, QueryView, StatusDot, Timestamp, type Column } from "../components/ui";
import { DASH } from "../lib/format";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";

const KEY = ["assistant", "settings"];
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const equal = (a: Record<string, string>, b: Record<string, string>) => Object.keys({ ...a, ...b }).every((k) => a[k] === b[k]);
/** The names of the settings, for the list of what is not saved yet. */
export const SETTING: Record<keyof AssistantSettings, string> = {
  enabled: "Global chat", connection_method: "Connection method", model: "Model", reasoning: "Reasoning", language: "Conversation language", context_scope: "Context scope", api_fallback: "API fallback",
  permissions: "Permissions", max_concurrent_jobs: "Concurrent research jobs", job_timeout_minutes: "Job timeout", retention_days: "Conversation retention", drafts_per_day: "Drafts in 24 hours", tests_per_week: "Counted tests in 7 days", calls_per_answer: "Tool calls in one answer", kept_calls: "Calls kept for recommendations",
};

export function AssistantSettingsPage() {
  const query = useAssistantSettings();
  const t = useT();
  return (
    <>
      <div className="mb-4">
        <h1 className="text-xl font-semibold leading-7 text-ink">{t("AI Assistant")}</h1>
        <p className="text-sm text-ink-3">{t("The global chat, its connection, defaults and permissions. Nothing here changes the Intraday agents.")}</p>
      </div>
      {codeOf(query.error) === "assistant_off" ? <Card><EmptyState title="The assistant is switched off on the server."><T>Its settings can be read again once the server switch is on.</T></EmptyState></Card>
        : <QueryView query={query}>{(view) => <Settings view={view} checked={query.dataUpdatedAt} reading={query.isFetching} onRead={() => void query.refetch()} />}</QueryView>}
    </>
  );
}

// ------------------------------------------------------------------------------------------ the fields
const BOX = "h-9 w-full min-w-0 rounded-lg border px-3 text-[13px] text-ink max-sm:h-11";

/** A value that cannot be edited here, with the reason when it is locked. */
function ReadField({ label, value, locked }: { label: string; value: ReactNode; locked?: string }) {
  return (
    <div className="min-w-0">
      <p className="text-xs leading-5 text-ink-3">{label}</p>
      <div className={cx(BOX, "flex items-center gap-2 border-line bg-surface-2")}>{locked !== undefined && <Icon name="lock" className="shrink-0 text-ink-3" />}<span className="truncate">{value}</span></div>
      {locked && <p className="mt-1 text-xs text-ink-3">{locked}</p>}
    </div>
  );
}

interface Choice { value: string; label: string; disabled?: boolean }
function SelectField({ label, value, choices, onChange, hint, row = false }: { label: string; value: string; choices: Choice[]; onChange: (value: string) => void; hint?: string; row?: boolean }) {
  const id = useId();
  return (
    <div className={cx("min-w-0", row && "grid items-center gap-x-4 gap-y-1 sm:grid-cols-[minmax(0,1fr)_minmax(0,14rem)]")}>
      <label htmlFor={id} className={row ? "text-[13px] text-ink" : "text-xs leading-5 text-ink-3"}>{label}</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} aria-describedby={hint ? `${id}-hint` : undefined} className={cx(BOX, "border-field bg-surface-2 focus:border-action focus:outline-none")}>
        {/* a stored value the server no longer offers stays visible: it is never replaced in silence */}
        {!choices.some((c) => c.value === value) && <option value={value}>{value}</option>}
        {choices.map((c) => <option key={c.value} value={c.value} disabled={c.disabled}>{c.label}</option>)}
      </select>
      {hint && <p id={`${id}-hint`} className={cx("mt-1 text-xs text-ink-3", row && "sm:col-span-2")}>{hint}</p>}
    </div>
  );
}

/** One limit: what is used now, and the value that will hold after saving. */
function QuotaField({ label, quota, value, range, onChange }: { label: string; quota: AssistantQuota; value: number; range: { min: number; max: number }; onChange: (value: number) => void }) {
  const t = useT();
  return (
    <div className="space-y-2">
      {quota.limit > 0 ? <Meter label={label} used={quota.used} limit={quota.limit} format={String} note="used" />
        : <p className="flex justify-between gap-3 text-[13px] text-ink-3"><span>{t(label)}</span><span className="num">{t("{n} used, none allowed", { n: quota.used })}</span></p>}
      <NumberField name="Limit" label={`${t(label)}: ${t("Limit")}`} value={value} range={range} hint="A whole number from {min} to {max}. 0 allows none." onChange={onChange} />
    </div>
  );
}

/** A whole number inside the range of the server. */
function NumberField({ name, label, value, range, hint, onChange }: { name: string; label: string; value: number; range: { min: number; max: number }; hint: string; onChange: (value: number) => void }) {
  const t = useT();
  const id = useId();
  const [text, setText] = useState(String(value));
  useEffect(() => { if (!Number.isNaN(value)) setText((now) => (Number(now) === value ? now : String(value))); }, [value]); // discarded or loaded again
  const n = Number(text);
  const bad = text.trim() === "" || !Number.isInteger(n) || n < range.min || n > range.max;
  return (
    <div className="space-y-2">
      <label htmlFor={id} className="flex items-center justify-between gap-3 text-[13px] text-ink">{t(name)}
        <input id={id} type="number" inputMode="numeric" min={range.min} max={range.max} step={1} value={text} aria-label={label} aria-invalid={bad || undefined} aria-describedby={`${id}-range`}
          onChange={(e) => { setText(e.target.value); onChange(e.target.value.trim() === "" ? Number.NaN : Number(e.target.value)); }} className={cx(BOX, "max-w-24 border-field bg-surface-2 text-right focus:border-action focus:outline-none", bad && "border-rose-500")} /></label>
      <p id={`${id}-range`} className={cx("text-xs", bad ? "text-rose-500" : "text-ink-3")}>{t(hint, range)}</p>
    </div>
  );
}

function Checks({ checks }: { checks: AssistantCheck[] }) {
  const t = useT();
  return (
    <ul className="grid gap-x-6 gap-y-1.5 text-[13px] sm:grid-cols-2" aria-label={t("Checks of the assistant")}>
      {checks.map((c) => (
        <li key={c.name} className="flex items-baseline gap-2"><StatusDot tone={c.ok ? "ok" : "warn"} />
          <span className="text-ink">{t(CHECK[c.name] ?? c.name)}</span><span className="text-ink-3">{t(CHECK_CODE[c.code] ?? c.code)}</span></li>
      ))}
    </ul>
  );
}

// ------------------------------------------------------------------------------------------ the form
function Settings({ view, checked, reading, onRead }: { view: AssistantSettingsView; checked: number; reading: boolean; onRead: () => void }) {
  const t = useT();
  const st = useServerText();
  const client = useQueryClient();
  const [base, setBase] = useState(view);
  const [draft, setDraft] = useState<AssistantSettings>(view.settings);
  const [audit, setAudit] = useState(false);
  const [signIn, setSignIn] = useState(false);
  const [checksOpen, setChecksOpen] = useState(false);
  const dirty = !same(draft, base.settings);
  const moved = view.version !== base.version;
  const adopt = (next: AssistantSettingsView) => { setBase(next); setDraft(next.settings); };
  // a newer version read in the background replaces the form only while nothing was edited
  useEffect(() => { if (moved && !dirty) adopt(view); }, [moved, dirty, view]);

  const reauth = useReauth(useWindowOpen(view.reauth_expires_at), [["assistant"], ["config-versions"]]);
  const test = useMutation({
    mutationFn: assistantApi.testConnection,
    onSuccess: () => { void client.invalidateQueries({ queryKey: ["assistant"] }); },
  });
  const set = (patch: Partial<AssistantSettings>) => setDraft({ ...draft, ...patch });
  const { options, locked, diagnostics } = view;
  const connection = test.data?.connection ?? view.connection;
  const status = CONNECTION[connection.status];
  const verified = connection.released && connection.account === "verified";
  const why = (code: string | undefined | null) => (code ? t(REASON[code] ?? code) : undefined);
  const named = (values: string[], words: Record<string, string>): Choice[] => values.map((v) => ({ value: v, label: t(words[v] ?? v) }));
  const timeout = (n: number | null) => (n === null ? t("Existing research limits") : t("{n} min", { n }));
  const profile = (Object.entries(options.profiles).find(([, values]) => equal(values, draft.permissions))?.[0] ?? "custom") as AssistantProfile;
  const valid = (["drafts_per_day", "tests_per_week", "calls_per_answer", "kept_calls"] as const).every((k) => Number.isInteger(draft[k]) && draft[k] >= options[k].min && draft[k] <= options[k].max);
  const changed = (Object.keys(draft) as Array<keyof AssistantSettings>).filter((k) => !same(draft[k], base.settings[k]));
  const save = () => reauth.ask({
    title: "Save the AI Assistant settings?", confirmLabel: "Save",
    detail: t("A new version of the assistant's settings is recorded. Trading, the engines and the Intraday agents are not changed."),
    run: async (credentials) => {
      try {
        const saved = await withReason(assistantApi.saveSettings(credentials, draft, base.version), t);
        client.setQueryData(KEY, saved);
        adopt(saved);
      } catch (error) {
        void client.invalidateQueries({ queryKey: KEY }); // a conflict shows the version that is saved now
        throw error;
      }
    },
  });

  return (
    <>
    <form className="space-y-4" aria-label={t("Settings of the AI Assistant")} onSubmit={(e) => { e.preventDefault(); if (dirty && valid && !moved) save(); }}>
      {moved && dirty && (
        <Notice tone="warn" title="These settings were changed somewhere else">
          <span className="flex flex-wrap items-center gap-3">{t("Version {n} is saved now. Load it and make your changes again; they cannot be saved over it.", { n: view.version })}
            <Button onClick={() => adopt(view)}><T>Load the saved version</T></Button></span>
        </Notice>
      )}

      <Card title="Connection and authentication" actions={<Badge tone={status.tone}><StatusDot tone={status.tone} />{t(status.label)}</Badge>}>
        <div className="space-y-4">
          <div className="grid gap-4 lg:grid-cols-3">
            <SelectField label={t("Connection method")} value={draft.connection_method} onChange={(v) => set({ connection_method: v })}
              choices={options.connection_method.map((m) => ({ value: m, label: `${t(METHOD[m] ?? m)}${options.connection_method_locked[m] ? ` · ${t("locked")}` : ""}`, disabled: Boolean(options.connection_method_locked[m]) }))} />
            <ReadField label={t("Runtime")} value={connection.runtime_version ?? t(connection.status === "connected" ? "Connected" : "Not connected")} />
            <ReadField label={t("Account / subscription")} value={connection.account === "verified" ? `${t("Verified")}${connection.plan ? ` · ${PLAN[connection.plan] ?? connection.plan}` : ""}` : t("Not verified")} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {/* no route signs in or out: that happens in the provider's own client only, so the button shows how */}
            <Button size="lg" disabled={!connection.released} aria-expanded={signIn} aria-controls="assistant-sign-in" onClick={() => setSignIn((open) => !open)}><T>Connect via official sign-in</T></Button>
            <Button size="lg" disabled={test.isPending} onClick={() => test.mutate()}>{test.isPending ? "Testing…" : "Test connection"}</Button>
            <span className="text-[13px] font-medium text-amber-300">{t("No automatic switch to API billing")}</span>
          </div>
          <div className="space-y-1 text-[13px] text-ink-3">
            <p>{!connection.released && <span className="text-ink-2">{why("connection_not_released")} </span>}{t("Signing in is possible only in the provider's own client, not from this page.")}</p>
            <p>{t("Authentication stays in the approved Claude client. TECHI stores no password and no subscription token.")}</p>
          </div>
          {connection.released && connection.reason && connection.reason !== "not_tested" && <p className="text-[13px] font-medium text-amber-300">{why(connection.reason)}</p>}
          {connection.login_ends_at && <p className="text-[13px] text-ink-2">{t("The sign-in ends")} <Timestamp iso={connection.login_ends_at} relative={false} />. {t("Sign in again before that date.")}</p>}
          {signIn && (
            <section id="assistant-sign-in" aria-label={t("Official sign-in on the server")} className="space-y-2 rounded-lg border border-line bg-surface-2/60 p-3 text-[13px] text-ink-2">
              <h3 className="font-medium text-ink">{t("Official sign-in on the server")}</h3>
              <ol className="list-decimal space-y-1 pl-5">
                <li>{t("Open a terminal on the server and run:")} <code className="break-all rounded bg-canvas px-1.5 py-0.5 font-mono text-xs text-ink">{SIGN_IN}</code></li>
                <li>{t("Open the address it shows, sign in with your Claude subscription and paste the code into the terminal.")}</li>
                <li>{t("Come back here and press Test connection.")}</li>
              </ol>
              <p className="text-ink-3">{t("To sign out:")} <code className="break-all font-mono text-xs">{SIGN_OUT}</code></p>
              <p className="text-ink-3">{t("Keep usage credits switched off in your Claude account: only then can no message cost more than the subscription.")}</p>
            </section>
          )}
          {test.error && <p role="alert" className="text-xs text-rose-500">{refusal(test.error, t) ?? errorText(test.error, t, st)}</p>}
          {test.data && <div role="status" className="rounded-lg border border-line bg-surface-2/60 p-3"><p className="mb-2 text-[13px] font-medium text-ink">{t("Result of the test: {state}", { state: t(status.label) })}</p><Checks checks={test.data.checks} /></div>}
        </div>
      </Card>

      <div className="grid items-start gap-4 lg:grid-cols-2">
        <Card title="Assistant defaults">
          <div className="space-y-4">
            <SelectField label={t("Global chat")} value={draft.enabled ? "on" : "off"} onChange={(v) => set({ enabled: v === "on" })}
              choices={[{ value: "off", label: t(verified ? "Off" : "Off until the connection is verified") }, { value: "on", label: t("On"), disabled: !verified && !base.settings.enabled }]} />
            <SelectField label={t("Model")} value={draft.model ?? ""} onChange={(v) => set({ model: v || null })}
              choices={[{ value: "", label: t(options.model.length ? "Default (Opus)" : "Default (Opus) · models are listed after the connection") }, ...options.model.map((m) => ({ value: m, label: m }))]} />
            <SelectField label={t("Reasoning")} value={draft.reasoning} onChange={(v) => set({ reasoning: v })} choices={named(options.reasoning, REASONING)} />
            <SelectField label={t("Conversation language")} value={draft.language} onChange={(v) => set({ language: v })} choices={named(options.language, LANGUAGE)} />
            <SelectField label={t("Context scope")} value={draft.context_scope} onChange={(v) => set({ context_scope: v })} choices={named(options.context_scope, SCOPE)} />
            <ReadField label={t("API fallback")} value={t(draft.api_fallback ? "On" : "Off")} locked={why(locked.api_fallback) ?? ""} />
          </div>
        </Card>
        <Card title="Permissions">
          <div className="space-y-3">
            <fieldset>
              <legend className="text-xs leading-5 text-ink-3">{t("Profile: it fills in the permissions below")}</legend>
              <div className="mt-1 grid gap-2 sm:grid-cols-2">
                {(Object.keys(PROFILE) as AssistantProfile[]).filter((name) => name === "custom" || name in options.profiles).map((name) => (
                  <label key={name} className={cx("flex items-start gap-2.5 rounded-lg border p-3", name === profile ? "border-action bg-surface-2" : "border-line bg-surface-2/60", name === "custom" && name !== profile ? "opacity-60" : "cursor-pointer hover:border-field")}>
                    <input type="radio" name="assistant-profile" value={name} checked={name === profile} disabled={name === "custom" && name !== profile} onChange={() => set({ permissions: { ...draft.permissions, ...options.profiles[name] } })} className="mt-1 accent-(--action) dark:scheme-dark" />
                    <span><span className="block text-sm font-medium text-ink">{t(PROFILE[name].label)}</span><span className="mt-0.5 block text-xs text-ink-3">{t(PROFILE[name].hint)}</span></span>
                  </label>
                ))}
              </div>
            </fieldset>
            {Object.entries(options.permissions).map(([name, choices]) => (
              <SelectField key={name} row label={t(PERMISSION[name] ?? name)} value={draft.permissions[name] ?? ""} choices={named(choices, CHOICE)}
                onChange={(v) => set({ permissions: { ...draft.permissions, [name]: v } })} />
            ))}
            <div className="grid items-center gap-x-4 gap-y-1 text-[13px] sm:grid-cols-[minmax(0,1fr)_minmax(0,14rem)]" data-testid="assistant-orders">
              <span className="text-ink">{t("DEMO / REAL orders and arbitrary shell")}</span>
              <span className="flex min-h-9 items-center gap-2 font-medium text-amber-300 sm:px-3"><Icon name="lock" />{t("Blocked")}<span className="font-normal text-ink-3">{why(locked.orders)}</span></span>
            </div>
            <p className="text-[13px] text-ink-3">{t("Every action passes the existing gates. A permission never bypasses risk, data licensing or the hold-out.")}</p>
          </div>
        </Card>
      </div>

      <Card title="Limits" subtitle="Counted by the server from the record: deleting a chat or a draft gives nothing back">
        <div className="space-y-4">
          <div className="grid gap-6 sm:grid-cols-2">
            <QuotaField label="Drafts in 24 hours" quota={view.quotas.drafts} value={draft.drafts_per_day} range={options.drafts_per_day} onChange={(n) => set({ drafts_per_day: n })} />
            <QuotaField label="Counted tests in 7 days" quota={view.quotas.tests} value={draft.tests_per_week} range={options.tests_per_week} onChange={(n) => set({ tests_per_week: n })} />
          </div>
          <div className="grid gap-6 border-t border-line pt-3 sm:grid-cols-2">
            <NumberField name="Tool calls in one answer" label={t("Tool calls in one answer")} value={draft.calls_per_answer} range={options.calls_per_answer} onChange={(n) => set({ calls_per_answer: n })}
              hint="A whole number from {min} to {max}. An answer still ends after five minutes." />
            <NumberField name="Calls kept for recommendations" label={t("Calls kept for recommendations")} value={draft.kept_calls} range={options.kept_calls} onChange={(n) => set({ kept_calls: n })}
              hint="A whole number from {min} to {max}. Reading never uses these calls up." />
          </div>
          <div className="grid gap-4 border-t border-line pt-3 sm:grid-cols-2">
              <SelectField label={t("Concurrent research jobs")} value={String(draft.max_concurrent_jobs)} onChange={(v) => set({ max_concurrent_jobs: Number(v) })}
                choices={options.max_concurrent_jobs.map((n) => ({ value: String(n), label: String(n) }))} />
              {options.job_timeout_minutes.length > 1
                ? <SelectField label={t("Job timeout")} value={String(draft.job_timeout_minutes)} onChange={(v) => set({ job_timeout_minutes: v === "null" ? null : Number(v) })}
                    choices={options.job_timeout_minutes.map((n) => ({ value: String(n), label: timeout(n) }))} />
                : <ReadField label={t("Job timeout")} value={timeout(draft.job_timeout_minutes)} />}
            </div>
        </div>
      </Card>

      <Card title="Diagnostics and history">
        <div className="space-y-4">
          <dl className="grid grid-cols-2 gap-4 lg:grid-cols-5">
            {([["MCP tools", String(diagnostics.tools)], ["Conversations", String(diagnostics.conversations)],
              ["Last connection test", (connection.last_test_at ?? diagnostics.last_test_at) ? <Timestamp iso={connection.last_test_at ?? diagnostics.last_test_at} /> : DASH],
              ["Session storage", diagnostics.session_storage === "server" ? t("On this server") : diagnostics.session_storage], ["Paid API usage", t(CHOICE[diagnostics.paid_api_usage] ?? diagnostics.paid_api_usage)]] as Array<[string, ReactNode]>).map(([label, value]) => (
              <div key={label} className="min-w-0"><dt className="text-xs text-ink-3">{t(label)}</dt><dd className="num text-[15px] font-semibold text-ink">{value}</dd></div>
            ))}
          </dl>
          <div className="flex flex-wrap items-end gap-3">
            <div className="w-full sm:w-56"><SelectField label={t("Conversation retention")} value={String(draft.retention_days)} onChange={(v) => set({ retention_days: Number(v) })}
              choices={options.retention_days.map((n) => ({ value: String(n), label: t("{n} days", { n }) }))} /></div>
            <Button size="lg" onClick={() => setAudit(true)}><T>Action history</T></Button>
            <Button size="lg" disabled={reading} onClick={() => { setChecksOpen(true); onRead(); }}><T>Run diagnostics</T></Button>
          </div>
          {checksOpen && <div role="status" className="rounded-lg border border-line bg-surface-2/60 p-3"><p className="mb-2 text-xs text-ink-3">{t(reading ? "Checking…" : "Checked")} {!reading && <Timestamp iso={new Date(checked).toISOString()} relative={false} />}</p><Checks checks={diagnostics.checks} /></div>}
          <TechDetails lazy summary="Tools the assistant may use"><Tools /></TechDetails>
        </div>
      </Card>

      <div data-testid="assistant-save" className={cx("flex flex-wrap items-center gap-2 rounded-xl border bg-surface px-4 py-3", dirty ? "sticky bottom-3 z-10 border-amber-500 max-md:bottom-20" : "border-line")}>
        {dirty ? <p role="status" className="mr-auto min-w-0 text-[13px] text-ink-2"><strong className="font-semibold text-amber-300">{t("Not saved yet")}:</strong> {changed.map((k) => t(SETTING[k] ?? k)).join(", ")}</p>
          : <p className="mr-auto text-[13px] text-ink-3">{base.version === 0 ? t("Never saved: these are the defaults.") : t("version {n}", { n: base.version })} · {t("Every change is recorded. The trading controls stay as they are.")}</p>}
        <Button size="lg" disabled={!dirty} onClick={() => adopt(view)}><T>Discard changes</T></Button>
        <Button size="lg" type="submit" tone="primary" disabled={!dirty || !valid || moved}><T>Save settings</T></Button>
      </div>
    </form>
    {audit && <Audit onClose={() => setAudit(false)} />}
    {reauth.dialog}
    </>
  );
}

function Tools() {
  const t = useT();
  const st = useServerText();
  const query = useAssistantTools(true);
  type Row = NonNullable<typeof query.data>["tools"][number];
  const columns: Column<Row>[] = [
    { key: "title", header: "Tool", wrap: true, cell: (x) => <><div className="text-ink">{st(x.title)}</div><div className="text-xs text-ink-3">{st(x.description)}</div></> },
    { key: "name", header: "Name", cell: (x) => <span className="font-mono text-xs">{x.name}</span> },
    { key: "level", header: "Level", cell: (x) => t(LEVEL[x.level] ?? x.level) },
    { key: "permission", header: "Permission", wrap: true, cell: (x) => t(PERMISSION[x.module] ?? x.module) },
  ];
  return <QueryView query={query}>{(data) => <DataTable rows={data.tools} columns={columns} rowKey={(x) => x.name} sticky />}</QueryView>;
}
export const LEVEL: Record<string, string> = { read: "Read only", research: "Research", operator: "Needs the operator" };

function Audit({ onClose }: { onClose: () => void }) {
  const query = useAssistantAudit();
  const st = useServerText();
  return (
    <Drawer title="Action history of the assistant" subtitle="The last 50 entries, newest first" label="Action history of the assistant" onClose={onClose}>
      <QueryView query={query}>{(data) => (data.entries.length === 0 ? <EmptyState compact title="Nothing recorded yet" /> : (
        <ol className="divide-y divide-line">
          {data.entries.map((e, i) => (
            <li key={i} className="py-2 text-[13px]"><div className="flex flex-wrap justify-between gap-2 text-xs text-ink-3"><span className="font-mono">{e.action}</span><span>{e.actor} · <Timestamp iso={e.at} relative={false} /></span></div>
              <p className="text-ink [overflow-wrap:anywhere]">{st(e.summary)}</p></li>
          ))}
        </ol>
      ))}</QueryView>
    </Drawer>
  );
}

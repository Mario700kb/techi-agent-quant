import { T, TN, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Lock } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { ApiError, api } from "../api/client";
import { useAnalysisConfig, useSettings } from "../api/hooks";
import type { AnalysisConfigView, AnalysisPreferences, Preferences, SettingsView } from "../api/types";
import { TechDetails } from "../components/kit";
import { FieldRow } from "../components/kitV31";
import { Badge, Button, Card, Grid, KeyValue, Notice, PageHeader, QueryView } from "../components/ui";
import { InstallAppButton, isStandalone, useInstallPrompt } from "../components/InstallApp";

const RESEARCH = [
  ["gpt", "GPT / Codex"],
  ["claude", "Claude"],
  ["gemini", "Gemini"],
  ["deepseek", "DeepSeek (research)"],
  ["nvidia", "NVIDIA"],
] as const;
import { DASH, formatPercent, titleCase } from "../lib/format";

/** Preferences: how the dashboard looks, for every device of the operator. */
export function SettingsPage() {
  const settings = useSettings();
  return (
    <>
      <PageHeader title="Preferences" description="Display preferences can be changed here. Everything else is shown read-only." />
      <QueryView query={settings}>{(data) => <div className="space-y-4"><PreferencesForm preferences={data.preferences} /><InstallAppCard /></div>}</QueryView>
    </>
  );
}

/** Maintenance: the tools that are rarely needed, and the configuration files as they stand. Read only. */
export function MaintenancePage() {
  const settings = useSettings();
  return (
    <>
      <PageHeader title="Maintenance" description="Tools that are rarely needed and the configuration files as the server reads them." />
      <div className="space-y-4">
        <Card title="Maintenance" subtitle="each tool opens where it runs and asks for its own confirmation">
          <FieldRow label="Legacy evidence register" action={<Go to="/advanced?tab=legacy" />}><T>read only</T></FieldRow>
          <FieldRow label="Factory history" action={<Go to="/advanced?tab=factory-campaigns" />}><T>campaigns, backtests and evidence of the retired workflow</T></FieldRow>
          <FieldRow label="Strategy registry" action={<Go to="/strategies?tab=versions" />}><T>register a bundled strategy file</T></FieldRow>
          <FieldRow label="Engine output and gateway checks" action={<Go to="/health" />}><T>re-read local files, gateway diagnostics, provider checks</T></FieldRow>
        </Card>
        <QueryView query={settings}>{(data) => <TechDetails summary="Configuration files, read only"><ReadOnly data={data} /></TechDetails>}</QueryView>
      </div>
    </>
  );
}
const Go = ({ to }: { to: string }) => <Link to={to} className="inline-flex h-8 items-center rounded-lg border border-field px-3 text-[13px] font-medium text-ink hover:bg-surface-2"><T>Open…</T></Link>;

function ReadOnly({ data }: { data: SettingsView }) {
  const st = useServerText();
  const t = useT();
  return (
    <div className="space-y-4">
      <Notice tone="info" title="Read-only configuration">{st(data.read_only_notice)}</Notice>
      {data.config_error && <Notice tone="bad" title="Configuration is invalid">{data.config_error}</Notice>}
      <Grid>
        <Card title="Execution safety" actions={<Lock className="size-4 text-ink-3" aria-hidden />}>
          <KeyValue
            items={[
              ["Trading execution", <Badge key="e" tone="neutral"><T>DISABLED</T></Badge>],
              ["Phase", data.execution.phase],
              ["Broker writes locked", t(data.execution.broker_writes_locked ? "yes (in code)" : "no")],
              ["Eligible account types", data.execution.allowed_account_kinds.map((k) => k.toUpperCase()).join(", ")],
            ]}
          />
          <p className="mt-3 text-xs text-ink-3"><T>These protections are mandatory and cannot be changed from the dashboard.</T></p>
        </Card>
      </Grid>
      <Grid className="lg:grid-cols-3">
        <Card title="AI agents">
          <KeyValue
            items={data.agents.map((a) => [
              String(a.display_name),
              <span key={String(a.id)} className="flex items-center justify-end gap-1">
                <span className="font-mono text-xs text-ink-3">{String(a.model)}</span>
                <Badge tone={a.enabled ? "ok" : "neutral"}>{a.enabled ? "ON" : "OFF"}</Badge>
              </span>,
            ])}
          />
          <p className="mt-3 text-xs text-ink-3"><TN text="CLI agents: config/model_config.yaml and config/deepseek_config.yaml. API keys: {link}." nodes={{ link: <Link to="/settings/ai-providers" className="text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>Settings → AI Providers</T></Link> }} /></p>
        </Card>
        <Card title="Analysis schedules">
          <KeyValue items={Object.entries(data.schedules).map(([k, v]) => [titleCase(k), <span key={k} className="text-xs">{v === null ? DASH : typeof v === "string" ? st(v) : String(v)}</span>])} />
        </Card>
        <Card title="Data refresh">
          <KeyValue items={Object.entries(data.refresh).map(([k, v]) => [titleCase(k), <span key={k} className="num">{v}s</span>])} />
        </Card>
      </Grid>
      <Card title="Risk parameters" subtitle="config/risk_config.yaml (validated; capped by the hard limits in code)">
        {data.risk ? <RiskParams risk={data.risk} /> : <p className="text-sm text-ink-3"><T>Not available.</T></p>}
      </Card>
    </div>
  );
}

function InstallAppCard() {
  const { available } = useInstallPrompt();
  const installed = isStandalone();
  return (
    <Card title="Install the app" subtitle="Open TECHI from the desktop, the taskbar or the phone home screen">
      {installed ? (
        <p className="text-sm text-ink-2"><T>TECHI is running as an installed app on this device.</T></p>
      ) : (
        <div className="space-y-3 text-sm text-ink-2">
          {available && <InstallAppButton className="w-auto justify-center py-2 text-sm" />}
          <ul className="list-disc space-y-1.5 pl-5 text-xs text-ink-3">
            <li><T>Chrome or Edge (computer, Android): the install icon in the address bar, or menu → Install app.</T></li>
            <li><T>iPhone or iPad (Safari): Share → Add to Home Screen.</T></li>
            <li><T>The device must trust the TECHI certificate (internal CA); otherwise the browser does not offer installation.</T></li>
          </ul>
          <p className="text-xs text-ink-3"><T>The app stores no trading data on the device: prices, positions and analyses always come live from the server.</T></p>
        </div>
      )}
    </Card>
  );
}

function RiskParams({ risk }: { risk: Record<string, unknown> }) {
  const t = useT();
  return (
    <Grid className="md:grid-cols-3">
      {Object.entries(risk).map(([section, values]) => (
        <div key={section}>
          <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-ink-3">{t(titleCase(section))}</div>
          {values && typeof values === "object" ? (
            <KeyValue
              items={Object.entries(values as Record<string, unknown>)
                .filter(([, v]) => typeof v !== "object" || v === null)
                .map(([k, v]) => [titleCase(k), <span key={k} className="num text-xs">{v === null ? t("not set") : typeof v === "number" && v > 0 && v < 1 ? formatPercent(v, 2) : String(v)}</span>])}
            />
          ) : (
            <span>{String(values)}</span>
          )}
        </div>
      ))}
    </Grid>
  );
}

function PreferencesForm({ preferences }: { preferences: Preferences }) {
  const client = useQueryClient();
  const [draft, setDraft] = useState(preferences);
  const [instruments, setInstruments] = useState(preferences.instruments.join(", "));
  useEffect(() => {
    setDraft(preferences);
    setInstruments(preferences.instruments.join(", "));
  }, [preferences]);
  const save = useMutation({
    mutationFn: api.updatePreferences,
    onSuccess: () => void client.invalidateQueries(),
  });
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate({ ...draft, instruments: instruments.split(/[\s,]+/).filter(Boolean) });
  };
  const t = useT();
  const field = "h-9 w-full max-w-sm rounded-lg border border-field bg-canvas px-3 text-[13px] text-ink focus:border-action focus:outline-none";
  const error = save.error instanceof ApiError ? t("The API rejected these values (check the instrument symbols and the refresh interval).") : save.error ? t("Could not save.") : null;
  return (
    <Card title="Preferences" subtitle="stored on the server for every device">
      <form onSubmit={submit} aria-label={t("Display preferences")}>
        <FieldRow label="Language" htmlFor="pref-language">
          <select id="pref-language" className={field} value={draft.language ?? "en"} onChange={(e) => setDraft({ ...draft, language: e.target.value as NonNullable<Preferences["language"]> })}>
            <option value="en">English</option><option value="sq">Shqip</option>
          </select>
        </FieldRow>
        <FieldRow label="Time zone" htmlFor="pref-timezone">
          <select id="pref-timezone" className={field} value={draft.timezone} onChange={(e) => setDraft({ ...draft, timezone: e.target.value as Preferences["timezone"] })}>
            <option value="utc">UTC</option><option value="local">{t("Browser local time")}</option>
          </select>
        </FieldRow>
        <FieldRow label="Theme" htmlFor="pref-theme">
          <select id="pref-theme" className={field} value={draft.theme} onChange={(e) => setDraft({ ...draft, theme: e.target.value as Preferences["theme"] })}>
            <option value="dark">{t("Dark")}</option><option value="light">{t("Light")}</option>
          </select>
        </FieldRow>
        <FieldRow label="Up / down colours" htmlFor="pref-colours">
          <select id="pref-colours" className={field} value={draft.price_colors} onChange={(e) => setDraft({ ...draft, price_colors: e.target.value as Preferences["price_colors"] })}>
            <option value="green_up">{t("Green up / red down")}</option><option value="red_up">{t("Red up / green down")}</option><option value="colorblind">{t("Colour-blind (blue / orange)")}</option>
          </select>
        </FieldRow>
        <FieldRow label="Refresh interval (seconds, 5–300)" htmlFor="pref-refresh">
          <input id="pref-refresh" type="number" min={5} max={300} className={field} value={draft.refresh_seconds} onChange={(e) => setDraft({ ...draft, refresh_seconds: Number(e.target.value) })} />
        </FieldRow>
        <FieldRow label="Monitored instruments (comma-separated)" htmlFor="pref-instruments">
          <input id="pref-instruments" className={field} value={instruments} onChange={(e) => setInstruments(e.target.value)} placeholder="XAUUSD, EURUSD, GBPUSD" />
        </FieldRow>
        <div className="flex items-center gap-3 pt-4">
          <Button type="submit" tone="primary" disabled={save.isPending}>{t("Save preferences")}</Button>
          {save.isSuccess && <span className="text-xs text-emerald-500">{t("Saved.")}</span>}
          {error && <span className="text-xs text-rose-500" role="alert">{error}</span>}
        </div>
      </form>
    </Card>
  );
}

export function AnalysisPreferencesPanel() {
  const config = useAnalysisConfig();
  return (
    <Card title="AI analysis preferences" subtitle="Defaults for the analysis form and per-call cost estimates (display only)">
      <QueryView query={config}>{(data) => <AnalysisPreferencesForm config={data} />}</QueryView>
    </Card>
  );
}

function AnalysisPreferencesForm({ config }: { config: AnalysisConfigView }) {
  const t = useT();
  const client = useQueryClient();
  const [draft, setDraft] = useState<AnalysisPreferences>(config.preferences);
  useEffect(() => setDraft(config.preferences), [config.preferences]);
  const save = useMutation({ mutationFn: api.updateAnalysisPreferences, onSuccess: () => void client.invalidateQueries() });
  const field = "mt-1 w-full rounded-md border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink focus:border-action focus:outline-none";
  const submit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate(draft);
  };
  return (
    <form onSubmit={submit} aria-label={t("AI analysis preferences")} className="grid gap-3 sm:grid-cols-2">
      <label className="text-xs text-ink-3"><T>Default mode</T>
        <select className={field} value={draft.default_mode} onChange={(e) => setDraft({ ...draft, default_mode: e.target.value as AnalysisPreferences["default_mode"] })}>
          <option value="offline_simulation">{t("Offline simulation (free)")}</option>
          <option value="research">{t("Research (paid providers)")}</option>
        </select>
      </label>
      <label className="text-xs text-ink-3"><T>Default timeframe</T>
        <select className={field} value={draft.default_timeframe} onChange={(e) => setDraft({ ...draft, default_timeframe: e.target.value })}>
          {config.timeframes.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
      </label>
      <fieldset className="text-xs text-ink-3 sm:col-span-2">
        <legend><T>Default agents and estimated cost per call (USD)</T></legend>
        <div className="mt-1 grid gap-2 sm:grid-cols-2">
          {RESEARCH.map(([id, label]) => (
            <div key={id} className="flex items-center gap-2 rounded-md border border-line px-2 py-1.5">
              <label className="flex min-w-0 flex-1 items-center gap-1.5 text-sm text-ink">
                <input type="checkbox" checked={draft.default_agents.includes(id)}
                  onChange={(e) => setDraft({ ...draft, default_agents: e.target.checked ? [...draft.default_agents, id] : draft.default_agents.filter((a) => a !== id) })} />
                {t(label)}
              </label>
              <input type="number" min={0} max={100} step="0.001" aria-label={t("Estimated cost per call for {agent}", { agent: t(label) })} placeholder={t("unknown")}
                value={draft.cost_per_call_usd[id] ?? ""}
                onChange={(e) => {
                  const next = { ...draft.cost_per_call_usd };
                  if (e.target.value === "") delete next[id];
                  else next[id] = Number(e.target.value);
                  setDraft({ ...draft, cost_per_call_usd: next });
                }}
                className="w-24 rounded border border-line bg-surface-2 px-1.5 py-1 text-right text-xs text-ink" />
            </div>
          ))}
        </div>
        <p className="mt-1 text-[11px] text-ink-3"><T>Estimates are shown in the confirmation dialog; they do not enable or limit anything. Paid analysis itself is enabled only on the server.</T></p>
      </fieldset>
      <div className="flex items-center gap-3 sm:col-span-2">
        <button type="submit" disabled={save.isPending} className="rounded-md bg-action px-3 py-1.5 text-sm font-medium text-on-action hover:bg-action-hover disabled:opacity-50"><T>Save analysis preferences</T></button>
        {save.isSuccess && <span className="text-xs text-emerald-500"><T>Saved.</T></span>}
        {save.isError && <span className="text-xs text-rose-500" role="alert"><T>The API rejected these values.</T></span>}
      </div>
    </form>
  );
}

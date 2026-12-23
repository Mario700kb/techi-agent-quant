import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
// Settings → AI Providers (ADR-0018, plan F3).
//
// API keys are write-only: a key typed here is sent once and never comes back (the API serves
// only "…last4" and a fingerprint). It lives in this component's state until the request
// finishes and is then cleared; it never enters the query cache or any storage.
// Every change asks for the password and a fresh authenticator code (reauth).

import { AnalysisPreferencesPanel } from "./Settings";
import { useQueryClient } from "@tanstack/react-query";
import { KeyRound, ShieldCheck } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link, Navigate, useLocation } from "react-router";
import { aiConfig } from "../api/client";
import { FIELD, useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { useAiAccounts, useAiProviders, useAnalysisConfig, useAnalysisSchedule } from "../api/hooks";
import type { AiAccountSettings, AiAccountView, AiProviderInfo, AiProvidersView, AnalysisScheduleConfig } from "../api/types";
import { Badge, Button, Card, Grid, KeyValue, PageHeader, QueryView, Timestamp } from "../components/ui";
import type { Tone } from "../lib/status";
import { runsInRange, scheduleQuotaProblems } from "../lib/scheduleQuota";


const NVIDIA_TERMS_URL = "https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf";
const UNTESTED = { tone: "neutral" as Tone, label: "NOT TESTED" };
const STATUS: Record<string, { tone: Tone; label: string }> = {
  ready: { tone: "ok", label: "KEY OK" },
  unverified: { tone: "warn", label: "UNVERIFIED" },
  rejected: { tone: "bad", label: "KEY REJECTED" },
  untested: { tone: "neutral", label: "NOT TESTED" },
};

/** Analysis and schedule: when the paid analysis runs, and the defaults of a run by hand. */
export function AnalysisSchedulePage() {
  const providers = useAiProviders();
  const until = useAiAccounts().data?.reauth_expires_at ?? null;
  const reauth = useReauth(useWindowOpen(until), [["ai-accounts"], ["analysis-config"], ["control-state"], ["scheduler"]]);
  return (
    <>
      <PageHeader title="Analysis and schedule" description="When the scheduled analysis runs and with which limits. Changes need your password and an authenticator code." />
      <QueryView query={providers}>
        {(info) => (
          <div className="space-y-4">
            <ScheduleCard ask={reauth.ask} paidEnabled={info.paid_analysis_enabled} />
            <ScheduleCard ask={reauth.ask} paidEnabled={info.paid_analysis_enabled} profile="binance_spot" />
            <p className="text-[13px] text-ink-3"><Link to="/scheduler" className="text-ink underline decoration-field underline-offset-2 hover:decoration-ink"><T>Mode, triggers and quotas of the scheduler</T></Link></p>
            <AnalysisPreferencesPanel />
          </div>
        )}
      </QueryView>
      {reauth.dialog}
    </>
  );
}

// ---------------------------------------------------------------- page
export function AiProvidersPage() {
  const t = useT();
  const { hash } = useLocation();
  const providers = useAiProviders();
  const accounts = useAiAccounts();
  const until = accounts.data?.reauth_expires_at ?? null;
  const windowOpen = useWindowOpen(until);
  const reauth = useReauth(windowOpen, [["ai-accounts"], ["analysis-config"], ["agents"], ["control-state"], ["scheduler"]]);
  if (hash === "#analysis-schedule") return <Navigate to="/settings/schedule#analysis-schedule" replace />; // links in older records
  return (
    <>
      <PageHeader
        title="AI Providers"
        description="API keys for the research agents. Keys are stored encrypted on the server and can never be shown again."
      />
      <QueryView query={providers}>
        {(info) => (
          <div className="space-y-4">
            <PaidAnalysisCard info={info} ask={reauth.ask} />
            <p className="flex items-center gap-1.5 text-xs text-ink-3">
              <ShieldCheck className="size-3.5" aria-hidden />
              {t("Changes need your password and an authenticator code; after that, 5 minutes without a code in this session. Testing a key only lists the provider's models: no prompt, no cost.")}
              {windowOpen && until && (
                <Badge tone="ok" title={t("Ends at the time shown; using it does not extend it")}>
                  {t("CONFIRMED UNTIL {time}", { time: new Date(until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) })}
                </Badge>
              )}
            </p>
            <QueryView query={accounts}>
              {(data) => (
                <Grid className="xl:grid-cols-2">
                  {info.providers.map((provider) => (
                    <ProviderCard key={provider.id} provider={provider}
                      accounts={data.accounts.filter((a) => a.provider === provider.id)} ask={reauth.ask} />
                  ))}
                </Grid>
              )}
            </QueryView>
          </div>
        )}
      </QueryView>
      {reauth.dialog}
    </>
  );
}


const AGENT_LABELS: Record<string, string> = { gpt: "GPT", claude: "Claude", gemini: "Gemini", deepseek: "DeepSeek", nvidia: "NVIDIA" };

/** Scheduled real analysis (ADR-0018 Amendment 3): off by default; turning it on is the cost confirmation. */
function ScheduleCard({ ask, paidEnabled, profile }: { ask: Ask; paidEnabled: boolean; profile?: "binance_spot" }) {
  const t = useT();
  const schedule = useAnalysisSchedule(profile);
  const crypto = profile === "binance_spot";
  const config = useAnalysisConfig();
  const client = useQueryClient();
  const [draft, setDraft] = useState<Partial<AnalysisScheduleConfig>>({});
  const current = schedule.data?.config;
  const { hash } = useLocation();
  const scheduleVisible = Boolean(current && config.data);
  useEffect(() => setDraft({}), [current?.updated_at]);
  useEffect(() => {
    if (!crypto && scheduleVisible && hash === "#analysis-schedule") {
      document.getElementById("analysis-schedule")?.focus();
    }
  }, [crypto, hash, scheduleVisible]);
  if (!schedule.data || !config.data || !current) return null;
  const choices = schedule.data.instruments ?? config.data.instruments;
  const dropped = schedule.data.dropped_instruments ?? [];
  if (crypto && choices.length === 0 && !current.enabled) {
    return (
      <section aria-label={t("Scheduled crypto analysis")} className="rounded-xl border border-line bg-surface p-4 text-xs text-ink-3">
        <div className="mb-1 text-sm font-semibold text-ink"><T>Scheduled analysis · Binance crypto</T></div>
        <T>Available while the Binance feed runs on the server.</T>
      </section>
    );
  }
  const value = { ...current, ...draft };
  // only this market's instruments are ever sent back (crypto plan phase 0: separate schedules)
  const mine = (list: string[]) => list.filter((i) => (schedule.data?.instruments ?? config.data?.instruments ?? []).includes(i));
  const changed = Object.keys(draft).length > 0;
  const limits = schedule.data.limits;
  const state = schedule.data.state;
  const toggle = (list: string[], item: string) => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item]);
  const save = (changes: Partial<AnalysisScheduleConfig>, title: string, confirmLabel: string, danger = false, detail?: string) =>
    ask({ title, confirmLabel, danger, detail, run: (r) => aiConfig.setSchedule(r, changes, profile),
      done: () => void client.invalidateQueries({ queryKey: ["analysis-schedule"] }) });
  const perDay = Math.round((24 * 60) / value.interval_minutes) * value.instruments.length;
  const quotas = schedule.data.agent_quotas;
  const inRange = runsInRange(value.max_runs_per_day, limits.max_runs_cap);
  const problems = inRange ? scheduleQuotaProblems(quotas, value.agents, value.max_runs_per_day, schedule.data.shared_runs) : [];
  // as on the server: the quotas are checked when the agents or the daily maximum change, and when the schedule is turned on
  const touchesQuota = "agents" in draft || "max_runs_per_day" in draft;
  const blocked = !inRange || (touchesQuota && problems.length > 0);
  const blockedOn = !inRange || problems.length > 0;
  const problemText = (p: ReturnType<typeof scheduleQuotaProblems>[number]) =>
    p.code === "agent_not_ready" ? t("Enable the NVIDIA account first (Settings → AI Providers).")
      : p.code === "agent_limit_too_low" ? t("{agent}: daily call limit {have} is below {need} runs a day; raise it first.", { agent: AGENT_LABELS[p.agent] ?? p.agent, have: p.have ?? "?", need: p.need })
        : t("{agent}: the daily budget of {have} USD is below about {need} USD for these runs; raise it in AI Models or lower the daily maximum.", { agent: AGENT_LABELS[p.agent] ?? p.agent, have: (p.have ?? 0).toFixed(2), need: p.need.toFixed(2) });
  return (
    <section id={crypto ? undefined : "analysis-schedule"} tabIndex={crypto ? undefined : -1} aria-label={t(crypto ? "Scheduled crypto analysis" : "Scheduled analysis")} className="space-y-3 rounded-xl border border-line bg-surface p-4">
      <div className="flex flex-wrap items-center gap-2 text-sm font-semibold text-ink">
        {crypto ? t("Scheduled analysis · Binance crypto") : t("Scheduled analysis")}
        <Badge tone={current.enabled ? "warn" : "neutral"}>{current.enabled ? t("ON · every {n} min", { n: current.interval_minutes }) : t("OFF")}</Badge>
        {current.enabled && !paidEnabled && <Badge tone="bad"><T>PAUSED: real AI analysis is OFF</T></Badge>}
      </div>
      {crypto ? (
        <p className="text-xs text-ink-3">
          <T>Separate from the MT5 schedule: its own instruments, timeframe, interval and daily maximum. Fresh Binance data only, one analysis at a time across both schedules, and it stops while the crypto kill switch is on. Turning it on is your cost confirmation for these runs.</T>
        </p>
      ) : (
        <p className="text-xs text-ink-3">
          {t("Runs a real (paid) analysis on a schedule, through the same checks as a manual run: fresh DEMO data only (a closed market is skipped), one analysis at a time, each AI account's daily limit and the daily maximum below. Turning it on is your cost confirmation for these runs.")}
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-4">
        <label className="text-xs text-ink-3">{t("Every (minutes)")}
          <input type="number" min={limits.min_interval} max={limits.max_interval} className={FIELD} value={value.interval_minutes}
            onChange={(e) => setDraft({ ...draft, interval_minutes: Number(e.target.value) })} />
        </label>
        <label className="text-xs text-ink-3">{t("Timeframe")}
          <select className={FIELD} value={value.timeframe} onChange={(e) => setDraft({ ...draft, timeframe: e.target.value })}>
            {config.data.timeframes.map((t) => <option key={t} value={t}>{t}</option>)}
          </select>
        </label>
        <label className="text-xs text-ink-3">{t("Max scheduled runs a day")}
          <input type="number" min={1} max={limits.max_runs_cap} className={FIELD} value={value.max_runs_per_day}
            onChange={(e) => setDraft({ ...draft, max_runs_per_day: Number(e.target.value) })} />
        </label>
        <div className="text-xs text-ink-3">{t("Today")}
          <div className="mt-2 text-sm text-ink num">{schedule.data.runs_today} / {current.max_runs_per_day}</div>
        </div>
      </div>
      <fieldset className="text-xs text-ink-3">
        <legend><T>Instruments</T></legend>
        <div className="mt-1 flex flex-wrap gap-2">
          {choices.map((i) => (
            <label key={i} className="flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-sm text-ink">
              <input type="checkbox" checked={value.instruments.includes(i)} onChange={() => setDraft({ ...draft, instruments: toggle(mine(value.instruments), i) })} />{i}
            </label>
          ))}
        </div>
      </fieldset>
      {dropped.length > 0 && (
        <p className="text-xs text-amber-500">
          {t("Removed from this schedule (they belong to the other market's schedule): {list}", { list: dropped.join(", ") })}
        </p>
      )}
      <fieldset className="text-xs text-ink-3">
        <legend><T>Agents</T></legend>
        <div className="mt-1 flex flex-wrap gap-2">
          {["claude", "gpt", "gemini", "deepseek", "nvidia"].map((a) => (
            <label key={a} className="flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-sm text-ink">
              <input type="checkbox" checked={value.agents.includes(a)} onChange={() => setDraft({ ...draft, agents: toggle(value.agents, a) })} />{AGENT_LABELS[a]}
            </label>
          ))}
        </div>
      </fieldset>
      <p className="text-xs text-amber-500">
        {t("Up to {n} analyses a day ({calls} AI call(s) each, max {max} scheduled runs). Raise the accounts' daily limits and set a spending limit at each provider.", { n: perDay, calls: value.agents.length, max: value.max_runs_per_day })}
      </p>
      {!inRange && <p role="alert" className="text-xs font-medium text-red-500">{t("The daily maximum must be a whole number from 1 to {cap}.", { cap: limits.max_runs_cap })}</p>}
      {inRange && limits.reachable_per_day !== undefined && value.max_runs_per_day > limits.reachable_per_day && (
        <p className="text-xs text-amber-500">{t("At most {h} scheduled runs start in an hour, so about {n} a trading day can start whatever the daily maximum.", { h: limits.max_per_hour ?? 3, n: limits.reachable_per_day })}</p>
      )}
      {quotas && value.agents.length > 0 && (
        <div aria-label={t("Quota check")} className="overflow-x-auto text-xs">
          <table className="w-full min-w-[34rem]">
            <thead className="text-ink-3"><tr>
              <th className="py-1 text-left font-medium"><T>Agent</T></th><th className="text-right font-medium"><T>Calls a day (limit)</T></th>
              <th className="text-right font-medium"><T>Used today</T></th><th className="text-right font-medium"><T>Daily budget (USD)</T></th>
              <th className="text-right font-medium"><T>Estimated cost a day (USD)</T></th><th className="text-right font-medium"><T>Check</T></th>
            </tr></thead>
            <tbody className="num text-ink">
              {value.agents.map((a) => {
                const q = quotas[a];
                const bad = problems.some((p) => p.agent === a);
                return (
                  <tr key={a} className="border-t border-line">
                    <td className="py-1">{AGENT_LABELS[a] ?? a}</td>
                    <td className="text-right">{q?.account ? q.daily_call_limit : t("no account")}</td>
                    <td className="text-right">{q?.calls_today ?? "–"}</td>
                    <td className="text-right">{q?.daily_budget_usd != null ? q.daily_budget_usd.toFixed(2) : "–"}</td>
                    <td className="text-right">{q?.per_call_usd != null ? (q.per_call_usd * value.max_runs_per_day).toFixed(2) : "–"}</td>
                    <td className="text-right"><Badge tone={bad ? "bad" : "ok"}>{t(bad ? "blocked" : "ok")}</Badge></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {problems.map((p) => <p key={p.agent} role="alert" className="mt-1 text-red-500">{problemText(p)}</p>)}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button tone="primary" disabled={!changed || blocked} onClick={() => save(draft, "Save the schedule", "Save")}><T>Save</T></Button>
        {changed && <span className="text-xs font-medium text-amber-500">{t("Unsaved changes: press Save (the server still uses {max} a day, every {n} min).", { max: current.max_runs_per_day, n: current.interval_minutes })}</span>}
        {current.enabled ? (
          <Button onClick={() => save({ enabled: false }, "Turn scheduled analysis OFF", "Turn OFF")}><T>Turn OFF</T></Button>
        ) : (
          <Button tone="primary" disabled={!value.instruments.length || !value.agents.length || blockedOn}
            onClick={() => save({ ...draft, enabled: true }, "Turn scheduled analysis ON", "Turn ON and confirm costs", true,
              t("Paid analyses will start every {n} min for {list} ({timeframe}), up to {max} a day, without a confirmation per run.", { n: value.interval_minutes, list: value.instruments.join(", "), timeframe: value.timeframe, max: value.max_runs_per_day }))}>
            <T>Turn ON</T>
          </Button>
        )}
        <span className="text-xs text-ink-3">
          {state.next_run_at && current.enabled ? <>{t("Next:")} <Timestamp iso={state.next_run_at} /> · </> : null}
          {state.last_result ? <>{t("Last:")} {state.last_result}</> : null}
        </span>
      </div>
    </section>
  );
}

function PaidAnalysisCard({ info, ask }: { info: AiProvidersView; ask: Ask }) {
  const t = useT();
  const on = info.paid_analysis_switch.enabled;
  const client = useQueryClient();
  const toggle = () =>
    ask({
      title: on ? "Turn real AI analysis OFF" : "Turn real AI analysis ON",
      detail: t(on
        ? "No new paid run can be requested or confirmed. A run already in progress finishes."
        : "Paid runs become possible: each one is started with a button and needs its own one-time confirmation, within each account's daily limit."),
      confirmLabel: on ? "Turn OFF" : "Turn ON",
      danger: !on,
      run: (reauth) => aiConfig.setPaidAnalysis(reauth, !on),
      done: () => void client.invalidateQueries({ queryKey: ["ai-providers"] }),
    });
  return (
    <section aria-label={t("Real AI analysis")} className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-surface p-4">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 text-sm font-semibold text-ink">
          {t("Real AI analysis")}
          <Badge tone={info.paid_analysis_enabled ? "warn" : "neutral"}>{info.paid_analysis_enabled ? "ON" : "OFF"}</Badge>
        </div>
        <p className="mt-1 text-xs text-ink-3">
          {t(!info.paid_analysis_allowed
            ? "The server does not allow paid analysis (MAQ_API_ENABLE_PAID_ANALYSIS is not 1), so it cannot be turned on here."
            : on
              ? "Paid runs can be requested on the AI Agents page; each needs its own confirmation and counts against the daily limit."
              : "Keys can be stored and tested for free. Turn this on to allow paid runs (each still needs its own confirmation).")}
          {info.paid_analysis_switch.updated_at && <> <T>Last change:</T> <Timestamp iso={info.paid_analysis_switch.updated_at} />.</>}
        </p>
      </div>
      <Button tone={on ? "neutral" : "primary"} disabled={!info.paid_analysis_allowed && !on} onClick={toggle}>
        {on ? "Turn OFF" : "Turn ON"}
      </Button>
    </section>
  );
}

function ProviderCard({ provider, accounts, ask }: { provider: AiProviderInfo; accounts: AiAccountView[]; ask: Ask }) {
  const st = useServerText();
  const t = useT();
  const [adding, setAdding] = useState(false);
  return (
    <Card title={provider.label} subtitle={`${t("API key")} ${st(provider.key_hint)}`} actions={<KeyRound className="size-4 text-ink-3" aria-hidden />}>
      <div className="space-y-4">
        {accounts.map((account) => <AccountPanel key={account.id} account={account} ask={ask} />)}
        {accounts.length === 0 || adding ? (
          <AddAccountForm provider={provider} first={accounts.length === 0} ask={ask} onDone={() => setAdding(false)} />
        ) : (
          <Button onClick={() => setAdding(true)}>{t("Add another {vendor} account", { vendor: provider.vendor })}</Button>
        )}
      </div>
    </Card>
  );
}

function AddAccountForm({ provider, first, ask, onDone }: { provider: AiProviderInfo; first: boolean; ask: Ask; onDone: () => void }) {
  const st = useServerText();
  const t = useT();
  const [name, setName] = useState(first ? `${provider.vendor} main` : "");
  const [key, setKey] = useState("");
  const [limit, setLimit] = useState(10);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const apiKey = key.trim();
    ask({
      title: t("Add {provider} account", { provider: provider.label }),
      detail: t("The key is encrypted on the server and tested for free (models list). The account starts disabled."),
      confirmLabel: "Store key and test",
      run: (reauth) => aiConfig.create(reauth, { provider: provider.id, name: name.trim(), api_key: apiKey || undefined, daily_call_limit: limit }),
      done: () => {
        setKey("");
        onDone();
      },
    });
  };
  return (
    <form onSubmit={submit} aria-label={t("Add {provider} account", { provider: provider.label })} className="grid gap-3 rounded-lg border border-dashed border-line p-3 sm:grid-cols-2">
      <label className="text-xs text-ink-3">{t("Account name")}
        <input className={FIELD} required maxLength={64} value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="text-xs text-ink-3">{t("Daily limit (real calls)")}
        <input type="number" min={0} max={1000} className={FIELD} value={limit} onChange={(e) => setLimit(Number(e.target.value))} />
      </label>
      <label className="text-xs text-ink-3 sm:col-span-2">{t("API key")}
        <input type="password" autoComplete="off" spellCheck={false} className={`${FIELD} font-mono`} value={key}
          placeholder={st(provider.key_hint)} onChange={(e) => setKey(e.target.value)} />
      </label>
      <div className="sm:col-span-2">
        <Button type="submit" tone="primary" disabled={!name.trim()}>{key ? "Add account" : "Add account without key"}</Button>
      </div>
    </form>
  );
}

function modelOptions(account: AiAccountView): string[] {
  const models = new Set(account.last_test?.models ?? []);
  if (account.default_model) models.add(account.default_model);
  return [...models].sort();
}

function AccountPanel({ account, ask }: { account: AiAccountView; ask: Ask }) {
  const st = useServerText();
  const t = useT();
  const [draft, setDraft] = useState<AiAccountSettings>({});
  const [newKey, setNewKey] = useState<string | null>(null);
  // Reset the draft when the account changes on the server (not on every poll).
  useEffect(() => setDraft({}), [account.version]);
  const model = draft.default_model !== undefined ? draft.default_model : account.default_model;
  const limit = draft.daily_call_limit ?? account.daily_call_limit;
  const timeout = draft.timeout_seconds ?? account.timeout_seconds;
  const options = modelOptions(account);
  const status = STATUS[account.status ?? "untested"] ?? UNTESTED;
  const changed = Object.keys(draft).length > 0;
  const nvidia = account.provider === "nvidia"; // enabling it needs the operator's statement about NVIDIA's terms
  const [basis, setBasis] = useState<AiAccountSettings["usage_basis"]>();
  const [accepted, setAccepted] = useState(false);
  const unconfirmed = nvidia && (!basis || !accepted);
  const update = (title: string, changes: AiAccountSettings, confirmLabel: string, danger = false) =>
    ask({ title, confirmLabel, danger, run: (r) => aiConfig.update(account.id, account.version, r, changes) });

  return (
    <section aria-label={t("{provider} account {name}", { provider: account.provider_label, name: account.name })} className="space-y-3 rounded-lg border border-line p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold text-ink">{account.name}</span>
        <Badge tone={account.enabled ? "ok" : "neutral"}>{t(account.enabled ? "ENABLED@ai-account" : "DISABLED@ai-account")}</Badge>
        <Badge tone={status.tone} title={account.status_detail ? st(account.status_detail) : undefined}>{status.label}</Badge>
      </div>
      <KeyValue
        items={[
          ["API key", account.key
            ? <span key="k" className="font-mono text-xs">{account.key.hint} <span className="text-ink-3">({account.key.fingerprint})</span></span>
            : <Badge key="k" tone="warn"><T>NO KEY</T></Badge>],
          ["Last test", account.last_test
            ? <span key="t" className="text-xs">{account.last_test.detail ? st(account.last_test.detail) : account.last_test.state} · <Timestamp iso={account.last_test.at} /></span>
            : t("never")],
          ...(account.last_call === undefined ? [] : [["Last real call", account.last_call
            ? <span key="c" className={account.last_call.status === "ok" ? "text-xs" : "text-xs text-bad [overflow-wrap:anywhere]"}>{account.last_call.status === "ok" ? t("answered") : account.last_call.error ?? t("failed")} · <Timestamp iso={account.last_call.at} /></span>
            : t("never")] as [string, ReactNode]]), // an older API does not send it: unknown, not "never"
          ["Real calls today (UTC)", <span key="c" className="num">{account.calls_today} / {account.daily_call_limit}</span>],
        ]}
      />
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="text-xs text-ink-3">{t("Model")}
          {options.length > 0 ? (
            <select className={FIELD} value={model ?? ""} onChange={(e) => setDraft({ ...draft, default_model: e.target.value || null })}>
              {!model && <option value="">{t("Choose a model")}</option>}
              {options.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          ) : (
            <input className={`${FIELD} font-mono`} value={model ?? ""} placeholder={t("test the key to list models")}
              onChange={(e) => setDraft({ ...draft, default_model: e.target.value || null })} />
          )}
        </label>
        <label className="text-xs text-ink-3">{t("Daily limit")}
          <input type="number" min={0} max={1000} className={FIELD} value={limit}
            onChange={(e) => setDraft({ ...draft, daily_call_limit: Number(e.target.value) })} />
        </label>
        <label className="text-xs text-ink-3">{t("Timeout (seconds)")}
          <input type="number" min={5} max={900} className={FIELD} value={timeout}
            onChange={(e) => setDraft({ ...draft, timeout_seconds: Number(e.target.value) })} />
        </label>
      </div>
      {newKey !== null && (
        <form aria-label={t("Replace API key")} className="flex flex-wrap items-end gap-2" onSubmit={(e) => {
          e.preventDefault();
          const value = newKey.trim();
          ask({
            title: t("Replace the {provider} key", { provider: account.provider_label }), confirmLabel: "Replace key and test",
            detail: t("The old key is deleted and the new one is tested (free)."),
            run: (r) => aiConfig.setKey(account.id, r, value), done: () => setNewKey(null),
          });
        }}>
          <label className="min-w-0 flex-1 text-xs text-ink-3">{t("New API key")}
            <input type="password" autoComplete="off" spellCheck={false} className={`${FIELD} font-mono`} value={newKey}
              onChange={(e) => setNewKey(e.target.value)} />
          </label>
          <Button type="submit" tone="primary" disabled={!newKey.trim()}><T>Replace</T></Button>
          <Button onClick={() => setNewKey(null)}><T>Cancel</T></Button>
        </form>
      )}
      {nvidia && !account.enabled && (
        <fieldset className="space-y-2 rounded-md border border-amber-500/40 p-3 text-xs text-ink-2">
          <legend className="px-1 font-semibold text-ink"><T>Before enabling: NVIDIA's terms of use</T></legend>
          <p><T>NVIDIA's free trial access is for testing and evaluation, not for production. Prompts and answers may be logged and used to improve NVIDIA products, and no confidential or personal data may be sent.</T></p>
          <a className="underline" href={NVIDIA_TERMS_URL} target="_blank" rel="noreferrer"><T>Read NVIDIA's terms</T></a>
          <label className="block">{t("Basis of use")}
            <select className={FIELD} value={basis ?? ""} onChange={(e) => setBasis((e.target.value || undefined) as AiAccountSettings["usage_basis"])}>
              <option value="">{t("Choose…")}</option>
              <option value="subscription">{t("I have an NVIDIA subscription that allows production use")}</option>
              <option value="evaluation">{t("Evaluation only: PAPER, no real money, under the trial terms")}</option>
            </select>
          </label>
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-0.5" checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />
            <span><T>I read the terms and accept that market data and PAPER account figures are sent to NVIDIA.</T></span>
          </label>
        </fieldset>
      )}
      <div className="flex flex-wrap gap-2">
        <Button tone="primary" disabled={!changed} onClick={() => update("Save account settings", draft, "Save")}><T>Save settings</T></Button>
        {account.enabled ? (
          <Button onClick={() => update(t("Disable {name}", { name: account.name }), { enabled: false }, "Disable")}><T>Disable</T></Button>
        ) : (
          <Button disabled={!account.key || !model || unconfirmed} title={!account.key ? t("Store a key first") : !model ? t("Choose a model first") : unconfirmed ? t("Confirm NVIDIA's terms first") : undefined}
            onClick={() => update(t("Enable {name}", { name: account.name }), { ...draft, enabled: true, ...(nvidia ? { usage_basis: basis, data_handling_confirmed: accepted } : {}) }, "Test and enable")}><T>Enable</T></Button>
        )}
        <Button disabled={!account.key} onClick={() => ask({
          title: t("Test the {provider} key", { provider: account.provider_label }), confirmLabel: "Run free test",
          detail: t("Lists the provider's models. No prompt is sent and nothing is charged."),
          run: (r) => aiConfig.test(account.id, r),
        })}><T>Test connection</T></Button>
        <Button onClick={() => setNewKey("")}>{account.key ? "Replace key" : "Add key"}</Button>
        {account.key && (
          <Button tone="danger" onClick={() => ask({
            title: t("Delete the {provider} key", { provider: account.provider_label }), confirmLabel: "Delete key", danger: true,
            detail: t("The account is disabled until a new key is stored."),
            run: (r) => aiConfig.deleteKey(account.id, r),
          })}><T>Delete key</T></Button>
        )}
        <Button tone="danger" onClick={() => ask({
          title: t("Delete account {name}", { name: account.name }), confirmLabel: "Delete account", danger: true,
          detail: t("The account and its key are removed. Past analysis results stay."),
          run: (r) => aiConfig.remove(account.id, r),
        })}><T>Delete account</T></Button>
      </div>
    </section>
  );
}

// Settings → AI Providers (ADR-0018, plan F3).
//
// API keys are write-only: a key typed here is sent once and never comes back (the API serves
// only "…last4" and a fingerprint). It lives in this component's state until the request
// finishes and is then cleared; it never enters the query cache or any storage.
// Every change asks for the password and a fresh authenticator code (reauth).

import { useQueryClient } from "@tanstack/react-query";
import { KeyRound, ShieldCheck } from "lucide-react";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, aiConfig } from "../api/client";
import { useAiAccounts, useAiProviders } from "../api/hooks";
import type { AiAccountSettings, AiAccountView, AiProviderInfo, AiProvidersView, Reauth } from "../api/types";
import { Badge, Button, Card, Grid, KeyValue, Modal, PageHeader, QueryView, Timestamp } from "../components/ui";
import type { Tone } from "../lib/status";

const FIELD = "mt-1 w-full rounded-md border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink focus:border-sky-500 focus:outline-none";

const UNTESTED = { tone: "neutral" as Tone, label: "NOT TESTED" };
const STATUS: Record<string, { tone: Tone; label: string }> = {
  ready: { tone: "ok", label: "KEY OK" },
  unverified: { tone: "warn", label: "UNVERIFIED" },
  rejected: { tone: "bad", label: "KEY REJECTED" },
  untested: { tone: "neutral", label: "NOT TESTED" },
};

export function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = (error.detail ?? {}) as { error?: string; message?: string };
    if (error.status === 401) {
      return "Password or code not accepted. A code works only once: wait for the next code and try again.";
    }
    if (error.status === 429) return "Too many attempts. Wait a minute and try again.";
    if (error.status === 503) return "The credential store is unavailable on the server.";
    if (detail.message) return detail.message;
    if (detail.error === "invalid_request") return "The values were not accepted (check the fields).";
    return `The API refused the change (${detail.error ?? error.status}).`;
  }
  return "The request failed. Check the connection to the API.";
}

// ---------------------------------------------------------------- reauth dialog
interface Pending {
  title: string;
  detail?: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  run: (reauth: Reauth) => Promise<unknown>;
  done?: () => void;
}

interface Open extends Pending {
  credentials: boolean;
  error?: string;
}

function reauthRequired(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && (error.detail as { error?: string } | null)?.error === "reauth_required";
}

/** True while this session's reauth window is open (re-evaluated every few seconds). */
function useWindowOpen(until: string | null): boolean {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 5000);
    return () => clearInterval(timer);
  }, []);
  return until !== null && Date.parse(until) > now;
}

function useReauth(windowOpen: boolean) {
  const client = useQueryClient();
  const [open, setOpen] = useState<Open | null>(null);
  const finish = (pending: Pending) => {
    pending.done?.();
    setOpen(null);
    void client.invalidateQueries({ queryKey: ["ai-accounts"] });
    void client.invalidateQueries({ queryKey: ["analysis-config"] });
    void client.invalidateQueries({ queryKey: ["agents"] });
  };
  const ask = (pending: Pending) => {
    if (!windowOpen) return setOpen({ ...pending, credentials: true });
    if (pending.danger) return setOpen({ ...pending, credentials: false });
    pending.run({}).then(
      () => finish(pending),
      (error: unknown) => setOpen({ ...pending, credentials: reauthRequired(error), error: reauthRequired(error) ? undefined : errorText(error) }),
    );
  };
  const dialog = open ? <ReauthDialog open={open} onClose={() => setOpen(null)} onDone={() => finish(open)}
    onExpired={() => setOpen({ ...open, credentials: true, error: undefined })} /> : null;
  return { ask, dialog };
}

function ReauthDialog({ open, onClose, onDone, onExpired }: { open: Open; onClose: () => void; onDone: () => void; onExpired: () => void }) {
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(open.error ?? null);
  useEffect(() => setError(open.error ?? null), [open.error, open.credentials]);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await open.run(open.credentials ? { password, code: code.trim() } : {});
      setPassword("");
      onDone();
    } catch (failure) {
      if (!open.credentials && reauthRequired(failure)) onExpired();
      else setError(errorText(failure));
      setCode("");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={open.title} onClose={onClose} labelledBy="reauth-title">
      <form onSubmit={submit} aria-label="Confirm with password and code" className="space-y-3">
        {open.detail && <div className="text-sm text-ink-2">{open.detail}</div>}
        {open.credentials ? (
          <>
            <p className="text-xs text-ink-3">
              Confirm with your password and a code from your authenticator app. Further changes in this session need no code for 5 minutes.
            </p>
            <label className="block text-xs text-ink-3">Password
              <input type="password" autoComplete="current-password" required className={FIELD} value={password}
                onChange={(e) => setPassword(e.target.value)} />
            </label>
            <label className="block text-xs text-ink-3">Authenticator code
              <input inputMode="numeric" autoComplete="one-time-code" required maxLength={8} className={FIELD} value={code}
                onChange={(e) => setCode(e.target.value)} />
            </label>
          </>
        ) : (
          <p className="text-xs text-ink-3">You confirmed with your password and code a moment ago; no code is needed.</p>
        )}
        {error && <p role="alert" className="text-xs text-rose-500">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" tone={open.danger ? "danger" : "primary"} disabled={busy || (open.credentials && (!password || !code))}>
            {busy ? "Working…" : open.confirmLabel}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------- page
export function AiProvidersPage() {
  const providers = useAiProviders();
  const accounts = useAiAccounts();
  const until = accounts.data?.reauth_expires_at ?? null;
  const windowOpen = useWindowOpen(until);
  const reauth = useReauth(windowOpen);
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
              Changes need your password and an authenticator code; after that, 5 minutes without a code in this
              session. Testing a key only lists the provider&apos;s models: no prompt, no cost.
              {windowOpen && until && (
                <Badge tone="ok" title="Ends at the time shown; using it does not extend it">
                  CONFIRMED UNTIL {new Date(until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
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

type Ask = (pending: Pending) => void;

function PaidAnalysisCard({ info, ask }: { info: AiProvidersView; ask: Ask }) {
  const on = info.paid_analysis_switch.enabled;
  const client = useQueryClient();
  const toggle = () =>
    ask({
      title: on ? "Turn real AI analysis OFF" : "Turn real AI analysis ON",
      detail: on
        ? "No new paid run can be requested or confirmed. A run already in progress finishes."
        : "Paid runs become possible: each one is started with a button and needs its own one-time confirmation, within each account's daily limit.",
      confirmLabel: on ? "Turn OFF" : "Turn ON",
      danger: !on,
      run: (reauth) => aiConfig.setPaidAnalysis(reauth, !on),
      done: () => void client.invalidateQueries({ queryKey: ["ai-providers"] }),
    });
  return (
    <section aria-label="Real AI analysis" className="flex flex-wrap items-center gap-3 rounded-xl border border-line bg-surface p-4">
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 text-sm font-semibold text-ink">
          Real AI analysis
          <Badge tone={info.paid_analysis_enabled ? "warn" : "neutral"}>{info.paid_analysis_enabled ? "ON" : "OFF"}</Badge>
        </div>
        <p className="mt-1 text-xs text-ink-3">
          {!info.paid_analysis_allowed
            ? "The server does not allow paid analysis (MAQ_API_ENABLE_PAID_ANALYSIS is not 1), so it cannot be turned on here."
            : on
              ? "Paid runs can be requested on the AI Agents page; each needs its own confirmation and counts against the daily limit."
              : "Keys can be stored and tested for free. Turn this on to allow paid runs (each still needs its own confirmation)."}
          {info.paid_analysis_switch.updated_at && <> Last change: <Timestamp iso={info.paid_analysis_switch.updated_at} />.</>}
        </p>
      </div>
      <Button tone={on ? "neutral" : "primary"} disabled={!info.paid_analysis_allowed && !on} onClick={toggle}>
        {on ? "Turn OFF" : "Turn ON"}
      </Button>
    </section>
  );
}

function ProviderCard({ provider, accounts, ask }: { provider: AiProviderInfo; accounts: AiAccountView[]; ask: Ask }) {
  const [adding, setAdding] = useState(false);
  return (
    <Card title={provider.label} subtitle={`API key ${provider.key_hint}`} actions={<KeyRound className="size-4 text-ink-3" aria-hidden />}>
      <div className="space-y-4">
        {accounts.map((account) => <AccountPanel key={account.id} account={account} ask={ask} />)}
        {accounts.length === 0 || adding ? (
          <AddAccountForm provider={provider} first={accounts.length === 0} ask={ask} onDone={() => setAdding(false)} />
        ) : (
          <Button onClick={() => setAdding(true)}>Add another {provider.vendor} account</Button>
        )}
      </div>
    </Card>
  );
}

function AddAccountForm({ provider, first, ask, onDone }: { provider: AiProviderInfo; first: boolean; ask: Ask; onDone: () => void }) {
  const [name, setName] = useState(first ? `${provider.vendor} main` : "");
  const [key, setKey] = useState("");
  const [limit, setLimit] = useState(10);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const apiKey = key.trim();
    ask({
      title: `Add ${provider.label} account`,
      detail: "The key is encrypted on the server and tested for free (models list). The account starts disabled.",
      confirmLabel: "Store key and test",
      run: (reauth) => aiConfig.create(reauth, { provider: provider.id, name: name.trim(), api_key: apiKey || undefined, daily_call_limit: limit }),
      done: () => {
        setKey("");
        onDone();
      },
    });
  };
  return (
    <form onSubmit={submit} aria-label={`Add ${provider.label} account`} className="grid gap-3 rounded-lg border border-dashed border-line p-3 sm:grid-cols-2">
      <label className="text-xs text-ink-3">Account name
        <input className={FIELD} required maxLength={64} value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="text-xs text-ink-3">Daily limit (real calls)
        <input type="number" min={0} max={1000} className={FIELD} value={limit} onChange={(e) => setLimit(Number(e.target.value))} />
      </label>
      <label className="text-xs text-ink-3 sm:col-span-2">API key
        <input type="password" autoComplete="off" spellCheck={false} className={`${FIELD} font-mono`} value={key}
          placeholder={provider.key_hint} onChange={(e) => setKey(e.target.value)} />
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
  const update = (title: string, changes: AiAccountSettings, confirmLabel: string, danger = false) =>
    ask({ title, confirmLabel, danger, run: (r) => aiConfig.update(account.id, account.version, r, changes) });

  return (
    <section aria-label={`${account.provider_label} account ${account.name}`} className="space-y-3 rounded-lg border border-line p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold text-ink">{account.name}</span>
        <Badge tone={account.enabled ? "ok" : "neutral"}>{account.enabled ? "ENABLED" : "DISABLED"}</Badge>
        <Badge tone={status.tone} title={account.status_detail ?? undefined}>{status.label}</Badge>
      </div>
      <KeyValue
        items={[
          ["API key", account.key
            ? <span key="k" className="font-mono text-xs">{account.key.hint} <span className="text-ink-3">({account.key.fingerprint})</span></span>
            : <Badge key="k" tone="warn">NO KEY</Badge>],
          ["Last test", account.last_test
            ? <span key="t" className="text-xs">{account.last_test.detail ?? account.last_test.state} · <Timestamp iso={account.last_test.at} /></span>
            : "never"],
          ["Real calls today (UTC)", <span key="c" className="num">{account.calls_today} / {account.daily_call_limit}</span>],
        ]}
      />
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="text-xs text-ink-3">Model
          {options.length > 0 ? (
            <select className={FIELD} value={model ?? ""} onChange={(e) => setDraft({ ...draft, default_model: e.target.value || null })}>
              {!model && <option value="">Choose a model</option>}
              {options.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          ) : (
            <input className={`${FIELD} font-mono`} value={model ?? ""} placeholder="test the key to list models"
              onChange={(e) => setDraft({ ...draft, default_model: e.target.value || null })} />
          )}
        </label>
        <label className="text-xs text-ink-3">Daily limit
          <input type="number" min={0} max={1000} className={FIELD} value={limit}
            onChange={(e) => setDraft({ ...draft, daily_call_limit: Number(e.target.value) })} />
        </label>
        <label className="text-xs text-ink-3">Timeout (seconds)
          <input type="number" min={5} max={900} className={FIELD} value={timeout}
            onChange={(e) => setDraft({ ...draft, timeout_seconds: Number(e.target.value) })} />
        </label>
      </div>
      {newKey !== null && (
        <form aria-label="Replace API key" className="flex flex-wrap items-end gap-2" onSubmit={(e) => {
          e.preventDefault();
          const value = newKey.trim();
          ask({
            title: `Replace the ${account.provider_label} key`, confirmLabel: "Replace key and test",
            detail: "The old key is deleted and the new one is tested (free).",
            run: (r) => aiConfig.setKey(account.id, r, value), done: () => setNewKey(null),
          });
        }}>
          <label className="min-w-0 flex-1 text-xs text-ink-3">New API key
            <input type="password" autoComplete="off" spellCheck={false} className={`${FIELD} font-mono`} value={newKey}
              onChange={(e) => setNewKey(e.target.value)} />
          </label>
          <Button type="submit" tone="primary" disabled={!newKey.trim()}>Replace</Button>
          <Button onClick={() => setNewKey(null)}>Cancel</Button>
        </form>
      )}
      <div className="flex flex-wrap gap-2">
        <Button tone="primary" disabled={!changed} onClick={() => update("Save account settings", draft, "Save")}>Save settings</Button>
        {account.enabled ? (
          <Button onClick={() => update(`Disable ${account.name}`, { enabled: false }, "Disable")}>Disable</Button>
        ) : (
          <Button disabled={!account.key || !model} title={!account.key ? "Store a key first" : !model ? "Choose a model first" : undefined}
            onClick={() => update(`Enable ${account.name}`, { ...draft, enabled: true }, "Test and enable")}>Enable</Button>
        )}
        <Button disabled={!account.key} onClick={() => ask({
          title: `Test the ${account.provider_label} key`, confirmLabel: "Run free test",
          detail: "Lists the provider's models. No prompt is sent and nothing is charged.",
          run: (r) => aiConfig.test(account.id, r),
        })}>Test connection</Button>
        <Button onClick={() => setNewKey("")}>{account.key ? "Replace key" : "Add key"}</Button>
        {account.key && (
          <Button tone="danger" onClick={() => ask({
            title: `Delete the ${account.provider_label} key`, confirmLabel: "Delete key", danger: true,
            detail: "The account is disabled until a new key is stored.",
            run: (r) => aiConfig.deleteKey(account.id, r),
          })}>Delete key</Button>
        )}
        <Button tone="danger" onClick={() => ask({
          title: `Delete account ${account.name}`, confirmLabel: "Delete account", danger: true,
          detail: "The account and its key are removed. Past analysis results stay.",
          run: (r) => aiConfig.remove(account.id, r),
        })}>Delete account</Button>
      </div>
    </section>
  );
}

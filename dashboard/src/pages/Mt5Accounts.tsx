import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
// Settings → MT5 accounts (ADR-0018 §5, plan F4).
//
// DEMO accounts only. "Activate" logs the MT5 terminal into the account through the gateway's
// admin route; a REAL account is refused and never kept. The password is write-only: typed
// here, sent once, then cleared. The login is only ever shown masked. Orders stay locked.

import { useQueryClient } from "@tanstack/react-query";
import { ChevronRight, MonitorCog, ShieldCheck } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { api, mt5Config, terminalAccounts } from "../api/client";
import { useQuery } from "@tanstack/react-query";
import { useSearchParam } from "../components/factory/Tabs";
import { useBroker, useMt5Accounts } from "../api/hooks";
import type { AccountTransitionView, BrokerView, Mt5AccountView, Mt5AccountsView, TerminalConnectionPhase } from "../api/types";
import { FIELD, useReauth, useWindowOpen, type Ask } from "../components/reauth";
import { accountTypeName } from "../components/CandleChart";
import { Icon } from "../components/icons";
import { TechDetails } from "../components/kit";
import { FieldRow, StateWord } from "../components/kitV31";
import { chipClass } from "../components/ToolTable";
import { Badge, Button, Card, KeyValue, Modal, Notice, PageHeader, QueryView, Timestamp } from "../components/ui";
import { DASH } from "../lib/format";
import { terminalTitle } from "../lib/terminals";
import type { Tone } from "../lib/status";

/** v03.4.8: what each in-progress transition state means for the operator. */
const TRANSITION_STEP: Record<Exclude<AccountTransitionView["state"], "idle" | "degraded">, string> = {
  activating: "logging the terminal into the account",
  reconciling: "logging the terminal back into the active account",
  verifying: "checking which account the terminal reports",
  rolling_back: "restoring the previous DEMO account",
};

const STATUS: Record<Mt5AccountView["status"], { tone: Tone; label: string }> = {
  connected: { tone: "ok", label: "CONNECTED" },
  untested: { tone: "neutral", label: "NOT LOGGED IN YET" },
  failed: { tone: "bad", label: "LOGIN FAILED" },
  rejected: { tone: "bad", label: "REFUSED: NOT DEMO" },
};

/** v03.7.3: each connection phase is shown on its own; only a verified terminal is "Connected". */
const PHASE: Record<TerminalConnectionPhase, { tone: Tone; label: string }> = {
  starting_terminal: { tone: "warn", label: "Starting terminal" },
  authenticating: { tone: "warn", label: "Authenticating" },
  broker_authorized: { tone: "warn", label: "Broker authorized" },
  ipc_initializing: { tone: "warn", label: "IPC initializing" },
  gateway_connecting: { tone: "warn", label: "Gateway connecting" },
  waiting_for_heartbeat: { tone: "warn", label: "Waiting for heartbeat" },
  connected: { tone: "ok", label: "Connected" },
  failed: { tone: "bad", label: "Failed" },
  not_connected: { tone: "neutral", label: "Not connected" },
};

const terminalQuery = (terminal: string) => ({ queryKey: ["terminal", terminal], queryFn: () => api.terminal(terminal), refetchInterval: 10_000 });

export function Mt5AccountsPage() {
  const accounts = useMt5Accounts();
  const broker = useBroker();
  const until = accounts.data?.reauth_expires_at ?? null;
  const windowOpen = useWindowOpen(until);
  const reauth = useReauth(windowOpen, [["mt5-accounts"], ["broker"], ["overview"]]);
  return (
    <>
      <PageHeader
        title="MT5 accounts"
        description="DEMO accounts for the MetaTrader 5 terminal. Passwords are stored encrypted on the server and never shown again."
      />
      <TransitionNotice transition={accounts.data?.transition ?? broker.data?.account_transition ?? null} />
      <TerminalNotice broker={broker.data} />
      <QueryView query={accounts}>{(data) => <Body data={data} ask={reauth.ask} windowOpen={windowOpen} />}</QueryView>
      {reauth.dialog}
    </>
  );
}

/** v03.4.8: an account switch in progress, or a degraded account state (market data held). */
function TransitionNotice({ transition }: { transition: AccountTransitionView | null }) {
  const st = useServerText();
  const t = useT();
  if (!transition || transition.state === "idle") return null;
  if (transition.state === "degraded") {
    return (
      <div className="mb-4">
        <Notice tone="bad" title="MT5 account state degraded: market data is held">
          {transition.detail ? `${st(transition.detail)}. ` : ""}
          <T>Analysis, the risk decision and PAPER decisions get no live MT5 data until a DEMO account is verified on the terminal. The api retries the active account; you can also activate an account.</T>
        </Notice>
      </div>
    );
  }
  return (
    <div className="mb-4">
      <Notice tone="warn" title={transition.account_label ? t("Account switch in progress: {label}", { label: transition.account_label }) : t("Account switch in progress")}>
        {t("Step: {step}. Another switch is refused until this one has finished; market data is held meanwhile.", { step: t(TRANSITION_STEP[transition.state]) })}
      </Notice>
    </div>
  );
}

/** Where the terminal is logged in right now, read live from the gateway. */
function TerminalNotice({ broker }: { broker: BrokerView | undefined }) {
  const t = useT();
  const m = broker?.managed_account;
  if (!broker || !m || !broker.account) return null;
  const where = t("{login} on {server}", { login: `${broker.account.login_masked ?? "?"}${m.terminal_label ? ` (${m.terminal_label})` : ""}`, server: broker.account.server ?? "?" });
  if (m.state === "managed") {
    return <div className="mb-4"><Notice tone="ok" title="The terminal is on the active account">{where}</Notice></div>;
  }
  if (m.state === "switching") {
    return (
      <div className="mb-4">
        <Notice tone="warn" title={m.active_label !== null && m.active_label !== undefined ? t("Moving the terminal to {label}", { label: m.active_label }) : t("Moving the terminal to the active account")}>
          {t("The terminal is still logged into {where}. The api logs it into the active account within about a minute (after a restart or an update this is normal).", { where })}
        </Notice>
      </div>
    );
  }
  return (
    <div className="mb-4">
      <Notice tone="info" title="No account is active: the terminal is not managed">
        {t("The terminal stays logged into {where} and keeps serving its data; after a restart it returns to the server's bootstrap account. Activate an account to manage it from here.", { where })}
      </Notice>
    </div>
  );
}

function Body({ data, ask, windowOpen }: { data: Mt5AccountsView; ask: Ask; windowOpen: boolean }) {
  const st = useServerText();
  const t = useT();
  const terminals = useQuery({ queryKey: ["terminals"], queryFn: api.terminals });
  const [chosen, setChosen] = useSearchParam("terminal");
  const ids = (terminals.data?.terminals ?? []).filter((x) => x.installed || x.terminal_id === "primary").map((x) => x.terminal_id);
  const terminal = chosen && ids.includes(chosen) ? chosen : "primary";
  const [replacing, setReplacing] = useState<string | null>(null);
  const change = (id: string) => { setReplacing(null); window.requestAnimationFrame(() => { setReplacing(id); document.getElementById("mt5-stored")?.setAttribute("open", ""); document.getElementById(`mt5-account-${id}`)?.scrollIntoView?.({ block: "center" }); }); };
  const accountOf = (id: string) => data.accounts.find((a) => a.terminal === id) ?? (id === "primary" ? data.accounts.find((a) => a.is_active) : undefined);
  return (
    <div className="space-y-4">
      <div className="grid items-stretch gap-4 2xl:grid-cols-2">
        {(ids.length ? ids : ["primary"]).map((id) => <TerminalStatus key={id} terminal={id} ask={ask} account={accountOf(id)} onChangePassword={change} />)}
      </div>
      {!data.gateway_admin && (
        <Notice tone="warn" title="Account switching is not available on this server">
          <T>Accounts can be stored, but activating needs the gateway admin route (MAQ_GATEWAY_ADMIN_TOKEN_FILE on the api and the gateway). Until then the terminal keeps the account set up on the server.</T>
        </Notice>
      )}
      <details id="mt5-stored" className="group rounded-xl border border-line bg-surface" open={data.accounts.length === 0 || chosen !== null}>
        <summary className="flex min-h-14 cursor-pointer list-none items-center gap-2 px-4 text-[15px] font-semibold text-ink [&::-webkit-details-marker]:hidden"><ChevronRight className="size-4 text-ink-3 transition-transform group-open:rotate-90" aria-hidden /><T>Stored accounts: passwords, account type and connection</T></summary>
        <div className="space-y-4 border-t border-line p-4">
          <div className="flex flex-wrap items-center gap-3 text-[13px] text-ink-3"><T>Connect an account to</T>
            <div role="tablist" aria-label={t("Terminal")} className="flex flex-wrap gap-2">
              {(ids.length ? ids : ["primary"]).map((id) => (
                <button key={id} type="button" role="tab" aria-selected={terminal === id} onClick={() => setChosen(id)} className={chipClass(terminal === id)}>{id}</button>
              ))}
            </div>
          </div>
          <p className="flex items-center gap-1.5 text-xs text-ink-3">
            <ShieldCheck className="size-3.5" aria-hidden />
            {st(data.notice)} <T>Changes need your password and an authenticator code; after that, 5 minutes without a code.</T>
            {windowOpen && data.reauth_expires_at && (
              <Badge tone="ok">{t("CONFIRMED UNTIL {time}", { time: new Date(data.reauth_expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) })}</Badge>
            )}
          </p>
          {data.demo_servers && data.demo_servers.length > 0 && (
            <p className="text-xs text-ink-3">{t("Allowed DEMO servers: {servers}", { servers: data.demo_servers.join(", ") })}</p>
          )}
          {data.accounts.map((account) => (
            <AccountCard key={account.id} account={account} ask={ask} gatewayAdmin={data.gateway_admin} terminal={terminal} replace={replacing === account.id}
              busy={!!data.transition && data.transition.state !== "idle" && data.transition.state !== "degraded"} />
          ))}
          <AddAccountForm ask={ask} first={data.accounts.length === 0} />
        </div>
      </details>
    </div>
  );
}

function AddAccountForm({ ask, first }: { ask: Ask; first: boolean }) {
  const t = useT();
  const [label, setLabel] = useState(first ? "Demo main" : "");
  const [server, setServer] = useState("MetaQuotes-Demo");
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [investor, setInvestor] = useState(false);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    const body = { label: label.trim(), server: server.trim(), login: login.trim(), account_password: password, investor };
    ask({
      title: "Store MT5 DEMO account",
      detail: t("The password is encrypted on the server. The account is stored inactive; activate it to log the terminal in."),
      confirmLabel: "Store account",
      run: (reauth) => mt5Config.create(reauth, body),
      done: () => {
        setPassword("");
        setLogin("");
      },
    });
  };
  return (
    <Card title="Add a DEMO account" actions={<MonitorCog className="size-4 text-ink-3" aria-hidden />}>
      <form onSubmit={submit} aria-label={t("Add MT5 account")} className="grid gap-3 sm:grid-cols-2">
        <label className="text-xs text-ink-3"><T>Label</T>
          <input className={FIELD} required maxLength={64} value={label} onChange={(e) => setLabel(e.target.value)} />
        </label>
        <label className="text-xs text-ink-3"><T>Trade server</T>
          <input className={FIELD} required maxLength={128} value={server} onChange={(e) => setServer(e.target.value)} />
        </label>
        <label className="text-xs text-ink-3"><T>Login (account number)</T>
          <input className={`${FIELD} font-mono`} required inputMode="numeric" autoComplete="off" maxLength={12} value={login}
            onChange={(e) => setLogin(e.target.value)} />
        </label>
        <label className="text-xs text-ink-3"><T>Password</T>
          <input type="password" className={FIELD} required autoComplete="new-password" maxLength={128} value={password}
            onChange={(e) => setPassword(e.target.value)} />
        </label>
        <label className="flex items-center gap-2 text-xs text-ink-3 sm:col-span-2">
          <input type="checkbox" checked={investor} onChange={(e) => setInvestor(e.target.checked)} />
          <T>This is the investor (read-only) password: the terminal can read the account but never trade</T>
        </label>
        <div className="sm:col-span-2">
          <Button type="submit" tone="primary" disabled={!label.trim() || !server.trim() || !login.trim() || !password}><T>Store account</T></Button>
        </div>
      </form>
    </Card>
  );
}

function AccountCard({ account, ask, gatewayAdmin, busy, terminal, replace }: { account: Mt5AccountView; ask: Ask; gatewayAdmin: boolean; busy: boolean; terminal: string; /** open with the new password asked */ replace: boolean }) {
  const st = useServerText();
  const t = useT();
  const client = useQueryClient();
  const [label, setLabel] = useState(account.label);
  const [newPassword, setNewPassword] = useState<string | null>(null);
  const [newInvestor, setNewInvestor] = useState(account.password?.mode === "investor");
  const [accountType, setAccountType] = useState(account.account_type ?? "");
  useEffect(() => { if (replace) setNewPassword(""); }, [replace]);
  useEffect(() => setLabel(account.label), [account.version, account.label]);
  useEffect(() => setAccountType(account.account_type ?? ""), [account.version, account.account_type]);
  // v03.7.3: an account bound to a further terminal shows that terminal's live phase (the same query as its card)
  const further = account.terminal ?? null;  // primary too, once its activation is recorded as its binding
  const bound = useQuery({ ...terminalQuery(further ?? "primary"), enabled: Boolean(further) });
  const phase = further ? bound.data?.connection : undefined;
  const target = useQuery({ ...terminalQuery(terminal), enabled: terminal !== "primary" });
  const attempt = terminal !== "primary" && target.data?.connection?.in_progress;
  // "Connected" describes the terminal only for the active account or a verified terminal; for the others it is
  // the result of their last login.
  const status = phase
    ? phase.phase === "connected"
      ? { tone: "ok" as Tone, label: t("CONNECTED ON {terminal}", { terminal: further ?? "" }) }
      : { tone: PHASE[phase.phase].tone, label: t(PHASE[phase.phase].label).toUpperCase() }
    : account.status === "connected" && !account.is_active
      ? { tone: "neutral" as Tone, label: "INACTIVE · LAST LOGIN OK" }
      : STATUS[account.status];
  return (
    <section id={`mt5-account-${account.id}`} aria-label={t("MT5 account {label}", { label: account.label })} className="space-y-3 rounded-xl border border-line bg-surface p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-semibold text-ink">{account.label}</span>
        {account.is_active && <Badge tone="ok"><T>ACTIVE</T></Badge>}
        <Badge tone={status.tone} title={account.status_detail ? st(account.status_detail) : undefined}>{status.label}</Badge>
        {account.account_kind && <Badge tone={account.account_kind === "demo" ? "info" : "bad"}>{account.account_kind.toUpperCase()}</Badge>}
        {account.server_allowed === false && <Badge tone="bad"><T>SERVER NOT ALLOWED</T></Badge>}
      </div>
      {account.server_allowed === false && (
        <Notice tone="bad" title="This server is not on the DEMO server allowlist">
          <T>The account can never be activated and its password is never sent to the terminal. Delete it here (its stored password is removed with it).</T>
        </Notice>
      )}
      <KeyValue
        items={[
          ["Trade server", <span key="s" className="font-mono text-xs">{account.server}</span>],
          ["Login", <span key="l" className="font-mono text-xs">{account.login_masked}</span>],
          ["Password", account.password
            ? <span key="p" className="font-mono text-xs text-ink-3">{t("stored ({fingerprint})", { fingerprint: account.password.fingerprint })}{account.password.mode === "investor" ? ` · ${t("investor (read-only)")}` : ""}</span>
            : <Badge key="p" tone="warn"><T>MISSING</T></Badge>],
          ["Account type", account.account_type ? t(accountTypeName(account.account_type) ?? "") : t("not declared")],
          ["Terminal", account.terminal ? <span key="tm" className="font-mono text-xs">{account.terminal}</span> : (account.is_active ? "primary" : t("none"))],
          ["Last login", account.last_checked_at
            ? <span key="c" className="text-xs">{account.status_detail ? st(account.status_detail) : account.status} · <Timestamp iso={account.last_checked_at} /></span>
            : t("never")],
        ]}
      />
      <div className="flex flex-wrap items-end gap-2">
        <label className="min-w-0 flex-1 text-xs text-ink-3"><T>Label</T>
          <input className={FIELD} maxLength={64} value={label} onChange={(e) => setLabel(e.target.value)} />
        </label>
        <Button disabled={label.trim() === account.label || !label.trim()} onClick={() => ask({
          title: "Rename account", confirmLabel: "Save",
          run: (r) => mt5Config.update(account.id, account.version, r, { label: label.trim() }),
        })}><T>Save label</T></Button>
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <label className="min-w-0 flex-1 text-xs text-ink-3"><T>Account type</T>
          <select className={FIELD} value={accountType} onChange={(e) => setAccountType(e.target.value)}>
            <option value="">{t("Not declared")}</option>
            <option value="standard">{t("Standard")}</option>
            <option value="raw_spread">{t("Raw Spread")}</option>
          </select>
        </label>
        <Button disabled={accountType === (account.account_type ?? "")} onClick={() => ask({
          title: "Declare the account type", confirmLabel: "Save account type",
          detail: t("This is your statement: MT5 does not report the account type. It is shown beside every price source of this account."),
          run: (r) => mt5Config.update(account.id, account.version, r, { account_type: accountType === "standard" || accountType === "raw_spread" ? accountType : null }),
        })}><T>Save account type</T></Button>
      </div>
      {newPassword !== null && (
        <form aria-label={t("Replace MT5 password")} className="flex flex-wrap items-end gap-2" onSubmit={(e) => {
          e.preventDefault();
          const value = newPassword;
          ask({
            title: t("Replace the password of {label}", { label: account.label }), confirmLabel: "Replace password",
            detail: t("Use this after you changed the password at the broker. Activate again to log in with it."),
            run: (r) => mt5Config.setPassword(account.id, r, value, newInvestor), done: () => setNewPassword(null),
          });
        }}>
          <label className="min-w-0 flex-1 text-xs text-ink-3"><T>New password</T>
            <input type="password" className={FIELD} autoComplete="new-password" maxLength={128} value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)} />
          </label>
          <label className="flex items-center gap-1 text-xs text-ink-3">
            <input type="checkbox" checked={newInvestor} onChange={(e) => setNewInvestor(e.target.checked)} /><T>investor (read-only)</T>
          </label>
          <Button type="submit" tone="primary" disabled={!newPassword}><T>Replace</T></Button>
          <Button onClick={() => setNewPassword(null)}><T>Cancel</T></Button>
        </form>
      )}
      <div className="flex flex-wrap gap-2">
        {terminal === "primary" && account.is_active ? (
          <Button onClick={() => ask({
            title: t("Stop managing {label}", { label: account.label }), confirmLabel: "Stop managing",
            detail: t("The terminal stays logged in as it is; the api stops restoring this account after restarts."),
            run: (r) => mt5Config.deactivate(account.id, r),
          })}><T>Stop managing</T></Button>
        ) : (() => {
          const elsewhere = (account.terminal && account.terminal !== terminal) || (terminal !== "primary" && account.is_active);
          const here = account.terminal === terminal;
          const reason = elsewhere ? t("This account is used by the terminal {terminal}", { terminal: account.terminal ?? "primary" })
            : terminal === "primary" && !gatewayAdmin ? t("The gateway admin route is not configured")
            : account.server_allowed === false ? t("This server is not on the DEMO server allowlist")
            : !account.password ? t("Store a password first") : busy ? t("Account switch in progress")
            : attempt ? t("A connection attempt is in progress; wait for it to finish") : undefined;
          if (elsewhere) return <span className="self-center text-xs text-ink-3">{reason}</span>;
          return (
            <Button tone="primary" disabled={Boolean(reason)} title={reason}
              onClick={() => ask({
                title: t("Connect {label} to {terminal}", { label: account.label, terminal }), confirmLabel: "Connect", danger: true,
                detail: terminal === "primary"
                  ? t("The MT5 terminal logs into this account (this can take up to a minute). Only a DEMO account on an allowed server is accepted. If the login fails, the previous DEMO account is restored and checked; if that fails too, market data is held until a DEMO account is verified.")
                  : t("The account is bound to {terminal} and logged in through that terminal's own gateway. A terminal that does not answer yet gets its one-time first login from the host (about 2-10 minutes). Trading permissions do not change.", { terminal }),
                run: (r) => mt5Config.connect(account.id, terminal, r),
                done: () => { for (const key of [["market"], ["terminals"], ["terminal", terminal]]) void client.invalidateQueries({ queryKey: key }); },
              })}>{here ? t("Reconnect to {terminal}", { terminal }) : t("Connect to {terminal}", { terminal })}</Button>
          );
        })()}
        <Button onClick={() => setNewPassword("")}><T>Replace password</T></Button>
        <Button tone="danger" onClick={() => ask({
          title: t("Delete {label}", { label: account.label }), confirmLabel: "Delete account", danger: true,
          detail: t(account.is_active ? "This is the active account: the terminal stays logged in, but the api stops managing it." : "The account and its password are removed."),
          run: (r) => mt5Config.remove(account.id, r),
        })}><T>Delete</T></Button>
      </div>
    </section>
  );
}

/** One terminal: the account it holds, its state and its two host actions (Figma V3.1). */
function TerminalStatus({ terminal, ask, account, onChangePassword }: { terminal: string; ask: Ask; account: Mt5AccountView | undefined; onChangePassword: (id: string) => void }) {
  const t = useT();
  const client = useQueryClient();
  const detail = useQuery(terminalQuery(terminal));
  const [leaving, setLeaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const d = detail.data;
  const m = d?.monitor;
  const mgmt = d?.account_management;
  const life = d?.lifecycle;
  const conn = d?.connection;
  const attempt = Boolean(conn?.in_progress || life?.pending);
  const login = d?.binding?.login_masked ?? account?.login_masked ?? m?.identity?.login_masked;
  const waiting = attempt ? t("A connection attempt is in progress; wait for it to finish") : undefined;
  const disconnect = async () => {
    setFailed(false);
    try {
      await terminalAccounts.disconnect(terminal, "disconnect from Settings > MT5 accounts");
      setLeaving(false);
    } catch {
      setFailed(true);
      return;
    }
    for (const key of [["terminal", terminal], ["terminals"], ["mt5-accounts"]]) void client.invalidateQueries({ queryKey: key });
  };
  return (
    <Card title={`${terminalTitle(t, terminal, login)} · ${terminal}`} subtitle={[accountTypeName(account?.account_type ?? null) ? t(accountTypeName(account?.account_type ?? null)!) : null, login ? `•••${login.slice(-3)}` : null].filter(Boolean).join(" ") || t("no account bound")}
      actions={conn && conn.phase !== "connected" ? <Badge tone={PHASE[conn.phase].tone}><T>{PHASE[conn.phase].label}</T></Badge> : <StateWord state={conn?.phase === "connected" || m?.state === "connected" ? "live" : m ? "unavailable" : "idle"} />}>
      <FieldRow label="Server">{d?.binding?.server ?? account?.server ?? m?.identity?.server ?? DASH}</FieldRow>
      <FieldRow label="Login">{login ? `•••${login.slice(-3)}` : DASH}</FieldRow>
      <FieldRow label={account?.password?.mode === "investor" ? "Investor password" : "Password"} action={account && <Button onClick={() => onChangePassword(account.id)}><T>Change…</T></Button>}>{account?.password ? "••••••••" : t("not stored")}</FieldRow>
      {conn?.detail && conn.phase !== "connected" && <p className="mt-3 text-xs text-amber-400">{conn.detail}</p>}
      {terminal !== "primary" ? (
        <>
          <div className="mt-4 flex flex-wrap gap-2">
            <Button disabled={!life?.available || attempt} title={waiting} onClick={() => ask({
              title: t("Restart {terminal}", { terminal }), confirmLabel: "Request restart",
              detail: t("The host recreates only this terminal's container. Accounts, credentials, locks and permissions do not change."),
              run: (r) => terminalAccounts.restart(terminal, r),
            })}><T>Restart terminal…</T></Button>
            <Button disabled={!d?.binding || attempt} title={waiting} onClick={() => setLeaving(true)}><span className="text-rose-400"><Icon name="stop" size={16} /></span><T>Disconnect…</T></Button>
          </div>
          <p className="mt-2 text-xs text-ink-3"><T>Disconnect stops the tick collection of this terminal and asks for confirmation.</T></p>
        </>
      ) : <p className="mt-4 text-xs text-ink-3"><T>This terminal is restarted on the server only.</T></p>}
      <div className="mt-4"><TechDetails summary="Connection details">
        <KeyValue items={[
          ["Heartbeat", m?.heartbeat_age_seconds == null ? t("no heartbeat yet") : t("{age} s ago (limit {max} s)", { age: Math.round(m.heartbeat_age_seconds), max: m.heartbeat_max_age_seconds })],
          ["Identity", d?.activation && !d.binding
            ? <Badge key="i" tone={d.activation.status === "verified" ? "ok" : "warn"}>{d.activation.status === "verified" ? t("active account verified") : d.activation.status}</Badge>
            : d ? <Badge key="i" tone={d.identity.status === "verified" ? "ok" : "warn"}>{d.identity.status}</Badge> : DASH],
          ...(mgmt?.last_login ? [["Last login", `${mgmt.last_login.state}: ${mgmt.last_login.detail}`] as [string, string]] : []),
          ...(mgmt?.retry_after ? [["Next login allowed", mgmt.retry_after] as [string, string]] : []),
          ...(life?.last_result?.status ? [["Last host action", `${life.last_result.action ?? ""} ${life.last_result.status} ${life.last_result.detail ?? ""}`] as [string, string]] : []),
          ...(life?.pending ? [["Host request", t("host request pending")] as [string, string]] : []),
        ]} />
        <p className="mt-2 text-xs text-ink-3"><T>Connecting an account never authorizes trading; the global and terminal locks stay in force.</T></p>
      </TechDetails></div>
      {leaving && (
        <Modal title={t("Disconnect {terminal}?", { terminal: terminalTitle(t, terminal, login) })} onClose={() => setLeaving(false)}>
          <div className="space-y-3 text-sm text-ink-2">
            <p><T>The terminal logs out of its account and its prices and ticks stop. An engine that reads this terminal gets no price until an account is connected again. Nothing is sent to a broker.</T></p>
            {failed && <p role="alert" className="text-xs text-rose-400"><T>The request failed. Check the connection to the API.</T></p>}
            <div className="flex justify-end gap-2"><Button onClick={() => setLeaving(false)}><T>Cancel</T></Button><Button onClick={() => void disconnect()}><span className="text-rose-400"><Icon name="stop" size={16} /></span><T>Disconnect</T></Button></div>
          </div>
        </Modal>
      )}
    </Card>
  );
}

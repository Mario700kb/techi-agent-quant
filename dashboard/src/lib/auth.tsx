import { T } from "./i18n";
// Operator sign-in for the dashboard (Phase 3.2a / M5, ADR-0015 §1-3).
//
// password -> TOTP (or a single-use recovery code) -> full session. An operator without TOTP
// gets an enrolment-only session: the authenticator secret is shown ONCE, a code confirms it,
// and ten recovery codes are shown ONCE. The session cookie is HttpOnly; the CSRF token lives
// only in memory (client.ts). There is no "remember me", no password reset by e-mail and no
// way to skip the second factor.

import { useQueryClient } from "@tanstack/react-query";
import { LogOut, ShieldAlert } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, auth, setCsrfToken, setUnauthorizedHandler, type SessionInfo } from "../api/client";

type Phase =
  | { kind: "checking" }
  | { kind: "not_configured" }
  | { kind: "signed_out"; message?: string }
  | { kind: "second_factor"; preAuthToken: string }
  | { kind: "enrolment" }
  | { kind: "recovery_codes"; codes: string[] }
  | { kind: "signed_in"; session: SessionInfo }
  | { kind: "unreachable" };

interface AuthState {
  session: SessionInfo | null;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthState>({ session: null, signOut: async () => {} });

export function useAuth(): AuthState {
  return useContext(AuthContext);
}

function errorCode(error: unknown): string | null {
  if (error instanceof ApiError && error.detail && typeof error.detail === "object") {
    const code = (error.detail as { error?: unknown }).error;
    return typeof code === "string" ? code : null;
  }
  return null;
}

const MESSAGES: Record<string, string> = {
  invalid_credentials: "Sign-in failed. Check the username and password.",
  invalid_code: "That code was not accepted.",
  invalid_pre_auth: "The sign-in attempt expired. Start again.",
  rate_limited: "Too many attempts. Wait a little and try again.",
  enrolment_not_allowed: "Authenticator enrolment is only possible from this host or the admin network, within 24 hours of the account being created or reset. Ask for `maq-api admin reset-mfa` on the host.",
  credential_store_unavailable: "The credential store is unavailable, so authenticator codes cannot be checked. Use a recovery code.",
  auth_not_configured: "No operator account exists yet.",
};

function describe(error: unknown): string {
  const code = errorCode(error);
  return (code && MESSAGES[code]) || "Something went wrong. Try again.";
}

export function AuthGate({ children }: { children: ReactNode }) {
  const [phase, setPhase] = useState<Phase>({ kind: "checking" });
  const queryClient = useQueryClient();

  const refresh = useCallback(async () => {
    try {
      const status = await auth.status();
      if (!status.auth_configured) return setPhase({ kind: "not_configured" });
      if (status.stage === "none") {
        setCsrfToken(null);
        return setPhase({ kind: "signed_out" });
      }
      const session = await auth.session();
      setCsrfToken(session.csrf_token);
      setPhase(session.stage === "full" ? { kind: "signed_in", session } : { kind: "enrolment" });
    } catch {
      setPhase({ kind: "unreachable" });
    }
  }, []);

  useEffect(() => {
    void refresh();
    setUnauthorizedHandler(() => {
      setCsrfToken(null);
      queryClient.clear();
      setPhase({ kind: "signed_out", message: "Your session ended. Sign in again." });
    });
    return () => setUnauthorizedHandler(null);
  }, [refresh, queryClient]);

  const signOut = useCallback(async () => {
    try {
      await auth.logout();
    } finally {
      setCsrfToken(null);
      queryClient.clear();
      setPhase({ kind: "signed_out" });
    }
  }, [queryClient]);

  if (phase.kind === "signed_in") {
    return <AuthContext.Provider value={{ session: phase.session, signOut }}>{children}</AuthContext.Provider>;
  }
  return (
    <AuthShell>
      {phase.kind === "checking" && <p className="text-sm text-ink-3"><T>Checking the session…</T></p>}
      {phase.kind === "unreachable" && <p className="text-sm text-rose-600 dark:text-rose-300" role="alert"><T>The dashboard cannot reach maq-api.</T></p>}
      {phase.kind === "not_configured" && (
        <div className="space-y-2 text-sm text-ink-2">
          <p className="font-medium text-ink"><T>No operator account exists yet.</T></p>
          <p><T>On the host, run</T> <code>maq-api secrets init</code> (once) and then <code>maq-api admin create --username &lt;name&gt;</code>. Then reload this page.</p>
        </div>
      )}
      {phase.kind === "signed_out" && (
        <PasswordStep
          message={phase.message}
          onTotp={(preAuthToken) => setPhase({ kind: "second_factor", preAuthToken })}
          onEnrolment={(csrf) => {
            setCsrfToken(csrf);
            setPhase({ kind: "enrolment" });
          }}
        />
      )}
      {phase.kind === "second_factor" && (
        <SecondFactorStep
          preAuthToken={phase.preAuthToken}
          onRestart={() => setPhase({ kind: "signed_out", message: MESSAGES.invalid_pre_auth })}
          onDone={(csrf) => {
            setCsrfToken(csrf);
            void refresh();
          }}
        />
      )}
      {phase.kind === "enrolment" && (
        <EnrolmentStep
          onDone={(csrf, codes) => {
            setCsrfToken(csrf);
            setPhase({ kind: "recovery_codes", codes });
          }}
        />
      )}
      {phase.kind === "recovery_codes" && <RecoveryCodes codes={phase.codes} onContinue={() => void refresh()} />}
    </AuthShell>
  );
}

function AuthShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-canvas px-4">
      <div className="w-full max-w-sm rounded-xl border border-line bg-surface p-6 shadow-sm">
        <div className="mb-1 text-lg font-semibold text-ink">TECHI Agent Quant</div>
        <div className="mb-5 text-xs text-ink-3"><T>Operator sign-in · trading execution is disabled</T></div>
        {children}
      </div>
    </div>
  );
}

const field = "w-full rounded-md border border-line bg-canvas px-3 py-2 text-sm text-ink outline-none focus:border-accent";
const primary = "w-full rounded-md bg-accent px-3 py-2 text-sm font-medium text-white disabled:opacity-50";

function PasswordStep({ message, onTotp, onEnrolment }: {
  message?: string;
  onTotp: (preAuthToken: string) => void;
  onEnrolment: (csrf: string) => void;
}) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await auth.login(username, password);
      setPassword("");
      if (result.stage === "totp" && result.pre_auth_token) onTotp(result.pre_auth_token);
      else if (result.stage === "enrolment" && result.csrf_token) onEnrolment(result.csrf_token);
    } catch (err) {
      setError(describe(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} className="space-y-3" aria-label="Sign in">
      {message && <p className="text-xs text-amber-600 dark:text-amber-300">{message}</p>}
      <label className="block text-xs text-ink-2">Username
        <input className={field} autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required />
      </label>
      <label className="block text-xs text-ink-2">Password
        <input className={field} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </label>
      {error && <p className="text-xs text-rose-600 dark:text-rose-300" role="alert">{error}</p>}
      <button type="submit" className={primary} disabled={busy}><T>Continue</T></button>
    </form>
  );
}

function SecondFactorStep({ preAuthToken, onDone, onRestart }: {
  preAuthToken: string;
  onDone: (csrf: string) => void;
  onRestart: () => void;
}) {
  const [useRecovery, setUseRecovery] = useState(false);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await auth.secondFactor(preAuthToken, useRecovery ? { recovery_code: value } : { code: value });
      onDone(result.csrf_token);
    } catch (err) {
      if (errorCode(err) === "invalid_pre_auth") return onRestart();
      setError(describe(err));
      setValue("");
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} className="space-y-3" aria-label="Second factor">
      <label className="block text-xs text-ink-2">
        {useRecovery ? "Recovery code" : "Authenticator code"}
        <input className={field} inputMode={useRecovery ? "text" : "numeric"} autoComplete="one-time-code"
          value={value} onChange={(e) => setValue(e.target.value)} required autoFocus />
      </label>
      {error && <p className="text-xs text-rose-600 dark:text-rose-300" role="alert">{error}</p>}
      <button type="submit" className={primary} disabled={busy}><T>Sign in</T></button>
      <button type="button" className="text-xs text-ink-3 underline" onClick={() => { setUseRecovery(!useRecovery); setValue(""); }}>
        {useRecovery ? "Use an authenticator code" : "Use a recovery code instead"}
      </button>
    </form>
  );
}

function EnrolmentStep({ onDone }: { onDone: (csrf: string, codes: string[]) => void }) {
  const [enrolment, setEnrolment] = useState<{ uri: string; secret: string } | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const start = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await auth.enrol();
      setEnrolment({ uri: result.otpauth_uri, secret: result.secret });
    } catch (err) {
      setError(describe(err));
    } finally {
      setBusy(false);
    }
  };
  const confirm = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await auth.confirmEnrolment(code);
      setEnrolment(null);
      onDone(result.csrf_token, result.recovery_codes ?? []);
    } catch (err) {
      setError(describe(err));
      setCode("");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="space-y-3 text-sm" aria-label="Authenticator enrolment">
      <p className="text-ink-2"><T>This account has no authenticator yet. A second factor is mandatory.</T></p>
      {!enrolment && <button type="button" className={primary} onClick={start} disabled={busy}><T>Set up an authenticator</T></button>}
      {enrolment && (
        <form onSubmit={confirm} className="space-y-3">
          <p className="text-xs text-amber-600 dark:text-amber-300"><T>Shown once. Add it to your authenticator app now.</T></p>
          <div className="rounded-md bg-surface-2 p-2 font-mono text-xs break-all" aria-label="Authenticator secret">{enrolment.secret}</div>
          <a className="text-xs text-accent underline break-all" href={enrolment.uri}><T>Open in an authenticator app</T></a>
          <label className="block text-xs text-ink-2">Code from the app
            <input className={field} inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} required />
          </label>
          <button type="submit" className={primary} disabled={busy}><T>Confirm</T></button>
        </form>
      )}
      {error && <p className="text-xs text-rose-600 dark:text-rose-300" role="alert">{error}</p>}
    </div>
  );
}

function RecoveryCodes({ codes, onContinue }: { codes: string[]; onContinue: () => void }) {
  const [saved, setSaved] = useState(false);
  return (
    <div className="space-y-3 text-sm" aria-label="Recovery codes">
      <p className="font-medium text-ink"><T>Recovery codes (shown once)</T></p>
      <p className="text-xs text-ink-2"><T>Each code works once, also when the credential store is unavailable. Store them offline.</T></p>
      <ul className="grid grid-cols-2 gap-1 rounded-md bg-surface-2 p-2 font-mono text-xs">
        {codes.map((c) => <li key={c}>{c}</li>)}
      </ul>
      <label className="flex items-center gap-2 text-xs text-ink-2">
        <input type="checkbox" checked={saved} onChange={(e) => setSaved(e.target.checked)} /> <T>I have stored these codes</T>
      </label>
      <button type="button" className={primary} disabled={!saved} onClick={onContinue}><T>Continue to the dashboard</T></button>
    </div>
  );
}

export function SessionControls() {
  const { session, signOut } = useAuth();
  if (!session) return null;
  return (
    <button type="button" onClick={() => void signOut()} title={`Signed in as ${session.operator.username}`}
      className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-ink-2 hover:bg-surface-2">
      <LogOut className="size-3.5" /> <T>Sign out</T>
    </button>
  );
}

export function CredentialStoreBanner() {
  const { session } = useAuth();
  if (!session || session.credential_store.available) return null;
  return (
    <div role="alert" className="flex items-start gap-2 border-b border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-600 dark:text-rose-300 md:px-6">
      <ShieldAlert className="mt-0.5 size-4 shrink-0" />
      <span>
        CRITICAL: the credential store is unavailable ({session.credential_store.reason ?? "unknown"}). Authenticator codes cannot be
        checked; sign-in works only with recovery codes ({session.recovery_codes_remaining} left). Restore the KEK on the host.
      </span>
    </div>
  );
}

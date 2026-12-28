import { forgetAssistant } from "./assistantMemory";
import { T, TN, useT } from "./i18n";
import { LanguageScope } from "./preferences";
import { BrandMark } from "../components/BrandMark";
// Operator sign-in for the dashboard (Phase 3.2a / M5, ADR-0015 §1-3).
//
// password -> TOTP (or a single-use recovery code) -> full session, or (OD-36 A) one passkey with
// Face ID / Touch ID / Windows Hello / a security key on the passkey origin. An operator without TOTP
// gets an enrolment-only session: the authenticator secret is shown ONCE, a code confirms it,
// and ten recovery codes are shown ONCE. The session cookie is HttpOnly; the CSRF token lives
// only in memory (client.ts). There is no "remember me", no password reset by e-mail and no
// way to skip the second factor.

import { useQueryClient } from "@tanstack/react-query";
import { LogOut, ShieldAlert } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, auth, setCsrfToken, setUnauthorizedHandler, type SessionInfo } from "../api/client";
import { browserError, cancelled, getPasskeyNow, passkeysUsableHere, requestOptions } from "./webauthn";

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
  passkey_challenge_expired: "The passkey request expired. Try again.",
  passkey_failed: "The passkey was not accepted. Use another passkey or sign in with the password and code.",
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
  const [passkeyOrigin, setPasskeyOrigin] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const refresh = useCallback(async () => {
    try {
      const status = await auth.status();
      setPasskeyOrigin(status.passkey_origin ?? null);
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
      forgetAssistant(); // an unsent text and the open chat belong to this session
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
      {phase.kind === "checking" && <p className="text-sm text-[#a39e99]"><T>Checking the session…</T></p>}
      {phase.kind === "unreachable" && <p className="text-sm text-rose-300" role="alert"><T>The dashboard cannot reach maq-api.</T></p>}
      {phase.kind === "not_configured" && (
        <div className="space-y-2 text-sm text-[#b3ada7]">
          <p className="font-medium text-[#f4f1ee]"><T>No operator account exists yet.</T></p>
          <p><TN text="On the host, run {init} (once) and then {create}. Then reload this page."
            nodes={{ init: <code>maq-api secrets init</code>, create: <code>maq-api admin create --username &lt;name&gt;</code> }} /></p>
        </div>
      )}
      {phase.kind === "signed_out" && (
        <PasswordStep
          message={phase.message}
          passkeyOrigin={passkeyOrigin}
          onSignedIn={(csrf) => {
            setCsrfToken(csrf);
            void refresh();
          }}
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

const LOGIN_LANGUAGE_KEY = "techi.login.language";

function readLoginLanguage(): "en" | "sq" {
  try {
    return window.localStorage.getItem(LOGIN_LANGUAGE_KEY) === "sq" ? "sq" : "en";
  } catch {
    return "en";
  }
}

const FEATURES: Array<[string, ReactNode]> = [
  ["Consensus of four AI agents on every decision", <path key="a" d="M12 3v3M5.6 5.6l2.1 2.1M3 12h3M18.4 5.6l-2.1 2.1M21 12h-3M8 16a4 4 0 1 1 8 0v2H8z" />],
  ["Live candlestick charts from the MT5 DEMO account", <path key="b" d="M7 4v16M17 4v16M5 8h4v7H5zM15 6h4v9h-4z" />],
  ["Risk limits enforced; order sending locked in code", <path key="c" d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6zM9 12l2 2 4-4" />],
];

function AuthShell({ children }: { children: ReactNode }) {
  const [language, setLanguage] = useState<"en" | "sq">(readLoginLanguage);
  const toggle = () => {
    const next = language === "sq" ? "en" : "sq";
    setLanguage(next);
    try {
      window.localStorage.setItem(LOGIN_LANGUAGE_KEY, next);
    } catch {
      /* a convenience only */
    }
  };
  return (
    <LanguageScope language={language}>
      <div className="grid min-h-screen bg-[#0a0a0b] text-[#f4f1ee] lg:grid-cols-2">
        <main className="flex items-center justify-center px-5 py-10 sm:px-10">
          <div className="w-full max-w-md">
            <div className="mb-10 flex items-center gap-4">
              <BrandMark />
              <div className="leading-tight">
                <div className="text-lg font-semibold tracking-tight">TECHI Agent Quant</div>
                <div className="text-sm text-[#a39e99]"><T>Trading analysis workspace</T></div>
              </div>
            </div>
            {children}
            <p className="mt-10 text-center text-sm text-[#8f8a85]"><T>Powered by</T> <b className="font-semibold text-[#d8d3ce]">Techi</b></p>
          </div>
        </main>
        <aside className="relative hidden overflow-hidden bg-[radial-gradient(120%_90%_at_100%_0%,#2b2622_0%,#1b1a1d_45%,#151417_100%)] lg:flex lg:items-center lg:px-14 xl:px-20">
          <div className="max-w-xl">
            <span className="inline-flex items-center gap-2 rounded-full bg-black/35 px-3 py-1.5 text-sm text-[#d8d3ce] ring-1 ring-white/5">
              <i className="size-2.5 rounded-full bg-emerald-400/90 shadow-[0_0_8px_rgba(52,211,153,0.6)]" />DEMO · PAPER · V3
            </span>
            <h2 className="mt-7 text-5xl font-bold leading-[1.05] tracking-tight xl:text-6xl">
              <T>AI market analysis and risk control</T>{" "}
              <span className="text-[#e2603f]"><T>for disciplined trading.</T></span>
            </h2>
            <p className="mt-7 text-lg leading-relaxed text-[#b3ada7]">
              <T>Four AI agents read the MT5 DEMO markets, the risk layer decides, and PAPER positions measure the result — from one panel, read-only towards any broker.</T>
            </p>
            <ul className="mt-10 space-y-5">
              {FEATURES.map(([text, icon]) => (
                <li key={text} className="flex items-center gap-4">
                  <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-[#e2603f]/12 ring-1 ring-[#e2603f]/20">
                    <svg viewBox="0 0 24 24" className="size-5 fill-none stroke-[#e2603f]" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden>{icon}</svg>
                  </span>
                  <span className="text-lg font-semibold"><T>{text}</T></span>
                </li>
              ))}
            </ul>
          </div>
        </aside>
        <button type="button" onClick={toggle} aria-label={language === "sq" ? "Switch to English" : "Kalo në shqip"}
          className="fixed right-4 top-4 inline-flex min-h-9 items-center gap-1.5 rounded-md px-2 text-sm font-semibold text-[#d8d3ce] hover:bg-white/5">
          <svg viewBox="0 0 24 24" className="size-4 fill-none stroke-current" strokeWidth={1.8} strokeLinecap="round" aria-hidden><path d="M4 5h9M8.5 3v2M6 5c0 4 3 7 6 8M11 5c-1 4-4 7-7 8M13 21l4-9 4 9M14.5 18h5" /></svg>
          {language === "sq" ? "SQ" : "EN"}
        </button>
      </div>
    </LanguageScope>
  );
}

/** A labelled input with a leading icon (and an optional trailing control). */
function Field({ label, icon, children, trailing }: { label: ReactNode; icon: ReactNode; children: ReactNode; trailing?: ReactNode }) {
  return (
    <label className="block text-sm font-medium text-[#d8d3ce]">
      {label}
      <span className="mt-2 flex items-center gap-3 rounded-xl border border-[#2f3546] bg-[#1d2232] px-4 focus-within:border-[#e2603f] focus-within:ring-2 focus-within:ring-[#e2603f]/25">
        <svg viewBox="0 0 24 24" className="size-5 shrink-0 fill-none stroke-[#9aa1b2]" strokeWidth={1.7} strokeLinecap="round" strokeLinejoin="round" aria-hidden>{icon}</svg>
        {children}
        {trailing}
      </span>
    </label>
  );
}

const USER_ICON = <path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM4 21a8 8 0 0 1 16 0" />;
const LOCK_ICON = <path d="M6 11h12v10H6zM8 11V7a4 4 0 0 1 8 0v4" />;
const SHIELD_ICON = <path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z" />;

const field = "min-h-12 w-full bg-transparent text-base text-[#f4f1ee] outline-none placeholder:text-[#7d8496]";
const plainField = "mt-2 min-h-12 w-full rounded-xl border border-[#2f3546] bg-[#1d2232] px-4 text-base text-[#f4f1ee] outline-none focus:border-[#e2603f] focus:ring-2 focus:ring-[#e2603f]/25";
const primary = "min-h-12 w-full rounded-xl bg-[#c4523a] px-4 text-base font-medium text-white transition-colors hover:bg-[#d25e44] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#e2603f] disabled:opacity-50";
const heading = "text-4xl font-bold tracking-tight";

// The sign-in options are fetched BEFORE the tap and refreshed before they expire (the server keeps a challenge
// for 120 s), so the tap itself opens the device prompt at once (Safari requires the prompt to follow the tap).
const PASSKEY_OPTIONS_MAX_AGE_MS = 90_000;

function PasskeyButton({ onSignedIn, onError }: { onSignedIn: (csrf: string) => void; onError: (message: string | null) => void }) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const prepared = useRef<{ options: PublicKeyCredentialRequestOptions; at: number } | null>(null);
  const prepare = useCallback(async () => {
    try {
      const { publicKey } = await auth.passkeyOptions();
      prepared.current = { options: requestOptions(publicKey), at: Date.now() };
    } catch {
      prepared.current = null;
    }
  }, []);
  useEffect(() => {
    void prepare();
    const timer = setInterval(() => void prepare(), PASSKEY_OPTIONS_MAX_AGE_MS);
    return () => clearInterval(timer);
  }, [prepare]);
  const signIn = () => {
    onError(null);
    const ready = prepared.current && Date.now() - prepared.current.at < PASSKEY_OPTIONS_MAX_AGE_MS ? prepared.current : null;
    prepared.current = null; // a challenge is used once
    setBusy(true);
    // The browser prompt is the first thing the tap does (no request before it).
    const credential = ready
      ? getPasskeyNow(ready.options)
      : auth.passkeyOptions().then(({ publicKey }) => getPasskeyNow(requestOptions(publicKey)));
    credential
      .then((json) => auth.passkeyVerify(json))
      .then((result) => onSignedIn(result.csrf_token))
      .catch((err: unknown) => {
        const failed = MESSAGES.passkey_failed ?? null;
        if (cancelled(err)) onError(null);
        else if (browserError(err)) onError(t(browserError(err) ?? ""));
        else if (err instanceof ApiError) onError(errorCode(err) === "invalid_credentials" ? failed : describe(err));
        else onError(failed);
        void prepare();
      })
      .finally(() => setBusy(false));
  };
  return (
    <button type="button" onClick={signIn} disabled={busy}
      className="flex min-h-12 w-full items-center justify-center gap-3 rounded-xl border border-[#2f3546] bg-[#1d2232] px-4 text-base font-medium text-[#f4f1ee] transition-colors hover:border-[#e2603f] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#e2603f] disabled:opacity-50">
      <svg viewBox="0 0 24 24" className="size-5 fill-none stroke-[#e2603f]" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        <path d="M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM2 21a7 7 0 0 1 11-5.7M17 11a3 3 0 1 1 2.6 4.5l-.6.5v2h-2v2h-2v-2.6l2.1-2.1A3 3 0 0 1 17 11Z" />
      </svg>
      <T>Sign in with a passkey</T>
    </button>
  );
}

function PasswordStep({ message, passkeyOrigin, onSignedIn, onTotp, onEnrolment }: {
  message?: string;
  passkeyOrigin: string | null;
  onSignedIn: (csrf: string) => void;
  onTotp: (preAuthToken: string) => void;
  onEnrolment: (csrf: string) => void;
}) {
  const passkeys = passkeysUsableHere(passkeyOrigin);
  const t = useT();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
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
    <form onSubmit={submit} className="space-y-5" aria-label={t("Sign in")}>
      <div>
        <h1 className={heading}><T>Welcome back</T></h1>
        <p className="mt-2 text-base text-[#a39e99]"><T>Sign in to your operator account to continue.</T></p>
      </div>
      {message && <p className="rounded-lg bg-amber-500/10 px-3 py-2 text-sm text-amber-300"><T>{message}</T></p>}
      {passkeys && (
        <>
          <PasskeyButton onSignedIn={onSignedIn} onError={setError} />
          <p className="flex items-center gap-3 text-sm text-[#8f8a85]" aria-hidden>
            <span className="h-px flex-1 bg-[#2f3546]" /><T>or with the password and code</T><span className="h-px flex-1 bg-[#2f3546]" />
          </p>
        </>
      )}
      <Field label={<T>Username</T>} icon={USER_ICON}>
        <input className={field} autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required />
      </Field>
      <Field label={<T>Password</T>} icon={LOCK_ICON}
        trailing={<button type="button" onClick={() => setShow(!show)} aria-label={t(show ? "Hide password" : "Show password")} className="grid size-9 place-items-center rounded-md text-[#9aa1b2] hover:text-[#f4f1ee]">
          <svg viewBox="0 0 24 24" className="size-5 fill-none stroke-current" strokeWidth={1.7} strokeLinecap="round" aria-hidden>{show ? <path d="M3 3l18 18M10.6 10.6a2 2 0 0 0 2.8 2.8M9.9 5.1A9.8 9.8 0 0 1 12 5c5 0 9 4 10 7a11 11 0 0 1-3 4.2M6.1 6.1A11 11 0 0 0 2 12c1 3 5 7 10 7 1.7 0 3.3-.4 4.6-1.2" /> : <path d="M2 12c1-3 5-7 10-7s9 4 10 7c-1 3-5 7-10 7S3 15 2 12ZM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z" />}</svg>
        </button>}>
        <input className={field} type={show ? "text" : "password"} autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </Field>
      <p className="flex items-center gap-2 text-sm text-[#8f8a85]">
        <svg viewBox="0 0 24 24" className="size-4 fill-none stroke-current" strokeWidth={1.7} aria-hidden>{SHIELD_ICON}</svg>
        <T>Step 1 of 2 · the authenticator code follows</T>
      </p>
      {error && <p className="rounded-lg bg-rose-500/10 px-3 py-2 text-sm text-rose-300" role="alert"><T>{error}</T></p>}
      <button type="submit" className={primary} disabled={busy}><T>Continue</T></button>
    </form>
  );
}

function SecondFactorStep({ preAuthToken, onDone, onRestart }: {
  preAuthToken: string;
  onDone: (csrf: string) => void;
  onRestart: () => void;
}) {
  const t = useT();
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
    <form onSubmit={submit} className="space-y-5" aria-label={t("Second factor")}>
      <div>
        <h1 className={heading}><T>Second factor</T></h1>
        <p className="mt-2 text-base text-[#a39e99]"><T>Step 2 of 2 · enter the 6-digit code from your authenticator app.</T></p>
      </div>
      <Field label={<T>{useRecovery ? "Recovery code" : "Authenticator code"}</T>} icon={SHIELD_ICON}>
        <input className={field} inputMode={useRecovery ? "text" : "numeric"} autoComplete="one-time-code"
          placeholder={useRecovery ? "XXXXX-XXXXX" : "123456"}
          value={value} onChange={(e) => setValue(e.target.value)} required autoFocus />
      </Field>
      {error && <p className="rounded-lg bg-rose-500/10 px-3 py-2 text-sm text-rose-300" role="alert"><T>{error}</T></p>}
      <button type="submit" className={primary} disabled={busy}><T>Sign in</T></button>
      <button type="button" className="w-full text-center text-sm text-[#a39e99] underline-offset-4 hover:text-[#f4f1ee] hover:underline" onClick={() => { setUseRecovery(!useRecovery); setValue(""); }}>
        <T>{useRecovery ? "Use an authenticator code" : "Use a recovery code instead"}</T>
      </button>
    </form>
  );
}

function EnrolmentStep({ onDone }: { onDone: (csrf: string, codes: string[]) => void }) {
  const t = useT();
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
    <div className="space-y-5 text-sm" aria-label={t("Authenticator enrolment")}>
      <h1 className={heading}><T>Set up an authenticator</T></h1>
      <p className="text-base text-[#b3ada7]"><T>This account has no authenticator yet. A second factor is mandatory.</T></p>
      {!enrolment && <button type="button" className={primary} onClick={start} disabled={busy}><T>Set up an authenticator</T></button>}
      {enrolment && (
        <form onSubmit={confirm} className="space-y-3">
          <p className="rounded-lg bg-amber-500/10 px-3 py-2 text-sm text-amber-300"><T>Shown once. Add it to your authenticator app now.</T></p>
          <div className="rounded-xl border border-[#2f3546] bg-[#1d2232] p-3 font-mono text-sm break-all" aria-label={t("Authenticator secret")}>{enrolment.secret}</div>
          <a className="text-sm text-[#e2603f] underline break-all" href={enrolment.uri}><T>Open in an authenticator app</T></a>
          <label className="block text-sm font-medium text-[#d8d3ce]"><T>Code from the app</T>
            <input className={plainField} inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} required />
          </label>
          <button type="submit" className={primary} disabled={busy}><T>Confirm</T></button>
        </form>
      )}
      {error && <p className="rounded-lg bg-rose-500/10 px-3 py-2 text-sm text-rose-300" role="alert"><T>{error}</T></p>}
    </div>
  );
}

function RecoveryCodes({ codes, onContinue }: { codes: string[]; onContinue: () => void }) {
  const t = useT();
  const [saved, setSaved] = useState(false);
  return (
    <div className="space-y-5 text-sm" aria-label={t("Recovery codes")}>
      <h1 className={heading}><T>Recovery codes (shown once)</T></h1>
      <p className="text-base text-[#b3ada7]"><T>Each code works once, also when the credential store is unavailable. Store them offline.</T></p>
      <ul className="grid grid-cols-2 gap-2 rounded-xl border border-[#2f3546] bg-[#1d2232] p-3 font-mono text-sm">
        {codes.map((c) => <li key={c}>{c}</li>)}
      </ul>
      <label className="flex items-center gap-2 text-sm text-[#d8d3ce]">
        <input type="checkbox" className="size-4 accent-[#c4523a]" checked={saved} onChange={(e) => setSaved(e.target.checked)} /> <T>I have stored these codes</T>
      </label>
      <button type="button" className={primary} disabled={!saved} onClick={onContinue}><T>Continue to the dashboard</T></button>
    </div>
  );
}

export function SessionControls() {
  const { session, signOut } = useAuth();
  const t = useT();
  if (!session) return null;
  return (
    <button type="button" onClick={() => void signOut()} title={t("Signed in as {name}", { name: session.operator.username })}
      className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs text-ink-2 hover:bg-surface-2">
      <LogOut className="size-3.5" /> <T>Sign out</T>
    </button>
  );
}

export function CredentialStoreBanner() {
  const { session } = useAuth();
  const t = useT();
  if (!session || session.credential_store.available) return null;
  return (
    <div role="alert" className="flex items-start gap-2 border-b border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-600 dark:text-rose-300 md:px-6">
      <ShieldAlert className="mt-0.5 size-4 shrink-0" />
      <span>
        <TN text="CRITICAL: the credential store is unavailable ({reason}). Authenticator codes cannot be checked; sign-in works only with recovery codes ({n} left). Restore the KEK on the host."
          nodes={{ reason: session.credential_store.reason ?? t("unknown"), n: session.recovery_codes_remaining }} />
      </span>
    </div>
  );
}

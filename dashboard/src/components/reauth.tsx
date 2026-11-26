import { T, translate, useT, type Vars } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
// Admin confirmation for credential settings (ADR-0018): password + an authenticator code, or
// nothing inside the session's 5-minute window (Amendment 1). Shared by Settings → AI Providers
// and Settings → MT5 accounts. Secrets typed here live in component state only.

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { ApiError } from "../api/client";
import type { Reauth } from "../api/types";
import { Button, Modal } from "./ui";

export const FIELD = "mt-1 w-full rounded-md border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink focus:border-sky-500 focus:outline-none";

export function errorText(error: unknown, t: (text: string, vars?: Vars) => string = (text, vars) => translate("en", text, vars),
  st: (text: string) => string = (text) => text): string {
  if (error instanceof ApiError) {
    const detail = (error.detail ?? {}) as { error?: string; message?: string };
    if (error.status === 401) {
      return t("Password or code not accepted. A code works only once: wait for the next code and try again.");
    }
    if (error.status === 429) return t("Too many attempts. Wait a minute and try again.");
    if (error.status === 503) return t("The credential store is unavailable on the server.");
    if (detail.message) return st(detail.message); // a server message: known texts are translated, others shown as written
    if (detail.error === "invalid_request") return t("The values were not accepted (check the fields).");
    return t("The API refused the change ({reason}).", { reason: detail.error ?? error.status });
  }
  return t("The request failed. Check the connection to the API.");
}

// ---------------------------------------------------------------- reauth dialog
export interface Pending {
  title: string;
  detail?: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  run: (reauth: Reauth) => Promise<unknown>;
  done?: () => void;
  /** Always ask for the password and a new code (an approval decision: the reauth window never covers it). */
  fresh?: boolean;
}

interface Open extends Pending {
  credentials: boolean;
  error?: string;
}

function reauthRequired(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && (error.detail as { error?: string } | null)?.error === "reauth_required";
}

/** True while this session's reauth window is open (re-evaluated every few seconds). */
export function useWindowOpen(until: string | null): boolean {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 5000);
    return () => clearInterval(timer);
  }, []);
  return until !== null && Date.parse(until) > now;
}

export function useReauth(windowOpen: boolean, invalidate: string[][] = []) {
  const t = useT();
  const st = useServerText();
  const client = useQueryClient();
  const [open, setOpen] = useState<Open | null>(null);
  const finish = (pending: Pending) => {
    pending.done?.();
    setOpen(null);
    for (const queryKey of invalidate) void client.invalidateQueries({ queryKey });
  };
  const ask = (pending: Pending) => {
    if (!windowOpen || pending.fresh) return setOpen({ ...pending, credentials: true });
    if (pending.danger) return setOpen({ ...pending, credentials: false });
    pending.run({}).then(
      () => finish(pending),
      (error: unknown) => setOpen({ ...pending, credentials: reauthRequired(error), error: reauthRequired(error) ? undefined : errorText(error, t, st) }),
    );
  };
  const dialog = open ? <ReauthDialog open={open} onClose={() => setOpen(null)} onDone={() => finish(open)}
    onExpired={() => setOpen({ ...open, credentials: true, error: undefined })} /> : null;
  return { ask, dialog };
}

function ReauthDialog({ open, onClose, onDone, onExpired }: { open: Open; onClose: () => void; onDone: () => void; onExpired: () => void }) {
  const t = useT();
  const st = useServerText();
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
      else setError(errorText(failure, t, st));
      setCode("");
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title={open.title} onClose={onClose} labelledBy="reauth-title">
      <form onSubmit={submit} aria-label={t("Confirm with password and code")} className="space-y-3">
        {open.detail && <div className="text-sm text-ink-2">{open.detail}</div>}
        {open.credentials ? (
          <>
            <p className="text-xs text-ink-3">
              {open.fresh
                ? <T>An approval decision always needs your password and a new code from your authenticator app.</T>
                : <T>Confirm with your password and a code from your authenticator app. Further changes in this session need no code for 5 minutes.</T>}
            </p>
            <label className="block text-xs text-ink-3"><T>Password</T>
              <input type="password" autoComplete="current-password" required className={FIELD} value={password}
                onChange={(e) => setPassword(e.target.value)} />
            </label>
            <label className="block text-xs text-ink-3"><T>Authenticator code</T>
              <input inputMode="numeric" autoComplete="one-time-code" required maxLength={8} className={FIELD} value={code}
                onChange={(e) => setCode(e.target.value)} />
            </label>
          </>
        ) : (
          <p className="text-xs text-ink-3"><T>You confirmed with your password and code a moment ago; no code is needed.</T></p>
        )}
        {error && <p role="alert" className="text-xs text-rose-500">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}><T>Cancel</T></Button>
          <Button type="submit" tone={open.danger ? "danger" : "primary"} disabled={busy || (open.credentials && (!password || !code))}>
            {busy ? "Working…" : open.confirmLabel}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

export type Ask = (pending: Pending) => void;

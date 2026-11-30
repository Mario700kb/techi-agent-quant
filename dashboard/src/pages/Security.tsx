import { T, TN, useT } from "../lib/i18n";
// Settings → Security (OD-36 A): the operator's passkeys. Adding and removing one needs the password and
// a NEW authenticator code every time (the 5-minute window of other settings never applies). Adding takes two
// taps: the password + code step prepares the registration options; the "Create passkey" button then opens the
// device prompt directly (Safari / Apple Passwords only allow the prompt as the immediate result of a tap). A
// passkey is reported as added only after the server stored it.

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, ShieldCheck } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { ApiError, auth, type PasskeyView } from "../api/client";
import { SettingsTabs } from "../components/kit";
import { FIELD } from "../components/reauth";
import { Badge, Button, Card, KeyValue, Modal, Notice, PageHeader, QueryView } from "../components/ui";
import { formatTimestamp } from "../lib/format";
import { browserError, cancelled, createPasskeyNow, creationOptions, passkeysUsableHere } from "../lib/webauthn";

const QUERY = ["auth-passkeys"];

type Pending = { kind: "add"; label: string } | { kind: "remove"; passkey: PasskeyView };

function failure(error: unknown, t: (text: string) => string): string {
  if (cancelled(error)) return t("The passkey prompt was closed. Nothing was saved.");
  const browser = browserError(error);
  if (browser) return `${t(browser)} (${(error as DOMException).name})`;
  if (error instanceof ApiError) {
    const code = (error.detail as { error?: string } | null)?.error;
    if (error.status === 401) return t("Password or code not accepted. A code works only once: wait for the next code and try again.");
    if (error.status === 429) return t("Too many attempts. Wait a minute and try again.");
    if (code === "passkey_limit") return t("This account already has the maximum of 5 passkeys. Remove one first.");
    if (code === "passkey_exists") return t("This passkey is already registered.");
    if (code === "passkey_challenge_expired") return t("The request expired. Try again.");
    if (code === "passkey_rejected") return t("The passkey was refused by the server (wrong site, no biometric/PIN check or an unsupported key).");
    if (code === "passkeys_unavailable") return t("Passkeys are not available on this server.");
  }
  return t("The request failed. Check the connection to the API.");
}

export function SecurityPage() {
  const passkeys = useQuery({ queryKey: QUERY, queryFn: auth.passkeys });
  return (
    <>
      <PageHeader title="Security" description="How you sign in: passkeys, and the password + authenticator code fallback." />
      <SettingsTabs />
      <QueryView query={passkeys}>{(data) => <SecurityBody list={data} />}</QueryView>
    </>
  );
}

function SecurityBody({ list }: { list: Awaited<ReturnType<typeof auth.passkeys>> }) {
  const t = useT();
  const client = useQueryClient();
  const [label, setLabel] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const usable = passkeysUsableHere(list.origin);
  const full = list.passkeys.length >= list.limit;
  const refresh = () => void client.invalidateQueries({ queryKey: QUERY });

  return (
    <div className="space-y-4">
      {!list.origin && (
        <Notice tone="warn" title="Passkeys are not available on this server">
          <T>Passkeys need the dashboard on its https domain name. Sign-in with the password and authenticator code works as before.</T>
        </Notice>
      )}
      {list.origin && !usable && (
        <Notice tone="info" title="Open the dashboard on its domain to use passkeys">
          <TN text="Passkeys are bound to {origin}. On another address (for example the IP address) sign in with the password and authenticator code."
            nodes={{ origin: <a className="font-medium underline" href={list.origin}>{list.origin}</a> }} />
        </Notice>
      )}
      {notice && <Notice tone="ok" title={notice} />}

      <Card title="Passkeys" subtitle="Sign in with Face ID, Touch ID, Windows Hello or a security key. One passkey is a complete sign-in."
        actions={<KeyRound className="size-4 text-ink-3" aria-hidden />}>
        {list.passkeys.length === 0 ? (
          <p className="text-sm text-ink-3"><T>No passkey yet.</T></p>
        ) : (
          <ul className="divide-y divide-line" aria-label={t("Registered passkeys")}>
            {list.passkeys.map((p) => (
              <PasskeyRow key={p.id} passkey={p} onRemove={() => setPending({ kind: "remove", passkey: p })} onRenamed={refresh} />
            ))}
          </ul>
        )}
        <form className="mt-4 flex flex-col gap-2 sm:flex-row sm:items-end" aria-label={t("Add a passkey")}
          onSubmit={(event: FormEvent) => { event.preventDefault(); setNotice(null); setPending({ kind: "add", label }); }}>
          <label className="block flex-1 text-xs text-ink-3"><T>Name (for example iPhone, MacBook, YubiKey)</T>
            <input className={FIELD} maxLength={64} value={label} onChange={(e) => setLabel(e.target.value)} />
          </label>
          <Button type="submit" tone="primary" disabled={!usable || full}
            title={full ? t("This account already has the maximum of 5 passkeys. Remove one first.") : undefined}>
            <T>Add a passkey</T>
          </Button>
        </form>
        <p className="mt-2 text-xs text-ink-3"><TN text="{n} of {limit} passkeys." nodes={{ n: list.passkeys.length, limit: list.limit }} /></p>
      </Card>

      <Card title="Sign-in protection" actions={<ShieldCheck className="size-4 text-emerald-500" aria-hidden />}>
        <KeyValue items={[
          ["Fallback", t("Password + authenticator code, or a recovery code")],
          ["Lockout", t("After 10 failed attempts: 15 minutes, doubling up to 24 hours")],
          ["During a lockout", t("A passkey still signs in and ends the lockout")],
          ["Lost device", t("Remove its passkey here, or on the host: maq-api admin revoke-passkeys")],
        ]} />
      </Card>

      {pending && (
        <ConfirmDialog pending={pending} onClose={() => setPending(null)}
          onDone={(message) => { setPending(null); setLabel(""); setNotice(message); refresh(); }} />
      )}
    </div>
  );
}

function PasskeyRow({ passkey, onRemove, onRenamed }: { passkey: PasskeyView; onRemove: () => void; onRenamed: () => void }) {
  const t = useT();
  const [editing, setEditing] = useState(false);
  const [label, setLabel] = useState(passkey.label);
  const [error, setError] = useState<string | null>(null);
  const save = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await auth.passkeyRename(passkey.id, label);
      setEditing(false);
      onRenamed();
    } catch (err) {
      setError(failure(err, t));
    }
  };
  return (
    <li className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        {editing ? (
          <form onSubmit={save} className="flex gap-2" aria-label={t("Rename passkey")}>
            <input className={FIELD} maxLength={64} required value={label} onChange={(e) => setLabel(e.target.value)} aria-label={t("Passkey name")} autoFocus />
            <Button type="submit" tone="primary"><T>Save</T></Button>
            <Button onClick={() => { setEditing(false); setLabel(passkey.label); }}><T>Cancel</T></Button>
          </form>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <span className="truncate font-medium text-ink">{passkey.label}</span>
            <Badge tone={passkey.synced ? "info" : "neutral"}>{t(passkey.synced ? "Synced" : "This device only")}</Badge>
          </div>
        )}
        <div className="mt-1 text-xs text-ink-3">
          <TN text="Added {added} · last used {used}" nodes={{
            added: formatTimestamp(passkey.created_at, "local"),
            used: passkey.last_used_at ? formatTimestamp(passkey.last_used_at, "local") : t("never"),
          }} />
        </div>
        {error && <p role="alert" className="mt-1 text-xs text-rose-500">{error}</p>}
      </div>
      {!editing && (
        <div className="flex shrink-0 gap-2">
          <Button onClick={() => setEditing(true)}><T>Rename</T></Button>
          <Button tone="danger" onClick={onRemove}><T>Remove</T></Button>
        </div>
      )}
    </li>
  );
}

// The registration challenge lives 120 s on the server; the prepared options are dropped a little earlier.
const REGISTRATION_WINDOW_MS = 100_000;

function ConfirmDialog({ pending, onClose, onDone }: { pending: Pending; onClose: () => void; onDone: (message: string) => void }) {
  const t = useT();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [prepared, setPrepared] = useState<{ handle: string; options: PublicKeyCredentialCreationOptions; at: number } | null>(null);
  useEffect(() => {
    if (!prepared) return;
    const timer = setTimeout(() => {
      setPrepared(null);
      setError(t("The request expired. Try again."));
    }, REGISTRATION_WINDOW_MS - (Date.now() - prepared.at));
    return () => clearTimeout(timer);
  }, [prepared, t]);

  const confirm = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    const reauth = { password, code: code.trim() };
    try {
      if (pending.kind === "add") {
        const options = await auth.passkeyRegisterOptions(reauth);
        setPassword("");
        setPrepared({ handle: options.handle, options: creationOptions(options.publicKey), at: Date.now() });
      } else {
        await auth.passkeyRevoke(pending.passkey.id, reauth);
        onDone(t("Passkey removed."));
      }
    } catch (err) {
      setError(failure(err, t));
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  // Step 2: the tap opens the device prompt at once (nothing awaited before navigator.credentials.create).
  const create = () => {
    if (!prepared || pending.kind !== "add") return;
    const { handle, options } = prepared;
    setPrepared(null); // the challenge is used once
    setError(null);
    setBusy(true);
    createPasskeyNow(options)
      .then((credential) => auth.passkeyRegister(handle, pending.label, credential))
      .then(() => onDone(t("Passkey added.")))
      .catch((err: unknown) => {
        setError(failure(err, t));
        setCode("");
      })
      .finally(() => setBusy(false));
  };

  const title = pending.kind === "add" ? "Add a passkey" : "Remove passkey";
  return (
    <Modal title={title} onClose={onClose} labelledBy="passkey-dialog-title">
      {prepared ? (
        <div className="space-y-3">
          <p className="text-sm text-ink-2"><T>Password and code accepted. Tap Create passkey: your device asks for Face ID, Touch ID, Windows Hello or the security key and saves the passkey (for example in Apple Passwords).</T></p>
          {error && <p role="alert" className="text-xs text-rose-500">{error}</p>}
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}><T>Cancel</T></Button>
            <Button tone="primary" onClick={create} disabled={busy}><T>Create passkey</T></Button>
          </div>
        </div>
      ) : (
        <form onSubmit={confirm} aria-label={t("Confirm with password and code")} className="space-y-3">
          <p className="text-sm text-ink-2">
            {pending.kind === "add"
              ? <T>Step 1 of 2: confirm with your password and a new authenticator code.</T>
              : <TN text="Remove {name}? It can no longer sign in. Confirm with your password and a new authenticator code." nodes={{ name: <b>{pending.passkey.label}</b> }} />}
          </p>
          <label className="block text-xs text-ink-3"><T>Password</T>
            <input type="password" autoComplete="current-password" required className={FIELD} value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          <label className="block text-xs text-ink-3"><T>Authenticator code</T>
            <input inputMode="numeric" autoComplete="one-time-code" required maxLength={8} className={FIELD} value={code} onChange={(e) => setCode(e.target.value)} />
          </label>
          {error && <p role="alert" className="text-xs text-rose-500">{error}</p>}
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}><T>Cancel</T></Button>
            <Button type="submit" tone={pending.kind === "add" ? "primary" : "danger"} disabled={busy || !password || !code}>
              {busy ? t("Working…") : t(pending.kind === "add" ? "Continue" : "Remove")}
            </Button>
          </div>
        </form>
      )}
    </Modal>
  );
}

// The sign-in ends at a fixed time (V3.1 R1): five minutes before it, every page says so, so that no form is lost by surprise.
import { useEffect, useState } from "react";
import { auth } from "../api/client";
import { useAuth } from "../lib/auth";
import { useT } from "../lib/i18n";
import { Button, Notice } from "./ui";

const BEFORE_MS = 5 * 60_000;
type Ends = { expires_at?: string | null; absolute_expires_at?: string | null } | null;
const at = (iso: string | null | undefined) => (iso ? Date.parse(iso) : Infinity); // unknown: no warning
const endOf = (s: Ends) => Math.min(at(s?.expires_at), at(s?.absolute_expires_at));

export function SessionWarning() {
  const t = useT();
  const { session, signOut } = useAuth();
  const [end, setEnd] = useState(() => endOf(session));
  const [now, setNow] = useState(() => Date.now());
  const left = end - now;
  const near = left <= BEFORE_MS;
  useEffect(() => {
    let live = true;
    // Asleep until the warning is due; then the server is asked once whether the use of the page has moved the end. That read itself counts as
    // use, so a hidden page never asks: its session must run out after the idle time. It looks again when somebody comes back to it.
    const check = () => {
      if (document.visibilityState === "hidden") return document.addEventListener("visibilitychange", check, { once: true });
      if (near) return setNow(Date.now());
      auth.session().then((s) => { if (live) setEnd(endOf(s)); }, () => undefined).finally(() => { if (live) setNow(Date.now()); });
    };
    const id = window.setTimeout(check, near ? 1000 : Math.min(left - BEFORE_MS + 500, 2 ** 31 - 1));
    return () => { live = false; window.clearTimeout(id); document.removeEventListener("visibilitychange", check); };
  }, [near, left]);
  if (!Number.isFinite(end) || !near || left <= 0) return null;
  const clock = `${Math.floor(left / 60_000)}:${String(Math.floor((left % 60_000) / 1000)).padStart(2, "0")}`;
  return (
    <div className="mb-4" role="status">
      <Notice tone="warn" title={t("Your session ends in {time}", { time: clock })}>
        <span className="flex flex-wrap items-center gap-3">{t("Finish or save what you are writing, then sign in again. The engines go on without you.")}<Button onClick={() => void signOut()}>{t("Sign in again")}</Button></span>
      </Notice>
    </div>
  );
}

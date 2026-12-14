// G4-C confirmatory governance (techi-g4c/1) inside Advanced Tools -> Factor discovery: the cumulative N_conf ledger,
// the operator's activation (fresh password + code), the pre-registered claims (draft -> register -> approve with a
// fresh password + code). Nothing here reads span E, runs a look, promotes or reaches a broker.
import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api, researchApi } from "../../api/client";
import type { ConfirmatoryClaim, ConfirmatoryView } from "../../api/types";
import { FIELD, type Ask } from "../reauth";
import { Badge, Button, Card, DataTable, KeyValue, Notice, QueryView } from "../ui";
import { DASH } from "../../lib/format";
import { T, useT } from "../../lib/i18n";

const short = (s?: string) => (s ? `${s.slice(0, 12)}…` : DASH);

export function ConfirmatoryPanel({ ask }: { ask: Ask }) {
  const view = useQuery({ queryKey: ["confirmatory"], queryFn: api.confirmatory });
  return (
    <QueryView query={view}>{(v) => (
      <div className="space-y-4">
        <Notice tone="info" title="Confirmatory research (G4-C)"><T>{v.notice}</T></Notice>
        <ActivationCard v={v} ask={ask} />
        <LedgerCard v={v} />
        <Claims v={v} ask={ask} />
      </div>
    )}</QueryView>
  );
}

function ActivationCard({ v, ask }: { v: ConfirmatoryView; ask: Ask }) {
  const t = useT();
  const a = v.acceptance;
  return (
    <Card title="G4-C activation" subtitle={`${a.rule} · ${short(a.sha256)}`}>
      <KeyValue items={[
        [t("Status"), v.binding_active ? t("active (binding)") : t("inactive (advisory)")],
        [t("Statistical acceptance"), a.evidence],
        [t("DSR threshold / lifetime alpha"), `${a.dsr_threshold} / ${a.lifetime_alpha}`],
        [t("HAC method"), a.hac_method],
        [t("Activated"), v.activation?.activated_at ? `${v.activation.activated_at.slice(0, 16)} · ${v.activation.activated_by ?? DASH}` : DASH],
      ]} />
      <p className="mt-2 text-xs text-ink-3"><T>Activation is the operator's decision: it needs a new password and authenticator code. Its only effect: a confirmed claim makes a version eligible for formal PAPER after every other gate and the operator's approval.</T></p>
      <div className="mt-3 flex flex-wrap gap-2">
        {!v.binding_active && <Button tone="primary" onClick={() => ask({ title: t("Activate G4-C (binding confirmatory decisions)"), confirmLabel: "Activate", fresh: true, run: (r) => researchApi.confirmatoryActivation(r, "activate", "operator activation") })}><T>Activate</T></Button>}
        {v.binding_active && <Button tone="danger" onClick={() => ask({ title: t("Deactivate G4-C"), confirmLabel: "Deactivate", danger: true, run: (r) => researchApi.confirmatoryActivation(r, "deactivate", "operator deactivation") })}><T>Deactivate</T></Button>}
      </div>
    </Card>
  );
}

function LedgerCard({ v }: { v: ConfirmatoryView }) {
  const t = useT();
  const l = v.ledger;
  return (
    <Card title="Confirmatory ledger (N_conf)" subtitle={l.rule}>
      <KeyValue items={[
        [t("N_conf (cumulative, never reset)"), String(l.n_conf)],
        [t("Counted claims"), String(l.claims_counted)],
        [t("Alpha spent / lifetime"), `${l.alpha_spent.toFixed(4)} / ${l.lifetime_alpha}`],
        [t("Burned windows"), String(l.burned_windows.length)],
      ]} />
      {l.families.length > 0 && (
        <DataTable rows={l.families} rowKey={(f) => f.family} dense columns={[
          { key: "k", header: "k", cell: (f) => f.index, align: "right" },
          { key: "f", header: "Family", cell: (f) => <code>{f.family}</code> },
          { key: "a", header: "alpha_k", cell: (f) => f.alpha.toFixed(4), align: "right" },
          { key: "u", header: "Units", cell: (f) => f.units, align: "right" },
        ]} />
      )}
    </Card>
  );
}

function Claims({ v, ask }: { v: ConfirmatoryView; ask: Ask }) {
  const t = useT();
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    let body: Record<string, unknown>;
    try {
      body = JSON.parse(text) as Record<string, unknown>;
    } catch {
      setError(t("Not valid JSON."));
      return;
    }
    setError(null);
    ask({ title: t("Create a confirmatory claim draft (counts nothing yet)"), confirmLabel: "Create draft", run: (r) => researchApi.createConfirmatoryClaim(r, body) });
  };
  const act = (c: ConfirmatoryClaim, action: "register" | "approve" | "cancel") => ask({
    title: action === "approve" ? t("Approve {key}: it counts in N_conf from now and allows its one look", { key: c.key })
      : action === "register" ? t("Register {key}: the pre-registration is sealed", { key: c.key }) : t("Cancel {key}", { key: c.key }),
    confirmLabel: action === "approve" ? "Approve" : action === "register" ? "Register" : "Cancel claim",
    fresh: action === "approve", danger: action === "cancel",
    run: (r) => researchApi.confirmatoryAction(r, c.key, action),
  });
  return (
    <Card title="Confirmatory claims">
      {v.claims.length === 0 ? <p className="text-xs text-ink-3"><T>No confirmatory claim yet.</T></p> : (
        <DataTable rows={v.claims} rowKey={(c) => c.key} dense columns={[
          { key: "k", header: "Claim", cell: (c) => <code>{c.key}</code> },
          { key: "f", header: "Family", cell: (c) => <code>{c.family}</code> },
          { key: "s", header: "Status", cell: (c) => <Badge tone={c.status === "approved" ? "accent" : "neutral"}>{c.status}</Badge> },
          { key: "p", header: "Pre-registration", cell: (c) => <code>{short(c.preregistration_sha256)}</code> },
          { key: "h", header: "Hypothesis", cell: (c) => c.hypothesis, wrap: true },
          { key: "a", header: "", cell: (c) => (
            <div className="flex gap-1">
              {c.status === "draft" && <Button onClick={() => act(c, "register")}><T>Register</T></Button>}
              {c.status === "registered" && <Button tone="primary" onClick={() => act(c, "approve")}><T>Approve</T></Button>}
              {["draft", "registered", "approved"].includes(c.status) && <Button tone="danger" onClick={() => act(c, "cancel")}><T>Cancel</T></Button>}
            </div>
          ) },
        ]} />
      )}
      <form className="mt-3 space-y-2" onSubmit={submit}>
        <label className="block text-xs text-ink-3"><T>Claim body (the prepared, frozen JSON; never edited here)</T>
          <textarea className={`${FIELD} h-28 font-mono text-xs`} value={text} onChange={(e) => setText(e.target.value)} />
        </label>
        {error && <p className="text-xs text-red-500">{error}</p>}
        <Button type="submit" disabled={!text.trim()}><T>Create draft</T></Button>
      </form>
    </Card>
  );
}

// F4 (wave 4): the operator actions inbox. One place for every pending gate, derived on the server
// (GET /operator/actions). Read only: nothing on this page performs an action; each entry links to the page that does,
// where a fresh re-authentication is asked when the entry says so.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api } from "../api/client";
import type { OperatorAction, OperatorActionSeverity, OperatorActionsView } from "../api/types";
import { Badge, Card, EmptyState, Notice, PageHeader, QueryView, Timestamp } from "../components/ui";
import { T, useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";

/** Shared by the navigation badge, the Overview and this page (one request: identical reads are shared). */
export function useOperatorActions() {
  return useQuery({ queryKey: ["operator-actions"], queryFn: api.operatorActions, refetchInterval: 60_000, refetchIntervalInBackground: false });
}

/** Short operator wording per gate; an unknown (new) policy gate shows its id. */
export const GATE_LABEL: Record<string, string> = {
  operator_start: "Start or resume a campaign",
  operator_ai_budget: "New AI budget (Continue Research)",
  dataset_admission: "Register a compatible dataset",
  operator_recovery: "Recovery decision",
  protected_validation: "Protected validation",
  promotion_approval: "Promotion approval",
  trading_activation: "PAPER enrolment",
  native_evidence: "Native evidence (Windows)",
  ea_control: "EA control",
};
const SEVERITY_TONE: Record<OperatorActionSeverity, "bad" | "warn" | "info" | "neutral"> = {
  critical: "bad", warning: "warn", action: "info", info: "neutral", blocked: "neutral",
};
const SEVERITY_LABEL: Record<OperatorActionSeverity, string> = {
  critical: "CRITICAL", warning: "WARNING", action: "ACTION", info: "OPTIONAL", blocked: "BLOCKED",
};
/** An action that blocks progress (the badge counts only these). */
export const blocksProgress = (a: OperatorAction): boolean => a.severity !== "blocked" && a.severity !== "info";

export function gateLabel(gate: string, t: (s: string) => string): string {
  const label = GATE_LABEL[gate];
  return label ? t(label) : gate;
}

export function ActionsPage() {
  const query = useOperatorActions();
  return (
    <>
      <PageHeader title="Operator actions" description="Every step that waits for you, from research campaigns, approvals, PAPER enrolment, native evidence and EA control. Read only: open an entry to act on its own page." />
      <QueryView query={query}>{(data) => <ActionsBody data={data} />}</QueryView>
    </>
  );
}

function ActionsBody({ data }: { data: OperatorActionsView }) {
  const t = useT();
  const st = useServerText();
  const failed = Object.entries(data.sources).filter(([, state]) => state === "error").map(([name]) => name);
  return (
    <div className="space-y-4">
      <Notice tone="info" title={t("Nothing here is executed")}>{st(data.notice, data.notice_msg)}</Notice>
      {failed.length > 0 && (
        <Notice tone="warn" title={t("Some sources could not be read")}>{failed.join(", ")}</Notice>
      )}
      {data.truncated && (
        <Notice tone="warn" title={t("Some lists were cut to their most recent entries")}>{(data.truncated_sources ?? []).join(", ")}</Notice>
      )}
      <div className="flex flex-wrap gap-2" aria-label={t("Gates")}>
        {data.gates.map((g) => (
          <Badge key={g.id} tone={g.count > 0 ? "warn" : "neutral"} title={st(g.description)}>
            {`${gateLabel(g.id, t)}: ${g.count}${g.optional ? ` ${t("(+{n} optional)", { n: g.optional })}` : ""}`}
          </Badge>
        ))}
      </div>
      <Card title="Waiting for you" subtitle={t("{n} open, {optional} optional, {blocked} blocked", { n: data.count, optional: data.optional_count ?? 0, blocked: data.blocked_count })}>
        {data.actions.length === 0
          ? <EmptyState compact title="Nothing waits for you"><T>The research orchestrator continues on its own; new gates appear here.</T></EmptyState>
          : <ul className="divide-y divide-line" data-testid="operator-actions">{data.actions.map((a) => <ActionRow key={a.id} a={a} />)}</ul>}
      </Card>
    </div>
  );
}

function ActionRow({ a }: { a: OperatorAction }) {
  const t = useT();
  const st = useServerText();
  return (
    <li className="flex flex-wrap items-start justify-between gap-3 py-2.5" data-gate={a.gate}>
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={SEVERITY_TONE[a.severity]}>{t(SEVERITY_LABEL[a.severity])}</Badge>
          <span className="text-sm font-medium text-ink [overflow-wrap:anywhere]">{st(a.title, a.title_msg)}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
          <span>{gateLabel(a.gate, t)}</span>
          {a.reauth_required && <Badge tone="accent">{t(a.performed_by === "host_command" ? "Host command" : "Re-authentication required")}</Badge>}
          {!a.reauth_required && a.performed_by === "host_command" && <Badge tone="accent">{t("Host command")}</Badge>}
          {a.since && <Timestamp iso={a.since} />}
        </div>
        {a.detail && <div className="text-xs text-ink-3 [overflow-wrap:anywhere]">{st(a.detail)}</div>}
        {a.blocked && <div className="text-xs text-amber-600 dark:text-amber-400">{st(a.blocked, a.blocked_msg)}</div>}
      </div>
      <Link to={a.link} className="inline-flex min-h-9 shrink-0 items-center rounded-md border border-line px-3 text-xs font-medium text-ink hover:bg-surface-2">
        <T>Open</T>
      </Link>
    </li>
  );
}

// F4 (wave 4): the operator actions inbox. One place for every pending gate, derived on the server
// (GET /operator/actions). Read only: nothing on this page performs an action; each entry links to the page that does,
// where a fresh re-authentication is asked when the entry says so.
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api } from "../api/client";
import type { OperatorAction, OperatorActionSeverity, OperatorActionsView } from "../api/types";
import { Badge, Card, EmptyState, Notice, PageHeader, QueryView, Timestamp } from "../components/ui";
import { KpiTile, TechDetails } from "../components/kit";
import { TagRequired } from "../components/kitV31";
import { ToolTable } from "../components/ToolTable";
import { DASH } from "../lib/format";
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
/** Where the action belongs, from what it is about; the gate itself stands in the opened row. */
const AREA: Record<string, string> = { campaign: "Research", approval_request: "Strategies", strategy_version: "Strategies", ea_portfolio: "EA PAPER" };
const GROUP: Record<OperatorActionSeverity, "urgent" | "required" | "optional" | "blocked"> = { critical: "urgent", warning: "urgent", action: "required", info: "optional", blocked: "blocked" };
const SEVERITY_LABEL: Record<OperatorActionSeverity, string> = {
  critical: "Critical", warning: "Blocks work", action: "Required", info: "Optional", blocked: "Not possible now",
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
  const urgent = data.actions.filter((a) => GROUP[a.severity] === "urgent");
  const order = ["urgent", "required", "optional", "blocked"];
  const rows = [...data.actions].sort((a, b) => order.indexOf(GROUP[a.severity]) - order.indexOf(GROUP[b.severity]));
  const failed = Object.entries(data.sources).filter(([, state]) => state === "error").map(([name]) => name);
  return (
    <div className="space-y-4">
      {failed.length > 0 && (
        <Notice tone="warn" title={t("Some sources could not be read")}>{failed.join(", ")}</Notice>
      )}
      {data.truncated && (
        <Notice tone="warn" title={t("Some lists were cut to their most recent entries")}>{(data.truncated_sources ?? []).join(", ")}</Notice>
      )}
      <div className="grid gap-4 2xl:grid-cols-12">
        <div className="grid grid-cols-2 content-start gap-2 sm:grid-cols-4 2xl:col-span-4">
          <KpiTile label="Blocks work" value={<span className={urgent.length ? "text-amber-400" : undefined}>{urgent.length}</span>} />
          <KpiTile label="Required" value={data.actions.filter((a) => GROUP[a.severity] === "required").length} />
          <KpiTile label="Optional" value={data.optional_count ?? 0} />
          <KpiTile label="Completed · 7 d" value={DASH} />
        </div>
        <Card className="2xl:col-span-8" title="Actions opened and closed, last 7 days">
          <EmptyState compact title="No history yet"><T>The server reports only the actions that are open now; completed ones and their dates are not recorded.</T></EmptyState>
        </Card>
      </div>
      <Card title="All actions" subtitle="grouped by urgency" padded={false}>
        <div data-testid="operator-actions">
          <ToolTable id="operator-actions" rows={rows} rowKey={(a) => a.id} pageSize={8} search={(a) => `${st(a.title, a.title_msg)} ${gateLabel(a.gate, t)} ${a.detail ?? ""}`}
            empty={<EmptyState compact title="Nothing waits for you"><T>The research orchestrator continues on its own; new gates appear here.</T></EmptyState>}
            chips={[
              { id: "open", label: "Open@actions", match: (a) => GROUP[a.severity] !== "blocked" }, { id: "urgent", label: "Blocks work", match: (a) => GROUP[a.severity] === "urgent" },
              { id: "required", label: "Required", match: (a) => GROUP[a.severity] === "required" }, { id: "optional", label: "Optional", match: (a) => GROUP[a.severity] === "optional" },
              ...(data.blocked_count ? [{ id: "blocked", label: "Not possible now", match: (a: OperatorAction) => GROUP[a.severity] === "blocked" }] : []),
            ]}
            expand={(a) => <ActionText a={a} />}
            columns={[
              { key: "group", header: "Group", cell: (a) => <GroupTag a={a} /> },
              { key: "area", header: "Area", cell: (a) => (AREA[a.target.type] ? t(AREA[a.target.type]!) : gateLabel(a.gate, t)) },
              { key: "action", header: "Action", wrap: true, cell: (a) => <span data-gate={a.gate}>{st(a.title, a.title_msg)}</span> },
              { key: "since", header: "Since", cell: (a) => (a.since ? <Timestamp iso={a.since} /> : DASH) },
              { key: "open", header: "", align: "right", cell: (a) => <Link to={a.link} className="inline-flex h-8 items-center rounded-lg border border-field px-3 text-[13px] font-medium text-ink hover:bg-surface-2"><T>Open</T></Link> },
            ]} />
        </div>
      </Card>
      <TechDetails summary="Every decision that only the operator can take">
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2" aria-label={t("Gates")}>
            {data.gates.map((g) => (
              <Badge key={g.id} tone={g.count > 0 ? "warn" : "neutral"} title={st(g.description)}>
                {`${gateLabel(g.id, t)}: ${g.count}${g.optional ? ` ${t("(+{n} optional)", { n: g.optional })}` : ""}`}
              </Badge>
            ))}
          </div>
          <p className="text-xs text-ink-3"><b className="font-medium text-ink-2">{t("Nothing here is executed")}</b> · {st(data.notice, data.notice_msg)}</p>
        </div>
      </TechDetails>
    </div>
  );
}

function GroupTag({ a }: { a: OperatorAction }) {
  const t = useT();
  if (GROUP[a.severity] === "required") return <TagRequired>{t(SEVERITY_LABEL[a.severity])}</TagRequired>;
  return <Badge tone={GROUP[a.severity] === "urgent" ? "warn" : "neutral"}>{t(SEVERITY_LABEL[a.severity])}</Badge>;
}

function ActionText({ a }: { a: OperatorAction }) {
  const t = useT();
  const st = useServerText();
  return (
    <div className="space-y-1 text-[13px]">
      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
        <span>{gateLabel(a.gate, t)}</span>
        {(a.reauth_required || a.performed_by === "host_command") && <span>{t(a.performed_by === "host_command" ? "Host command" : "Re-authentication required")}</span>}
      </div>
      {a.detail && <div className="text-xs text-ink-3 [overflow-wrap:anywhere]">{st(a.detail)}</div>}
      {a.blocked && <div className="text-xs text-amber-400">{st(a.blocked, a.blocked_msg)}</div>}
    </div>
  );
}

// v03.5.1 controlled strategy promotion: the gating chain of one version (GET /factory/promotion/{id}: what is met and
// what is missing, the one-time hold-out status, the locks) and the Approvals panel (GET /factory/approvals). An
// approval is two-step: a REQUEST (lifecycle panel, reason + reauth) and a DECISION here (approve / reject, a reason and
// ALWAYS a fresh password + code). The server re-checks every guard and the evidence hash; nothing here evaluates the
// hold-out (a host command), starts PAPER execution or reaches a broker: DEMO eligibility is a record behind the locks.
import { useState } from "react";
import { managerApi } from "../../api/client";
import { useApprovals, usePromotion } from "../../api/hooks";
import type { ApprovalRequest, PromotionChain, PromotionStepKey, PromotionStepStatus } from "../../api/types";
import { DASH } from "../../lib/format";
import { T, useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import type { Tone } from "../../lib/status";
import { FIELD, useReauth, type Ask } from "../reauth";
import { Badge, Button, cx, EmptyState, ErrorState, Loading, Timestamp } from "../ui";
import { ACTION_LABEL, STATE_LABEL } from "./Manager";
import { short } from "./Research";

const STEP_LABEL: Record<PromotionStepKey, string> = {
  qualification: "Qualification PASS (recorded campaign result)", approval_holdout: "Operator approval: hold-out evaluation",
  holdout: "One-time hold-out (validated, non-synthetic)",
  approval_paper: "Operator approval: Qualified PAPER", qualified_paper_eligible: "Qualified PAPER eligible",
  paper_active: "Qualified PAPER started", paper_requirement: "At least 8 active weeks and 100 closed trades",
  paper_completed: "Qualified PAPER completed", approval_demo: "Operator approval: DEMO eligibility",
  demo_eligible: "DEMO eligible", execution: "Execution",
};
const STEP_STATUS: Record<PromotionStepStatus, { label: string; tone: Tone }> = {
  met: { label: "met", tone: "ok" }, pending: { label: "pending", tone: "warn" }, missing: { label: "missing", tone: "neutral" },
  failed: { label: "failed", tone: "bad" }, blocked: { label: "not counted", tone: "bad" }, locked: { label: "locked", tone: "neutral" },
};
const HOLDOUT_STATUS: Record<PromotionChain["holdout"]["status"], { label: string; tone: Tone }> = {
  unused: { label: "not used", tone: "neutral" }, claimed: { label: "claimed", tone: "warn" },
  validated: { label: "validated", tone: "ok" }, failed: { label: "failed", tone: "bad" }, error: { label: "evaluation error", tone: "bad" },
};
const APPROVAL_STATUS: Record<ApprovalRequest["status"], { label: string; tone: Tone }> = {
  pending: { label: "pending", tone: "warn" }, approved: { label: "approved", tone: "ok" }, rejected: { label: "rejected", tone: "bad" },
};
const HOLDOUT_APPROVAL_LABEL = "Evaluate the one-time hold-out";
/** The label of an approval's action (the two promotion transitions, or OD-P1's hold-out evaluation). */
function actionLabel(action: ApprovalRequest["action"]): string {
  return action === "evaluate_holdout" ? HOLDOUT_APPROVAL_LABEL : ACTION_LABEL[action];
}
const SELF_APPROVAL_LABEL: Record<NonNullable<ApprovalRequest["policy"]["rule"]>, string> = {
  allowed: "allowed (single operator)", forbidden: "forbidden", forbidden_if_multiple_operators: "forbidden once a second operator exists",
};
export const PROMOTION_INVALIDATE = [["factory-manager"], ["factory-manager-version"], ["factory-promotion"], ["factory-approvals"], ["factory-research"]];

// ------------------------------------------------------------------------------------------ the gating chain
export function PromotionChainPanel({ id, ask }: { id: string; ask?: Ask }) {
  const t = useT();
  const st = useServerText();
  const q = usePromotion(id);
  const [reason, setReason] = useState("");
  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />;
  const c = q.data;
  const h = c.holdout;
  return (
    <section className="space-y-2 text-xs" role="region" aria-label={t("Promotion chain")}>
      <h3 className="text-[11px] font-semibold uppercase tracking-wide text-ink-3"><T>Promotion chain</T></h3>
      <ol className="grid gap-1 sm:grid-cols-2 xl:grid-cols-5">
        {c.steps.map((s, i) => (
          <li key={s.key} className={cx("rounded-md border border-line px-2 py-1.5", c.next === s.key && "border-sky-500/60 bg-surface-2")}
            aria-current={c.next === s.key ? "step" : undefined}>
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-ink"><span className="tabular-nums text-ink-3">{i + 1}. </span>{t(STEP_LABEL[s.key])}</span>
              <Badge tone={STEP_STATUS[s.status].tone}>{t(STEP_STATUS[s.status].label)}</Badge>
            </div>
            <p className="mt-0.5 text-ink-3 [overflow-wrap:anywhere]">{st(s.detail, s.detail_msg)}</p>
          </li>
        ))}
      </ol>
      <p className="text-ink-2">
        {c.next ? t("Next missing link: {step}", { step: t(STEP_LABEL[c.next]) }) : t("Every link of the chain is met.")}
      </p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        <dt className="text-ink-3"><T>Hold-out status</T></dt>
        <dd className="flex flex-wrap items-center gap-1.5">
          <Badge tone={HOLDOUT_STATUS[h.status].tone}>{t(HOLDOUT_STATUS[h.status].label)}</Badge>
          {h.synthetic && <Badge tone="warn" title={t("A synthetic hold-out never counts for a promotion")}>{t("synthetic")}</Badge>}
          {h.verdict && <span className="text-ink-3">{t("protocol verdict {verdict}", { verdict: h.verdict })}</span>}
          {h.completed_at ? <span className="text-ink-3"><Timestamp iso={h.completed_at} relative={false} /></span>
            : h.claimed_at ? <span className="text-ink-3"><Timestamp iso={h.claimed_at} relative={false} /></span> : null}
        </dd>
        <dt className="text-ink-3"><T>Sealed dataset</T></dt>
        <dd className="[overflow-wrap:anywhere]">
          {h.dataset ? (
            <span className="font-mono text-[10px] text-ink-2" title={h.dataset.data_sha256}>
              {short(h.dataset.dataset_id)} · {h.dataset.server} · {h.dataset.instrument} {h.dataset.timeframe} · {h.dataset.rows}
            </span>
          ) : <span className="text-ink-3">{DASH}</span>}
        </dd>
        <dt className="text-ink-3"><T>Self-approval</T></dt>
        <dd className="text-ink-2">{t(SELF_APPROVAL_LABEL[c.policy.rule ?? c.policy.self_approval])}</dd>
        {c.decisions && (
          <>
            <dt className="text-ink-3"><T>Decisions in force</T></dt>
            <dd className="text-ink-2">
              {t("hold-out approval: {approval} · timeframes: {timeframes} · hold-out minimum trades: {trades}", {
                approval: t(c.decisions.holdout_needs_approval ? "required" : "not required"),
                timeframes: c.decisions.holdout_timeframes.join(", "), trades: c.decisions.holdout_min_trades })}
            </dd>
          </>
        )}
      </dl>
      {ask && c.steps.some((s) => s.key === "approval_holdout" && s.status === "missing") && c.holdout.status === "unused" && (
        <div className="flex flex-wrap items-center gap-2">
          <input aria-label={t("Reason for the hold-out approval request")} placeholder={t("Reason (required)")} value={reason}
            maxLength={500} onChange={(e) => setReason(e.target.value)} className={cx(FIELD, "mt-0 w-64")} />
          <Button tone="primary" disabled={reason.trim().length < 3}
            title={reason.trim().length < 3 ? t("Give a reason of at least 3 characters") : undefined}
            onClick={() => requestApproval(ask, t, id, short(id), "evaluate_holdout", reason.trim(), () => setReason(""))}>
            {t("Request approval: {action}", { action: t(HOLDOUT_APPROVAL_LABEL) })}
          </Button>
        </div>
      )}
      <p className="text-ink-3">
        <T>The hold-out is evaluated once, by a host command with the operator's authorization; no button here evaluates it. DEMO eligibility is a record: the execution locks stay.</T>
      </p>
    </section>
  );
}

// ------------------------------------------------------------------------------------------ approvals
function ApprovalDetail({ r, reason }: { r: ApprovalRequest; reason: string }) {
  const t = useT();
  return (
    <div className="space-y-1 text-xs">
      <p>{t("{name}: {from} → {to}", { name: `${r.strategy_id ?? short(r.version_id)} v${r.version ?? ""}`, from: t(STATE_LABEL[r.from]), to: t(STATE_LABEL[r.to]) })}</p>
      <p className="font-mono text-[10px] text-ink-3 [overflow-wrap:anywhere]">{t("Evidence sha256: {sha}", { sha: r.evidence_sha256 })}</p>
      <p className="text-ink-3">{t("Reason: {reason}", { reason })}</p>
      <p className="text-ink-3"><T>The server re-checks every guard and refuses if the evidence changed since the request.</T></p>
    </div>
  );
}

export function ApprovalsPanel() {
  const t = useT();
  const [status, setStatus] = useState<"pending" | "decided" | "all">("pending");
  const [reason, setReason] = useState("");
  const list = useApprovals(status);
  const reauth = useReauth(false, PROMOTION_INVALIDATE);
  const decide = (r: ApprovalRequest, decision: "approved" | "rejected") => reauth.ask({
    title: t(decision === "approved" ? "Approve request #{id}" : "Reject request #{id}", { id: r.id }),
    detail: <ApprovalDetail r={r} reason={reason.trim()} />,
    confirmLabel: t(decision === "approved" ? "Approve" : "Reject"), danger: decision === "approved", fresh: true,
    run: (a) => managerApi.decideApproval(r.id, decision, reason.trim(), r.evidence_sha256, a),
    done: () => setReason(""),
  });
  return (
    <div className="space-y-3" role="region" aria-label={t("Approvals")}>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <div role="tablist" aria-label={t("Approval views")} className="flex overflow-hidden rounded-md border border-line">
          {([["pending", "Pending"], ["decided", "Decided"], ["all", "All"]] as const).map(([id, label]) => (
            <button key={id} type="button" role="tab" aria-selected={status === id} onClick={() => setStatus(id)}
              className={cx("px-2.5 py-1 font-medium", status === id ? "bg-surface-2 text-ink" : "text-ink-3 hover:text-ink-2")}>{t(label)}</button>
          ))}
        </div>
        <input aria-label={t("Reason for the decision")} placeholder={t("Reason (required)")} value={reason} maxLength={500}
          onChange={(e) => setReason(e.target.value)} className={cx(FIELD, "mt-0 w-64")} />
        {list.data && (
          <span className="text-ink-3">
            {t("Self-approval: {policy}", { policy: t(SELF_APPROVAL_LABEL[list.data.policy.rule ?? list.data.policy.self_approval]) })}
          </span>
        )}
      </div>
      {list.isPending ? <Loading /> : list.isError ? <ErrorState error={list.error} onRetry={() => void list.refetch()} /> :
        list.data.approvals.length === 0 ? <EmptyState compact title={status === "pending" ? "No pending approval" : "No approval recorded"} /> : (
          <div className="overflow-x-auto rounded-md border border-line">
            <table className="w-full border-collapse text-xs">
              <thead className="text-left text-ink-3"><tr>
                {["Request", "Version", "Transition", "Requested", "Reason", "Evidence", "Status"].map((h) => (
                  <th key={h} scope="col" className="border-b border-line bg-surface px-2 py-1.5 font-medium">{t(h)}</th>
                ))}
                <th scope="col" className="border-b border-line bg-surface px-2 py-1.5 text-right font-medium">{t("Actions")}</th>
              </tr></thead>
              <tbody className="divide-y divide-line">
                {list.data.approvals.map((r) => (
                  <tr key={r.id} className="align-top hover:bg-surface-2">
                    <td className="px-2 py-1 tabular-nums">#{r.id}</td>
                    <td className="whitespace-nowrap px-2 py-1 text-ink">{r.strategy_id ?? short(r.version_id)} v{r.version ?? ""}</td>
                    <td className="px-2 py-1">
                      <div>{t(actionLabel(r.action))}</div>
                      <div className="text-ink-3">{t(STATE_LABEL[r.from])} → {t(STATE_LABEL[r.to])}</div>
                    </td>
                    <td className="whitespace-nowrap px-2 py-1 text-ink-3"><Timestamp iso={r.requested_at} relative={false} /></td>
                    <td className="px-2 py-1 text-ink-2 [overflow-wrap:anywhere]">{r.reason}</td>
                    <td className="px-2 py-1 font-mono text-[10px] text-ink-3" title={r.evidence_sha256}>
                      {short(r.evidence_sha256)}{r.policy.synthetic_seam && <> <Badge tone="warn">{t("synthetic")}</Badge></>}
                    </td>
                    <td className="px-2 py-1">
                      <Badge tone={APPROVAL_STATUS[r.status].tone}>{t(APPROVAL_STATUS[r.status].label)}</Badge>
                      {r.decision && (
                        <div className="mt-0.5 text-ink-3">
                          <Timestamp iso={r.decision.decided_at} relative={false} />
                          {r.decision.self_approval && <span> · {t("self-approved")}</span>}
                          <div className="[overflow-wrap:anywhere]">{r.decision.reason}</div>
                        </div>
                      )}
                    </td>
                    <td className="whitespace-nowrap px-2 py-1 text-right">
                      {r.status === "pending" ? (
                        <span className="inline-flex gap-1">
                          <Button tone="primary" disabled={reason.trim().length < 3} onClick={() => decide(r, "approved")}
                            title={reason.trim().length < 3 ? t("Give a reason of at least 3 characters") : undefined}><T>Approve</T></Button>
                          <Button disabled={reason.trim().length < 3} onClick={() => decide(r, "rejected")}
                            title={reason.trim().length < 3 ? t("Give a reason of at least 3 characters") : undefined}><T>Reject</T></Button>
                        </span>
                      ) : <span className="text-ink-3">{DASH}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      <p className="text-xs text-ink-3">
        <T>Approvals are append-only and audited: a decision is never edited or deleted. Approving records the lifecycle transition only if every guard still passes.</T>
      </p>
      {reauth.dialog}
    </div>
  );
}

/** The "Request approval" control of a promotion transition (lifecycle panel). */
export function requestApproval(ask: Ask, t: (text: string, vars?: Record<string, string | number>) => string, id: string, name: string,
  action: ApprovalRequest["action"], reason: string, done: () => void) {
  ask({
    title: t("Request approval: {action} ({name})", { action: t(actionLabel(action)), name }),
    detail: (
      <div className="space-y-1 text-xs">
        <p>{t("Reason: {reason}", { reason })}</p>
        <p className="text-ink-3"><T>The request records the evidence it rests on; a decision (approve or reject) follows in Approvals.</T></p>
      </div>
    ),
    confirmLabel: t("Request approval"), danger: true,
    run: (r) => managerApi.requestApproval(id, action, reason, r),
    done,
  });
}

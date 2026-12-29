// What the assistant prepared for the operator. A task is a record with exact parameters and their hash. What runs, registers or tests is approved here with a
// new password and code; what only begins a draft or accepts an idea is confirmed; what has its own process is decided on its own page.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { assistantApi } from "../../api/client";
import { useAssistantTask } from "../../api/hooks";
import type { AssistantOutcome, AssistantState, AssistantTask, AssistantTaskAction } from "../../api/types";
import { T, useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import { Icon } from "../icons";
import { errorText, FIELD, useReauth } from "../reauth";
import { Badge, Button, cx, Modal, Timestamp } from "../ui";
import { ByAi, CardDetails, Exactly, useTitle, written } from "./card";
import { CATEGORY, inside, OUTCOME, PRIORITY, refusal, TASK_KIND, TASK_REASON, taskBadge, withReason } from "./text";

const CHANGED = [["assistant", "tasks"], ["assistant", "state"], ["assistant", "conversation"], ["research-campaigns"], ["research-campaign"], ["operator-actions"]];

/** What a card can do. One object for the chat, the task list and the recommendations: there is one way to decide. */
export interface Desk {
  approve: (task: AssistantTask) => void; act: (task: AssistantTask, action: Exclude<AssistantTaskAction, "approve">) => void;
  busy: string | null; failed: { id: string; error: unknown } | null; dialog: ReactNode;
  quotas: AssistantState["quotas"];
  /** the next message is about this task */
  discuss: (task: AssistantTask) => void;
  /** show a recommendation or a review in its section */
  open: (id: string) => void;
  /** a link to a page was followed: a drawer that covers the page makes room for it */
  leave: () => void;
}
type Asked = { task: AssistantTask; how: "stop" | "reject" | "record_outcome" };

export function useTaskActions(): Pick<Desk, "approve" | "act" | "busy" | "failed" | "dialog"> {
  const t = useT();
  const client = useQueryClient();
  const reauth = useReauth(false); // never the window of an earlier confirmation
  const [asked, setAsked] = useState<Asked | null>(null);
  // also after a failure: the answer may be lost after the decision was kept, and the card must not offer it again
  const changed = (id: string) => { for (const queryKey of [...CHANGED, ["assistant", "task", id]]) void client.invalidateQueries({ queryKey }); };
  const write = useMutation({
    mutationFn: ({ run }: { id: string; run: () => Promise<unknown> }) => run(),
    onSettled: (_, __, { id }) => changed(id),
  });
  const now = (task: AssistantTask, run: () => Promise<unknown>) => { setAsked(null); write.mutate({ id: task.id, run }); };
  return {
    approve: (task) => reauth.ask({
      title: "Approve this task?", confirmLabel: "Approve", fresh: true, detail: <ToApprove task={task} />,
      run: (credentials) => withReason(assistantApi.approveTask(task.id, task.params_sha256, credentials), t).finally(() => changed(task.id)),
    }),
    act: (task, action) => {
      if (action === "confirm") now(task, () => assistantApi.confirmTask(task.id, task.params_sha256));
      else if (action === "withdraw") now(task, () => assistantApi.withdrawTask(task.id, false));
      else if (action === "archive") now(task, () => assistantApi.archiveTask(task.id));
      else if (action === "reject" && task.kind !== "recommendation") now(task, () => assistantApi.rejectTask(task.id, null));
      else { write.reset(); setAsked({ task, how: action }); }
    },
    busy: write.isPending ? write.variables.id : null,
    failed: write.error ? { id: write.variables.id, error: write.error } : null,
    dialog: <>{reauth.dialog}{asked && <AskDialog asked={asked} onClose={() => setAsked(null)}
      onStop={() => now(asked.task, () => assistantApi.withdrawTask(asked.task.id, true))} onReject={(reason) => now(asked.task, () => assistantApi.rejectTask(asked.task.id, reason))}
      onOutcome={(outcome, note) => now(asked.task, () => assistantApi.recordOutcome(asked.task.id, outcome, note))} />}</>,
  };
}

/** What cannot be taken back, or needs a word of the operator, is asked once. The focus goes to the harmless choice and returns afterwards. */
function AskDialog({ asked: { task, how }, onClose, onStop, onReject, onOutcome }: { asked: Asked; onClose: () => void; onStop: () => void; onReject: (reason: string | null) => void; onOutcome: (outcome: AssistantOutcome, note: string | null) => void }) {
  const t = useT();
  const title = useTitle();
  const box = useRef<HTMLFormElement>(null);
  const [note, setNote] = useState("");
  const [outcome, setOutcome] = useState<AssistantOutcome | null>(null);
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    box.current?.querySelector<HTMLElement>("input, textarea, button")?.focus();
    return () => before?.focus?.();
  }, []);
  const words = note.trim() || null;
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (how === "stop") onStop(); else if (how === "reject") onReject(words); else if (outcome) onOutcome(outcome, words);
  };
  const draft = task.kind === "research_brief";
  return (
    <div onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
      <Modal title={how === "stop" ? (draft ? "Stop writing this draft?" : "Stop this campaign for good?") : how === "reject" ? "Reject this recommendation?" : "How did it end?"} onClose={onClose} labelledBy="assistant-ask-title">
        <form ref={box} onSubmit={submit} className="space-y-3 text-sm">
          <p className="font-medium text-ink [overflow-wrap:anywhere]">{title(task)}</p>
          {how === "stop" && <p className="text-ink-2">{t(draft ? "The research session ends now. A draft that was already stored is kept; otherwise none is written. The brief can be prepared again." : "A stopped campaign cannot be resumed. Its queued runs are withdrawn; what was already tested stays counted. No order and no PAPER change is involved.")}</p>}
          {how === "record_outcome" && (
            <fieldset className="space-y-1.5"><legend className="mb-1 text-xs text-ink-3">{t("The result is kept with the recommendation and is used for later ones.")}</legend>
              {(Object.keys(OUTCOME) as AssistantOutcome[]).map((value) => <label key={value} className="flex items-center gap-2 text-ink max-sm:min-h-11"><input type="radio" name="outcome" checked={outcome === value} onChange={() => setOutcome(value)} className="accent-(--action)" />{t(OUTCOME[value].label)}</label>)}
            </fieldset>
          )}
          {how !== "stop" && <label className="block text-xs text-ink-3">{t(how === "reject" ? "Reason (optional)" : "Note (optional)")}<textarea rows={3} maxLength={how === "reject" ? 200 : 600} value={note} onChange={(e) => setNote(e.target.value)} className={FIELD} /></label>}
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>{how === "stop" ? "Let it run" : "Cancel"}</Button>
            <Button type="submit" tone="primary" disabled={how === "record_outcome" && outcome === null}>{how === "stop" ? (draft ? "Stop the session" : "Stop it for good") : how === "reject" ? "Reject" : "Record"}</Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

const AFTER: Partial<Record<AssistantTask["kind"], string>> = {
  register_and_test: "The strategy is registered and tested on historical data. The registration and every counted trial stay for good.",
  backtest: "The test runs on historical data. Every counted trial stays for good.", strategy_registration: "The version is registered for good. No test is started.",
  campaign_action: "Only this campaign is changed.", job_cancel: "Queued runs are withdrawn.",
};
/** The whole card again beside the password: this and nothing else is approved. */
function ToApprove({ task }: { task: AssistantTask }) {
  const t = useT();
  const title = useTitle();
  return (
    <div className="space-y-2">
      <p className="font-medium text-ink [overflow-wrap:anywhere]">{t(TASK_KIND[task.kind] ?? task.kind)}: {title(task)}</p>
      {AFTER[task.kind] && <p className="text-[13px]">{t(AFTER[task.kind]!)} {t("No order, no PAPER change.")}</p>}
      <CardDetails task={task} />
      <Exactly task={task} open={!task.card} />
      <p className="text-xs text-ink-3">{t("You approve exactly these parameters. The server refuses the approval if they changed.")}</p>
    </div>
  );
}

function Progress({ of }: { of: NonNullable<AssistantTask["progress"]> }) {
  const t = useT();
  const share = of.total > 0 ? Math.min(100, Math.round((of.done / of.total) * 100)) : 0;
  return (
    <div className="mt-2 text-xs text-ink-2">
      <p className="num">{t("{done} of {total} runs finished", { done: of.done, total: of.total })}{of.failed > 0 && <span className="text-amber-300"> · {t("{n} failed", { n: of.failed })}</span>}{of.paused && <span className="text-amber-300"> · {t("Paused")}</span>}</p>
      <div role="progressbar" aria-label={t("Progress")} aria-valuemin={0} aria-valuemax={of.total} aria-valuenow={of.done} className="mt-1 h-1.5 overflow-hidden rounded-full bg-surface"><div className="h-full rounded-full bg-ink-3" style={{ width: `${share}%` }} /></div>
    </div>
  );
}

const GO = "inline-flex min-h-8 items-center justify-center rounded-lg px-3 text-[13px] font-medium max-sm:min-h-11";
const LINK: Partial<Record<AssistantTask["kind"], string>> = { paper_candidate: "Open the strategy page", configuration_change: "Open the page of the decision" };

/** ``short``: the details stay closed (a list of tasks). */
export function TaskCard({ task, desk, short = false }: { task: AssistantTask; desk: Desk; short?: boolean }) {
  const t = useT();
  const title = useTitle();
  const st = useServerText();
  if (task.kind === "recommendation" || task.kind === "session_review") return <NoteCard task={task} desk={desk} />;
  const can = (action: AssistantTaskAction) => task.actions.includes(action);
  const decide = can("approve");
  const waits = task.state === "awaiting_approval" || task.state === "proposal";
  const brief = task.kind === "research_brief" && can("confirm");
  const badge = taskBadge(task);
  const link = inside(task.link);
  const busy = desk.busy === task.id;
  const elsewhere = waits && task.kind in LINK;
  const running = task.state === "running" || Boolean(task.progress?.paused);
  const expires = waits && task.expires_at && <span className="text-xs">{t("Expires")} <Timestamp iso={task.expires_at} /></span>;
  const reason = task.reason && task.reason !== "paused" ? t(TASK_REASON[task.reason] ?? task.reason) : null;
  const { drafts } = desk.quotas;
  return (
    <section aria-label={t("Task: {title}", { title: title(task) })} data-testid={`task-${task.id}`} data-decide={decide || undefined}
      className={cx("overflow-hidden rounded-lg", decide ? "border-2 border-amber-500" : "border border-line bg-surface-2/60")}>
      {decide && <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 bg-amber-500/15 px-3 py-2 text-[13px] font-medium text-amber-300"><Icon name="lock" /><span className="mr-auto">{t("Your approval is needed")}</span>{expires}</p>}
      <div className="p-3">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <h4 className="text-sm font-semibold text-ink [overflow-wrap:anywhere]">{title(task)}{written(task, "title") && <> <ByAi /></>}</h4>
            <p className="mt-0.5 text-xs text-ink-3">{t(TASK_KIND[task.kind] ?? task.kind)}
              {!decide && <> · {task.decided_at ? <>{t("Decided")} <Timestamp iso={task.decided_at} /></> : expires || <>{t("Prepared")} <Timestamp iso={task.created_at} /></>}</>}</p>
          </div>
          {!decide && <span data-testid="task-state"><Badge tone={badge.tone}>{badge.label}</Badge></span>}
        </div>
        {task.summary && <p className="mt-1.5 whitespace-pre-wrap text-[13px] text-ink-2 [overflow-wrap:anywhere]">{written(task, "summary") ? <>{task.summary} <ByAi /></> : st(task.summary)}</p>}
        {reason && <p className="mt-1.5 text-[13px] text-amber-300">{reason}</p>}
        {task.progress && <Progress of={task.progress} />}
        {short || !waits && task.state !== "draft" ? (task.card || Object.keys(task.params).length > 0) && <details open={brief || undefined} className="mt-1 text-xs"><summary className="cursor-pointer py-1 text-ink-2 max-sm:py-3">{t("Details")}</summary><CardDetails task={task} /><Exactly task={task} open={!task.card} /></details>
          : <><CardDetails task={task} /><Exactly task={task} open={!task.card} /></>}
        {brief && (
          <div className="mt-2.5 rounded-lg bg-surface px-3 py-2 text-[13px] text-ink-2" data-testid="brief-what">
            <p className="font-medium text-ink">{t("What happens when you confirm")}</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              <li>{t("A separate research session writes one draft. It sees development evidence only, and nothing of this chat.")}</li>
              <li>{t("It uses one of your drafts: {used} of {limit} used in 24 hours.", { used: drafts.used, limit: drafts.limit })}</li>
              <li>{t("Nothing is registered or tested. The chat waits until the session ends.")}</li>
            </ul>
          </div>
        )}
        {decide && <p className="mt-2 text-xs text-ink-3">{t("Approve asks for password + code, every time. If a parameter changes, this approval is no longer valid.")}</p>}
        {elsewhere && <p className="mt-2 flex items-start gap-2 rounded-lg bg-surface px-3 py-2 text-[13px] text-ink-2"><Icon name="lock" className="mt-0.5 shrink-0" />{t("The assistant cannot carry this out. It is decided on its own page, with the checks that exist there.")}</p>}
        <div className="mt-3 flex flex-wrap gap-2 max-sm:*:flex-1">
          {decide && <Button tone="primary" disabled={busy} onClick={() => desk.approve(task)}><T>Approve</T></Button>}
          {can("confirm") && <Button tone="primary" disabled={busy} onClick={() => desk.act(task, "confirm")}>{brief ? "Confirm: write one draft" : "Confirm"}</Button>}
          {elsewhere && link && <Link to={link} onClick={desk.leave} className={cx(GO, "bg-action text-on-action hover:bg-action-hover")}>{t(LINK[task.kind]!)}</Link>}
          {can("reject") ? <Button disabled={busy} onClick={() => desk.act(task, "reject")}><T>Reject</T></Button> : can("withdraw") && <Button disabled={busy} onClick={() => desk.act(task, "withdraw")}><T>Withdraw</T></Button>}
          {can("stop") && <Button disabled={busy} onClick={() => desk.act(task, "stop")}><T>Stop the task</T></Button>}
          {!elsewhere && link && <Link to={link} onClick={desk.leave} className={cx(GO, "border border-field bg-surface-2 text-ink hover:border-ink-3")}>{t(LINK[task.kind] ?? (task.kind === "research_brief" ? "Open the draft" : running ? "Follow it on its page" : "Open the result"))}</Link>}
          <Button disabled={busy} onClick={() => desk.discuss(task)}><T>Discuss</T></Button>
          {can("archive") && <Button disabled={busy} onClick={() => desk.act(task, "archive")}><T>Archive</T></Button>}
        </div>
        {task.related.recommendation_id && <button type="button" onClick={() => desk.open(task.related.recommendation_id!)} className="mt-2 text-xs text-ink underline decoration-field underline-offset-2 hover:decoration-ink">{t("It comes from a recommendation")}</button>}
        <Failed task={task} desk={desk} />
      </div>
    </section>
  );
}

export function Failed({ task, desk }: { task: AssistantTask; desk: Desk }) {
  const t = useT();
  const st = useServerText();
  if (desk.failed?.id !== task.id) return null;
  return <p role="alert" className="mt-2 text-xs text-rose-500">{refusal(desk.failed.error, t) ?? errorText(desk.failed.error, t, st)}</p>;
}

/** A recommendation or a review in the chat: its name and the way to it. It is read and decided in its section. */
function NoteCard({ task, desk }: { task: AssistantTask; desk: Desk }) {
  const t = useT();
  const title = useTitle();
  const r = task.recommendation;
  const badge = taskBadge(task);
  return (
    <section aria-label={t("Task: {title}", { title: title(task) })} data-testid={`task-${task.id}`} className="flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg border border-line bg-surface-2/60 p-3">
      <div className="min-w-0 flex-1 basis-52">
        <h4 className="text-sm font-semibold text-ink [overflow-wrap:anywhere]">{title(task)}</h4>
        <p className="mt-0.5 text-xs text-ink-3">{[t(TASK_KIND[task.kind]), r && t(CATEGORY[r.category] ?? r.category), r && t(PRIORITY[r.priority]?.label ?? r.priority), t(badge.label)].filter(Boolean).join(" · ")}</p>
        {r?.uncertainty === "insufficient_evidence" && <p className="mt-0.5 text-xs font-medium text-amber-300">{t("Not enough evidence")}</p>}
      </div>
      <Button onClick={() => desk.open(task.id)}>{r ? "Open the recommendation" : "Open the review"}</Button>
    </section>
  );
}

/** A task named by its id: from the lists that are there (undefined: still loading), else read once. */
export function TaskById({ id, list, desk, short }: { id: string; list: AssistantTask[] | undefined; desk: Desk; short?: boolean }) {
  const t = useT();
  const known = list?.find((task) => task.id === id);
  const one = useAssistantTask(id, list !== undefined && known === undefined);
  const task = known ?? one.data;
  if (task) return <TaskCard task={task} desk={desk} short={short} />;
  return one.isError ? <p className="text-xs text-ink-3">{t("A task of this message cannot be shown.")}</p> : null;
}

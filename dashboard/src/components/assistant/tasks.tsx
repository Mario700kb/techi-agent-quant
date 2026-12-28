// What the assistant prepared for the operator. A task is a record with exact parameters and their hash; it is decided here with a new password and
// code, or, when the assistant may only prepare it, on the page where the existing approval lives.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { assistantApi } from "../../api/client";
import type { AssistantTask } from "../../api/types";
import { T, useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import { Icon } from "../icons";
import { errorText, useReauth } from "../reauth";
import { Badge, Button, cx, Timestamp } from "../ui";
import { inside, refusal, TASK_KIND, TASK_STATUS, withReason } from "./text";

const CHANGED = [["assistant", "tasks"], ["assistant", "state"], ["assistant", "conversation"], ["research-campaigns"], ["operator-actions"]];
/** The parameters the assistant worded itself; the title and the summary of a task are the server's. */
const WORDED = new Set(["name", "note", "proposal"]);

export interface TaskActions { approve: (task: AssistantTask) => void; reject: (task: AssistantTask) => void; withdraw: (task: AssistantTask) => void; busy: string | null; failed: { id: string; error: unknown } | null; dialog: ReactNode }

export function useTaskActions(): TaskActions {
  const t = useT();
  const client = useQueryClient();
  const reauth = useReauth(false, CHANGED); // never the window of an earlier confirmation
  const write = useMutation({
    mutationFn: ({ task, how }: { task: AssistantTask; how: "reject" | "withdraw" }) => (how === "reject" ? assistantApi.rejectTask(task.id) : assistantApi.withdrawTask(task.id)),
    onSettled: () => { for (const queryKey of CHANGED) void client.invalidateQueries({ queryKey }); },
  });
  return {
    approve: (task) => reauth.ask({
      title: "Approve this task?", confirmLabel: "Approve", fresh: true,
      detail: <Exactly task={task} />,
      run: (credentials) => withReason(assistantApi.approveTask(task.id, task.params_sha256, credentials), t),
    }),
    reject: (task) => write.mutate({ task, how: "reject" }),
    withdraw: (task) => write.mutate({ task, how: "withdraw" }),
    busy: write.isPending ? write.variables.task.id : null,
    failed: write.error ? { id: write.variables.task.id, error: write.error } : null,
    dialog: reauth.dialog,
  };
}

/** The parameters as they are recorded, and their hash: this and nothing else is approved. */
function Exactly({ task }: { task: AssistantTask }) {
  const t = useT();
  return (
    <div className="space-y-2">
      <p className="font-medium text-ink">{t(TASK_KIND[task.kind] ?? task.kind)}: {task.title}</p>
      <Json task={task} />
      <p className="font-mono text-[11px] text-ink-3 [overflow-wrap:anywhere]">{`sha256 ${task.params_sha256}`}</p>
      <p className="text-xs text-ink-3">{t("You approve exactly these parameters. The server refuses the approval if they changed.")}</p>
    </div>
  );
}

function Json({ task }: { task: AssistantTask }) {
  const t = useT();
  return <pre aria-label={t("Exact parameters")} className="max-h-64 overflow-auto rounded-lg border border-line bg-canvas p-3 font-mono text-[12px] leading-5 text-ink" tabIndex={0}>{JSON.stringify(task.params, null, 2)}</pre>;
}

export function Row({ label, children }: { label: ReactNode; children: ReactNode }) {
  return <div className="grid grid-cols-[minmax(6.5rem,9rem)_minmax(0,1fr)] gap-x-3 border-t border-line py-1.5 first:border-t-0"><dt className="text-ink-3 [overflow-wrap:anywhere]">{label}</dt><dd className="min-w-0 text-ink [overflow-wrap:anywhere]">{children}</dd></div>;
}

/** The plain values under the names of the record, the assistant's own words marked as such; what is nested stands complete in the fold below. */
function Params({ task, open }: { task: AssistantTask; open: boolean }) {
  const t = useT();
  const entries = Object.entries(task.params).filter(([, value]) => value !== null);
  const plain = entries.filter(([, value]) => typeof value !== "object");
  return (
    <>
      <dl className="mt-2 text-[13px]">
        {plain.map(([name, value]) => (
          <Row key={name} label={<><span className="font-mono text-xs">{name}</span>{WORDED.has(name) && <span className="block text-xs text-amber-300">{t("Assistant's text")}</span>}</>}><span className="whitespace-pre-wrap">{String(value)}</span></Row>
        ))}
        <Row label={t("Parameters SHA-256")}><span className="font-mono text-[11px] text-ink-2">{task.params_sha256}</span></Row>
      </dl>
      <details open={open && plain.length < entries.length} className="text-xs">
        <summary className="cursor-pointer py-1 text-ink-2 max-sm:py-3">{t("Exact parameters")}</summary>
        <Json task={task} />
      </details>
    </>
  );
}

const GO = "inline-flex min-h-8 items-center justify-center rounded-lg px-3 text-[13px] font-medium max-sm:min-h-11";

/** ``short``: the parameters stay closed (a list of tasks). */
export function TaskCard({ task, actions, onLeave, short = false }: { task: AssistantTask; actions: TaskActions; onLeave: () => void; short?: boolean }) {
  const t = useT();
  const st = useServerText();
  const late = task.status === "awaiting_approval" && task.expires_at !== null && Date.parse(task.expires_at) <= Date.now();
  const waits = task.status === "awaiting_approval" && !late;
  const decide = waits && task.executable; // decided here; everything else that waits is decided on its own page
  const status = TASK_STATUS[late ? "expired" : task.status];
  const next = inside(task.next_step);
  const link = inside(task.result?.link);
  const busy = actions.busy === task.id;
  const expires = task.expires_at && <span className="text-xs">{t("Expires")} <Timestamp iso={task.expires_at} /></span>;
  return (
    <section aria-label={t("Task: {title}", { title: task.title })} data-testid={`task-${task.id}`} data-decide={decide || undefined}
      className={cx("overflow-hidden rounded-lg", decide ? "border-2 border-amber-500" : "border border-line bg-surface-2/60")}>
      {decide && <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 bg-amber-500/15 px-3 py-2 text-[13px] font-medium text-amber-300"><Icon name="lock" /><span className="mr-auto">{t("Your approval is needed")}</span>{expires}</p>}
      <div className="p-3">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <h4 className="text-sm font-semibold text-ink [overflow-wrap:anywhere]">{st(task.title)}</h4>
            <p className="mt-0.5 text-xs text-ink-3">{t(TASK_KIND[task.kind] ?? task.kind)}
              {!decide && <> · {task.decided_at ? <>{t("Decided")} <Timestamp iso={task.decided_at} /></> : waits && expires ? expires : <>{t("Prepared")} <Timestamp iso={task.created_at} /></>}</>}</p>
          </div>
          {!decide && <Badge tone={status?.tone ?? "neutral"}>{waits ? "Prepared only" : status?.label ?? task.status}</Badge>}
        </div>
        {task.summary && <p className="mt-1.5 whitespace-pre-wrap text-[13px] text-ink-2 [overflow-wrap:anywhere]">{st(task.summary)}</p>}
        {task.result?.text && <p className="mt-1.5 text-[13px] text-ink-2 [overflow-wrap:anywhere]">{st(task.result.text)}</p>}
        {waits && !short ? <Params task={task} open={decide} /> : <details className="mt-1 text-xs"><summary className="cursor-pointer py-1 text-ink-2 max-sm:py-3">{t("Parameters")}</summary><Params task={task} open={false} /></details>}
        {decide && <p className="mt-2 text-xs text-ink-3">{t("Approve asks for password + code, every time. If a parameter changes, this approval is no longer valid.")}</p>}
        {waits && !task.executable && <p className="mt-2 flex items-start gap-2 rounded-lg bg-surface px-3 py-2 text-[13px] text-ink-2"><Icon name="lock" className="mt-0.5 shrink-0" />{t("The assistant cannot carry this out. It is decided on its own page, with the checks that exist there.")}</p>}
        <div className="mt-3 flex flex-wrap gap-2 empty:hidden max-sm:*:flex-1">
          {decide && <Button tone="primary" disabled={busy} onClick={() => actions.approve(task)}><T>Approve</T></Button>}
          {waits && !task.executable && next && <Link to={next} onClick={onLeave} className={cx(GO, "bg-action text-on-action hover:bg-action-hover")}>{t("Open the page of the decision")}</Link>}
          {waits && <Button disabled={busy} onClick={() => actions.reject(task)}><T>Reject</T></Button>}
          {task.status === "running" && <Button disabled={busy} onClick={() => actions.withdraw(task)}><T>Stop the task</T></Button>}
          {link && <Link to={link} onClick={onLeave} className={cx(GO, "border border-field bg-surface-2 text-ink hover:border-ink-3")}>{t("Open the result")}</Link>}
        </div>
        {task.status === "running" && <p className="mt-2 text-xs text-ink-3">{t("Stopping withdraws the queued jobs. No order and no PAPER change is involved.")}</p>}
        {actions.failed?.id === task.id && <p role="alert" className="mt-2 text-xs text-rose-500">{refusal(actions.failed.error, t) ?? errorText(actions.failed.error, t, st)}</p>}
      </div>
    </section>
  );
}

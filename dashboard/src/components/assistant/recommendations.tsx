// What the assistant proposes by itself, and what a review of a session found. Both are tasks of the same list (group=recommendations), read only while
// this section is open. An expected effect is an expectation and is called one; without enough evidence that is the first thing said.
import { useMemo, useState, type ReactNode } from "react";
import { useAssistantRecommendations, useAssistantTask, useOlderAssistantTasks } from "../../api/hooks";
import type { AssistantIntent, AssistantRecommendation, AssistantReview, AssistantTask } from "../../api/types";
import { T, useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import { Icon } from "../icons";
import { Badge, Button, cx, EmptyState, ErrorState, Loading, Timestamp } from "../ui";
import { ByAi, Row, Studies, useTitle } from "./card";
import { Examined } from "./examined";
import { Failed, TaskById, type Desk } from "./tasks";
import { CATEGORY, CERTAINTY, EFFORT, OUTCOME, PRIORITY, SOURCE_KIND, taskBadge, UNCERTAINTY } from "./text";

export interface Say { text: string; intent?: AssistantIntent; session?: string; about?: string }

const STATES = { current: "Open@notes", proposal: "Waits for you", accepted: "Accepted", ended: "With a result", rejected: "Rejected", archived: "Archived", all: "All states" } as const;
type StateFilter = keyof typeof STATES;
const matches = (task: AssistantTask, state: StateFilter): boolean => {
  if (state === "all") return true;
  if (state === "current") return !["rejected", "archived", "expired"].includes(task.state);
  if (state === "ended") return Boolean(task.recommendation?.result);
  return task.state === state;
};
const LEVELS = ["high", "medium", "low"];
const SELECT = "h-8 min-w-0 rounded-lg border border-field bg-surface-2 px-2 text-[13px] text-ink max-sm:h-11";

export function Recommendations({ desk, note, onNote, onSay, cannot, wide, work }: {
  desk: Desk; note: string | null; onNote: (id: string | null) => void; onSay: (message: Say) => void;
  /** why no message can be sent now; null: one can */
  cannot: string | null;
  /** room for the list beside what is open */
  wide: boolean; work: AssistantTask[] | undefined;
}) {
  const t = useT();
  const title = useTitle();
  const query = useAssistantRecommendations();
  const older = useOlderAssistantTasks("recommendations", query.data);
  const [category, setCategory] = useState("");
  const [priority, setPriority] = useState("");
  const [state, setState] = useState<StateFilter>("current");
  const [session, setSession] = useState("");
  const all = useMemo(() => [...(query.data?.tasks ?? []), ...older.tasks], [query.data, older.tasks]);
  const missing = useAssistantTask(note ?? "", note !== null && query.data !== undefined && !all.some((x) => x.id === note));
  const open = note === null ? undefined : all.find((x) => x.id === note) ?? missing.data;
  const ideas = all.filter((x) => x.recommendation && matches(x, state) && (!category || x.recommendation.category === category) && (!priority || x.recommendation.priority === priority))
    .sort((a, b) => LEVELS.indexOf(a.recommendation!.priority) - LEVELS.indexOf(b.recommendation!.priority) || b.created_at.localeCompare(a.created_at));
  const reviews = category || priority ? [] : all.filter((x) => x.kind === "session_review" && state !== "ended" && matches(x, state));
  const anyIdea = all.some((x) => x.recommendation && matches(x, "current"));
  const pick = (label: string, value: string, set: (value: string) => void, options: Array<readonly [string, string]>) => (
    <select aria-label={t(label)} value={value} onChange={(e) => set(e.target.value)} className={cx(SELECT, "flex-1 basis-28")}>{options.map(([key, name]) => <option key={key} value={key}>{t(name)}</option>)}</select>
  );
  const line = (task: AssistantTask, below: ReactNode) => (
    <li key={task.id}><button type="button" aria-current={task.id === note || undefined} data-testid={`note-${task.id}`} onClick={() => onNote(task.id)}
      className={cx("w-full rounded-lg border p-3 text-left", task.id === note ? "border-ink-3 bg-surface-2" : "border-line bg-surface-2/60 hover:border-field")}>{below}</button></li>
  );

  const list = (
    <div className="space-y-4">
      <section aria-label={t("Ask the assistant")} className="space-y-2 rounded-lg border border-line p-3">
        <div className="flex flex-wrap items-center gap-2 max-sm:*:flex-1">
          <Button tone="primary" disabled={cannot !== null} onClick={() => onSay({ text: t("Look for improvements of the whole system."), intent: "recommendations" })}><T>Look for improvements</T></Button>
          <span className="text-xs text-ink-3 max-sm:basis-full">{t("It proposes only what evidence supports.")}</span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button disabled={cannot !== null} onClick={() => onSay({ text: session ? t("Review the trading session of {date}.", { date: session }) : t("Review the latest trading session."), intent: "session_review", ...(session ? { session } : {}) })}><T>Review the session</T></Button>
          <label className="flex items-center gap-2 text-xs text-ink-3">{t(session ? "of" : "the latest, or of")}<input type="date" aria-label={t("Date of the session")} value={session} max={new Date().toISOString().slice(0, 10)} onChange={(e) => setSession(e.target.value)} className={cx(SELECT, "dark:scheme-dark")} /></label>
        </div>
        {cannot && <p className="text-xs text-amber-300">{cannot}</p>}
      </section>
      <div className="flex flex-wrap gap-2" role="group" aria-label={t("Filters")}>
        {pick("Category", category, setCategory, [["", "All categories"], ...Object.entries(CATEGORY)])}
        {pick("Priority", priority, setPriority, [["", "All priorities"], ...LEVELS.map((x) => [x, PRIORITY[x as keyof typeof PRIORITY].label] as const)])}
        {pick("State", state, (x) => setState(x as StateFilter), Object.entries(STATES))}
      </div>
      {query.isError && !query.data ? <ErrorState error={query.error} onRetry={() => void query.refetch()} /> : !query.data ? <Loading /> : (
        <>
          <section aria-label={t("Recommendations")}>
            {ideas.length > 0 ? <ul className="space-y-2">{ideas.map((task) => line(task, <Idea task={task} />))}</ul>
              : anyIdea || state !== "current" ? <EmptyState compact title="Nothing matches the filters" /> : <EmptyState compact title="No new recommendation supported by evidence." />}
          </section>
          {reviews.length > 0 && <section aria-label={t("Session reviews")}><h3 className="mb-2 text-sm font-semibold text-ink">{t("Session reviews")}</h3><ul className="space-y-2">{reviews.map((task) => line(task,
            <span className="flex items-center gap-2"><span className="min-w-0 flex-1"><span className="block text-sm font-medium text-ink">{task.review ? t("Session of {date}", { date: task.review.session }) : title(task)}</span><span className="block text-xs text-ink-3"><Timestamp iso={task.created_at} /></span></span>
              {task.state !== "completed" && <Badge tone={taskBadge(task).tone}>{taskBadge(task).label}</Badge>}</span>))}</ul></section>}
          <Older older={older} />
        </>
      )}
    </div>
  );
  const detail = open ? (open.recommendation ? <Detail key={open.id} task={open} r={open.recommendation} desk={desk} onSay={onSay} cannot={cannot} work={work} /> : <ReviewDetail key={open.id} task={open} desk={desk} onNote={onNote} />)
    : note !== null && (missing.isError ? <EmptyState compact title="This entry cannot be shown" /> : <Loading />);
  if (wide) return (
    <div className="flex min-h-0 flex-1">
      <div className="relative w-104 shrink-0 overflow-y-auto border-r border-line p-4">{list}</div>
      <div className="relative min-w-0 flex-1 overflow-y-auto p-5"><div className="mx-auto max-w-4xl">{detail || <EmptyState title="Nothing is open"><T>Choose a recommendation or a review on the left.</T></EmptyState>}</div></div>
    </div>
  );
  return <div key={note ?? "list"} className="relative min-h-0 flex-1 overflow-y-auto p-4">{note === null ? list
    : <><Button onClick={() => onNote(null)}><Icon name="back" /><T>All recommendations</T></Button><div className="mt-3">{detail}</div></>}</div>;
}

export function Older({ older }: { older: ReturnType<typeof useOlderAssistantTasks> }) {
  const t = useT();
  return <>{older.error && <p role="alert" className="mt-2 text-xs text-rose-500">{t("The older entries could not be read.")}</p>}
    {older.more && <div className="mt-3 text-center"><Button disabled={older.loading} onClick={older.load}>{older.loading ? "Loading" : "Show older"}</Button></div>}</>;
}

/** Two facts stand out before any other: how it ended, and that there is not enough evidence. */
function Marks({ task, r }: { task: AssistantTask; r: AssistantRecommendation }) {
  const badge = taskBadge(task);
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <Badge>{CATEGORY[r.category] ?? r.category}</Badge><Badge tone={PRIORITY[r.priority]?.tone ?? "neutral"}>{PRIORITY[r.priority]?.label ?? r.priority}</Badge>
      {r.result ? <Badge tone={OUTCOME[r.result.outcome]?.tone ?? "neutral"}>{OUTCOME[r.result.outcome]?.label ?? r.result.outcome}</Badge> : <Badge tone={badge.tone}>{badge.label}</Badge>}
      {r.uncertainty === "insufficient_evidence" && <Badge tone="warn"><Icon name="warn" size={14} /><T>Not enough evidence</T></Badge>}
    </span>
  );
}

function Idea({ task }: { task: AssistantTask }) {
  const r = task.recommendation!;
  return <><span className="block text-sm font-medium text-ink [overflow-wrap:anywhere]">{task.title}</span><span className="mb-2 mt-1 line-clamp-2 text-[13px] text-ink-3 [overflow-wrap:anywhere]">{r.problem}</span><Marks task={task} r={r} /></>;
}

const Text = ({ children }: { children: string }) => <span className="whitespace-pre-wrap">{children}</span>;

function Detail({ task, r, desk, onSay, cannot, work }: { task: AssistantTask; r: AssistantRecommendation; desk: Desk; onSay: (message: Say) => void; cannot: string | null; work: AssistantTask[] | undefined }) {
  const t = useT();
  const st = useServerText();
  const can = (action: AssistantTask["actions"][number]) => task.actions.includes(action);
  const busy = desk.busy === task.id;
  const alive = task.state === "proposal" || task.state === "accepted";
  return (
    <article aria-label={task.title} data-testid="recommendation" className="space-y-4 text-[13px]">
      <header className="space-y-2">
        <h3 className="text-[17px] font-semibold leading-6 text-ink [overflow-wrap:anywhere]">{task.title}</h3>
        <Marks task={task} r={r} />
        <p className="flex flex-wrap items-center gap-2 text-xs text-ink-3"><ByAi />{t("Prepared")} <Timestamp iso={task.created_at} />{task.decided_at && <>· {t("Decided")} <Timestamp iso={task.decided_at} /></>}</p>
      </header>
      {r.uncertainty === "insufficient_evidence" && <p className="rounded-lg border border-amber-500 px-3 py-2 text-ink-2"><strong className="font-semibold text-amber-300">{t("Not enough evidence")}.</strong> {t("Treat it as a question to examine, not as a finding.")}</p>}
      {r.result && (
        <section aria-label={t("How it ended")} className="rounded-lg border border-line bg-surface-2/60 p-3">
          <h4 className="flex flex-wrap items-center gap-2 font-semibold text-ink">{t("How it ended")} <Badge tone={OUTCOME[r.result.outcome]?.tone ?? "neutral"}>{OUTCOME[r.result.outcome]?.label ?? r.result.outcome}</Badge></h4>
          <p className="mt-1 text-ink-2">{r.result.source === "campaign" ? t("From the result of campaign {key}", { key: r.result.campaign ?? "" }) : t("Recorded by the operator")}{r.result.at && <> · <Timestamp iso={r.result.at} /></>}</p>
          {r.result.note && r.result.source === "operator" && <p className="mt-1 whitespace-pre-wrap text-ink">{r.result.note}</p>}
        </section>
      )}
      {task.state === "accepted" && !r.result && <p className="text-ink-2">{t("Accepted. It is followed until there is a result.")}</p>}
      <Examined task={task} />
      <dl>
        <Row label={t("Problem")}><Text>{r.problem}</Text></Row>
        <Row label={t("Evidence")}><Text>{r.evidence}</Text></Row>
        <Row label={t("Sources, checked by the server")}>{r.sources.length === 0 ? t("None") : <ul className="space-y-1">{r.sources.map((x) => <li key={`${x.kind}${x.ref}`}>{st(x.title)} <span className="text-ink-3">{[t(SOURCE_KIND[x.kind] ?? x.kind), x.ref, x.status].filter(Boolean).join(" · ")}</span></li>)}</ul>}</Row>
        <Row label={t("Cause")}><span className="font-medium">{t(CERTAINTY[r.cause.certainty] ?? r.cause.certainty)}</span>: <Text>{r.cause.text}</Text></Row>
        <Row label={t("Proposed improvement")}><Text>{r.improvement}</Text></Row>
        <Row label={<>{t("Expected effect")}<span className="block text-xs text-amber-300">{t("An expectation, not a proven result")}</span></>}><Text>{r.expected_effect}</Text></Row>
        <Row label={t("Uncertainty")}>{t(UNCERTAINTY[r.uncertainty] ?? r.uncertainty)}</Row>
        <Row label={t("Technical risk")}><Text>{r.technical_risk}</Text></Row>
        <Row label={t("Effort and cost")}>{t(EFFORT[r.effort] ?? r.effort)} · <Text>{r.cost}</Text></Row>
        <Row label={t("How to test it")}><Text>{r.test_method}</Text></Row>
        <Row label={t("What you would do")}><Text>{r.operator_action}</Text></Row>
        {r.mechanism && <Row label={t("Mechanism")}>{r.mechanism.replaceAll("_", " ")}</Row>}
        {r.difference && <Row label={t("Different from earlier studies")}><Text>{r.difference}</Text></Row>}
        {r.related_studies.length > 0 && <Row label={t("Related studies")}><Studies studies={r.related_studies} /></Row>}
      </dl>
      <div className="space-y-2">
        <div className="flex flex-wrap gap-2 max-sm:*:flex-1">
          {can("confirm") && <Button tone="primary" disabled={busy} onClick={() => desk.act(task, "confirm")}><T>Accept</T></Button>}
          {can("reject") && <Button disabled={busy} onClick={() => desk.act(task, "reject")}><T>Reject</T></Button>}
          {can("record_outcome") && <Button disabled={busy} onClick={() => desk.act(task, "record_outcome")}><T>Record the outcome</T></Button>}
          {can("archive") && <Button disabled={busy} onClick={() => desk.act(task, "archive")}><T>Archive</T></Button>}
        </div>
        <div className="flex flex-wrap gap-2 max-sm:*:flex-1">
          <Button onClick={() => desk.discuss(task)}><Icon name="chat" /><T>Discuss in chat</T></Button>
          {alive && <><Button disabled={cannot !== null} onClick={() => onSay({ text: t("Prepare a research brief for this recommendation: {title}", { title: task.title }), about: task.id })}><T>Prepare for research</T></Button>
            <Button disabled={cannot !== null} onClick={() => onSay({ text: t("Turn this recommendation into a task: {title}", { title: task.title }), about: task.id })}><T>Turn into a task</T></Button></>}
        </div>
        <p className="text-xs text-ink-3">{cannot ?? t("Accepting changes nothing: no order, no setting, no strategy. A test needs its own approval.")}</p>
        <Failed task={task} desk={desk} />
      </div>
      {task.related.task_ids.length > 0 && <section aria-label={t("What came out of it")}><h4 className="mb-2 font-semibold text-ink">{t("What came out of it")}</h4><div className="space-y-2">{task.related.task_ids.map((id) => <TaskById key={id} id={id} list={work} desk={desk} short />)}</div></section>}
    </article>
  );
}

function ReviewDetail({ task, desk, onNote }: { task: AssistantTask; desk: Desk; onNote: (id: string) => void }) {
  const t = useT();
  const title = useTitle();
  const v: AssistantReview | null = task.review;
  const badge = taskBadge(task);
  const group = (title: string, hint: string | null, items: ReactNode[]) => items.length > 0 && (
    <section aria-label={t(title)} className="border-t border-line pt-3"><h4 className="text-sm font-semibold text-ink">{t(title)}</h4>{hint && <p className="text-xs text-ink-3">{t(hint)}</p>}
      <ul className="mt-1.5 space-y-2">{items.map((item, i) => <li key={i} className="text-ink [overflow-wrap:anywhere]">{item}</li>)}</ul></section>
  );
  const with_ = (text: string, label: string, value: string) => <><Text>{text}</Text><span className="block text-xs text-ink-3">{t(label)}: {value}</span></>;
  return (
    <article aria-label={title(task)} data-testid="session-review" className="space-y-4 text-[13px]">
      <header className="space-y-2">
        <h3 className="text-[17px] font-semibold leading-6 text-ink">{v ? t("Session of {date}", { date: v.session }) : title(task)}</h3>
        <p className="flex flex-wrap items-center gap-2 text-xs text-ink-3">{task.state !== "completed" && <Badge tone={badge.tone}>{badge.label}</Badge>}<ByAi />{t("Prepared")} <Timestamp iso={task.created_at} /></p>
      </header>
      {v && <>
        {v.next_step && <section aria-label={t("The next step")} className="rounded-lg border border-line bg-surface-2/60 p-3"><h4 className="text-sm font-semibold text-ink">{t("The next step")}</h4><p className="mt-1 text-sm text-ink"><Text>{v.next_step}</Text></p></section>}
        {group("Facts", "Read from the platform", v.facts.map((x) => with_(x.text, "Source", x.source)))}
        {group("Defects", "What does not work as it should", v.defects.map((x) => with_(x.text, "Source", x.source)))}
        {group("Hypotheses", "Possible explanations, not proven", v.hypotheses.map((x) => with_(x.text, "Based on", x.basis)))}
        {group("Not enough evidence", "No conclusion is drawn from this", v.insufficient.map((x) => <><Text>{x.text}</Text>{x.n !== undefined && x.n !== null && <span className="block text-xs text-ink-3">{t("Cases: {n}", { n: x.n })}</span>}</>))}
        {group("What was learned", null, v.learned.map((x) => <Text>{x}</Text>))}
        {v.improvements.length === 0 && <p className="border-t border-line pt-3 text-ink-2">{t("No new recommendation supported by evidence.")}</p>}
        {group("Improvements, most important first", null, [...v.improvements].sort((a, b) => LEVELS.indexOf(a.priority) - LEVELS.indexOf(b.priority)).map((x) => <span className="flex flex-wrap items-start gap-2"><Badge tone={PRIORITY[x.priority]?.tone ?? "neutral"}>{PRIORITY[x.priority]?.label ?? x.priority}</Badge><span className="min-w-0 flex-1 basis-52"><Text>{x.text}</Text>
          {x.recommendation_id && <button type="button" onClick={() => onNote(x.recommendation_id!)} className="block text-xs underline decoration-field underline-offset-2 hover:decoration-ink">{t("Open the recommendation")}</button>}</span></span>))}
      </>}
      <div className="flex flex-wrap gap-2 max-sm:*:flex-1">
        <Button onClick={() => desk.discuss(task)}><Icon name="chat" /><T>Discuss in chat</T></Button>
        {task.actions.includes("archive") && <Button disabled={desk.busy === task.id} onClick={() => desk.act(task, "archive")}><T>Archive</T></Button>}
      </div>
      <Failed task={task} desk={desk} />
    </article>
  );
}

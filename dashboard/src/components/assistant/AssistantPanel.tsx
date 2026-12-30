// The content of the global AI Assistant: conversations, prepared tasks and the message field. It shows what the server says and nothing else:
// while the connection is not released a message cannot be sent, and the panel says why. An approval is never a chat message.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { ApiError, assistantApi } from "../../api/client";
import { useAssistantConversation, useAssistantConversations, useAssistantRecommendations, useAssistantTasks, useAssistantTools, useOlderAssistantTasks } from "../../api/hooks";
import type { AssistantBlock, AssistantConversation, AssistantConversationDetail, AssistantKind, AssistantMessage, AssistantState, AssistantTask, AssistantTool } from "../../api/types";
import type { AssistantMemory, AssistantView } from "../../lib/assistantMemory";
import { T, useT } from "../../lib/i18n";
import { useServerText } from "../../lib/serverText";
import { Icon, type IconName } from "../icons";
import { Seg } from "../kitV31";
import { errorText } from "../reauth";
import { Badge, Button, cx, EmptyState, ErrorState, Loading, Notice, StatusDot, Timestamp } from "../ui";
import { Row, useTitle } from "./card";
import type { AssistantPage } from "./dock";
import { Older, Recommendations, type Say } from "./recommendations";
import { TaskById, TaskCard, useTaskActions, type Desk } from "./tasks";
import { BLOCKED, CONNECTION, EXAMPLES, KIND, MESSAGE_STATUS, METHOD, NEW_CHAT, REASON, refusal, SCOPE_SHORT, TOOL_STATE, TURN_END } from "./text";
import { useAssistantTurn, type LiveTurn } from "./turn";

const SETTINGS = "/settings/assistant";
/** The server takes a path of this form as the page of a message. */
const PAGE = /^\/[A-Za-z0-9/_-]{0,119}$/;
/** The campaign a page has open, as the server takes it. */
const CAMPAIGN = /^rc-\d{4,6}$/;
const QUIET_LINK = "text-ink underline decoration-field underline-offset-2 hover:decoration-ink";

export function AssistantPanel({ state, failed, onRetry, page, phone, columns, full, memory, onMemory, onClose, onFull, onLeave }: {
  state: AssistantState; failed: boolean; onRetry: () => void; page: AssistantPage; phone: boolean;
  /** wide enough for the history (and from 1600 px the tasks) next to the conversation */
  columns: boolean;
  /** null: there is no choice at this width */
  full: boolean | null;
  memory: AssistantMemory; onMemory: (patch: Partial<AssistantMemory> | ((now: AssistantMemory) => Partial<AssistantMemory>)) => void;
  onClose: () => void; onFull: () => void;
  /** a link to a page was followed: a drawer that covers the page makes room for it */
  onLeave: () => void;
}) {
  const t = useT();
  const client = useQueryClient();
  const [past, setPast] = useState(false); // the history, where it has no column of its own
  const { selected, draft, about, view, note } = memory;
  const turn = useAssistantTurn(state.active_turn);
  const conversation = useAssistantConversation(selected);
  const tasks = useAssistantTasks();
  const work = tasks.data?.tasks;
  const field = useRef<HTMLTextAreaElement>(null);
  const title = useTitle();
  const focus = page.campaign && CAMPAIGN.test(page.campaign) ? page.campaign : null;

  // the counts of the state say that a task was prepared, decided or finished, or that the separate session began or ended: its notice is in the chat
  const counts = [state.open_tasks, state.waiting_approval, state.open_recommendations, state.background?.task_id, state.background?.status].join("/");
  const seen = useRef(counts);
  useEffect(() => {
    if (seen.current === counts) return;
    seen.current = counts;
    void client.invalidateQueries({ queryKey: ["assistant", "tasks"] });
    void client.invalidateQueries({ queryKey: ["assistant", "conversation"] });
  }, [counts, client]);
  // an answer that was already running is shown when nothing else is
  const running = turn.live?.conversation ?? null;
  useEffect(() => { if (running) onMemory((now) => ({ selected: now.selected ?? running })); }, [running]); // eslint-disable-line react-hooks/exhaustive-deps
  // the chat that was open before a reload may be deleted by now
  const gone = conversation.error instanceof ApiError && conversation.error.status === 404;
  useEffect(() => { if (gone) onMemory({ selected: null }); }, [gone]); // eslint-disable-line react-hooks/exhaustive-deps
  // opened: the message field, except on a phone, where its keyboard would cover the panel
  useEffect(() => {
    if (phone || !field.current) document.getElementById("assistant-panel")?.focus();
    else field.current.focus();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const go = (next: AssistantView) => { setPast(false); onMemory({ view: next }); };
  const show = (id: string | null) => { setPast(false); onMemory({ selected: id, view: "chat" }); };
  const chat = conversation.data?.id === selected ? conversation.data : undefined;
  const old = chat?.kind === "research"; // a chat of the earlier kind stays readable; what is written now begins a chat of today's kind
  // the first message makes the conversation: an empty one is never left behind
  const send = useMutation({
    mutationFn: async (message: Say & { id: string | null }) => {
      const id = message.id ?? (await assistantApi.createConversation("general")).id;
      if (message.id === null) onMemory((now) => ({ selected: now.selected === selected ? id : now.selected }));
      const { id: _, ...body } = message;
      return { ...(await assistantApi.send(id, { ...body, page: PAGE.test(page.path) ? page.path : null, ...(focus ? { focus } : {}) })), id };
    },
    onSuccess: (sent, message) => {
      // a refused message stays in the field
      onMemory((now) => ({ ...(now.draft.trim() === message.text ? { draft: "" } : {}), ...(now.about?.id === message.about ? { about: null } : {}) }));
      turn.start(sent.turn_id, sent.id);
    },
    onSettled: () => { for (const key of ["conversation", "conversations", "state"]) void client.invalidateQueries({ queryKey: ["assistant", key] }); },
  });
  const stop = useMutation({ mutationFn: assistantApi.stopTurn });
  const say = (message: Say) => {
    if (send.isPending) return;
    go("chat");
    stop.reset();
    send.mutate({ ...message, id: old ? null : selected });
  };
  const actions = useTaskActions();
  const desk: Desk = {
    ...actions, quotas: state.quotas, leave: onLeave,
    discuss: (task) => { go("chat"); onMemory({ about: { id: task.id, title: title(task) } }); if (!phone) window.setTimeout(() => field.current?.focus()); },
    open: (id) => { go("recommendations"); onMemory({ note: id }); },
  };

  const connection = CONNECTION[state.connection.status];
  const pageName = page.view && page.area && page.view.toLowerCase() !== page.area.toLowerCase() ? `${t(page.area)} · ${t(page.view)}` : page.area ? t(page.area) : page.path;
  const scope = SCOPE_SHORT[state.context_scope];
  const blocked = !state.ready && !turn.running ? state.blocked_by : null;
  const at = past && !columns ? "history" : view; // the history has its own column there
  const heading = selected === null ? t(blocked ? "No chat open" : NEW_CHAT) : chat ? titleOf(chat, t) : "";
  const writing = state.background;
  const cannot = blocked ? t(REASON[blocked] ?? blocked) : failed ? t("The assistant cannot be reached") : turn.running ? t("An answer is still running. Wait for it or stop it.") : writing ? t("A research session is writing a draft. The chat answers again when it ends.") : null;
  const control = (name: IconName, label: string, onClick: () => void, words = false, pressed?: boolean) => (
    <button type="button" onClick={onClick} aria-label={label} title={label} aria-pressed={pressed}
      className={cx("inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border text-[13px] font-medium text-ink max-sm:h-11", pressed ? "border-ink-3 bg-surface" : "border-field bg-surface-2 hover:border-ink-3", words ? "px-3 max-sm:w-11 max-sm:justify-center max-sm:px-0" : "w-8 justify-center max-sm:w-11")}>
      <Icon name={name} />{words && <span className="max-sm:hidden">{label}</span>}</button>
  );
  const history = <History selected={selected} running={turn.running ? running : null} onSelect={show} onDeleted={(id) => { if (id === selected) onMemory({ selected: null }); }} />;
  const taskList = <TaskList query={tasks} desk={desk} />;
  const number = (n: number, waits = false) => n > 0 && <span className={cx("num ml-1.5 rounded-full px-1.5 text-[11px] leading-4", waits ? "bg-amber-500 font-semibold text-canvas" : "bg-surface-2 text-ink-2")}>{n}</span>;
  const sections = <Seg label="Sections of the assistant" value={at === "history" ? "" : at} onChange={(next) => { if (next) go(next); }} options={[["chat", "Chat"], ["tasks", "Tasks", number(state.open_tasks, state.waiting_approval > 0)], ["recommendations", "Recommendations", number(state.open_recommendations)]] as const} />;
  const gear = <Link to={SETTINGS} onClick={onLeave} aria-label={t("Settings of the AI Assistant")} title={t("Settings of the AI Assistant")} className="grid size-8 shrink-0 place-items-center rounded-lg text-ink-3 hover:text-ink max-sm:h-11"><Icon name="gear" size={18} /></Link>;
  const why = blocked && <Blocked why={blocked} state={state} onLeave={onLeave} />;

  return (
    <>
      <header className="shrink-0 border-b border-line px-4 py-3">
        <div className="flex items-start gap-2">
          <div className={cx("flex min-h-8 min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1", !columns && "flex-1")}>
            <h2 className="text-[17px] font-semibold leading-6 text-ink">{t("AI Assistant")}</h2>
            <span data-testid="assistant-connection"><Badge tone={failed ? "bad" : connection.tone}><StatusDot tone={failed ? "bad" : connection.tone} />{failed ? t("Disconnected from the server") : t(connection.label)}</Badge></span>
          </div>
          {columns && <div className="mr-auto pl-3">{sections}</div>}
          {!columns && control("past", t("History"), () => setPast(!past), true, at === "history")}
          {control("plus", t(NEW_CHAT), () => { show(null); field.current?.focus(); }, true)}
          {full !== null && control(full ? "leave" : "fs", t(full ? "Leave full screen" : "Full screen"), () => { setPast(false); onFull(); }, false, full)}
          {columns && gear}
          {control("close", t("Close the assistant"), onClose)}
        </div>
        {!columns && <div className="mt-2 flex items-center gap-x-2"><div className="flex min-w-0 flex-1">{sections}</div>{gear}</div>}
        {at === "chat" && (!columns || old) && <p className="mt-1.5 flex min-w-0 items-center gap-2 text-xs text-ink-3">{old && <span className="shrink-0 rounded-full bg-surface-2 px-2 py-0.5 font-medium text-ink-2">{t("Earlier research chat")}</span>}<span className="truncate" data-testid="assistant-heading">{heading}</span></p>}
      </header>

      <div className="flex min-h-0 flex-1">
        {columns && at !== "recommendations" && <div className="w-72 relative shrink-0 overflow-y-auto border-r border-line p-3">{history}</div>}
        <div className={cx("flex min-w-0 flex-1 flex-col", columns && at !== "recommendations" && "mx-auto max-w-4xl")}>
          {failed && (
            <div className="px-4 pt-3"><Notice tone="bad" title="The assistant cannot be reached">
              <span className="flex flex-wrap items-center gap-3">{t("What you see is the last known state. Your draft is kept.")}<Button onClick={onRetry}><T>Retry</T></Button></span>
            </Notice></div>
          )}

          {at === "history" ? <div className="min-h-0 relative flex-1 overflow-y-auto p-4">{history}</div>
            : at === "tasks" ? <div className="min-h-0 relative flex-1 overflow-y-auto p-4">{taskList}</div>
              : at === "recommendations" ? <Recommendations desk={desk} note={note} onNote={(id) => onMemory({ note: id })} onSay={say} cannot={cannot} wide={columns} work={work} />
                : selected === null ? <div className="min-h-0 relative flex-1 overflow-y-auto p-4">{why || <NewChat cannot={cannot !== null} onSay={say} onExample={(text) => { onMemory({ draft: text }); field.current?.focus(); }} />}</div>
                  : <Conversation key={selected} query={conversation} live={turn.live?.conversation === selected ? turn.live : null} onRetry={turn.retry} tasks={work} desk={desk} foot={why}
                      onContinue={cannot !== null || send.isPending ? null : () => say({ text: t("Continue the analysis."), intent: "continue" })} />}

          {writing && (
            <p role="status" data-testid="assistant-background" className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-2 text-xs text-ink-2"><StatusDot tone="info" />{t(writing.status === "queued" ? "A research session waits to start; it will write one draft." : "A separate research session is writing one draft.")}{writing.started_at && <Timestamp iso={writing.started_at} />}
              {at !== "tasks" && <button type="button" className={QUIET_LINK} onClick={() => go("tasks")}>{t("Show the task")}</button>}</p>
          )}
          {turn.running && running !== selected && (
            <p className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-2 text-xs text-ink-3">{t("An answer is running in another conversation.")}
              <button type="button" className={QUIET_LINK} onClick={() => show(running)}>{t("Open it")}</button></p>
          )}
          {at !== "recommendations" && <Composer field={field} state={state} blocked={blocked} disconnected={failed} waits={writing !== null} draft={draft} onDraft={(text) => onMemory({ draft: text })} first={selected === null} running={turn.running} sending={send.isPending} error={send.error ?? stop.error} stopping={stop.isPending}
            about={about} onAbout={() => onMemory({ about: null })}
            context={state.context_scope === "none" ? t("No page context") : `${t("Context: {page}", { page: focus ? `${pageName} · ${focus}` : pageName })}${scope ? ` · ${t(scope)}` : ""}`}
            reason={blocked && at !== "chat" ? <>{t(REASON[blocked] ?? blocked)} <Link to={SETTINGS} onClick={onLeave} className={QUIET_LINK}>{t("Open AI Assistant settings")}</Link></> : old && at === "chat" && t("This earlier chat can only be read. Your message begins a new chat.")}
            onSend={(text) => say({ text, ...(about ? { about: about.id } : {}) })}
            onStop={() => { if (turn.live) stop.mutate(turn.live.id); }} />}
        </div>
        {columns && at === "chat" && <div className="w-96 relative shrink-0 overflow-y-auto border-l border-line p-3 max-2xl:hidden">{taskList}</div>}
      </div>
      {actions.dialog}
    </>
  );
}

const titleOf = (c: { title: string | null; kind: AssistantKind }, t: (text: string) => string) => (!c.title ? t(KIND[c.kind].label) : c.title === NEW_CHAT ? t(NEW_CHAT) : c.title);

/** No message can be sent now: why, what still works, and that nothing is switched to paid use. */
function Blocked({ why, state, onLeave }: { why: AssistantBlock; state: AssistantState; onLeave: () => void }) {
  const t = useT();
  const st = useServerText();
  const client = useQueryClient();
  const { connection } = state;
  const test = useMutation({ mutationFn: assistantApi.testConnection, onSettled: () => void client.invalidateQueries({ queryKey: ["assistant", "state"] }) });
  const limit = why === "usage_limit";
  return (
    <section role="note" aria-label={t("Messages cannot be sent now")} data-testid="assistant-blocked" className="rounded-lg border border-amber-500 p-3 text-[13px]">
      <h3 className="flex items-center gap-2 text-[15px] font-semibold text-ink"><Icon name="warn" className="shrink-0 text-amber-300" />{t(BLOCKED[why] ?? "Messages cannot be sent now")}</h3>
      <p className="mt-2 text-ink-2">{t(REASON[connection.reason && why !== "disabled" && why !== "server_off" ? connection.reason : why] ?? REASON[why] ?? why)} {t(limit ? "Send the message again after the reset; nothing goes on by itself." : "Until this changes the server refuses every message, and no answer is simulated.")}</p>
      <dl className="mt-2">
        {limit ? <>
          <Row label={t("Resets at")}>{connection.limit_resets_at ? <><Timestamp iso={connection.limit_resets_at} relative={false} /> · <Timestamp iso={connection.limit_resets_at} /></> : t("Not known")}</Row>
          <Row label={t("Trading engines")}>{t("Not affected")}</Row>
        </> : <>
          <Row label={t("Connection")}>{t(METHOD[connection.method] ?? connection.method)} · {t(CONNECTION[connection.status].label)}</Row>
          <Row label={t("Account")}>{t(connection.account === "verified" ? "Verified" : "Not verified")}</Row>
          <Row label={t("Works now")}>{t("History, tasks, approvals and settings")}</Row>
          <Row label={t("Does not work")}>{t("Sending messages")}</Row>
        </>}
      </dl>
      <div className="mt-3 flex flex-wrap gap-2 max-sm:flex-col">
        <Link to={SETTINGS} onClick={onLeave} className="inline-flex min-h-8 items-center justify-center rounded-lg border border-field bg-surface-2 px-3 font-medium text-ink hover:border-ink-3 max-sm:min-h-11">{t("Open AI Assistant settings")}</Link>
        {(why === "connection_not_released" || why === "connection_not_verified") && <Button disabled={test.isPending} onClick={() => test.mutate()}>{test.isPending ? "Testing…" : "Test connection"}</Button>}
      </div>
      {test.data && <p role="status" className="mt-2 text-xs text-ink-2">{t("Result of the test: {state}", { state: t(CONNECTION[test.data.connection.status].label) })}</p>}
      {test.error && <p role="alert" className="mt-2 text-xs text-rose-500">{refusal(test.error, t) ?? errorText(test.error, t, st)}</p>}
      <p className="mt-3 text-xs font-medium text-amber-300">{t("No automatic switch to API billing")}</p>
    </section>
  );
}

// ------------------------------------------------------------------------------------------ a new chat and the history
function NewChat({ cannot, onSay, onExample }: { cannot: boolean; onSay: (message: Say) => void; onExample: (text: string) => void }) {
  const t = useT();
  const line = "flex min-h-9 w-full items-center justify-between gap-2 rounded-lg border border-line bg-surface-2/60 px-3 text-left text-[13px] text-ink hover:border-field disabled:opacity-45 max-sm:min-h-11";
  return (
    <>
      <h3 className="text-[15px] font-semibold text-ink">{t("One chat for everything")}</h3>
      <p className="mt-1 text-[13px] text-ink-3">{t("Ask about the platform, PAPER results or research, and prepare a new strategy here. The assistant prepares; you decide.")}</p>
      <h4 className="mb-2 mt-5 text-xs text-ink-3">{t("Begin with")}</h4>
      <div className="space-y-1.5">
        <button type="button" disabled={cannot} onClick={() => onSay({ text: t("Review the latest trading session."), intent: "session_review" })} className={line}>{t("Review the latest session")}<Icon name="chat" className="shrink-0 text-ink-3" /></button>
        <button type="button" disabled={cannot} onClick={() => onSay({ text: t("Look for improvements of the whole system."), intent: "recommendations" })} className={line}>{t("Look for improvements")}<Icon name="chat" className="shrink-0 text-ink-3" /></button>
      </div>
      <h4 className="mb-2 mt-5 text-xs text-ink-3">{t("Examples")}</h4>
      <ul className="space-y-1.5">
        {EXAMPLES.map((text) => (
          <li key={text}><button type="button" onClick={() => onExample(t(text))} className={line}>{t(text)}<Icon name="back" className="shrink-0 rotate-180 text-ink-3" /></button></li>
        ))}
      </ul>
    </>
  );
}

function History({ selected, running, onSelect, onDeleted }: { selected: string | null; running: string | null; onSelect: (id: string) => void; onDeleted: (id: string) => void }) {
  const t = useT();
  const st = useServerText();
  const client = useQueryClient();
  const query = useAssistantConversations();
  const [asked, setAsked] = useState<string | null>(null);
  const remove = useMutation({
    mutationFn: (id: string) => assistantApi.deleteConversation(id),
    onSuccess: (_, id) => { setAsked(null); onDeleted(id); client.removeQueries({ queryKey: ["assistant", "conversation", id] }); void client.invalidateQueries({ queryKey: ["assistant", "conversations"] }); },
  });
  if (query.isError && !query.data) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  if (!query.data) return <Loading />;
  if (query.data.conversations.length === 0) return <EmptyState compact title="No conversation yet"><T>The first message starts one.</T></EmptyState>;
  const row = (c: AssistantConversation) => (
    <li key={c.id} className={cx("rounded-lg border", c.id === selected ? "border-line bg-surface-2" : "border-transparent hover:bg-surface-2")}>
      <div className="flex items-center gap-1">
        <button type="button" aria-current={c.id === selected || undefined} onClick={() => onSelect(c.id)} className="min-w-0 flex-1 px-3 py-2 text-left">
          <span className="block truncate text-sm font-medium text-ink">{titleOf(c, t)}</span>
          <span className="flex flex-wrap gap-x-1.5 text-xs text-ink-3">{c.kind === "research" && <>{t("Earlier research chat")} · </>}{t("{n} messages", { n: c.messages })} · <Timestamp iso={c.updated_at} />{c.id === running && <> · {t("answering")}</>}</span>
        </button>
        <button type="button" disabled={c.id === running} onClick={() => { remove.reset(); setAsked(c.id); }} aria-label={t("Delete the conversation {title}", { title: titleOf(c, t) })} title={t("Delete")}
          className="mr-1 grid size-8 shrink-0 place-items-center rounded-lg text-ink-3 hover:text-ink disabled:opacity-40 max-sm:size-11"><Icon name="bin" /></button>
      </div>
      {asked === c.id && (
        <div className="flex flex-wrap items-center gap-2 px-3 pb-2 text-xs text-ink-2" role="group" aria-label={t("Delete this conversation?")}>
          <span className="mr-auto">{t("Delete this conversation?")}</span>
          <Button onClick={() => setAsked(null)}><T>Keep</T></Button><Button disabled={remove.isPending} onClick={() => remove.mutate(c.id)}><T>Delete</T></Button>
          {remove.error && <span role="alert" className="w-full text-rose-500">{refusal(remove.error, t) ?? errorText(remove.error, t, st)}</span>}
        </div>
      )}
    </li>
  );
  return <><h3 className="mb-2 px-1 text-sm font-semibold text-ink">{t("History")}</h3><ul className="space-y-1">{query.data.conversations.map(row)}</ul></>;
}

// ------------------------------------------------------------------------------------------ one conversation
/** The assistant's text as text: line breaks, and only fenced code, inline code and bold are set apart. HTML, an image or an address in it stays
 *  text: nothing is interpreted, loaded from elsewhere or made a link. */
export function PlainText({ text }: { text: string }) {
  const inline = (part: string): ReactNode[] => part.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/).map((s, i) => (i % 2 === 0 ? s
    : s.startsWith("**") ? <strong key={i} className="font-semibold">{s.slice(2, -2)}</strong> : <code key={i} className="rounded bg-surface-2 px-1 font-mono text-[12px]">{s.slice(1, -1)}</code>));
  return (
    <div className="text-sm leading-[22px] text-ink [overflow-wrap:anywhere]">
      {text.split(/```[^\n`]*\n([\s\S]*?)(?:```|$)/).map((part, i) => (i % 2 === 1
        ? <pre key={i} className="my-2 overflow-x-auto rounded-lg border border-line bg-surface-2 p-3 font-mono text-[12px] leading-5">{part}</pre>
        : part && <div key={i} className="whitespace-pre-wrap">{inline(part)}</div>))}
    </div>
  );
}

function ToolLines({ tools, names }: { tools: LiveTurn["tools"]; names: AssistantTool[] | undefined }) {
  const t = useT();
  const st = useServerText();
  if (tools.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-xs text-ink-3">
      <span aria-hidden>{t("Tools used")}</span>
      <ul className="contents" aria-label={t("Tools used")}>
        {tools.map((tool, i) => {
          const title = names?.find((x) => x.name === tool.name)?.title;
          const state = TOOL_STATE[tool.state];
          return <li key={i} title={title ? st(title) : undefined} className={cx("font-mono", tool.state === "refused" ? "text-amber-300" : "text-ink-2")}>{tool.name}{state && <span className="font-sans"> · {t(state)}</span>}</li>;
        })}
      </ul>
    </div>
  );
}

function Conversation({ query, live, onRetry, tasks, desk, foot, onContinue }: {
  /** null: nothing can be sent now */
  onContinue: (() => void) | null;
  foot: ReactNode; query: ReturnType<typeof useAssistantConversation>; live: LiveTurn | null; onRetry: () => void; tasks: AssistantTask[] | undefined; desk: Desk;
}) {
  const t = useT();
  const st = useServerText();
  const box = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  const data: AssistantConversationDetail | undefined = query.data;
  const messages = data?.messages.filter((m) => !(live && m.status === "streaming")) ?? []; // the running answer is shown from its stream
  const tools = useAssistantTools(messages.some((m) => m.tools.length > 0 || (m.refused?.length ?? 0) > 0) || Boolean(live?.tools.length)).data?.tools;
  useEffect(() => { if (box.current && atEnd.current) box.current.scrollTop = box.current.scrollHeight; });
  // a task is named by several messages (prepared, begun, ended): its one card stands at the last of them, with its state of now
  const last = new Map<string, string>([...messages.flatMap((m) => m.tasks.map((id) => [id, m.id] as const)), ...(live?.tasks ?? []).map((id) => [id, "live"] as const)]);
  // recommendations and reviews are on a list of their own: it is read once when this chat names something the tasks do not hold, not once for every card
  const strange = tasks !== undefined && [...last.keys()].some((id) => !tasks.some((task) => task.id === id));
  const notes = useAssistantRecommendations(strange);
  const list = !strange ? tasks : notes.isPending ? undefined : [...tasks, ...(notes.data?.tasks ?? [])];
  if (query.isError && !data) return <div className="min-h-0 flex-1"><ErrorState error={query.error} onRetry={() => void query.refetch()} /></div>;
  if (!data) return <div className="min-h-0 flex-1"><Loading /></div>;

  const cards = (ids: string[], at: string) => [...new Set(ids)].map((id) => (last.get(id) === at || !last.has(id) ? <TaskById key={id} id={id} list={list} desk={desk} />
    : <p key={id} className="text-xs text-ink-3">{t("The card of this task stands further below.")}</p>));
  const others = (tasks ?? []).filter((x) => x.conversation_id === data.id && !last.has(x.id)).map((x) => x.id);
  const bubble = (m: AssistantMessage) => {
    if (m.role === "notice") return <li key={m.id} data-testid="assistant-notice" className="space-y-2.5"><p className="border-l-2 border-field pl-3 text-[13px] text-ink-2"><span className="mr-2 text-xs text-ink-3"><Timestamp iso={m.at} /></span>{st(m.text)}</p>{cards(m.tasks, m.id)}</li>;
    const own = m.role === "operator";
    const ended = MESSAGE_STATUS[m.status];
    return (
      <li key={m.id} className="space-y-2.5">
        <article className={cx(own && "ml-auto w-fit max-w-[85%] rounded-lg border border-line bg-surface-2 px-3 py-2")}>
          <Who own={own} at={m.at} />
          <PlainText text={m.text} />
          {ended && <p className="mt-1 text-xs text-amber-300">{t(ended)}</p>}
          <ToolLines tools={[...m.tools.map((name) => ({ name, state: "finished" as const })), ...(m.refused ?? []).map((name) => ({ name, state: "refused" as const }))]} names={tools} />
        </article>
        {cards(m.tasks, m.id)}
      </li>
    );
  };
  const end = live ? TURN_END[live.status] : undefined;
  // the last answer, when a limit cut it short: what the server recorded, never read out of the text
  const short = messages.filter((m) => m.role !== "notice").at(-1)?.limit;
  return (
    // ``relative`` on every scroller here: a visually hidden line is placed absolutely, and without it such a line makes the whole document longer
    <div ref={box} className="min-h-0 relative flex-1 overflow-y-auto p-4" tabIndex={0} role="log" aria-label={t("Conversation")} aria-live="off"
      onScroll={(e) => { const el = e.currentTarget; atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40; }}>
      {messages.length === 0 && !live && <EmptyState compact title="No message yet"><T>Write a question below. The assistant answers from the platform's own records.</T></EmptyState>}
      <ol className="space-y-4">
        {messages.map(bubble)}
        {live && (live.text || live.tools.length > 0 || !end) && (
          <li className="space-y-2.5">
            <article aria-busy={!end}>
              <Who own={false} />
              <PlainText text={live.text} />
              {!end && live.status !== "complete" && live.link === "open" && <p className="mt-1 text-xs text-ink-3">{t(live.status === "queued" ? "Waiting to start…" : "Answering…")}</p>}
              <ToolLines tools={live.tools} names={tools} />
            </article>
            {cards(live.tasks, "live")}
          </li>
        )}
      </ol>
      {live && (end || live.error) && <p className="mt-2 text-xs text-amber-300">{end ? t(end) : t("This answer failed.")}{live.error && ` ${REASON[live.error] ? t(REASON[live.error]!) : `(${live.error})`}`}</p>}
      {live?.link === "retrying" && <p role="status" className="mt-2 text-xs text-amber-300">{t("The connection was interrupted. It is taken up again from the last received part…")}</p>}
      {live?.link === "lost" && <div className="mt-2"><Notice tone="warn" title="The answer could not be followed"><span className="flex flex-wrap items-center gap-3">{t("It may still be running on the server.")}<Button onClick={onRetry}><T>Reconnect</T></Button></span></Notice></div>}
      {short && (!live || end || live.status === "complete") && <div className="mt-3"><Notice tone="info" title="The analysis may not be finished">
        <span className="flex flex-wrap items-center gap-3">{short.kind !== "studies" ? t(short.kind === "time" ? "The answer reached its time limit." : "The answer used its tool calls.") : short.unread.length === 0 && t("This answer did not reach its end.")}{short.unread.length > 0 && ` ${t("Studies not read: {n}.", { n: short.unread.length })}`}
          <Button disabled={!onContinue} onClick={() => onContinue?.()}><T>Continue the analysis</T></Button></span></Notice></div>}
      {others.length > 0 && <div className="mt-3 space-y-2">{cards(others, "")}</div>}
      {foot && <div className="mt-4">{foot}</div>}
      <span role="status" className="sr-only">{live && !end && live.status !== "complete" ? t("The assistant is answering") : ""}</span>
    </div>
  );
}

function Who({ own, at }: { own: boolean; at?: string }) {
  const t = useT();
  return <p className="mb-1 flex items-center gap-2 text-xs text-ink-3"><span className={own ? undefined : "font-medium text-ink"}>{t(own ? "You" : "AI Assistant")}</span>{at && <Timestamp iso={at} />}</p>;
}

function TaskList({ query, desk }: { query: ReturnType<typeof useAssistantTasks>; desk: Desk }) {
  const t = useT();
  const older = useOlderAssistantTasks("work", query.data);
  if (query.isError && !query.data) return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  if (!query.data) return <Loading />;
  const order = (task: AssistantTask) => (task.actions.includes("approve") ? 0 : task.state === "proposal" ? 1 : task.state === "running" || task.state === "approved" ? 2 : 3);
  const tasks = query.data.tasks.filter((task) => task.state !== "archived").sort((a, b) => order(a) - order(b) || b.created_at.localeCompare(a.created_at));
  const card = (task: AssistantTask) => <TaskCard key={task.id} task={task} desk={desk} short />;
  return <><h3 className="mb-2 text-sm font-semibold text-ink">{t("Tasks")}</h3>
    {tasks.length === 0 && <EmptyState compact title="No task yet"><T>What the assistant prepares and what waits for your approval stands here.</T></EmptyState>}
    <div className="space-y-2">{tasks.map(card)}{older.tasks.filter((task) => task.state !== "archived").map(card)}</div>
    <Older older={older} />
    <p className="mt-3 text-xs text-ink-3">{t("Approvals are decided in the task, with password + code. A chat message never approves anything.")}</p></>;
}

// ------------------------------------------------------------------------------------------ the message field
function Composer({ field, state, blocked, reason, context, disconnected, waits, about, onAbout, draft, onDraft, first, running, sending, stopping, error, onSend, onStop }: {
  /** the separate session is writing: the server refuses an answer until it ends */
  waits: boolean; about: AssistantMemory["about"]; onAbout: () => void;
  field: React.RefObject<HTMLTextAreaElement | null>; state: AssistantState; blocked: AssistantBlock | null; reason: ReactNode; context: string; disconnected: boolean; draft: string; onDraft: (text: string) => void;
  /** no conversation is open: the message begins one */
  first: boolean; running: boolean; sending: boolean; stopping: boolean; error: unknown; onSend: (text: string) => void; onStop: () => void;
}) {
  const t = useT();
  const st = useServerText();
  const max = state.limits.max_message_chars;
  const length = [...draft].length; // counted as the server counts
  const text = draft.trim();
  const can = state.ready && !disconnected && !waits && !running && !sending && text !== "" && length <= max;
  const submit = (event?: FormEvent) => { event?.preventDefault(); if (can) onSend(text); };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && can) { event.preventDefault(); submit(); }
  };
  const hint = blocked === "connection_not_released" ? "Messages are off until the connection is released" : blocked ? "Messages are off now" : first ? "Write the first message…" : "Ask about TECHI Quant…";
  return (
    <form onSubmit={submit} aria-label={t("Message to the assistant")} className="shrink-0 px-4 pb-3 pt-2">
      {reason && <p className="mb-2 text-xs text-amber-300">{reason}</p>}
      <div className="rounded-lg border border-field bg-surface-2 p-3 focus-within:border-action">
        {about && <p className="mb-2 flex items-center gap-2 text-xs text-ink-2" data-testid="assistant-about"><span className="shrink-0 text-ink-3">{t("About")}</span><span className="min-w-0 flex-1 truncate text-ink">{about.title}</span>
          <button type="button" onClick={onAbout} aria-label={t("Do not refer to it")} title={t("Do not refer to it")} className="grid size-6 shrink-0 place-items-center rounded text-ink-3 hover:text-ink max-sm:size-11"><Icon name="close" size={14} /></button></p>}
        <textarea ref={field} rows={2} value={draft} onChange={(e) => onDraft(e.target.value)} onKeyDown={onKeyDown} aria-label={t("Message")} aria-invalid={length > max || undefined} aria-describedby="assistant-count"
          placeholder={t(hint)} className="block field-sizing-content max-h-60 min-h-11 w-full resize-none bg-transparent text-sm text-ink placeholder:text-ink-3 outline-none! max-sm:text-base" />
        <div className="mt-2 flex items-center gap-3 text-xs text-ink-3">
          <span className="mr-auto min-w-0 sm:truncate" data-testid="assistant-context">{context}</span>
          <span id="assistant-count" className={cx("num shrink-0", length > max && "text-rose-500")}>{length > max ? t("{n} characters too many", { n: length - max }) : `${length} / ${max.toLocaleString("en")}`}</span>
          {running ? <Button disabled={stopping} onClick={onStop}><T>Stop the answer</T></Button> : <Button type="submit" tone="primary" disabled={!can}>{sending ? "Sending…" : "Send"}</Button>}
        </div>
      </div>
      {error !== null && <p role="alert" className="mt-2 text-xs text-rose-500">{refusal(error, t) ?? errorText(error, t, st)}</p>}
      <p className="mt-2 text-xs text-ink-3 [@media(max-height:820px)_and_(min-width:768px)]:hidden">{t("Orders are blocked in code. Backtests and PAPER need your approval.")}</p>
    </form>
  );
}

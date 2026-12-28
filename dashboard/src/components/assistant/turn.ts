// One running answer: its event stream, kept open while the operator moves through the dashboard, and taken up again from the last event.
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { assistantApi } from "../../api/client";
import type { AssistantState, AssistantTurnEvent, AssistantTurnStatus } from "../../api/types";

const ENDED: ReadonlySet<AssistantTurnStatus> = new Set(["complete", "cancelled", "failed", "limited", "timeout"]);
/** Waiting times before each new attempt; after the last one the operator is asked. */
export const RETRY_MS = [1_000, 2_000, 4_000, 8_000, 15_000];

export interface LiveTurn {
  id: string; conversation: string; text: string; status: AssistantTurnStatus; error: string | null;
  tools: Array<{ name: string; state: "started" | "finished" | "refused" }>; tasks: string[];
  /** the stream itself: open, being taken up again, or given up */
  link: "open" | "retrying" | "lost";
}

const added = (turn: LiveTurn, event: AssistantTurnEvent): LiveTurn => {
  if (event.type === "delta") return { ...turn, text: turn.text + (event.text ?? "") };
  if (event.type === "status" && event.status) return { ...turn, status: event.status };
  if (event.type === "error") return { ...turn, error: event.code ?? "error" };
  if (event.type === "task" && event.task_id && !turn.tasks.includes(event.task_id)) return { ...turn, tasks: [...turn.tasks, event.task_id] };
  if (event.type === "tool" && event.name && event.state) {
    const last = turn.tools.map((x) => x.name === event.name && x.state === "started").lastIndexOf(true);
    const line = { name: event.name, state: event.state };
    return { ...turn, tools: last >= 0 && event.state !== "started" ? turn.tools.map((x, i) => (i === last ? line : x)) : [...turn.tools, line] };
  }
  return turn;
};

export function useAssistantTurn(active: AssistantState["active_turn"] | undefined) {
  const client = useQueryClient();
  const [live, setLive] = useState<LiveTurn | null>(null);
  const run = useRef<{ id: string; after: number; tries: number; source: EventSource | null; timer: number | undefined } | null>(null);
  const alive = useRef(false);
  const over = useRef(new Set<string>()); // turns whose end was seen: an older state must not start them again

  const close = useCallback(() => {
    run.current?.source?.close();
    window.clearTimeout(run.current?.timer);
  }, []);

  /** The answer is stored now: the record takes the place of what was streamed, which stays on the screen if the record cannot be read. */
  const finish = useCallback((id: string, conversation: string) => {
    close();
    run.current = null;
    over.current.add(id);
    void client.invalidateQueries({ queryKey: ["assistant", "state"] });
    void client.invalidateQueries({ queryKey: ["assistant", "tasks"] });
    void client.invalidateQueries({ queryKey: ["assistant", "conversations"] });
    client.invalidateQueries({ queryKey: ["assistant", "conversation", conversation] }, { throwOnError: true })
      .then(() => setLive((now) => (now?.id !== id ? now : now.error || now.status === "timeout" ? { ...now, text: "", tools: [], tasks: [] } : null)), () => undefined);
  }, [client, close]);

  const connect = useCallback((conversation: string) => {
    const now = run.current;
    if (!now || typeof EventSource === "undefined") return;
    const source = new EventSource(assistantApi.eventsUrl(now.id, now.after));
    now.source = source;
    source.addEventListener("message", (message) => {
      if (run.current !== now || now.source !== source) return;
      let event: AssistantTurnEvent;
      try {
        event = JSON.parse((message as MessageEvent<string>).data) as AssistantTurnEvent;
      } catch {
        return; // a malformed event says nothing
      }
      if (typeof event.n !== "number" || event.n <= now.after) return; // already shown before the stream was taken up again
      now.after = event.n;
      now.tries = 0;
      setLive((turn) => (turn?.id === now.id ? { ...added(turn, event), link: "open" } : turn));
      if (event.type === "task") void client.invalidateQueries({ queryKey: ["assistant", "tasks"] });
      if (event.type === "status" && event.status && ENDED.has(event.status)) finish(now.id, conversation);
    });
    // the browser would ask again without the last number, so the stream is closed and opened here
    source.onerror = () => {
      source.close();
      if (run.current !== now || now.source !== source) return;
      const wait = RETRY_MS[now.tries];
      now.tries += 1;
      setLive((turn) => (turn?.id === now.id ? { ...turn, link: wait === undefined ? "lost" : "retrying" } : turn));
      if (wait !== undefined) now.timer = window.setTimeout(() => connect(conversation), wait);
      // refused twice: the answer may have ended meanwhile (the server forgets it, 404 unknown_turn), and then its record is there to be read
      if (now.tries > 1) client.fetchQuery({ queryKey: ["assistant", "state"], queryFn: assistantApi.state, staleTime: 0 })
        .then((state) => { if (run.current === now && state.active_turn?.id !== now.id) finish(now.id, conversation); }, () => undefined);
    };
  }, [client, finish]);

  const start = useCallback((id: string, conversation: string) => {
    if (!alive.current || run.current?.id === id) return; // the drawer was closed meanwhile: it is taken up when it opens again
    close();
    run.current = { id, after: 0, tries: 0, source: null, timer: undefined };
    setLive({ id, conversation, text: "", status: "queued", error: null, tools: [], tasks: [], link: "open" });
    connect(conversation);
  }, [close, connect]);

  const retry = useCallback(() => {
    if (!run.current || !live) return;
    run.current.tries = 0;
    setLive({ ...live, link: "retrying" });
    connect(live.conversation);
  }, [connect, live]);

  useEffect(() => { alive.current = true; return () => { alive.current = false; close(); run.current = null; }; }, [close]);
  // an answer that was running before this page was loaded, or that another window started
  const [id, conversation] = [active?.id, active?.conversation_id];
  useEffect(() => {
    if (id && conversation && !run.current && !over.current.has(id)) start(id, conversation);
  }, [id, conversation, start]);

  const running = live !== null && !ENDED.has(live.status);
  return { live, running, start, retry };
}

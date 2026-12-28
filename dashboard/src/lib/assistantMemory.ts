// What the AI Assistant keeps in this browser tab, also over a reload: the open chat, the unsent text and what it is about. It is gone with the tab
// and with a sign-out, and it belongs to one operator: after a session that just ended, another one who signs in finds nothing of it. Never an answer, a parameter or a credential; and never that the drawer was open: it starts closed.
export type AssistantView = "chat" | "tasks" | "recommendations";
export interface AssistantMemory {
  /** the open conversation; null: a new one */
  selected: string | null;
  draft: string;
  /** the task or recommendation the next message is about */
  about: { id: string; title: string } | null;
  view: AssistantView;
  /** the open recommendation or review */
  note: string | null;
  /** an answer or a draft was being written when the state was last read; ``finished``: it ended while the drawer was closed */
  running: boolean; finished: boolean;
}
export const NOTHING: AssistantMemory = { selected: null, draft: "", about: null, view: "chat", note: null, running: false, finished: false };
const KEY = "techi.assistant";
const text = (x: unknown) => (typeof x === "string" ? x : null);

export function readAssistant(owner: string | null): AssistantMemory {
  try {
    const kept = JSON.parse(window.sessionStorage.getItem(KEY) ?? "{}") as Partial<Record<keyof AssistantMemory | "owner", unknown>>;
    if ((kept.owner ?? null) !== owner) return NOTHING; // and the next write replaces it
    const about = kept.about as { id?: unknown; title?: unknown } | null | undefined;
    return {
      selected: text(kept.selected), draft: text(kept.draft) ?? "", about: text(about?.id) !== null ? { id: String(about!.id), title: String(about!.title ?? "") } : null,
      view: kept.view === "tasks" || kept.view === "recommendations" ? kept.view : "chat", note: text(kept.note), running: kept.running === true, finished: kept.finished === true,
    };
  } catch {
    return NOTHING;
  }
}
export function keepAssistant(memory: AssistantMemory, owner: string | null): void {
  try {
    window.sessionStorage.setItem(KEY, JSON.stringify({ ...memory, owner }));
  } catch {
    /* no storage: it lasts until the page is loaded again */
  }
}
export function forgetAssistant(): void {
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    /* nothing was kept */
  }
}

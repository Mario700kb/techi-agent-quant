// The global AI Assistant: one button on every page, a drawer that is closed at every load and never covers the stops, a chat that shows only what
// the server allows, approvals that always ask for a new password and code, and its settings page.
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "@testing-library/react";
import { PlainText } from "../components/assistant/AssistantPanel";
import { pageStrip } from "../components/assistant/dock";
import * as words from "../components/assistant/text";
import { RETRY_MS } from "../components/assistant/turn";
import { NAV } from "../components/Layout";
import { SQ } from "../lib/i18n-sq";
import { LEVEL } from "../pages/AssistantSettings";
import { assistantRoutes, CLOSED_STATE, CONVERSATION, READY_STATE, SCALPING, SETTINGS, SHA } from "./assistantData";
import { SAME_IN_BOTH_ALLOWED } from "./i18nAllowlist";
import { json, mockApi, renderApp, scenarios, type FetchCall } from "./render";

(globalThis as { keepFolds?: boolean }).keepFolds = true; // what is read without the operator opening anything

type Handler = (body: any) => Response; // eslint-disable-line @typescript-eslint/no-explicit-any
/** The scenario of the dashboard, the assistant's GET routes, and an answer per ``METHOD path`` for its writes. */
function serve(routes: Record<string, unknown>, writes: Record<string, Handler> = {}) {
  const { calls, fetchMock } = mockApi(scenarios.loaded, routes);
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1/assistant/", "");
    const write = writes[`${init?.method ?? "GET"} ${path}`];
    if (!write) return fetchMock(input, init);
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method: init?.method ?? "GET", url: `/api/v1/assistant/${path}`, body, headers: {} });
    return write(body);
  });
  return calls;
}
const of = (calls: FetchCall[], method: string, path: string) => calls.filter((c) => c.method === method && c.url.split("?")[0] === `/api/v1/assistant/${path}`);
const refused = (status: number, error: string): Handler => () => json({ error, field: null, message: `server: ${error}` }, status);

const button = () => screen.findByTestId("assistant-button");
const panel = () => document.getElementById("assistant-panel");
async function open() {
  await userEvent.click(await button());
  await screen.findByRole("textbox", { name: "Message" });
  return within(panel()!);
}
async function openChat() {
  const p = await open();
  await userEvent.click(p.getByRole("button", { name: "History" }));
  await userEvent.click(await p.findByRole("button", { name: /^Breakout ideas/ }));
  await p.findByText("Two ideas were tested.");
  return p;
}
/** A window of this width: jsdom has none. */
const width = (px: number) => vi.stubGlobal("matchMedia", (query: string) => ({
  matches: px <= Number(/max-width: (\d+)px/.exec(query)?.[1] ?? 0), addEventListener: () => undefined, removeEventListener: () => undefined }));

class Stream {
  static all: Stream[] = [];
  onerror: (() => void) | null = null;
  closed = false;
  private heard: Array<(event: MessageEvent<string>) => void> = [];
  constructor(public url: string) { if (url.includes("/assistant/")) Stream.all.push(this); }
  addEventListener(_: string, fn: (event: MessageEvent<string>) => void) { this.heard.push(fn); }
  say(event: object) { act(() => this.heard.forEach((fn) => fn({ data: JSON.stringify(event) } as MessageEvent<string>))); }
  close() { this.closed = true; }
}

beforeEach(() => {
  Stream.all = [];
  vi.stubGlobal("EventSource", Stream);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

describe("one button, one drawer", () => {
  it("shows nothing at all while the server has no assistant", async () => {
    for (const routes of [{ "assistant/state": { ...CLOSED_STATE, available: false } }, {}]) {
      const calls = serve(routes);
      const { unmount } = renderApp("/risk");
      await waitFor(() => expect(of(calls, "GET", "state")).toHaveLength(1));
      await screen.findAllByRole("button", { name: /Emergency stop/ });
      expect(screen.queryByTestId("assistant-button")).toBeNull();
      expect(panel()).toBeNull();
      unmount();
    }
  });

  it.each(NAV.map((item) => item.to))("%s: closed at load, exactly one button, only the state is read", async (route) => {
    const calls = serve(assistantRoutes(READY_STATE)); // two tasks wait for an approval: that opens nothing
    renderApp(route);
    const one = await button();
    expect(one).toHaveAttribute("aria-expanded", "false");
    expect(one).toHaveAccessibleName("AI Assistant: 2 tasks wait for your approval");
    expect(one).toHaveTextContent("AI2");
    expect(screen.getAllByTestId("assistant-button")).toHaveLength(1);
    expect(panel()).toBeNull();
    const read = new Set(calls.filter((c) => c.url.includes("/assistant/")).map((c) => c.url));
    expect([...read].filter((url) => url !== "/api/v1/assistant/state")).toEqual(route === "/settings/assistant" ? ["/api/v1/assistant/settings"] : []);
  });

  it("opens, and is closed by the button, the X and Escape; the focus returns to the button", async () => {
    serve(assistantRoutes(READY_STATE));
    renderApp("/");
    const one = await button();
    const ways = [() => userEvent.click(one), () => userEvent.click(within(panel()!).getByRole("button", { name: "Close the assistant" })), () => userEvent.keyboard("{Escape}")];
    for (const close of ways) {
      const p = await open();
      expect(one).toHaveAttribute("aria-expanded", "true");
      expect(one).toHaveAttribute("aria-controls", "assistant-panel");
      expect(p.getByRole("textbox", { name: "Message" })).toHaveFocus();
      await close();
      expect(panel()).toBeNull();
      expect(one).toHaveFocus();
    }
  });

  it("stays open with its conversation and draft while the operator changes pages; a new load is closed again", async () => {
    serve(assistantRoutes(READY_STATE));
    const { unmount } = renderApp("/");
    const p = await openChat();
    await userEvent.type(p.getByRole("textbox", { name: "Message" }), "half a question");
    expect(p.getByTestId("assistant-context")).toHaveTextContent("Context: Overview");
    const before = panel();
    await userEvent.click(within(screen.getAllByRole("navigation", { name: "Main" }).at(-1)!).getByRole("link", { name: "Risk Management" }));
    await waitFor(() => expect(screen.getByTestId("current-area")).toHaveTextContent("Risk Management"));
    expect(panel()).toBe(before); // the same element: a running answer goes on
    expect(p.getByRole("textbox", { name: "Message" })).toHaveValue("half a question");
    expect(p.getByText("Two ideas were tested.")).toBeInTheDocument();
    expect(p.getByTestId("assistant-context")).toHaveTextContent("Context: Risk Management");
    await userEvent.click(await button()); // closed and opened again: still there
    await userEvent.click(await button());
    expect(await screen.findByRole("textbox", { name: "Message" })).toHaveValue("half a question");
    expect(await screen.findByText("Two ideas were tested.")).toBeInTheDocument();
    unmount();
    renderApp("/");
    await button();
    expect(panel()).toBeNull();
    expect(Object.keys(window.localStorage).filter((key) => /assist/i.test(key))).toEqual([]);
  });
});

describe("the stops and the banners stay free", () => {
  it.each([["/trading/intraday"], ["/trading/scalping"], ["/risk"]])("%s: the drawer is a column next to the page, which is not inert", async (route) => {
    serve({ ...assistantRoutes(READY_STATE), scalping: SCALPING });
    renderApp(route);
    const stops = await screen.findAllByRole("button", { name: /Emergency stop/ });
    if (route === "/risk") await waitFor(() => expect(screen.getAllByRole("button", { name: /Emergency stop/ })).toHaveLength(2)); // both engines
    await open();
    const main = screen.getByRole("main");
    expect(panel()).toHaveAttribute("data-place", "beside");
    expect(panel()!.parentElement).toBe(main.parentElement);
    expect(panel()!.className).not.toMatch(/\bfixed\b|\babsolute\b/);
    expect(main).toHaveAttribute("data-beside");
    expect(main).not.toHaveAttribute("inert");
    for (const stop of [...stops, ...screen.getAllByRole("button", { name: /Emergency stop/ })]) expect(stop.closest("[data-keep=stop]"), "a stop is known to the strip").not.toBeNull();
  });

  it("full screen, and every width up to 1719 px, starts below the strip of the page", async () => {
    serve(assistantRoutes(READY_STATE));
    const { unmount } = renderApp("/risk");
    const p = await open();
    await userEvent.click(p.getByRole("button", { name: "Full screen" }));
    expect(panel()).toHaveAttribute("data-place", "below");
    expect(panel()!.previousElementSibling).toBe(screen.getByRole("main"));
    unmount();
    width(1440);
    renderApp("/risk");
    const q = await open();
    expect(panel()).toHaveAttribute("data-place", "below");
    expect(q.queryByRole("button", { name: "Full screen" })).toBeNull(); // no choice at this width
  });

  it("the strip reaches down to the last stop, and scrolls to it when the drawer needs the room", () => {
    expect(pageStrip([], [], 800)).toEqual({ height: 0, scroll: 0 });
    expect(pageStrip([200], [260], 800)).toEqual({ height: 276, scroll: 0 }); // the whole header of the engine
    expect(pageStrip([200, 500], [], 1300)).toEqual({ height: 516, scroll: 0 });
    expect(pageStrip([200, 700], [], 800)).toEqual({ height: 400, scroll: 316 }); // the drawer keeps half; the last stop is scrolled in
  });

  it("no hidden line inside the drawer can make the document longer: every scroller holds its own", async () => {
    serve(assistantRoutes(READY_STATE));
    renderApp("/trading/scalping");
    const p = await openChat();
    const check = () => {
      const scrollers = [...panel()!.querySelectorAll("[class*=overflow-y-auto]")];
      expect(scrollers.length).toBeGreaterThan(0);
      for (const el of scrollers) expect(el).toHaveClass("relative");
    };
    check();
    await userEvent.click(p.getByRole("button", { name: "Full screen" }));
    check();
    expect(screen.getByRole("main")).toHaveClass("relative", "overflow-y-auto");
  });

  it("on a phone it is the whole window: the sixth tab opens a dialog with its own close button", async () => {
    width(390);
    serve(assistantRoutes(READY_STATE));
    renderApp("/trading/scalping");
    const tabs = await screen.findByRole("navigation", { name: "Quick navigation" });
    expect(await within(tabs).findByTestId("assistant-button")).toBe(await button());
    await open();
    expect(screen.getByRole("dialog", { name: "AI Assistant" })).toHaveAttribute("aria-modal", "true");
    expect(document.body.style.overflow).toBe("hidden");
    await userEvent.click(within(panel()!).getByRole("button", { name: "Close the assistant" }));
    expect(panel()).toBeNull();
    expect(document.body.style.overflow).toBe("");
  });
});

describe("messages", () => {
  it("a blocked message shows why and where to look; a draft can be written, Send stays off", async () => {
    const calls = serve(assistantRoutes(CLOSED_STATE));
    renderApp("/");
    const p = await open();
    const why = await p.findByTestId("assistant-blocked");
    expect(why).toHaveTextContent("Connection not released");
    expect(why).toHaveTextContent("No automatic switch to API billing");
    expect(within(why).getByRole("link", { name: "Open AI Assistant settings" })).toHaveAttribute("href", "/settings/assistant");
    await userEvent.type(p.getByRole("textbox", { name: "Message" }), "for later{Enter}");
    expect(p.getByRole("textbox", { name: "Message" })).toHaveValue("for later\n");
    expect(p.getByRole("button", { name: "Send" })).toBeDisabled();
    expect(calls.filter((c) => c.method !== "GET" && c.url.includes("/assistant/"))).toEqual([]);
  });

  it("the usage limit says when it ends", async () => {
    serve(assistantRoutes({ ...READY_STATE, ready: false, blocked_by: "usage_limit", connection: { ...READY_STATE.connection, status: "limited", limit_resets_at: "2099-01-01T09:30:00Z" } }));
    renderApp("/");
    const p = await open();
    expect(await p.findByTestId("assistant-blocked")).toHaveTextContent(/Usage limit of the subscription reached.*2099-01-01 09:30:00/);
  });

  it("the first message makes a conversation of the chosen kind and names the page", async () => {
    const calls = serve(assistantRoutes(READY_STATE), {
      "POST conversations": () => json({ ...CONVERSATION, id: "c9", title: null, messages: 0 }, 201),
      "GET conversations/c9": () => json({ ...CONVERSATION, id: "c9", title: null, messages: [] }),
      "POST conversations/c9/messages": () => json({ turn_id: "u1", message_id: "m1" }, 202),
    });
    renderApp("/risk");
    const p = await open();
    await userEvent.click(p.getByRole("radio", { name: /^Research/ }));
    await userEvent.type(p.getByRole("textbox", { name: "Message" }), "What was tested?{Enter}");
    await waitFor(() => expect(of(calls, "POST", "conversations/c9/messages").map((c) => c.body)).toEqual([{ text: "What was tested?", page: "/risk" }]));
    expect(of(calls, "POST", "conversations").map((c) => c.body)).toEqual([{ kind: "research", title: null }]);
    await waitFor(() => expect(p.getByRole("textbox", { name: "Message" })).toHaveValue(""));
  });

  it.each([["licensed_data", /COMEX data/], ["date_outside_development", /outside the development data/]])("a message refused with %s stays in the field, with the reason", async (code, reason) => {
    serve(assistantRoutes(READY_STATE), { "POST conversations/c1/messages": refused(422, code) });
    renderApp("/");
    const p = await openChat();
    await userEvent.type(p.getByRole("textbox", { name: "Message" }), "a question");
    await userEvent.click(p.getByRole("button", { name: "Send" }));
    expect(await p.findByRole("alert")).toHaveTextContent(reason);
    expect(p.getByRole("textbox", { name: "Message" })).toHaveValue("a question");
  });

  it("counts the characters and refuses a text that is too long", async () => {
    serve(assistantRoutes({ ...READY_STATE, limits: { ...READY_STATE.limits, max_message_chars: 5 } }));
    renderApp("/");
    const p = await open();
    fireEvent.change(p.getByRole("textbox", { name: "Message" }), { target: { value: "12345678" } });
    expect(p.getByText("3 characters too many")).toBeInTheDocument();
    expect(p.getByRole("button", { name: "Send" })).toBeDisabled();
  });
});

describe("a running answer", () => {
  const running = { ...READY_STATE, active_turn: { id: "u1", conversation_id: "c1", status: "running" as const, started_at: null } };

  it("is streamed, taken up again after the last event, and replaced by its record", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let state: object = running;
    const calls = serve(assistantRoutes(running), { "GET state": () => json(state) });
    renderApp("/");
    const p = await open();
    await waitFor(() => expect(Stream.all).toHaveLength(1));
    expect(Stream.all[0]!.url).toBe("/api/v1/assistant/turns/u1/events?after=0");
    Stream.all[0]!.say({ n: 1, type: "status", status: "running" });
    Stream.all[0]!.say({ n: 2, type: "tool", name: "get_scalping_status", state: "refused" });
    Stream.all[0]!.say({ n: 3, type: "delta", text: "The engine " });
    expect(await p.findByText(/The engine/)).toBeInTheDocument();
    expect(p.getByText(/refused by the server/)).toBeInTheDocument();
    act(() => Stream.all[0]!.onerror!());
    expect(p.getByText(/The connection was interrupted/)).toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(RETRY_MS[0]! + 50));
    expect(Stream.all).toHaveLength(2);
    expect(Stream.all[0]!.closed).toBe(true);
    expect(Stream.all[1]!.url).toBe("/api/v1/assistant/turns/u1/events?after=3");
    Stream.all[1]!.say({ n: 3, type: "delta", text: "The engine " }); // sent twice, shown once
    Stream.all[1]!.say({ n: 4, type: "delta", text: "runs." });
    expect(p.getByText("The engine runs.")).toBeInTheDocument();
    state = READY_STATE;
    const reads = of(calls, "GET", "conversations/c1").length;
    Stream.all[1]!.say({ n: 5, type: "status", status: "complete" });
    await waitFor(() => expect(p.queryByText("The engine runs.")).toBeNull());
    expect(of(calls, "GET", "conversations/c1").length).toBeGreaterThan(reads);
    expect(Stream.all[1]!.closed).toBe(true);
    expect(p.getByRole("button", { name: "Send" })).toBeInTheDocument();
  });

  it("reads the record when the server no longer knows the answer", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let state: object = running;
    const calls = serve(assistantRoutes(running), { "GET state": () => json(state) });
    renderApp("/");
    const p = await open();
    await waitFor(() => expect(Stream.all).toHaveLength(1));
    state = READY_STATE; // it ended while the stream was away: 404 unknown_turn
    act(() => Stream.all[0]!.onerror!());
    await act(() => vi.advanceTimersByTimeAsync(RETRY_MS[0]! + 50));
    const reads = of(calls, "GET", "conversations/c1").length;
    act(() => Stream.all[1]!.onerror!());
    await waitFor(() => expect(of(calls, "GET", "conversations/c1").length).toBeGreaterThan(reads));
    await waitFor(() => expect(p.getByRole("button", { name: "Send" })).toBeInTheDocument());
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(Stream.all).toHaveLength(2); // not asked for again
  });

  it("is stopped with its own route", async () => {
    const calls = serve(assistantRoutes(running), { "POST turns/u1/stop": () => json({ status: "cancelled" }) });
    renderApp("/");
    const p = await open();
    await userEvent.click(await p.findByRole("button", { name: "Stop the answer" }));
    await waitFor(() => expect(of(calls, "POST", "turns/u1/stop")).toHaveLength(1));
  });
});

describe("tasks and approvals", () => {
  it("an approval shows the exact parameters and always asks for a new password and code", async () => {
    let answer: Handler = refused(409, "params_changed");
    const calls = serve({ ...assistantRoutes(READY_STATE), "assistant/settings": { ...SETTINGS, reauth_expires_at: "2099-01-01T00:00:00Z" } }, { "POST tasks/t1/approve": (body) => answer(body) }); // the window of an earlier confirmation is open
    renderApp("/");
    const p = await openChat();
    const card = await p.findByTestId("task-t1");
    expect(card).toHaveAttribute("data-decide");
    expect(card).toHaveTextContent("Your approval is needed");
    expect(within(card).getAllByText("Assistant's text")).toHaveLength(2); // name and note; the title is the server's
    expect(within(card).getByLabelText("Exact parameters")).toHaveTextContent(/"rules".*"atr": 1.5/);
    await userEvent.click(within(card).getByRole("button", { name: "Approve" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Approve this task?" }));
    expect(dialog.getByText(`sha256 ${SHA}`)).toBeInTheDocument();
    expect(dialog.getByLabelText("Exact parameters")).toHaveTextContent(/"atr": 1.5/);
    expect(of(calls, "POST", "tasks/t1/approve")).toEqual([]); // nothing is sent before the credentials
    expect(dialog.getByRole("button", { name: "Approve" })).toBeDisabled();
    const confirm = async (code: string) => {
      await userEvent.type(dialog.getByLabelText("Authenticator code"), code);
      await userEvent.click(dialog.getByRole("button", { name: "Approve" }));
    };
    await userEvent.type(dialog.getByLabelText("Password"), "secret");
    await confirm("123456");
    expect(await dialog.findByRole("alert")).toHaveTextContent("The parameters changed since you opened this task.");
    expect(of(calls, "POST", "tasks/t1/approve")[0]!.body).toEqual({ params_sha256: SHA, password: "secret", code: "123456" });
    answer = () => json({});
    await confirm("654321");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Approve this task?" })).toBeNull());
    expect(panel()).not.toBeNull();
  });

  it("Escape never closes the assistant under an open approval", async () => {
    serve(assistantRoutes(READY_STATE));
    renderApp("/");
    const p = await openChat();
    await userEvent.click(within(await p.findByTestId("task-t1")).getByRole("button", { name: "Approve" }));
    await screen.findByRole("dialog", { name: "Approve this task?" });
    await userEvent.type(screen.getByLabelText("Password"), "secret{Escape}");
    expect(screen.getByLabelText("Password")).toHaveValue("secret");
    expect(panel()).not.toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog", { name: "Approve this task?" })).toBeNull();
  });

  it("what the assistant may only prepare is a link to its own page; a running task is withdrawn", async () => {
    const calls = serve(assistantRoutes(READY_STATE), { "POST tasks/t3/withdraw": () => json({}) });
    renderApp("/");
    const p = await open();
    await userEvent.click(p.getByRole("button", { name: /^Tasks/ }));
    const prepared = within(await p.findByTestId("task-t2"));
    expect(prepared.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(prepared.getByRole("link", { name: "Open the page of the decision" })).toHaveAttribute("href", "/strategies");
    await userEvent.click(within(p.getByTestId("task-t3")).getByRole("button", { name: "Stop the task" }));
    await waitFor(() => expect(of(calls, "POST", "tasks/t3/withdraw")).toHaveLength(1));
  });

  it("deletes a conversation only after a second click", async () => {
    const calls = serve(assistantRoutes(READY_STATE), { "POST conversations/c1/delete": () => json({ deleted: true }) });
    renderApp("/");
    const p = await open();
    await userEvent.click(p.getByRole("button", { name: "History" }));
    await userEvent.click(await p.findByRole("button", { name: "Delete the conversation Breakout ideas" }));
    expect(of(calls, "POST", "conversations/c1/delete")).toEqual([]);
    await userEvent.click(within(p.getByRole("group", { name: "Delete this conversation?" })).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(of(calls, "POST", "conversations/c1/delete")).toHaveLength(1));
  });
});

describe("the assistant's text", () => {
  it("stays text: no HTML, no image, no link", () => {
    const text = "<img src=x onerror=alert(1)> <script>alert(1)</script> [a](https://example.org) ![b](https://example.org/x.png)\n**bold** `code`\n```js\n<b>x</b>\n```";
    const { container } = render(<PlainText text={text} />);
    expect(container.querySelectorAll("img, script, a, b, iframe")).toHaveLength(0);
    expect(container).toHaveTextContent("<img src=x onerror=alert(1)>");
    expect(container.querySelector("strong")).toHaveTextContent("bold");
    expect(container.querySelector("pre")).toHaveTextContent("<b>x</b>");
  });

  it("a link of the server leads only into this dashboard", () => {
    expect(words.inside("/strategies")).toBe("/strategies");
    for (const other of ["https://example.org", "//example.org", "/\\example.org", "javascript:alert(1)", null]) expect(words.inside(other)).toBeNull();
  });

  it("every word for a server code has its Albanian entry", () => {
    const all = [words.CONNECTION, words.BLOCKED, words.REASON, words.KIND, words.EXAMPLES, words.TASK_KIND, words.TASK_STATUS, words.MESSAGE_STATUS, words.TURN_END, words.TOOL_STATE, words.METHOD, words.REASONING,
      words.LANGUAGE, words.SCOPE, words.SCOPE_SHORT, words.CHOICE, words.PERMISSION, words.CHECK, words.CHECK_CODE, LEVEL].flatMap((map) => Object.values(map as Record<string, unknown>))
      .flatMap((v) => (typeof v === "string" ? [v] : Array.isArray(v) ? v : Object.entries(v as object).filter(([k]) => k !== "tone").map(([, x]) => x))) as string[];
    expect(all.filter((text) => !(text in SQ) && !(SAME_IN_BOTH_ALLOWED as unknown as { has?: (x: string) => boolean; includes?: (x: string) => boolean }).has?.(text))).toEqual([]);
  });
});

describe("Settings: AI Assistant", () => {
  const page = async (view: object = SETTINGS, writes: Record<string, Handler> = {}) => {
    const calls = serve({ ...assistantRoutes(), "assistant/settings": view }, writes);
    renderApp("/settings/assistant");
    return { calls, form: within(await screen.findByRole("form", { name: "Settings of the AI Assistant" })) };
  };
  const choices = (el: HTMLElement) => [...(el as HTMLSelectElement).options].map((o) => o.value);

  it("offers what the server offers, and shows what is locked as locked", async () => {
    const { form } = await page();
    expect(screen.getByText(/Nothing here changes the Intraday agents/)).toBeInTheDocument();
    expect(screen.queryByText(/DESIGN PREVIEW/i)).toBeNull();
    for (const [label, values] of [["Strategy drafts and code proposals", ["off", "allowed"]], ["Historical backtest and Shadow", ["off", "approval"]], ["Context scope", ["page_and_modules", "none"]], ["Conversation retention", ["7", "30", "90", "365"]]] as const)
      expect(choices(form.getByLabelText(label))).toEqual(values);
    expect(within(form.getByLabelText("Connection method")).getByRole("option", { name: /Anthropic API \(paid\) · locked/ })).toBeDisabled();
    expect(within(form.getByLabelText("Global chat")).getByRole("option", { name: "On" })).toBeDisabled(); // the connection is not verified
    expect(form.getByRole("button", { name: "Connect via official sign-in" })).toBeDisabled();
    expect(form.getByText("Paid API use is locked in code. It needs a separate decision of the operator.")).toBeInTheDocument();
    const orders = form.getByTestId("assistant-orders");
    expect(orders).toHaveTextContent("Blocked");
    expect(orders.querySelector("input, select, button")).toBeNull();
    for (const label of ["API fallback", "Job timeout"]) expect(form.queryByLabelText(label)).toBeNull(); // read-only text, not a field
    expect(form.getByText("Existing research limits")).toBeInTheDocument();
  });

  it("shows how to sign in on the server, who is connected and until when", async () => {
    const connection = { ...SETTINGS.connection, status: "not_connected" as const, released: true, reason: "not_signed_in" };
    const { form } = await page({ ...SETTINGS, connection });
    expect(form.getByText("Nobody is signed in to Claude on the server.")).toBeInTheDocument();
    expect(form.queryByText(/claude auth login/)).toBeNull();
    fireEvent.click(form.getByRole("button", { name: "Connect via official sign-in" }));
    const how = within(form.getByRole("region", { name: "Official sign-in on the server" }));
    expect(how.getByText("docker exec -it techi-assistant claude auth login")).toBeInTheDocument();
    expect(how.getByText(/Keep usage credits switched off/)).toBeInTheDocument();
    expect(form.queryByLabelText(/password|token|key/i)).toBeNull(); // the page never takes a credential of the provider
  });
  it("names the plan and the end of the sign-in", async () => {
    const connection = { ...SETTINGS.connection, status: "connected" as const, released: true, reason: null, account: "verified" as const, plan: "max", login_ends_at: "2027-01-20T10:00:00Z" };
    const { form } = await page({ ...SETTINGS, connection });
    expect(form.getByText("Verified · Claude Max")).toBeInTheDocument();
    expect(form.getByText(/The sign-in ends/)).toBeInTheDocument();
  });

  it("follows other choices of the server without a change here", async () => {
    const { form } = await page({ ...SETTINGS, options: { ...SETTINGS.options, permissions: { ...SETTINGS.options.permissions, paper: ["off"] }, job_timeout_minutes: [null, 30] } });
    expect(choices(form.getByLabelText("PAPER activation and configuration"))).toEqual(["approval", "off"]); // the stored value stays visible
    expect(choices(form.getByLabelText("Job timeout"))).toEqual(["null", "30"]);
  });

  it("tests the connection for free and shows the checks", async () => {
    const { calls, form } = await page(SETTINGS, { "POST connection/test": () => json({ connection: SETTINGS.connection, checks: SETTINGS.diagnostics.checks }) });
    await userEvent.click(form.getByRole("button", { name: "Test connection" }));
    expect(await form.findByText("Result of the test: Not configured")).toBeInTheDocument();
    expect(of(calls, "POST", "connection/test")).toHaveLength(1);
  });

  it("saves the whole document on its version", async () => {
    let view = SETTINGS;
    const { calls, form } = await page({}, { "GET settings": () => json(view), "PUT settings": (body) => { view = { ...SETTINGS, version: 4, settings: body.settings }; return json(view); } });
    expect(form.getByRole("button", { name: "Save settings" })).toBeDisabled();
    await userEvent.selectOptions(form.getByLabelText("Conversation retention"), "30");
    await userEvent.click(form.getByRole("button", { name: "Save settings" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Save the AI Assistant settings?" }));
    await userEvent.type(dialog.getByLabelText("Password"), "secret");
    await userEvent.type(dialog.getByLabelText("Authenticator code"), "123456");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(of(calls, "PUT", "settings").map((c) => c.body)).toEqual([{ settings: { ...SETTINGS.settings, retention_days: 30 }, base_version: 3, password: "secret", code: "123456" }]);
    expect(form.getByLabelText("Conversation retention")).toHaveValue("30");
  });

  it("a version conflict is said, and the newer version must be loaded first", async () => {
    let view = SETTINGS;
    const { form } = await page({}, { "GET settings": () => json(view), "PUT settings": (body) => { view = { ...SETTINGS, version: 4 }; return refused(409, "version_conflict")(body); } });
    await userEvent.selectOptions(form.getByLabelText("Reasoning"), "low");
    await userEvent.click(form.getByRole("button", { name: "Save settings" }));
    const dialog = within(await screen.findByRole("dialog"));
    await userEvent.type(dialog.getByLabelText("Password"), "secret");
    await userEvent.type(dialog.getByLabelText("Authenticator code"), "123456");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("The settings were changed somewhere else since you opened this page.");
    await userEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    expect(await form.findByText(/Version 4 is saved now/)).toBeInTheDocument();
    expect(form.getByLabelText("Reasoning")).toHaveValue("low"); // the edits are not thrown away in silence
    expect(form.getByRole("button", { name: "Save settings" })).toBeDisabled();
    await userEvent.click(form.getByRole("button", { name: "Load the saved version" }));
    expect(form.getByLabelText("Reasoning")).toHaveValue("high");
  });

  it("shows the audit log, newest entries only", async () => {
    const { form } = await page();
    await userEvent.click(form.getByRole("button", { name: "View audit log" }));
    expect(await screen.findByText("assistant.settings_saved")).toBeInTheDocument();
  });

  it("says when the assistant is off on the server", async () => {
    serve({}, { "GET settings": refused(404, "assistant_off") });
    renderApp("/settings/assistant");
    expect(await screen.findByText("The assistant is switched off on the server.")).toBeInTheDocument();
  });
});

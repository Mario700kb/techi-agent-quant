// The AI Control Center inside the assistant: honest states, whole approval cards, one chat with its research brief, recommendations, session reviews and settings.
import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import type { AssistantTask } from "../api/types";
import { refusal, taskBadge } from "../components/assistant/text";
import { SQ } from "../lib/i18n-sq";
import { AT, assistantRoutes, BRIEF, CARD, CONVERSATION, EXAMINED, NOTES, PROFILES, READY_STATE, RECOMMENDATION, REVIEW, SETTINGS, SHA, task, TASKS } from "./assistantData";
import { button, of, open, openChat, panel, refused, section, serve, type Handler } from "./assistantServe";
import { json, renderApp, scenarios } from "./render";

(globalThis as { keepFolds?: boolean }).keepFolds = true;
afterEach(() => { vi.unstubAllGlobals(); window.localStorage.clear(); });

const list = (tasks: AssistantTask[], more = false) => ({ ...assistantRoutes(READY_STATE), "assistant/tasks": { tasks, more } });
const chatWith = (messages: object[]) => ({ "assistant/conversations/c1": { ...CONVERSATION, messages: messages.map((m, i) => ({ id: `m${i + 1}`, seq: i + 1, role: "assistant", text: "Two ideas were tested.", at: AT, status: "complete", tools: [], refused: [], tasks: [], ...m })) } });
const ok = () => json({});

describe("states say what is true", () => {
  it("is green only for a real success, and a paused one reads paused", () => {
    const of = (patch: Partial<AssistantTask>) => taskBadge(task({ id: "x", ...patch }));
    for (const outcome of ["no_candidate", "inconclusive", "limit_reached"] as const) expect(of({ outcome }).tone, outcome).not.toBe("ok");
    expect(of({ outcome: null }).tone).toBe("neutral"); // finished, and nothing more is known
    expect(of({ outcome: "candidate_found" })).toEqual({ label: "Candidate found", tone: "ok" });
    expect(of({ state: "running", progress: { done: 1, total: 4, failed: 0, paused: true } }).label).toBe("Paused");
    expect(of({ state: "blocked", reason: "paused" }).label).toBe("Paused");
    for (const state of ["proposal", "draft", "awaiting_approval", "approved", "running", "failed", "cancelled", "blocked", "expired", "rejected", "accepted", "archived"] as const) expect(of({ state }).tone, state).not.toBe("ok");
  });

  it("shows outcome, reason and progress on the card", async () => {
    serve(list([
      task({ id: "a", outcome: "no_candidate" }), task({ id: "b", state: "failed", reason: "no_draft", kind: "research_brief" }),
      task({ id: "c", state: "running", progress: { done: 3, total: 8, failed: 1, paused: true }, actions: ["stop"] }),
    ]));
    renderApp("/");
    const p = await section("Tasks");
    expect(within(await p.findByTestId("task-a")).getByTestId("task-state")).toHaveTextContent("No candidate");
    expect(p.getByTestId("task-b")).toHaveTextContent("The research session ended without a draft that passes the checks.");
    const c = within(p.getByTestId("task-c"));
    expect(c.getByTestId("task-state")).toHaveTextContent("Paused");
    expect(c.getByText(/3 of 8 runs finished/)).toHaveTextContent("1 failed");
    expect(c.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "3");
  });

  it("links the draft of a brief that failed after it was stored, and calls an unchecked diversity unchecked", async () => {
    const unchecked = { ...CARD, diversity: { level: "not_checked" as const, mechanism: "range_breakout", same_mechanism: null, records: [] } };
    serve(list([
      task({ id: "a", state: "failed", reason: "runtime_failed", kind: "research_brief", link: "/strategies" }),
      task({ id: "b", state: "failed", reason: "interrupted", kind: "research_brief" }),
      task({ id: "c", state: "draft", kind: "research_brief", link: "/strategies", card: unchecked }),
    ]));
    renderApp("/");
    const p = await section("Tasks");
    const a = within(await p.findByTestId("task-a"));
    expect(a.getByTestId("task-state")).toHaveTextContent("Failed");
    expect(a.getByRole("link", { name: "Open the draft" })).toHaveAttribute("href", "/strategies");
    expect(within(p.getByTestId("task-b")).queryByRole("link")).toBeNull();
    expect(p.getByTestId("task-b")).toHaveTextContent("It was interrupted");
    expect(p.getByTestId("task-c")).toHaveTextContent("Not checked");
  });

  it.each(["already_registered", "paid_campaign", "chat_closed", "still_open", "not_accepted"])("has its own words for the refusal %s, in both languages", (code) => {
    const text = refusal(new ApiError(409, "/x", { error: code, message: "server words" }), (words) => words);
    expect(text).toBeTruthy();
    expect(SQ[text!]).toBeTruthy();
  });

  it("asks before a running campaign is stopped, and says that it cannot be resumed", async () => {
    const calls = serve(assistantRoutes(READY_STATE), { "POST tasks/t3/withdraw": ok });
    renderApp("/");
    const p = await section("Tasks");
    const stop = within(await p.findByTestId("task-t3")).getByRole("button", { name: "Stop the task" });
    await userEvent.click(stop);
    let dialog = within(await screen.findByRole("dialog", { name: "Stop this campaign for good?" }));
    expect(dialog.getByText(/A stopped campaign cannot be resumed\./)).toBeInTheDocument();
    expect(dialog.getByRole("button", { name: "Let it run" })).toHaveFocus(); // the harmless choice
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Stop this campaign for good?" })).toBeNull();
    expect(panel()).not.toBeNull();
    expect(of(calls, "POST", "tasks/t3/withdraw")).toEqual([]);
    expect(stop).toHaveFocus();
    await userEvent.click(stop);
    dialog = within(await screen.findByRole("dialog", { name: "Stop this campaign for good?" }));
    await userEvent.click(dialog.getByRole("button", { name: "Stop it for good" }));
    await waitFor(() => expect(of(calls, "POST", "tasks/t3/withdraw").map((c) => c.body)).toEqual([{ confirm: true }]));
  });

  it("a refused decision says why at its own card", async () => {
    serve(list([task({ id: "a", state: "proposal", kind: "job_cancel", actions: ["withdraw"] })]), { "POST tasks/a/withdraw": refused(409, "task_not_open") });
    renderApp("/");
    const p = await section("Tasks");
    await userEvent.click(within(await p.findByTestId("task-a")).getByRole("button", { name: "Withdraw" }));
    expect(await within(p.getByTestId("task-a")).findByRole("alert")).toHaveTextContent("This task no longer waits for a decision.");
  });

  it("loads older tasks by the last one it has", async () => {
    const calls = serve({ ...list(TASKS, true), "assistant/tasks:older": { tasks: [task({ id: "old", title: "Backtest of March", created_at: "2026-03-01T00:00:00Z" })], more: false } });
    renderApp("/");
    const p = await section("Tasks");
    await userEvent.click(await p.findByRole("button", { name: "Show older" }));
    expect(await p.findByTestId("task-old")).toBeInTheDocument();
    const url = new URL(calls.find((c) => c.url.includes("before="))!.url, "http://x");
    expect(Object.fromEntries(url.searchParams)).toMatchObject({ group: "work", before: TASKS.at(-1)!.created_at });
    await waitFor(() => expect(p.queryByRole("button", { name: "Show older" })).toBeNull());
  });
});

describe("links of a result", () => {
  const campaigns = {
    "research/campaigns": { campaigns: ["rc-0041", "rc-0042"].map((key) => ({ key, version: 1, name: `Name ${key}`, mode: "existing", status: "completed", strategies: 1, outcome: null, evaluation: null, recovery_of: null, created_at: AT })),
      preset: null, generation: { available: true, reason: "ok", models: [], templates: [] }, limits_max: {}, trial_accounting: { n_raw: 1, n_sel: 1, binding: "N_sel", format: "techi-trial-accounting/2" }, exploratory_label: "x", statuses: [], actions: [] },
  };
  it("switches the campaign also when the research view is already open", async () => {
    const calls = serve({ ...assistantRoutes(READY_STATE), ...campaigns });
    renderApp("/research?view=campaigns&campaign=rc-0041");
    const read = (key: string) => calls.filter((c) => c.url === `/api/v1/research/campaigns/${key}`).length;
    await waitFor(() => expect(read("rc-0041")).toBeGreaterThan(0));
    const p = await section("Tasks");
    const link = within(await p.findByTestId("task-t3")).getByRole("link", { name: "Follow it on its page" });
    expect(link).toHaveAttribute("href", "/research?campaign=rc-0042");
    expect(read("rc-0042")).toBe(0);
    await userEvent.click(link);
    await waitFor(() => expect(read("rc-0042")).toBeGreaterThan(0));
  });

  it("a PAPER candidate leads to its own strategy, never to a foreign address", async () => {
    serve(list([TASKS[1]!, task({ id: "bad", link: "https://example.org" })]));
    renderApp("/");
    const p = await section("Tasks");
    expect(within(await p.findByTestId("task-t2")).getByRole("link", { name: "Open the strategy page" })).toHaveAttribute("href", "/strategies/v2");
    expect(within(p.getByTestId("task-bad")).queryByRole("link")).toBeNull();
  });
});

describe("the approval card", () => {
  it("lays out everything the decision is about, without raw JSON", async () => {
    serve(assistantRoutes(READY_STATE));
    renderApp("/");
    const p = await openChat();
    const root = await p.findByTestId("task-t1");
    const card = within(root).getByTestId("task-card");
    for (const text of ["SF-XAU-M5-BRK-001 v0.1", "XAUUSD · M5", "range breakout", "SF-XAU-M5-MOM-001 v0.5", "Entry BUY", "hh10", "Stop loss (× ATR)", "07:00", "Risk per trade1 %", "Daily loss at most3.5 %", "IC Markets Standard", "base · combined stress",
      "310 (N_sel) · 1200 (N_raw)", "311 (N_sel) · 1204 (N_raw)", "This mechanism was tested before", "Ten-bar breakout", "Development", "can run", "cannot run", "v03.41.0-rc1"]) expect(card).toHaveTextContent(text);
    expect(card).toHaveTextContent(/Session range SF-XAU-M15-BRK-002 · Not measured yet · another timeframe/); // planned only: no failure
    expect(root.textContent).not.toMatch(/[{}[\]]|":/);
    expect(within(root).getByText(`sha256 ${SHA}`)).toBeInTheDocument();
    expect(within(card).getByText("Written by the assistant").parentElement).toHaveTextContent("Hypothesis");
  });

  it("hides no parameter of an indicator, an entry, an exit or a filter", async () => {
    serve(assistantRoutes(READY_STATE));
    renderApp("/");
    const card = within(await (await openChat()).findByTestId("task-t1")).getByTestId("task-card");
    for (const text of ["bb_up = bollinger(20, close)", "Bandupper", "Band width (k)2.5", "asia = session_high(1, close)", "Clocklondon", "From01:15", "Until06:45", "slow = ema(200, close)", "TimeframeH1", "Once perleg",
      "Largest stop distance3 × atr14", "15:55", "Spread limitabove_hour_p95", "From07:00", "without the current bar"]) expect(card).toHaveTextContent(text);
    expect(card).not.toHaveTextContent("Take profit (R)"); // null: not used
  });

  it("shows a field this page has never heard of, on the card and in the approval", async () => {
    const rules = structuredClone(CARD.rules!) as { indicators: Record<string, object>; entries: Array<{ all: object[] }>; exits: object; filters: object };
    Object.assign(rules.indicators.bb_up!, { zz_indicator: "i-1" });
    Object.assign(rules.entries[0]!, { zz_entry: 0 });
    Object.assign(rules.entries[0]!.all[0]!, { zz_condition: "c-1" });
    Object.assign(rules.exits, { zz_exit: { zz_deep: "x-1" } });
    Object.assign(rules.filters, { zz_filter: false });
    Object.assign(rules, { zz_rule: "r-1" });
    const card = { ...CARD, rules, plan: { ...CARD.plan, zz_plan: "p-1" }, diversity: { ...CARD.diversity!, same_variant: 2 }, zz_part: "a-1" };
    serve(list([{ ...TASKS[0]!, card }]));
    renderApp("/");
    const p = await section("Tasks");
    const all = ["zz indicatori-1", "zz entry0", "zz conditionc-1", "zz deepx-1", "zz filterNo", "zz ruler-1", "zz planp-1", "zz parta-1", "Versions with the same variant2"];
    for (const text of all) expect(within(await p.findByTestId("task-t1")).getByTestId("task-card")).toHaveTextContent(text);
    await userEvent.click(p.getByRole("button", { name: "Approve" }));
    const dialog = await screen.findByRole("dialog", { name: "Approve this task?" });
    for (const text of all) expect(within(dialog).getByTestId("task-card")).toHaveTextContent(text);
  });

  it("stopping a brief says that a stored draft is kept", async () => {
    serve(list([{ ...BRIEF, state: "running", actions: ["stop"] }]));
    renderApp("/");
    const p = await section("Tasks");
    await userEvent.click(await p.findByRole("button", { name: "Stop the task" }));
    expect(await screen.findByRole("dialog", { name: "Stop writing this draft?" })).toHaveTextContent("A draft that was already stored is kept; otherwise none is written.");
  });

  it("reads the lists again after an approval whose answer was lost, so that it is not offered twice", async () => {
    let done = false;
    serve(assistantRoutes(READY_STATE), {
      "GET tasks": () => json({ tasks: [done ? { ...TASKS[0]!, state: "running", actions: ["stop"] } : TASKS[0]!], more: false }),
      "POST tasks/t1/approve": () => { done = true; throw new TypeError("network"); },
    });
    renderApp("/");
    const p = await section("Tasks");
    await userEvent.click(await p.findByRole("button", { name: "Approve" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Approve this task?" }));
    await userEvent.type(dialog.getByLabelText("Password"), "secret");
    await userEvent.type(dialog.getByLabelText("Authenticator code"), "123456");
    await userEvent.click(dialog.getByRole("button", { name: "Approve" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("The request failed");
    await waitFor(() => expect(within(p.getByTestId("task-t1")).queryByRole("button", { name: "Approve" })).toBeNull());
    expect(within(p.getByTestId("task-t1")).getByRole("button", { name: "Stop the task" })).toBeInTheDocument();
  });

  it("a comparison that could not be made is not called new", async () => {
    serve(list([{ ...TASKS[0]!, card: { ...TASKS[0]!.card, diversity: { level: "not_checked" } } }]));
    renderApp("/");
    const p = await section("Tasks");
    await userEvent.click(within(await p.findByTestId("task-t1")).getByText("Details"));
    expect(p.getByTestId("task-t1")).toHaveTextContent("Not checked");
    expect(p.getByTestId("task-t1")).not.toHaveTextContent("New mechanism");
  });

  it("a card whose release changed offers no approval and says why", async () => {
    serve(list([{ ...TASKS[0]!, state: "blocked", reason: "platform_changed", actions: ["withdraw"] }]));
    renderApp("/");
    const p = await section("Tasks");
    const card = within(await p.findByTestId("task-t1"));
    expect(card.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(card.getByText(/The release or the settings changed since this was prepared/)).toBeInTheDocument();
  });

  it("stopping a campaign by an approval says that it is final", async () => {
    serve(list([task({ id: "stop", kind: "campaign_action", state: "awaiting_approval", actions: ["approve", "reject"], params: { campaign: "rc-0042", action: "cancel" }, card: { action: { campaign: "rc-0042", action: "cancel" } } })]));
    renderApp("/");
    const p = await section("Tasks");
    await userEvent.click(within(await p.findByTestId("task-stop")).getByRole("button", { name: "Approve" }));
    expect(await screen.findByRole("dialog", { name: "Approve this task?" })).toHaveTextContent("A stopped campaign cannot be resumed.");
  });
});

describe("one chat", () => {
  it("goes on with an analysis that a limit cut short, only when the operator asks", async () => {
    const limit = { kind: "calls", calls: 40, read: ["a.one"], unread: ["a.two", "a.three"] };
    const calls = serve({ ...assistantRoutes(READY_STATE), ...chatWith([{ limit }, { role: "notice", text: "A notice of the server." }]) }, { "POST conversations/c1/messages": () => json({ turn_id: "t9" }) });
    renderApp("/");
    const p = await openChat();
    expect(await p.findByText("The analysis may not be finished")).toBeInTheDocument();
    expect(p.getByText(/The answer used its tool calls\./)).toHaveTextContent("Studies not read: 2.");
    expect(of(calls, "POST", "conversations/c1/messages")).toEqual([]); // never by itself
    await userEvent.click(p.getByRole("button", { name: "Continue the analysis" }));
    await waitFor(() => expect(of(calls, "POST", "conversations/c1/messages").map((c) => c.body)).toEqual([{ text: "Continue the analysis.", intent: "continue", page: "/" }]));
  });

  it("names the studies a finished continuation did not read, and blames no limit", async () => {
    serve({ ...assistantRoutes(READY_STATE), ...chatWith([{ limit: { kind: "studies", calls: 1, read: ["a.one"], unread: ["a.two"] } }]) });
    renderApp("/");
    const p = await openChat();
    expect(await p.findByText(/Studies not read: 1\./)).not.toHaveTextContent(/The answer (used|reached)/);
    expect(p.getByRole("button", { name: "Continue the analysis" })).toBeEnabled();
  });

  it("says why a continuation is offered also when no study is left", async () => {
    serve({ ...assistantRoutes(READY_STATE), ...chatWith([{ limit: { kind: "studies", calls: 1, read: ["a.one"], unread: [] } }]) });
    renderApp("/");
    expect(await (await openChat()).findByText(/This answer did not reach its end\./)).toBeInTheDocument();
  });

  it("offers no continuation for an older answer or a finished one", async () => {
    serve({ ...assistantRoutes(READY_STATE), ...chatWith([{ limit: { kind: "time", calls: 12, read: [], unread: [] } }, { text: "All of it." , limit: null }]) });
    renderApp("/");
    const p = await openChat();
    expect(await p.findByText("All of it.")).toBeInTheDocument();
    expect(p.queryByText("The analysis may not be finished")).not.toBeInTheDocument();
  });

  it("shows refused tools as refused also after a reload", async () => {
    serve({ ...assistantRoutes(READY_STATE), ...chatWith([{ tools: ["get_scalping_status"], refused: ["get_terminals"] }]) });
    renderApp("/");
    const p = await openChat();
    expect(p.getByText("get_terminals").textContent).toContain("refused by the server");
    expect(p.getByText("get_scalping_status").textContent).not.toContain("refused");
  });

  it("a research brief says what happens and is confirmed without a password", async () => {
    const calls = serve({ ...list([BRIEF]), ...chatWith([{ tasks: ["b1"] }]) }, { "POST tasks/b1/confirm": ok });
    renderApp("/");
    const p = await openChat();
    const card = within(await p.findByTestId("task-b1"));
    expect(card.getByTestId("brief-what")).toHaveTextContent(/A separate research session writes one draft.*1 of 5 used in 24 hours.*Nothing is registered or tested/);
    expect(card.getByText(/The mechanism was chosen in a chat that has seen results/)).toBeInTheDocument();
    await userEvent.click(card.getByRole("button", { name: "Confirm: write one draft" }));
    await waitFor(() => expect(of(calls, "POST", "tasks/b1/confirm").map((c) => c.body)).toEqual([{ params_sha256: SHA }]));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("the separate session is shown, and the message waits in the field", async () => {
    serve(assistantRoutes({ ...READY_STATE, background: { kind: "research", task_id: "b1", conversation_id: "c1", status: "running", started_at: AT } as never }));
    renderApp("/");
    const p = await open();
    expect(p.getByTestId("assistant-background")).toHaveTextContent("A separate research session is writing one draft.");
    await userEvent.type(p.getByRole("textbox", { name: "Message" }), "wait");
    expect(p.getByRole("button", { name: "Send" })).toBeDisabled();
  });

  it("one card per task, at its last mention; a notice is no answer of the assistant", async () => {
    serve({ ...list([BRIEF, TASKS[2]!]), ...chatWith([{ tasks: ["b1"] }, { role: "notice", text: "The draft is ready.", tasks: ["b1"] }]) });
    renderApp("/");
    const p = await openChat();
    const notice = p.getByTestId("assistant-notice");
    expect(notice).toHaveTextContent("The draft is ready.");
    expect(p.getAllByTestId("task-b1")).toHaveLength(1);
    expect(within(notice).getByTestId("task-b1")).toBeInTheDocument();
    expect(p.getByText("The card of this task stands further below.")).toBeInTheDocument();
  });

  it("discusses any task, and names the page and the open campaign", async () => {
    const calls = serve({ ...assistantRoutes(READY_STATE) }, { "POST conversations/c1/messages": () => json({ turn_id: "u1", message_id: "m2" }, 202) });
    vi.stubGlobal("EventSource", class { addEventListener() { /* silent */ } close() { /* silent */ } });
    renderApp("/research?view=campaigns&campaign=rc-0041");
    const p = await openChat();
    await userEvent.click(within(await p.findByTestId("task-t1")).getByRole("button", { name: "Discuss" }));
    expect(p.getByTestId("assistant-about")).toHaveTextContent("Register and test SF-XAU-M5-BRK-001");
    await userEvent.type(p.getByRole("textbox", { name: "Message" }), "Why this one?{Enter}");
    await waitFor(() => expect(of(calls, "POST", "conversations/c1/messages").map((c) => c.body)).toEqual([{ text: "Why this one?", about: "t1", page: "/research", focus: "rc-0041" }]));
    await waitFor(() => expect(p.queryByTestId("assistant-about")).toBeNull()); // for one message only
  });

  it("an earlier research chat is read only: the next message begins a general chat", async () => {
    const old = { ...CONVERSATION, kind: "research" as const };
    const calls = serve({ ...assistantRoutes(READY_STATE), "assistant/conversations": { conversations: [old] }, "assistant/conversations/c1": { ...old, messages: [{ id: "m1", seq: 1, role: "assistant", text: "Two ideas were tested.", at: AT, status: "complete", tools: [], tasks: [] }] } }, {
      "POST conversations": () => json({ ...CONVERSATION, id: "c2" }, 201), "GET conversations/c2": () => json({ ...CONVERSATION, id: "c2", messages: [] }), "POST conversations/c2/messages": () => json({ turn_id: "u1", message_id: "m2" }, 202) });
    vi.stubGlobal("EventSource", class { addEventListener() { /* silent */ } close() { /* silent */ } });
    renderApp("/");
    const p = await openChat();
    expect(p.getByText(/This earlier chat can only be read/)).toBeInTheDocument();
    await userEvent.type(p.getByRole("textbox", { name: "Message" }), "Go on{Enter}");
    await waitFor(() => expect(of(calls, "POST", "conversations/c2/messages")).toHaveLength(1));
    expect(of(calls, "POST", "conversations").map((c) => c.body)).toEqual([{ kind: "general", title: null }]);
  });
});

describe("what survives, and what the closed button says", () => {
  it("keeps the unsent text and the chat over a reload, closed again; signing out clears them", async () => {
    serve(assistantRoutes(READY_STATE));
    const first = renderApp("/");
    const p = await openChat();
    await userEvent.type(p.getByRole("textbox", { name: "Message" }), "half a question");
    first.unmount();
    renderApp("/settings");
    await button();
    expect(panel()).toBeNull();
    const q = await open();
    expect(q.getByRole("textbox", { name: "Message" })).toHaveValue("half a question");
    expect(await q.findByText("Two ideas were tested.")).toBeInTheDocument();
    expect(window.sessionStorage.getItem("techi.assistant")).toContain("half a question");
    await userEvent.click(q.getByRole("button", { name: "Close the assistant" }));
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(window.sessionStorage.getItem("techi.assistant")).toBeNull());
  });

  it("after a session that ended, the same operator finds the text again and another one does not", async () => {
    const kept = { owner: "operator", selected: "c1", draft: "half a question", about: { id: "r1", title: "Measure" }, view: "chat" };
    window.sessionStorage.setItem("techi.assistant", JSON.stringify(kept));
    serve(assistantRoutes(READY_STATE));
    const first = renderApp("/");
    expect((await open()).getByRole("textbox", { name: "Message" })).toHaveValue("half a question");
    first.unmount();
    window.sessionStorage.setItem("techi.assistant", JSON.stringify({ ...kept, owner: "somebody else" }));
    renderApp("/");
    const p = await open();
    expect(p.getByRole("textbox", { name: "Message" })).toHaveValue("");
    expect(p.queryByTestId("assistant-about")).toBeNull();
    expect(p.queryByText("Two ideas were tested.")).toBeNull();
    expect(window.sessionStorage.getItem("techi.assistant")).not.toContain("half a question"); // gone, not only hidden
  });

  it("says that an answer is written, that it has ended, and what waits; it never opens itself", async () => {
    let state: object = { ...READY_STATE, active_turn: { id: "u1", conversation_id: "c1", status: "running", started_at: AT } };
    serve(assistantRoutes(READY_STATE), { "GET state": () => json(state) });
    const { client } = renderApp("/");
    const one = await button();
    expect(one).toHaveAccessibleName("AI Assistant: 2 tasks wait for your approval · an answer is being written");
    expect(within(one).getByTestId("assistant-sign")).toHaveTextContent("Writing");
    state = READY_STATE;
    await act(() => client.invalidateQueries({ queryKey: ["assistant", "state"] }));
    await waitFor(() => expect(one).toHaveAccessibleName("AI Assistant: 2 tasks wait for your approval · the last answer or draft has ended"));
    expect(panel()).toBeNull();
    await open();
    expect(one).toHaveAccessibleName("AI Assistant: 2 tasks wait for your approval"); // seen
  });
});

describe("AI Recommendations", () => {
  const start = async (tasks = NOTES, writes: Record<string, Handler> = {}) => {
    vi.stubGlobal("EventSource", class { addEventListener() { /* silent */ } close() { /* silent */ } });
    const calls = serve({ ...assistantRoutes(READY_STATE), "assistant/tasks:recommendations": { tasks, more: false } }, {
      "POST conversations": () => json({ ...CONVERSATION, id: "c9" }, 201), "GET conversations/c9": () => json({ ...CONVERSATION, id: "c9", messages: [] }), "POST conversations/c9/messages": () => json({ turn_id: "u1", message_id: "m1" }, 202), ...writes });
    renderApp("/");
    const p = await open();
    expect(calls.some((c) => c.url.includes("group=recommendations"))).toBe(false); // read only while the section is open
    await userEvent.click(p.getByRole("button", { name: /^Recommendations/ }));
    await waitFor(() => expect(calls.some((c) => c.url.includes("group=recommendations"))).toBe(true));
    return { calls, p, sent: () => of(calls, "POST", "conversations/c9/messages").map((c) => c.body) };
  };

  it("shows every field, the expectation as an expectation, and that evidence is missing", async () => {
    const { p } = await start();
    const row = await p.findByTestId("note-r1");
    expect(row).toHaveTextContent(/Trading analysis.*High priority.*Waits for you.*Not enough evidence/);
    await userEvent.click(row);
    const detail = await p.findByTestId("recommendation");
    const r = RECOMMENDATION.recommendation!;
    for (const text of [r.problem, r.evidence, r.cause.text, r.improvement, r.expected_effect, r.technical_risk, r.cost, r.test_method, r.operator_action, "Suspected", "Scalping by session", "get_scalping_period", "Cost study", "Small"]) expect(detail).toHaveTextContent(text);
    expect(within(detail).getByText("An expectation, not a proven result").closest("div")).toHaveTextContent(r.expected_effect);
    expect(detail).toHaveTextContent("Treat it as a question to examine, not as a finding.");
    expect(within(detail).getByText("Written by the assistant")).toBeInTheDocument();
  });

  it("shows what was found, changed and measured, and never calls written code a success", async () => {
    const note = { ...RECOMMENDATION, examined: EXAMINED };
    const measured = { cases: 3, enough: false, without_a_named_limit: 1, by_cause: [{ code: "overload", cause: "pass_seconds_commit", n: 2 }] };
    const { p, calls } = await start([note], { "GET tasks/r1": () => json({ ...note, examined: { ...EXAMINED, measured } }) });
    expect(calls.some((c) => c.url.includes("assistant/tasks/r1"))).toBe(false); // the counts are read for an open entry only
    await userEvent.click(await p.findByTestId("note-r1"));
    const box = await p.findByTestId("examined");
    expect(await within(box).findByText("3 of 20 cases recorded, too few to conclude anything")).toBeInTheDocument();
    for (const text of ["Partly right", "Being measured", "Exits are late.", "Not confirmed", "Every exit records its delay.", "No limit was changed.", "None was named.", "Overload: slow pass, writing to the database: 2",
      "Without a named limit: 1", "v9.9.9", "abcdef12", "AQ #39", "Written code is no success. How it ended is recorded by you."]) expect(box).toHaveTextContent(text);
    expect(box).not.toHaveTextContent("Worked");
  });

  it("says that the work waits for the operator, and that a release is not installed", async () => {
    const { p } = await start([{ ...RECOMMENDATION, examined: { ...EXAMINED, stage: "implemented", installed_since: null, waits_for_operator: "Run it with your own key." } }]);
    await userEvent.click(await p.findByTestId("note-r1"));
    const box = await p.findByTestId("examined");
    for (const text of ["Written, not installed", "Run it with your own key.", "not installed", "It begins when the release is installed."]) expect(box).toHaveTextContent(text);
  });

  it("filters by category, priority and state", async () => {
    const other = { ...RECOMMENDATION, id: "r2", title: "Remove a duplicate read", recommendation: { ...RECOMMENDATION.recommendation!, category: "system" as const, priority: "low" as const } };
    const gone = { ...RECOMMENDATION, id: "r3", title: "Old idea", state: "archived" as const, actions: [] };
    const { p } = await start([RECOMMENDATION, other, gone]);
    await p.findByTestId("note-r1");
    expect(p.queryByTestId("note-r3")).toBeNull();
    await userEvent.selectOptions(p.getByLabelText("Category"), "system");
    expect(p.queryByTestId("note-r1")).toBeNull();
    expect(p.getByTestId("note-r2")).toBeInTheDocument();
    await userEvent.selectOptions(p.getByLabelText("Priority"), "high");
    expect(p.getByText("Nothing matches the filters")).toBeInTheDocument();
    await userEvent.selectOptions(p.getByLabelText("Category"), "");
    await userEvent.selectOptions(p.getByLabelText("State"), "archived");
    expect(p.getByTestId("note-r3")).toBeInTheDocument();
  });

  it("invents nothing: without one it says so", async () => {
    const { p } = await start([]);
    expect(await p.findByText("No new recommendation supported by evidence.")).toBeInTheDocument();
  });

  it("looks for improvements with its own intent", async () => {
    const { p, sent } = await start([]);
    await userEvent.click(p.getByRole("button", { name: "Look for improvements" }));
    await waitFor(() => expect(sent()).toEqual([{ text: "Look for improvements of the whole system.", intent: "recommendations", page: "/" }]));
    expect(p.getByRole("button", { name: /^Chat/ })).toHaveAttribute("aria-pressed", "true"); // the answer is in the chat
  });

  it.each([["Prepare for research", /^Prepare a research brief for this recommendation: Measure/], ["Turn into a task", /^Turn this recommendation into a task: Measure/]])("%s is a chat message about it", async (name, text) => {
    const { p, sent } = await start();
    await userEvent.click(await p.findByTestId("note-r1"));
    await userEvent.click(await p.findByRole("button", { name }));
    await waitFor(() => expect(sent()).toEqual([{ text: expect.stringMatching(text), about: "r1", page: "/" }]));
  });

  it("is accepted, rejected with a reason, archived, and its outcome is recorded", async () => {
    const accepted = { ...RECOMMENDATION, id: "r4", state: "accepted" as const, actions: ["record_outcome", "archive"] as AssistantTask["actions"], related: { recommendation_id: null, task_ids: ["t3"] } };
    const { p, calls } = await start([RECOMMENDATION, accepted], { "POST tasks/r1/confirm": ok, "POST tasks/r1/reject": ok, "POST tasks/r4/archive": ok, "POST tasks/r4/outcome": ok });
    await userEvent.click(await p.findByTestId("note-r1"));
    await userEvent.click(await p.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(of(calls, "POST", "tasks/r1/confirm").map((c) => c.body)).toEqual([{ params_sha256: SHA }]));
    await waitFor(() => expect(p.getByRole("button", { name: "Reject" })).toBeEnabled());
    await userEvent.click(p.getByRole("button", { name: "Reject" }));
    await userEvent.type(within(await screen.findByRole("dialog", { name: "Reject this recommendation?" })).getByLabelText("Reason (optional)"), "Too small");
    await userEvent.click(within(screen.getByRole("dialog", { name: "Reject this recommendation?" })).getByRole("button", { name: "Reject" }));
    await waitFor(() => expect(of(calls, "POST", "tasks/r1/reject").map((c) => c.body)).toEqual([{ reason: "Too small" }]));
    await userEvent.click(p.getByRole("button", { name: "All recommendations" }));
    await userEvent.click(await p.findByTestId("note-r4"));
    expect(within(await p.findByRole("region", { name: "What came out of it" })).getByTestId("task-t3")).toBeInTheDocument(); // the linked task is followed
    await userEvent.click(p.getByRole("button", { name: "Record the outcome" }));
    const dialog = within(await screen.findByRole("dialog", { name: "How did it end?" }));
    expect(dialog.getByRole("button", { name: "Record" })).toBeDisabled();
    await userEvent.click(dialog.getByRole("radio", { name: "It did not work" }));
    await userEvent.click(dialog.getByRole("button", { name: "Record" }));
    await waitFor(() => expect(of(calls, "POST", "tasks/r4/outcome").map((c) => c.body)).toEqual([{ outcome: "did_not_work", note: null }]));
    await waitFor(() => expect(p.getByRole("button", { name: "Archive" })).toBeEnabled());
    await userEvent.click(p.getByRole("button", { name: "Archive" }));
    await waitFor(() => expect(of(calls, "POST", "tasks/r4/archive")).toHaveLength(1));
  });

  it("shows how it ended, and a failure is not green", async () => {
    const ended = { ...RECOMMENDATION, state: "accepted" as const, actions: ["archive"] as AssistantTask["actions"], recommendation: { ...RECOMMENDATION.recommendation!, result: { outcome: "did_not_work" as const, source: "campaign" as const, campaign: "rc-0042", note: null, at: AT } } };
    const { p } = await start([ended]);
    await userEvent.click(await p.findByTestId("note-r1"));
    const how = await p.findByRole("region", { name: "How it ended" });
    expect(how).toHaveTextContent(/It did not work.*From the result of campaign rc-0042/);
  });
});

describe("the review of a session", () => {
  it("asks for the latest session, or for the chosen date", async () => {
    vi.stubGlobal("EventSource", class { addEventListener() { /* silent */ } close() { /* silent */ } });
    const bodies: unknown[] = [];
    serve(assistantRoutes(READY_STATE), { "POST conversations": () => json({ ...CONVERSATION, id: "c9" }, 201), "GET conversations/c9": () => json({ ...CONVERSATION, id: "c9", messages: [] }),
      "POST conversations/c9/messages": (body) => { bodies.push(body); return json({ turn_id: "u1", message_id: "m1" }, 202); } });
    const first = renderApp("/");
    let p = await section("Recommendations");
    await userEvent.click(p.getByRole("button", { name: "Review the session" }));
    await waitFor(() => expect(bodies).toEqual([{ text: "Review the latest trading session.", intent: "session_review", page: "/" }]));
    first.unmount();
    window.sessionStorage.clear();
    renderApp("/");
    p = await section("Recommendations");
    fireEvent.change(p.getByLabelText("Date of the session"), { target: { value: "2026-12-23" } });
    await userEvent.click(p.getByRole("button", { name: "Review the session" }));
    await waitFor(() => expect(bodies[1]).toEqual({ text: "Review the trading session of 2026-12-23.", intent: "session_review", session: "2026-12-23", page: "/" }));
  });

  it("keeps facts, hypotheses, defects and missing evidence apart, improvements by priority, and names the next step", async () => {
    serve(assistantRoutes(READY_STATE));
    renderApp("/");
    const p = await section("Recommendations");
    await userEvent.click(await p.findByTestId("note-v1"));
    const review = within(await p.findByTestId("session-review"));
    const v = REVIEW.review!;
    for (const [name, text] of [["Facts", v.facts[0]!.text], ["Hypotheses", v.hypotheses[0]!.text], ["Defects", v.defects[0]!.text], ["Not enough evidence", v.insufficient[0]!.text], ["What was learned", v.learned[0]!], ["The next step", v.next_step!]] as const)
      expect(review.getByRole("region", { name }), name).toHaveTextContent(text);
    expect(review.getByRole("region", { name: "Facts" })).not.toHaveTextContent(v.hypotheses[0]!.text);
    const improvements = review.getByRole("region", { name: "Improvements, most important first" });
    expect(improvements.textContent!.indexOf("Measure the exits.")).toBeLessThan(improvements.textContent!.indexOf("Show the gap on the page."));
    await userEvent.click(within(improvements).getByRole("button", { name: "Open the recommendation" }));
    expect(await p.findByTestId("recommendation")).toBeInTheDocument();
  });
});

describe("settings", () => {
  const page = async (writes: Record<string, Handler> = {}) => {
    const calls = serve(assistantRoutes(), writes);
    renderApp("/settings/assistant");
    return { calls, form: within(await screen.findByRole("form", { name: "Settings of the AI Assistant" })) };
  };

  it("a profile fills in the permissions; another choice is Custom; the change is visible until it is saved or discarded", async () => {
    const { form } = await page();
    expect(form.getByRole("radio", { name: /^System Operator/ })).toBeChecked();
    expect(form.getByTestId("assistant-save")).not.toHaveTextContent("Not saved yet");
    await userEvent.click(form.getByRole("radio", { name: /^Observer/ }));
    expect(form.getByLabelText("Strategy drafts")).toHaveValue("off");
    expect(form.getByLabelText("Registration and historical tests")).toHaveValue("off");
    expect(form.getByTestId("assistant-save")).toHaveTextContent("Not saved yet");
    await userEvent.selectOptions(form.getByLabelText("Strategy drafts"), "allowed");
    expect(form.getByRole("radio", { name: /^Custom/ })).toBeChecked();
    await userEvent.click(form.getByRole("button", { name: "Discard changes" }));
    expect(form.getByRole("radio", { name: /^System Operator/ })).toBeChecked();
    expect(form.getByTestId("assistant-save")).not.toHaveTextContent("Not saved yet");
  });

  it("shows both quotas, refuses a value outside the range, and saves with password and code", async () => {
    const { calls, form } = await page({ "PUT settings": (body) => json({ ...SETTINGS, version: 4, settings: body.settings }) });
    const drafts = form.getByLabelText("Drafts in 24 hours: Limit");
    expect(drafts).toHaveValue(5);
    expect(form.getByText("Counted by the server from the record: deleting a chat or a draft gives nothing back")).toBeInTheDocument();
    fireEvent.change(drafts, { target: { value: "99" } });
    expect(form.getByRole("button", { name: "Save settings" })).toBeDisabled();
    fireEvent.change(drafts, { target: { value: "3" } });
    const calls1 = form.getByLabelText("Tool calls in one answer"), kept = form.getByLabelText("Calls kept for recommendations");
    expect([calls1, kept].map((x) => (x as HTMLInputElement).value)).toEqual(["40", "6"]);
    fireEvent.change(calls1, { target: { value: "81" } });
    expect(form.getByRole("button", { name: "Save settings" })).toBeDisabled();
    fireEvent.change(calls1, { target: { value: "60" } });
    await userEvent.click(form.getByRole("radio", { name: /^Research & Development/ }));
    await userEvent.click(form.getByRole("button", { name: "Save settings" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Save the AI Assistant settings?" }));
    await userEvent.type(dialog.getByLabelText("Password"), "secret");
    await userEvent.type(dialog.getByLabelText("Authenticator code"), "123456");
    await userEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(of(calls, "PUT", "settings").map((c) => c.body)).toEqual([{ settings: { ...SETTINGS.settings, drafts_per_day: 3, calls_per_answer: 60, permissions: PROFILES.research }, base_version: 3, password: "secret", code: "123456" }]));
  });
});

describe("what is read", () => {
  it("reads the recommendations once for a chat with thirty of them, and once more when something changed", async () => {
    const notes = Array.from({ length: 30 }, (_, i) => ({ ...RECOMMENDATION, id: `n${i}`, title: `Idea ${i}` }));
    let state: object = READY_STATE;
    const calls = serve({ ...assistantRoutes(READY_STATE), "assistant/tasks:recommendations": { tasks: notes, more: true }, "assistant/tasks/old1": { ...RECOMMENDATION, id: "old1", title: "An older idea" },
      ...chatWith([{}, ...notes.map((x) => ({ text: x.title, tasks: [x.id] })), { text: "And one more.", tasks: ["old1"] }]) }, { "GET state": () => json(state) });
    const { client } = renderApp("/");
    const p = await openChat();
    expect(await p.findByTestId("task-n29")).toBeInTheDocument();
    expect(await p.findByTestId("task-old1")).toBeInTheDocument(); // on no page that was read: read by its id
    const reads = () => calls.filter((c) => c.method === "GET" && c.url.includes("/assistant/tasks")).map((c) => c.url.replace("/api/v1/assistant/", ""));
    const lists = () => reads().filter((url) => url.includes("group=recommendations")).length, single = () => reads().filter((url) => url.startsWith("tasks/"));
    expect(lists()).toBe(1);
    expect(single()).toEqual(["tasks/old1"]);
    state = { ...READY_STATE, open_recommendations: 7 };
    await act(() => client.invalidateQueries({ queryKey: ["assistant", "state"] }));
    await waitFor(() => expect(lists()).toBe(2));
    expect(single()).toEqual(["tasks/old1"]);
  });

  it("sends only a campaign key the server takes", async () => {
    const calls = serve({ ...assistantRoutes(READY_STATE), "research/campaigns": { campaigns: [] } }, { "POST conversations/c1/messages": () => json({ turn_id: "u1", message_id: "m1" }) });
    renderApp("/research?view=campaigns&campaign=rc-123");
    const p = await openChat();
    expect(p.getByTestId("assistant-context")).not.toHaveTextContent("rc-123");
    await userEvent.type(p.getByRole("textbox", { name: "Message" }), "Why?{Enter}");
    await waitFor(() => expect(of(calls, "POST", "conversations/c1/messages")).toHaveLength(1));
    expect(of(calls, "POST", "conversations/c1/messages")[0]!.body).not.toHaveProperty("focus");
  });
});

describe("Albanian", () => {
  const albanian = () => {
    const data = structuredClone(scenarios.loaded);
    (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    return data;
  };

  it("reads the server's titles, summaries, notices and reasons in Albanian", async () => {
    const work = [{ ...TASKS[0]!, title: "Register and test SF-XAU-M5-BRK-001 0.1" }, { ...BRIEF, title: "Research brief: breakout_level XAUUSD M5 scalping", summary: "A separate session writes one draft from this brief. It registers nothing and tests nothing.",
      card: { brief: { ...BRIEF.card!.brief, mechanism_means: "trade with a break of the N-bar high / low" }, evidence: { closed_family: "OD-57: no new scalping study on completed M1 and M5 candles without the operator's own decision",
        baseline: "A profit after all costs (G1), and more than 95 % of 200 random strategies with the same number of trades, sides, holding times and costs (G2). Beating chance alone is no edge.",
        standing: "Exploratory: development data that earlier studies have used. It can refuse an idea; only an independent period can confirm one.", new_information: "Measured in ATR" } }, ai_text: ["evidence.new_information"] },
      task({ id: "stop", kind: "campaign_action", title: "Cancel rc-0042", state: "awaiting_approval", actions: ["approve", "reject"], card: { action: { campaign: "rc-0042", action: "cancel" } } })];
    const review = { ...REVIEW, title: "Session review 2026-12-24" };
    serve({ ...assistantRoutes(READY_STATE), "assistant/tasks": { tasks: work, more: false }, "assistant/tasks:recommendations": { tasks: [review, RECOMMENDATION], more: false }, ...chatWith([
      { role: "notice", text: "The research session of 'Research brief: breakout_level XAUUSD M5 scalping' ended without a draft (no_draft)." },
      { role: "notice", text: "The research session stored the draft SF-XAU-M5-A1 (draft_id d1). Can the data run it: yes. Seen before: known_mechanism, 3 related studies." },
      { tasks: ["t1", "b1", "stop", review.id, "r1"] }]) }, {}, albanian());
    renderApp("/");
    await userEvent.click(await button());
    await userEvent.click(await screen.findByRole("button", { name: "Historiku" }));
    await userEvent.click(await screen.findByRole("button", { name: /^Breakout ideas/ }));
    const chat = await screen.findByRole("log");
    const test = await within(chat).findByTestId("task-t1");
    expect(test).toHaveTextContent("Regjistro dhe testo SF-XAU-M5-BRK-001 0.1");
    expect(test).toHaveTextContent("si version të pandryshueshëm dhe kryen 4 backtest-e");
    expect(test).toHaveTextContent("nuk ka dataset të regjistruar");
    const brief = within(chat).getByTestId("task-b1");
    expect(brief).toHaveTextContent("Përmbledhje për kërkim: breakout_level");
    expect(brief).toHaveTextContent("tregton në drejtim të thyerjes së majës");
    expect(brief).toHaveTextContent(/Familje e mbyllur.*OD-57: asnjë studim i ri.*Çfarë ka të re.*Shkruar nga asistenti.*Measured in ATR.*Matet kundrejt.*Fitim pas të gjitha kostove.*Vlera e provës.*Eksploruese/);
    expect(within(chat).getByTestId("task-stop")).toHaveTextContent(/Ndal.*fushatën.*: rc-0042/);
    expect(await within(chat).findByTestId(`task-${review.id}`)).toHaveTextContent("Rishikimi i seancës 2026-12-24");
    expect(within(chat).getByTestId("task-r1")).toHaveTextContent(RECOMMENDATION.title); // the assistant's words
    const notices = within(chat).getAllByTestId("assistant-notice").map((x) => x.textContent);
    expect(notices[0]).toContain("Sesioni i kërkimit për 'Përmbledhje për kërkim: breakout_level XAUUSD M5 scalping' përfundoi pa draft (no_draft).");
    expect(notices[1]).toContain("A mund ta testojnë të dhënat: po. Parë më parë: mekanizëm i njohur, 3 studime");
    await userEvent.click(within(brief).getByRole("button", { name: "Diskuto" }));
    expect(screen.getByTestId("assistant-about")).toHaveTextContent("Përmbledhje për kërkim: breakout_level");
  });

  it("reads in Albanian, and the assistant's own words stay as they were written", async () => {
    const data = structuredClone(scenarios.loaded);
    (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    serve(assistantRoutes(READY_STATE), {}, data);
    renderApp("/risk");
    await userEvent.click(await button());
    await userEvent.click(await screen.findByRole("button", { name: /^Rekomandimet/ }));
    await userEvent.click(await screen.findByTestId("note-r1"));
    const detail = await screen.findByTestId("recommendation");
    expect(detail).toHaveTextContent("Pritshmëri, jo rezultat i provuar");
    expect(detail).toHaveTextContent(RECOMMENDATION.recommendation!.problem);
    expect(within(detail).getByRole("button", { name: "Prano" })).toBeInTheDocument();
  });
});

// F4 (wave 4): the operator actions inbox (page, navigation badge) and F6a: the legacy factory campaign tools are
// behind an explicit disclosure with a "use Strategy Research" notice.
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { OperatorAction, OperatorActionsView, ResearchOverview } from "../api/types";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const base = scenarios.loaded["operator/actions"] as OperatorActionsView;

function action(over: Partial<OperatorAction>): OperatorAction {
  return {
    id: "operator_start:campaign:rc-0040:campaign_start", gate: "operator_start", kind: "campaign_start", severity: "action",
    title: "Start the draft campaign DRAFT-X", title_msg: { code: "operator_actions.campaign_start", params: { campaign: "DRAFT-X" } },
    detail: null, target: { type: "campaign", id: "rc-0040", label: "DRAFT-X" }, link: "/research?campaign=rc-0040",
    reauth_required: true, performed_by: "dashboard", executable: false, blocked: null, blocked_msg: null, since: "2026-12-09T10:00:00Z",
    ...over,
  };
}

const INBOX: OperatorActionsView = {
  ...base,
  count: 3,
  blocked_count: 1,
  optional_count: 1,
  actions: [
    action({ id: "ea_control:ea_portfolio:ea-1:ea_emergency_stopped", gate: "ea_control", kind: "ea_emergency_stopped", severity: "critical",
      title: "EA portfolio EA-1 is EMERGENCY STOPPED", title_msg: { code: "operator_actions.ea_emergency_stopped", params: { portfolio: "EA-1" } },
      target: { type: "ea_portfolio", id: "ea-1", label: "EA-1" }, link: "/control" }),
    action({}),
    action({ id: "dataset_admission:campaign:rc-0041:campaign_dataset", gate: "dataset_admission", kind: "campaign_dataset", performed_by: "host_command",
      title: "RC-41: robustness waits for a compatible registered development dataset", detail: "no compatible registered dataset for 2 development candidate(s)",
      title_msg: { code: "operator_actions.campaign_dataset", params: { campaign: "RC-41" } }, link: "/research?campaign=rc-0041" }),
    action({ id: "promotion_approval:approval_request:7:approval_decision", gate: "promotion_approval", kind: "approval_decision", severity: "blocked",
      title: "Decide approval request #7: mark_paper_eligible of SF-X 0.1",
      title_msg: { code: "operator_actions.approval_pending", params: { request: 7, action: "mark_paper_eligible", strategy: "SF-X", version: "0.1" } },
      blocked: "promotion is disabled on this server (MAQ_API_ENABLE_PROMOTION)",
      blocked_msg: { code: "operator_actions.blocked_promotion_disabled", params: {} }, link: "/strategies?tab=manager&version=" + "c".repeat(64) }),
    action({ id: "operator_ai_budget:campaign:rc-0042:campaign_continuation", gate: "operator_ai_budget", kind: "campaign_continuation", severity: "info",
      title: "RC-42: Continue Research needs a new model and AI budget",
      title_msg: { code: "operator_actions.campaign_continuation", params: { campaign: "RC-42" } }, link: "/research?campaign=rc-0042" }),
  ],
  gates: base.gates.map((g) => ({ ...g, count: ({ ea_control: 1, operator_start: 1, dataset_admission: 1 } as Record<string, number>)[g.id] ?? 0,
    optional: g.id === "operator_ai_budget" ? 1 : 0 })),
};

it("the navigation badge shows the open actions (blocked ones excluded) and disappears at zero", async () => {
  mockApi(scenarios.loaded, { "operator/actions": INBOX });
  renderApp("/risk");
  const badges = await screen.findAllByTestId("nav-actions-badge");
  const counted = badges.filter((b) => b.textContent === "3"); // the collapsed sidebar shows a dot with the same label
  expect(counted.length).toBeGreaterThan(0);
  expect(badges.every((b) => b.getAttribute("aria-label") === "3 operator actions waiting")).toBe(true);
});

it("no badge without open actions", async () => {
  const { calls } = mockApi(scenarios.loaded, { "operator/actions": { ...base, count: 0, blocked_count: 1, actions: [INBOX.actions[3]] } });
  renderApp("/risk");
  await waitFor(() => expect(calls.some((c) => c.url === "/api/v1/operator/actions")).toBe(true));
  expect(screen.queryByTestId("nav-actions-badge")).toBeNull();
  expect(screen.getAllByRole("link", { name: /^Operator actions/i })[0]).toHaveAttribute("href", "/actions");
});

it("the actions page lists every action with its gate, deep link and reauth flag; it executes nothing", async () => {
  const { calls } = mockApi(scenarios.loaded, { "operator/actions": INBOX });
  renderApp("/actions");
  const list = await screen.findByTestId("operator-actions");
  // the open actions first; one that is not possible now has a chip of its own. A row opens to what it needs.
  const body = () => within(list).getAllByRole("row").slice(1);
  expect(body()).toHaveLength(4);
  for (const button of within(list).getAllByRole("button", { name: "Details" })) fireEvent.click(button);
  const all = body();
  const rows = [0, 2, 4, 6].map((i) => all[i]!), more = [1, 3, 5, 7].map((i) => all[i]!); // a row, and what it opened to
  expect(rows[0]).toHaveTextContent("EA portfolio EA-1 is EMERGENCY STOPPED");
  expect(within(rows[0]!).getByText("Critical")).toBeInTheDocument();
  expect(within(rows[0]!).getByRole("link", { name: "Open" })).toHaveAttribute("href", "/control");
  expect(within(more[1]!).getByText("Re-authentication required")).toBeInTheDocument();
  expect(within(rows[1]!).getByRole("link", { name: "Open" })).toHaveAttribute("href", "/research?campaign=rc-0040");
  expect(within(more[2]!).getByText("Host command")).toBeInTheDocument();
  expect(within(more[2]!).getByText(/no compatible registered dataset/)).toBeInTheDocument();
  expect(screen.getByText("Register a compatible dataset: 1")).toBeInTheDocument();
  expect(within(rows[3]!).getByText("Optional")).toBeInTheDocument();
  expect(screen.getByText("New AI budget (Continue Research): 0 (+1 optional)")).toBeInTheDocument();
  expect(screen.getByText("Native evidence (Windows): 0")).toBeInTheDocument(); // a policy gate listed by the server
  expect(screen.getByText(/never performs an action/)).toBeInTheDocument();
  fireEvent.click(within(list).getByRole("button", { name: /^Not possible now/ }));
  expect(within(body()[0]!).getByText("Not possible now")).toBeInTheDocument();
  fireEvent.click(within(list).getByRole("button", { name: "Details" }));
  expect(within(list).getByText(/promotion is disabled/)).toBeInTheDocument();
  expect(calls.filter((c) => c.method !== "GET" && c.url !== "/api/v1/auth/logout")).toEqual([]);
});

it("the actions page has an empty state", async () => {
  mockApi(scenarios.loaded);
  renderApp("/actions");
  expect(await screen.findByText("Nothing waits for you")).toBeInTheDocument();
});

const LEGACY: ResearchOverview = {
  versions: [], backtests: [], artifacts: [], candidates: [], activity: [], cost_profiles: [], accounting: [],
  chain: { rows: 0, ok: true, first_bad: null, head: null },
  campaigns: [],
} as unknown as ResearchOverview;

it("F6a: the legacy factory campaign tools sit behind an explicit disclosure that points to Strategy Research", async () => {
  mockApi(scenarios.loaded, { "factory/research": LEGACY, "factory/strategies": { versions: [], bundled: [] }, "factory/cost-profiles": [] });
  renderApp("/advanced?tab=factory-campaigns");
  expect(await screen.findByText("Legacy: use Strategy Research")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open Strategy Research" })).toHaveAttribute("href", "/research");
  expect(screen.queryByRole("button", { name: "Pre-register a campaign" })).toBeNull();
  const toggle = screen.getByRole("button", { name: "Show legacy tools" });
  expect(toggle).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(toggle);
  expect(await screen.findByRole("button", { name: "Pre-register a campaign" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Hide legacy tools" })).toHaveAttribute("aria-expanded", "true");
});

it("the overview lists only actions that block progress (never optional or blocked ones)", async () => {
  mockApi(scenarios.loaded, { "operator/actions": INBOX });
  renderApp("/");
  const notice = await screen.findByTestId("overview-actions");
  expect(within(notice).getAllByRole("listitem")).toHaveLength(3);
  expect(within(notice).queryByText(/Continue Research needs/)).toBeNull();
  expect(within(notice).queryByText(/Decide approval request/)).toBeNull();
});

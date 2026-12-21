// v03.24.1 (AF21-08, AF21-09): a preliminary approval is never shown as an execution, and the two daily limits are told apart.
import { screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { FusionOverviewView } from "../api/fusion2";
import type { Page, PaperExecution, SignalView } from "../api/types";
import { PAPER_CODE, RISK_STEP } from "../components/paperExecution";
import { signalMarkers } from "../components/market";
import { explainFusion } from "../pages/Signals";
import { SQ } from "../lib/i18n-sq";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());
const signals = scenarios.loaded.signals as Page<SignalView>;
const steps = (...s: Array<PaperExecution["steps"][number]["state"]>): PaperExecution["steps"] => (["fusion", "risk", "entry", "paper"] as const).map((key, i) => ({ key, state: s[i]! }));
const refused: PaperExecution = {
  status: "REJECTED", code: "reward_risk_below_minimum", reason: "reward/risk 0.69 below the minimum 1", trade_id: null, trade_status: null, ledger: "baseline_paper",
  facts: { proposed_stop_distance: 6, effective_stop_distance: 17.4846, target_distance: 12, reward_risk: 0.69, min_reward_risk: 1 }, steps: steps("passed", "passed", "stopped", "not_reached"),
};
const signal = (paper: PaperExecution | null): SignalView => ({ ...signals.items[0]!, id: "s-1", simulated: false, research_action: "SELL", final_action: "SELL", risk_outcome: "approved", paper_execution: paper });
const show = (paper: PaperExecution | null) => mockApi(scenarios.loaded, { signals: { ...signals, items: [signal(paper)], total: 1 }, "signals/s-1": signal(paper), "signals/:id": signal(paper) });

it("shows an approved signal that was refused at the entry as refused, with the reason and the distances", async () => {
  show(refused);
  renderApp("/signals/s-1");
  const path = await within(await screen.findByRole("dialog")).findByTestId("paper-path");
  expect(within(path).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
    "1 · AI Fusion decisionSELL", "2 · Preliminary risk approvalPassed", "3 · Final entry checkStopped here", "4 · PAPER resultREJECTED",
  ]);
  expect(path).toHaveTextContent("The target is too close for the final stop");
  expect(path).toHaveTextContent("17.48");
  expect(path).toHaveTextContent("0.69");
  expect(screen.getByTestId("fusion-explanation")).toHaveTextContent("No PAPER position was opened: The target is too close");
  expect(within(path.closest("[role=dialog]") as HTMLElement).queryByText("Approved")).not.toBeInTheDocument();
});

it.each([
  ["EXECUTED", "opened", "EXECUTED"], ["REJECTED", "kill_switch", "REJECTED"], ["NOT_EXECUTED", "position_already_open", "NOT EXECUTED"],
  ["PENDING", "pending", "PENDING"], ["UNKNOWN", "not_recorded", "UNKNOWN"],
] as const)("names the result %s in the signal list", async (status, code, label) => {
  show({ ...refused, status, code, facts: {}, steps: steps("passed", "passed", "unknown", "unknown") });
  renderApp("/signals?view=history");
  const row = await waitFor(() => {
    const found = screen.getAllByText("Pre-approved").map((x) => x.closest("tr")).find(Boolean);
    if (!found) throw new Error("no signal row yet");
    return found;
  });
  expect(within(row).getByText(label)).toBeInTheDocument();
});

it("says nothing about the result when the server sends none", async () => {
  show(null);
  renderApp("/signals/s-1");
  const text = await screen.findByTestId("fusion-explanation");
  expect(text).not.toHaveTextContent("PAPER position");
  const dialog = within(text.closest("[role=dialog]") as HTMLElement);
  for (const label of ["EXECUTED", "REJECTED"]) expect(dialog.queryByText(label)).not.toBeInTheDocument();
});

it("tells the limit of the schedule from the hard limit of each AI account", async () => {
  const base = scenarios.loaded["fusion2/overview"] as FusionOverviewView;
  mockApi(scenarios.loaded, { "fusion2/overview": { ...base, budget: { ...base.budget, used_today: 30, max_per_day: 44, left_today: 14, provider_calls: [{ agent: "claude", used_today: 31, limit: 48 }] } } });
  renderApp("/signals");
  expect(await screen.findByText("Scheduled analyses left today")).toBeInTheDocument();
  expect(screen.getByText("31 / 48")).toBeInTheDocument();
  expect(screen.getByText("30 / 44")).toBeInTheDocument();
  expect(screen.getByText(/counts every analysis, scheduled or manual/)).toBeInTheDocument();
});

it("has an Albanian text for every reason", () => {
  for (const text of [...Object.values(PAPER_CODE), ...Object.values(RISK_STEP)]) expect(SQ[text], text).toBeTruthy();
});

it.each([["UNKNOWN", "not_recorded", "PAPER result not recorded"], ["PENDING", "pending", "PAPER result pending"]] as const)("never claims that no position exists when the result is %s", async (status, code, marker) => {
  const paper: PaperExecution = { ...refused, status, code, reason: null, facts: {}, steps: steps("passed", "passed", "unknown", "unknown") };
  expect(explainFusion(signal(paper))).not.toMatch(/No PAPER position was opened|A PAPER position was opened/);
  expect(explainFusion(signal(paper))).toContain(PAPER_CODE[code]);
  expect(signalMarkers([signal(paper)])[0]!.paper).toBe(marker);
  expect(signalMarkers([signal(refused)])[0]!.paper).toBe("no PAPER position");
  expect(signalMarkers([signal(null)])[0]!.paper).toBeUndefined();
});

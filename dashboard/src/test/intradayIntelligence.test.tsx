import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AgentView } from "../api/types";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const REASON = "paused after 3 permanent errors in a row (last: HTTP 402); asked again after 2026-12-24 02:00 UTC, or once its account is tested or changed in Settings → AI Providers";

it("shows a paused agent with its reason, and its availability apart from its validity", async () => {
  const agents = (scenarios.loaded["agents"] as AgentView[]).map((a) => a.id !== "nvidia" ? a : {
    ...a, enabled: true, configured: true, paused_until: "2026-12-24T02:00:00Z", analysis_selectable: false, analysis_reason: REASON,
    stats: { ...a.stats, success_rate: 0.6, availability_rate: 0.9, validity_rate: 0.667, left_out: 4 },
  });
  mockApi({ ...scenarios.loaded, agents });
  renderApp("/agents");
  const row = (await screen.findAllByText(REASON))[0]!.closest("tr")!; // in the first table, nothing to open
  expect(within(row).getByText("Paused")).toBeInTheDocument();
  expect(within(row).getByText("90.0")).toBeInTheDocument();
  expect(within(row).getByText("66.7")).toBeInTheDocument();
  const fold = await screen.findByText("Run an analysis, readiness and every run");
  fireEvent.click(fold);
  const card = (await screen.findAllByText(REASON)).at(-1)!.closest("section")!;
  expect(within(card).getByText("Paused")).toBeInTheDocument();
  expect(card).toHaveTextContent(/Success60\.?0?%/);
  expect(card).toHaveTextContent(/Answered90\.?0?%/);
  expect(card).toHaveTextContent(/Usable answers66\.7%|Usable answers67%/);
});

const frequency = {
  fused: { runs: 10, buy: 2, sell: 1, hold: 7, hold_share: 0.7 },
  hold_reasons: { quorum_not_met: 4 }, refused_entries: { reward_risk_below_minimum: 1, no_fresh_quote: 2 },
  directional_decisions: 3, opened_paper: 0, conversion_rate: 0, by_epoch: [], runs_considered: 10,
  agents: [{ agent_id: "gemini", outputs: 10, buy: 3, sell: 4, hold: 2, failed: 1, hold_share: 0.2222, left_out: 2,
    availability_rate: 0.8333, validity_rate: 0.9, hold_reasons: { no_setup: 1, not_stated: 1 } }],
};

it("keeps the agents' reasons, the ensemble's reasons and the refused entries apart", async () => {
  mockApi(scenarios.loaded, { "ai-diagnostics": { ...(scenarios.loaded["ai-diagnostics"] as object), frequency } });
  renderApp("/diagnostics");
  const own = await screen.findByRole("region", { name: "Agents' own reasons for HOLD" });
  expect(await within(own).findByText("No setup 1 · No reason stated 1")).toBeInTheDocument();
  expect(within(own).queryByText("Quorum not met")).toBeNull();
  const card = await screen.findByRole("region", { name: "Signal frequency" });
  expect(within(card).queryByText(/No reason stated/)).toBeNull();
  expect(within(card).getByText("Quorum not met")).toBeInTheDocument();
  expect(within(card).getByText("Reward/risk below the minimum")).toBeInTheDocument();
});

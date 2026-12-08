import { screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

const iso = (secondsAgo: number) => new Date(Date.now() - secondsAgo * 1000).toISOString();

it("shows the real host health report with its checks (AQ #14)", async () => {
  mockApi(scenarios.loaded, {
    "host-health": {
      configured: true, available: true, stale: false, generated_at: iso(60), age_seconds: 60, status: "warn",
      checks: [
        { name: "gateway_data", status: "ok", detail: "newest market snapshot 1 s old" },
        { name: "disk", status: "warn", detail: "max 72.0 % used" },
        { name: "sandbox_image", status: "crit", detail: "pinned sandbox image sha256:9694c83d is missing locally" },
      ],
    },
  });
  renderApp("/health");
  const section = await screen.findByRole("region", { name: "Host health checks" });
  expect(await within(section).findByText("Market data (gateway)")).toBeInTheDocument();
  expect(within(section).getByText("newest market snapshot 1 s old")).toBeInTheDocument();
  expect(within(section).getAllByText("Warning").length).toBeGreaterThan(0);
  expect(within(section).getByText("Sandbox image")).toBeInTheDocument();
});

it("says not configured instead of inventing data", async () => {
  mockApi(scenarios.loaded, {
    "host-health": { configured: false, available: false, stale: false, generated_at: null, age_seconds: null, status: null, checks: [] },
  });
  renderApp("/health");
  const section = await screen.findByRole("region", { name: "Host health checks" });
  expect(await within(section).findByText("Not configured")).toBeInTheDocument();
  expect(within(section).getByText("The host health report is not connected.")).toBeInTheDocument();
});

it("flags a stale report", async () => {
  mockApi(scenarios.loaded, {
    "host-health": { configured: true, available: true, stale: true, generated_at: iso(1800), age_seconds: 1800, status: "ok", checks: [] },
  });
  renderApp("/health");
  const section = await screen.findByRole("region", { name: "Host health checks" });
  expect(await within(section).findByText("Stale")).toBeInTheDocument();
});

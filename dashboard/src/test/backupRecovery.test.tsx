import { screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { mockApi, renderApp, scenarios } from "./render";

afterEach(() => vi.unstubAllGlobals());

it("shows a verified successful backup independently of failed cleanup", async () => {
  mockApi(scenarios.loaded, {
    "backup-status": {
      backup: { status: "SUCCESS", integrity: "VERIFIED", encrypted: true, size_bytes: 1048576 },
      cleanup: { status: "FAILED", reason: "retention" },
      backup_type: "FULL_APPLICATION", location: "LOCAL", history: [],
      retained_sets: 2, retention_days: 5, minimum_verified_sets: 2,
    },
  });
  renderApp("/health");
  expect(await screen.findByText("Retention cleanup failed")).toBeInTheDocument();
  expect(screen.getByText("Succeeded")).toBeInTheDocument();
  expect(screen.getByText("1.0 MiB")).toBeInTheDocument();
  expect(screen.getByText("AGE")).toBeInTheDocument();
  expect(screen.getByText("Backup & Recovery")).toBeInTheDocument();
});

it("shows unknown for both when backup metadata cannot be loaded", async () => {
  mockApi(scenarios.loaded, { "backup-status": new Response("{}", { status: 503 }) });
  renderApp("/health");
  const section = (await screen.findByText("Backup & Recovery")).closest("section");
  expect(section).not.toBeNull();
  expect(await within(section!).findAllByText("Unknown")).toHaveLength(2);
});

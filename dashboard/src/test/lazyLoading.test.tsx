// P2-04: route-level code splitting and the on-demand Albanian dictionary. English needs no dictionary; an Albanian
// page is held behind a loader until the dictionary chunk has loaded (no English keys shown), and switching the
// language keeps the mounted pages and their state.
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import fs from "node:fs";
import path from "node:path";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PageLoadBoundary } from "../App";
import { T } from "../lib/i18n";
import { loadSq, rememberedLanguage, resetSqForTests, sqDictionary } from "../lib/i18nDictionary";
import { LanguageScope } from "../lib/preferences";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

beforeEach(() => resetSqForTests());
afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const SRC = path.resolve(__dirname, "..");

describe("the Albanian dictionary is loaded on demand", () => {
  it("English renders at once and never requests the dictionary", async () => {
    render(<LanguageScope language="en"><p><T>Overview</T></p></LanguageScope>);
    expect(screen.getByText("Overview")).toBeVisible();
    expect(screen.queryByTestId("dictionary-loading")).toBeNull();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 20)); });
    expect(sqDictionary()).toBeNull();
  });

  it("Albanian shows a loader, never the English key, until the dictionary arrives", async () => {
    render(<LanguageScope language="sq"><p><T>Overview</T></p></LanguageScope>);
    expect(screen.getByTestId("dictionary-loading")).toBeInTheDocument();
    const english = screen.queryByText("Overview");
    if (english) expect(english).not.toBeVisible();
    expect(await screen.findByText("Përmbledhje")).toBeVisible();
    expect(screen.queryByTestId("dictionary-loading")).toBeNull();
    expect(sqDictionary()).not.toBeNull();
  });

  it("switching to Albanian keeps the mounted page and its state", async () => {
    function Field() {
      const [value, setValue] = useState("");
      return <label><T>Reason</T><input aria-label="field" value={value} onChange={(e) => setValue(e.target.value)} /></label>;
    }
    const view = render(<LanguageScope language="en"><Field /></LanguageScope>);
    await userEvent.type(screen.getByLabelText("field"), "kept");
    view.rerender(<LanguageScope language="sq"><Field /></LanguageScope>);
    await waitFor(() => expect(screen.queryByTestId("dictionary-loading")).toBeNull());
    expect(screen.getByLabelText("field")).toHaveValue("kept");
    expect(screen.getByText("Arsyeja")).toBeVisible();
  });

  it("shares one request between concurrent callers", async () => {
    const [a, b] = await Promise.all([loadSq(), loadSq()]);
    expect(a).toBe(b);
    expect(a["Overview"]).toBe("Përmbledhje");
  });

  it("the dashboard in Albanian waits for the dictionary and remembers the language on this device", async () => {
    const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
    (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
    mockApi(data);
    renderApp("/");
    expect((await screen.findAllByText("Përmbledhje")).length).toBeGreaterThan(0);
    for (const node of screen.queryAllByText("Overview")) expect(node).not.toBeVisible();
    await waitFor(() => expect(rememberedLanguage()).toBe("sq"));
  });
});

describe("route-level code splitting", () => {
  it("the shell imports no page statically (each route is its own chunk)", () => {
    const app = fs.readFileSync(path.join(SRC, "App.tsx"), "utf8");
    expect(app).not.toMatch(/^import [^;]* from "\.\/pages\//m);
    expect(app).toMatch(/lazy\(\(\) => import\("\.\/pages\/Overview"\)/);
    // the navigation may use the light operator-actions hook only, never a heavy page module
    const layout = fs.readFileSync(path.join(SRC, "components/Layout.tsx"), "utf8");
    const pages = [...layout.matchAll(/from "\.\.\/pages\/(\w+)"/g)].map((m) => m[1]);
    expect(pages).toEqual(["Actions"]);
    // the dictionary is never a static import
    for (const file of ["lib/i18n.tsx", "lib/serverText.tsx", "lib/preferences.tsx", "main.tsx"]) {
      expect(fs.readFileSync(path.join(SRC, file), "utf8"), file).not.toMatch(/from "\.\/i18n-sq"|from "\.\.\/lib\/i18n-sq"/);
    }
  });

  it("a lazy route renders its page after the chunk resolves (with the shared loader meanwhile)", async () => {
    mockApi(scenarios.loaded);
    renderApp("/risk");
    expect(await screen.findByText("Execution authorization")).toBeInTheDocument();
  });
});

describe("a page chunk that cannot be loaded", () => {
  it("shows a reload notice instead of an empty dashboard", () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => undefined);
    function Broken(): never {
      throw new TypeError("Failed to fetch dynamically imported module");
    }
    try {
      render(<LanguageScope language="en"><PageLoadBoundary><Broken /></PageLoadBoundary></LanguageScope>);
      expect(screen.getByText("Could not load this page")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Reload the dashboard" })).toBeInTheDocument();
    } finally {
      quiet.mockRestore();
    }
  });
});

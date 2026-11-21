import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { translate } from "../lib/i18n";
import { SQ } from "../lib/i18n-sq";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";

afterEach(() => vi.unstubAllGlobals());

function albanian(): Scenario {
  const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
  (data.settings as { preferences: Record<string, unknown> }).preferences.language = "sq";
  return data;
}

// Albanian words that would suggest an order control (the English list lives in pages.test.tsx).
const FORBIDDEN_SQ = /\b(bli|shit|urdhër|ekzekuto|vendos urdhër|mbyll pozicionin|aktivizo tregtimin|zhblloko)\b/i;

describe("Albanian (sq)", () => {
  it("falls back to English for a missing key and fills variables", () => {
    expect(translate("sq", "Overview")).toBe("Përmbledhje");
    expect(translate("sq", "no such text")).toBe("no such text");
    expect(translate("sq", "{n} trade(s) today · UTC day", { n: 3 })).toBe("3 trade sot · dita UTC");
    expect(translate("en", "Overview")).toBe("Overview");
  });

  it("keeps every placeholder of the English key in the Albanian text", () => {
    for (const [en, sq] of Object.entries(SQ)) {
      const vars = (s: string) => (s.match(/\{\w+\}/g) ?? []).sort().join(",");
      expect(vars(sq), en).toBe(vars(en));
    }
  });

  it("shows the dashboard in Albanian, with the safety badge and no order control", async () => {
    mockApi(albanian());
    renderApp("/");
    expect((await screen.findAllByText("EKZEKUTIMI I TREGTIMIT: I ÇAKTIVIZUAR")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("Terminali i tregtimit").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Sinjali i fundit i fusion-it").length).toBeGreaterThan(0);
    await waitFor(() => expect(screen.queryAllByText(/Po ngarkohet…/).length).toBe(0), { timeout: 3000 });
    for (const button of screen.queryAllByRole("button")) {
      expect(button.textContent ?? "").not.toMatch(FORBIDDEN_SQ);
    }
    expect(document.documentElement.lang).toBe("sq");
  });

  it("switches the language through the stored preference only", async () => {
    const { calls } = mockApi(scenarios.loaded);
    renderApp("/");
    await userEvent.click(await screen.findByRole("button", { name: "Kalo dashboard-in në shqip" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.url).toBe("/api/v1/settings/preferences");
    expect(put.body).toEqual({ language: "sq" });
  });
});

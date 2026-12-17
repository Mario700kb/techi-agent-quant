// Server message codes and the presentation mapping of server text (v03.4.7).
import { cleanup, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import type { RouterStatus } from "../api/types";
import { SQ } from "../lib/i18n-sq";
import { KNOWN_SERVER_TEXT, SERVER_TEMPLATES, localizeServer } from "../lib/serverText";
import marketResearch from "./fixtures/marketResearch.json";
import routerFixture from "./fixtures/router.json";
import { mockApi, renderApp, scenarios, type Scenario } from "./render";
import { loadSq } from "../lib/i18nDictionary";

// P2-04: the Albanian dictionary is loaded on demand; these tests call the translation functions directly.
beforeAll(async () => { await loadSq(); });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

const names = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
const ctx = (code: string) => `@${code.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;

function scenario(language: "en" | "sq"): Scenario {
  const data = JSON.parse(JSON.stringify(scenarios.loaded)) as Scenario;
  (data.settings as { preferences: Record<string, unknown> }).preferences.language = language;
  return data;
}

function router(): RouterStatus {
  const data = JSON.parse(JSON.stringify(routerFixture)) as RouterStatus;
  data.reauth_expires_at = null;
  return data;
}

describe("server message dictionary", () => {
  it("every coded template has an Albanian form with the same placeholders", () => {
    for (const [code, template] of Object.entries(SERVER_TEMPLATES)) {
      const sq = SQ[template + ctx(code)] ?? SQ[template];
      expect(sq, `${code}: ${template}`).toBeDefined();
      expect(names(sq!), code).toEqual(names(template));
      expect(sq, code).not.toBe(template);
    }
  });

  it("every known server text has an Albanian form with the same placeholders", () => {
    for (const text of KNOWN_SERVER_TEXT) {
      expect(SQ[text], text).toBeDefined();
      expect(names(SQ[text]!), text).toEqual(names(text));
      expect(/\}\{/.test(text), `adjacent placeholders: ${text}`).toBe(false);
    }
  });
});

describe("localizeServer", () => {
  it("English always shows the server's text, coded or not", () => {
    expect(localizeServer("en", "DEMO on Test-Demo", { code: "router.account_demo", params: { server: "Test-Demo" } })).toBe("DEMO on Test-Demo");
    expect(localizeServer("en", "anything the server wrote")).toBe("anything the server wrote");
  });

  it("translates a code with its parameters", () => {
    expect(localizeServer("sq", "DEMO on Test-Demo", { code: "router.account_demo", params: { server: "Test-Demo" } })).toBe("DEMO në Test-Demo");
    expect(localizeServer("sq", "maq-api, uptime 42s", { code: "health.backend_uptime", params: { seconds: 42 } })).toBe("maq-api, në punë prej 42s");
  });

  it("renders nested codes in place, with a per-code form", () => {
    const msg = { code: "agents.ui_account", params: { name: "Claude main", state: { code: "agents.account_disabled", params: {} }, key: { code: "agents.key_stored", params: {} } } };
    expect(localizeServer("sq", "API account 'Claude main' (disabled, key stored; Settings → AI Providers)", msg))
      .toBe("llogaria API 'Claude main' (e çaktivizuar, çelësi i ruajtur; Cilësimet → Ofruesit AI)");
    const r1 = { code: "router.account_unconfirmed", params: { reason: { code: "gateway.not_connected", params: { connection: "disconnected" } }, server: "Test-Demo" } };
    expect(localizeServer("sq", "x", r1)).toBe("gateway-i nuk është i lidhur (disconnected): regjistri i llogarisë aktive thotë Test-Demo, e pakonfirmuar nga terminali");
  });

  it("an unknown code falls back to the server's text (translated only if it is a known text)", () => {
    expect(localizeServer("sq", "some new server sentence", { code: "router.from_the_future", params: {} })).toBe("some new server sentence");
    expect(localizeServer("sq", "not polled yet", { code: "router.from_the_future", params: {} })).toBe("ende pa u kontrolluar");
    const nestedUnknown = { code: "router.account_unconfirmed", params: { reason: { code: "gateway.new_reason", params: {} }, server: "S" } };
    expect(localizeServer("sq", "a reason: the active account record says S, not confirmed by the terminal", nestedUnknown))
      .toBe("a reason: regjistri i llogarisë aktive thotë S, e pakonfirmuar nga terminali");
  });

  it("maps exact known sentences and anchored templates of stored text", () => {
    expect(localizeServer("sq", "MAQ_GATEWAY_URL / MAQ_GATEWAY_TOKEN not set")).toBe("MAQ_GATEWAY_URL / MAQ_GATEWAY_TOKEN nuk janë vendosur");
    expect(localizeServer("sq", "maq-api 0.1.0+unknown started (monitoring and analysis only, execution DISABLED)"))
      .toBe("maq-api 0.1.0+unknown u nis (vetëm monitorim dhe analizë, ekzekutimi I ÇAKTIVIZUAR)");
    expect(localizeServer("sq", "research analysis of XAUUSD M5: completed (3 ok, 1 failed) in 12.5s"))
      .toBe("analiza research e XAUUSD M5: përfunduar (3 ok, 1 dështuan) në 12.5s");
    expect(localizeServer("sq", "SIMULATED offline_simulation analysis of EURUSD M15: completed (2 ok, 0 failed) in 0.0s"))
      .toBe("SIMULUAR: analiza offline_simulation e EURUSD M15: përfunduar (2 ok, 0 dështuan) në 0.0s");
    expect(localizeServer("sq", "scheduled analysis (MT5): skipped: real AI analysis is off"))
      .toBe("analiza e planifikuar (MT5): u anashkalua: analiza reale AI është joaktive");
    expect(localizeServer("sq", "CLI `codex` not found on PATH")).toBe("CLI `codex` nuk u gjet në PATH");
  });

  it("translates a captured parameter only when it is itself a known server text", () => {
    expect(localizeServer("sq", "MT5 gateway is disconnected: not polled yet")).toBe("gateway-i MT5 është i shkëputur: ende pa u kontrolluar");
    expect(localizeServer("sq", "MT5 gateway is error: HTTP 502 from the proxy")).toBe("gateway-i MT5 është error: HTTP 502 from the proxy");
  });

  it("shows unknown text exactly as written (no partial or fuzzy matches)", () => {
    for (const text of [
      "a sentence no server code emits",
      "MAQ_GATEWAY_URL / MAQ_GATEWAY_TOKEN not set, and more",   // anchored: a longer text is not the template
      "prefix: kill switch released",
      "contact ops@team",                                        // never stripped like a "@context" key
      "",
    ]) expect(localizeServer("sq", text)).toBe(text);
    expect(localizeServer("sq", null)).toBe("");
  });
});

describe("coded messages in the pages", () => {
  it("Strategy Router: checks and the unconfirmed terminal identity in Albanian", async () => {
    mockApi(scenario("sq"), { router: router() });
    renderApp("/router");
    const card = await screen.findByRole("region", { name: /^Router-i i strategjive|SF-XAU-M5-MOM-001/ });
    expect(within(card).getByText(/^I PAPËRPUTHSHËM: evidenca është nga Test-Demo; llogaria e gateway-t është në MetaQuotes-Demo\./)).toBeInTheDocument();
    expect(within(card).getByText(/^e padisponueshme: një provë backtest nuk e përmban kurrë hold-out-in/)).toBeInTheDocument();
    expect(within(card).getByText("XAUUSD monitorohet; simboli i tij te brokeri ende nuk është përcaktuar")).toBeInTheDocument();
    expect(within(card).getByText(/^gateway-i nuk është i konfiguruar: regjistri i llogarisë aktive thotë MetaQuotes-Demo/)).toBeInTheDocument();
    expect(screen.queryByText(/^INCOMPATIBLE: the evidence is from/)).toBeNull();
    const gateway = screen.getByRole("region", { name: "Gateway" });
    expect(within(gateway).getByText("E PAKONFIRMUAR")).toBeInTheDocument();
    expect(within(gateway).getByText("gateway-i nuk është i konfiguruar")).toBeInTheDocument();
  });

  it("Strategy Router: the same page in English shows the server's text", async () => {
    mockApi(scenario("en"), { router: router() });
    renderApp("/router");
    const card = await screen.findByRole("region", { name: /^Router strategy SF-XAU-M5-MOM-001/ });
    expect(within(card).getByText(/^INCOMPATIBLE: the evidence is from Test-Demo; the gateway account is on MetaQuotes-Demo\./)).toBeInTheDocument();
    expect(within(card).getByText("XAUUSD is monitored; its broker symbol is not resolved yet")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Gateway" })).getByText("NOT CONFIRMED")).toBeInTheDocument();
  });

  it("Strategy Router: an unknown code and an unknown detail are shown as the server wrote them", async () => {
    const status = router();
    const check = status.strategies[0]!.compatibility.checks[0]!;
    check.detail = "a detail of a newer server";
    check.detail_msg = { code: "router.newer_code", params: {} };
    mockApi(scenario("sq"), { router: status });
    renderApp("/router");
    expect(await screen.findByText("a detail of a newer server")).toBeInTheDocument();
  });

  it("System Health: component and provider details in Albanian", async () => {
    mockApi(scenario("sq"));
    renderApp("/health");
    expect(await screen.findByText(/^maq-api, në punë prej \d+s$/)).toBeInTheDocument();
    expect(screen.getByText("I ÇAKTIVIZUAR: shkrimet te brokeri janë të bllokuara në kod (Faza 1)")).toBeInTheDocument();
    expect(screen.getAllByText("variabla e çelësit API NVIDIA_API_KEY nuk është vendosur").length).toBe(1);
    expect(screen.getByText("llogaria API 'Claude main' (e çaktivizuar, çelësi i ruajtur; Cilësimet → Ofruesit AI)")).toBeInTheDocument();
  });

  it("events log: stored event rows mapped by template in Albanian, unchanged in English", async () => {
    mockApi(scenario("sq"));
    renderApp("/health");
    expect((await screen.findAllByText("maq-api 0.1.0+unknown u nis (vetëm monitorim dhe analizë, ekzekutimi I ÇAKTIVIZUAR)")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("u importuan 2 skedarë cikli").length).toBeGreaterThan(0);
    cleanup();
    vi.unstubAllGlobals();
    mockApi(scenario("en"));
    renderApp("/health");
    expect((await screen.findAllByText("maq-api 0.1.0+unknown started (monitoring and analysis only, execution DISABLED)")).length).toBeGreaterThan(0);
  });

  it("Research: the snapshot's residual risks are mapped for display only (the artifact is unchanged)", async () => {
    const before = JSON.stringify(marketResearch);
    const research = {
      versions: [], backtests: [], artifacts: [], campaigns: [], candidates: [], activity: [], cost_profiles: [],
      accounting: [], chain: { rows: 1, ok: true, first_bad: null, head: "x" }, market_research: [marketResearch],
    };
    mockApi(scenario("sq"), { "factory/research": research });
    renderApp("/factory?tab=research");
    expect(await screen.findByText(/^Vetëm dritarja brenda mostrës \(IS\): regjimet jashtë saj/)).toBeInTheDocument();
    expect(screen.getByText(/^Njohuria e modelit gjuhësor për çmimet e arit/)).toBeInTheDocument();
    expect(JSON.stringify(marketResearch)).toBe(before);
  });
});

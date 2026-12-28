import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";
import { App } from "../App";
import empty from "./fixtures/empty.json";
import loaded from "./fixtures/loaded.json";

export type Scenario = Record<string, unknown>;
export const scenarios = { empty: empty as Scenario, loaded: loaded as Scenario };

export interface FetchCall {
  method: string;
  url: string;
  body: unknown;
  headers: Record<string, string>;
}

/** Answer /api/v1/* from a scenario captured from the real API (see test_api_contract.py). */
export function mockApi(scenario: Scenario, overrides: Record<string, unknown> = {}) {
  const calls: FetchCall[] = [];
  const data: Scenario = { ...scenario, ...overrides };
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url: url.pathname + url.search, body, headers: { ...((init?.headers as Record<string, string> | undefined) ?? {}) } });
    const path = url.pathname.replace(/^\/api\/v1\//, "");
    let key = path;
    if (path === "paper/signals" && url.searchParams.get("engine")) key = `paper/signals:${url.searchParams.get("engine")}`;
    if (path === "config/analysis-schedule" && url.searchParams.get("profile")) key = `config/analysis-schedule:${url.searchParams.get("profile")}`;
    // a chart that names its terminal gets that terminal's answer only: `market/bars:<terminal>`, `market/ticks:<terminal>` (never another's)
    const terminal = url.searchParams.get("terminal");
    if (terminal && /^market\/[^/]+\/bars$/.test(path)) key = `market/bars:${terminal}`;
    if (terminal && path === "market/ticks") key = `market/ticks:${terminal}`;
    if (path === "assistant/tasks" && url.searchParams.get("before")) key = "assistant/tasks:older";
    else if (path === "assistant/tasks" && url.searchParams.get("group") === "recommendations") key = "assistant/tasks:recommendations";
    // Signed in by default (tests of the sign-in flow override these keys).
    if (path === "auth/status" && !("auth/status" in data)) return json({ auth_configured: true, stage: "full" });
    if (path === "auth/session" && !("auth/session" in data)) return json(SIGNED_IN_SESSION);
    if (method === "POST" && path === "auth/logout") return json({ stage: "none" });
    if (method === "PUT" && path === "settings/preferences") {
      const base = (data.settings as { preferences: object }).preferences;
      return json({ ...base, ...(body as object) });
    }
    if (method === "PUT" && path === "settings/analysis") return json(body);
    if (method === "PUT" && path === "settings/ai-prices") return json(data["ai-costs"]);
    if (method === "POST" && path === "factory/versions") return json({ ...(data["factory/versions/:id"] as object ?? {}), created: true }, 201);
    if (method === "POST" && path === "factory/cost-profiles") return json({ id: "p".repeat(64), samples: 1, representative: false }, 201);
    if (method === "PUT" && path === "config/crypto-halt") {
      const b = body as { halted: boolean; mode: string; reason: string };
      const health = data["crypto/health"] as Record<string, unknown>;
      return json({ ...health, halt: { halted: b.halted, global: null, crypto: b.halted ? { mode: b.mode, reason: b.reason, engaged_at: "2026-11-22T10:00:00Z", engaged_by: "dashboard" } : null } });
    }
    if (method === "POST" && path === "agents/probe") return json([]);
    if (method === "POST" && path === "analysis/requests") {
      const b = body as { mode: string; instrument: string; timeframe: string; agents: string[] };
      const paid = b.mode === "research";
      return json({
        id: "req-test", instrument: b.instrument, timeframe: b.timeframe, mode: b.mode, agents: { ids: b.agents },
        state: paid ? "awaiting_confirmation" : "queued", paid_calls: paid ? b.agents.length : 0, estimated_cost_usd: null,
        cost_acknowledged: false, confirmation_expires_at: paid ? "2026-11-14T12:10:00Z" : null, confirmed_at: null,
        started_at: null, finished_at: null, duration_ms: null, data_source: null, data_age_seconds: null, run_id: null,
        error: null, progress: { agents: {} }, created_at: "2026-11-14T12:00:00Z", confirmation_code: paid ? "K7Q2MX" : null,
        provenance: null, replayed: false,
      }, 201);
    }
    if (method === "POST" && /^analysis\/requests\/[^/]+\/(confirm|discard)$/.test(path)) {
      return json({ id: "req-test", state: path.endsWith("confirm") ? "queued" : "discarded" });
    }
    if (method === "POST" && path === "ingest") {
      return json({ cycles_scanned: 0, cycles_ingested: 0, cycles_failed: 0, paper_available: false, paper_orders: 0, errors: [] });
    }
    if (!(key in data)) {
      if (/^analysis-runs\/[^/]+$/.test(path)) key = "analysis-runs/:id";
      else if (/^signals\/[^/]+$/.test(path)) key = "signals/:id";
      else if (/^agents\/[^/]+$/.test(path)) key = "agents/gpt";
      else if (/^factory\/versions\/[^/]+$/.test(path)) key = "factory/versions/:id";
      else if (/^market\/[^/]+\/history$/.test(path)) key = "market/EURUSD/history";
      else if (!terminal && /^market\/[^/]+\/bars$/.test(path)) key = "market/EURUSD/bars"; // gitleaks:allow (a fixture name, not a credential)
      else if (/^crypto\/[^/]+\/bars$/.test(path)) key = "crypto/BTCUSDT/bars"; // gitleaks:allow (a fixture name, not a credential)
    }
    if (!(key in data)) return new Response(JSON.stringify({ detail: "Not Found" }), { status: 404 });
    const value = data[key];
    if (value instanceof Response) return value;
    return json(value);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

export const SIGNED_IN_SESSION = {
  stage: "full", operator: { username: "operator", role: "admin", totp_enrolled: true },
  csrf_token: "csrf-test-token", expires_at: "2026-11-14T12:30:00Z", absolute_expires_at: "2026-11-15T00:00:00Z",
  credential_store: { available: true, reason: null }, recovery_codes_remaining: 10, enrolment_expires_at: null,
};

export function json(value: unknown, status = 200): Response {
  return new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
}

export function renderApp(path = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchInterval: false, staleTime: Infinity } } });
  const rendered = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...rendered, client }; // the client of THIS render only: tests may wait for it to be idle
}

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
}

/** Answer /api/v1/* from a scenario captured from the real API (see test_api_contract.py). */
export function mockApi(scenario: Scenario, overrides: Record<string, unknown> = {}) {
  const calls: FetchCall[] = [];
  const data: Scenario = { ...scenario, ...overrides };
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url: url.pathname + url.search, body });
    const path = url.pathname.replace(/^\/api\/v1\//, "");
    let key = path;
    if (method === "PUT" && path === "settings/preferences") {
      const base = (data.settings as { preferences: object }).preferences;
      return json({ ...base, ...(body as object) });
    }
    if (method === "POST" && path === "ingest") {
      return json({ cycles_scanned: 0, cycles_ingested: 0, cycles_failed: 0, paper_available: false, paper_orders: 0, errors: [] });
    }
    if (!(key in data)) {
      if (/^analysis-runs\/[^/]+$/.test(path)) key = "analysis-runs/:id";
      else if (/^signals\/[^/]+$/.test(path)) key = "signals/:id";
      else if (/^agents\/[^/]+$/.test(path)) key = "agents/gpt";
      else if (/^market\/[^/]+\/history$/.test(path)) key = "market/EURUSD/history";
    }
    if (!(key in data)) return new Response(JSON.stringify({ detail: "Not Found" }), { status: 404 });
    const value = data[key];
    if (value instanceof Response) return value;
    return json(value);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}

function json(value: unknown): Response {
  return new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } });
}

export function renderApp(path = "/") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchInterval: false, staleTime: Infinity } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

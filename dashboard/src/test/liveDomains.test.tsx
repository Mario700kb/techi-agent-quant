// P1-07: the change stream's `domains` field scopes the refetch of a data change to the queries of the changed
// domains (plus the summaries every write moves); "*", an unknown domain or an older server refetches everything.
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useLiveUpdates } from "../api/hooks";
import { affectedByDomains } from "../lib/queryPolicy";

describe("affectedByDomains", () => {
  it.each([
    [["research-campaigns"], ["research"], true],
    [["factory-manager", {}], ["research"], true],
    [["signals"], ["research"], false],
    [["broker"], ["research"], false],
    [["overview"], ["research"], true], // summaries move with every write
    [["operator-actions"], ["ea"], true],
    [["ea"], ["ea"], true],
    [["research-campaigns"], ["ea"], false],
    [["signals"], ["*"], true],
    [["signals"], ["settings"], true], // a domain without a rule: everything
    [["signals"], ["research", "config"], true],
    [["signals"], undefined, true], // an older server
    [["signals"], [], true],
    [["config-versions", "ai_model"], ["research"], true],
    [["config-versions"], ["factory"], true],
    [["risk"], ["terminals"], true],
    [["gateway-diagnostics"], ["terminals"], true],
    [["symbol-diagnostics", "XAUUSD"], ["terminals"], true],
    [["router"], ["terminals"], true],
    [["ai-usage"], ["research"], false], // AI analysis usage: not moved by a research write
  ] as const)("%j after %j -> %s", (key, domains, expected) => {
    expect(affectedByDomains(key as unknown as readonly unknown[], domains as readonly string[] | undefined)).toBe(expected);
  });
});

class FakeEventSource {
  static last: FakeEventSource | null = null;
  onerror: (() => void) | null = null;
  private listeners: Array<(event: MessageEvent<string>) => void> = [];
  constructor(public url: string) {
    FakeEventSource.last = this;
  }
  addEventListener(_type: string, fn: (event: MessageEvent<string>) => void) {
    this.listeners.push(fn);
  }
  emit(data: Record<string, unknown>) {
    for (const fn of this.listeners) fn({ data: JSON.stringify(data) } as MessageEvent<string>);
  }
  close() {}
}

describe("useLiveUpdates refetches by domain", () => {
  beforeEach(() => vi.stubGlobal("EventSource", FakeEventSource));
  afterEach(() => vi.unstubAllGlobals());

  it("refetches only the changed domain's queries, everything for '*' or a tick without domains", async () => {
    const counts = { research: 0, signals: 0, overview: 0 };
    function Probe() {
      useLiveUpdates();
      useQuery({ queryKey: ["research-campaigns"], queryFn: async () => ++counts.research });
      useQuery({ queryKey: ["signals"], queryFn: async () => ++counts.signals });
      useQuery({ queryKey: ["overview"], queryFn: async () => ++counts.overview });
      return null;
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    render(<QueryClientProvider client={client}><Probe /></QueryClientProvider>);
    const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    await flush();
    expect(counts).toEqual({ research: 1, signals: 1, overview: 1 });
    const source = FakeEventSource.last!;
    const tick = async (version: number, domains?: string[]) => {
      source.emit({ type: "tick", version, market: 0, ...(domains ? { domains } : {}) });
      await flush();
    };
    await tick(1, ["*"]); // the first tick only sets the baseline
    expect(counts).toEqual({ research: 1, signals: 1, overview: 1 });
    await tick(2, ["research"]);
    expect(counts).toEqual({ research: 2, signals: 1, overview: 2 });
    await tick(2, []); // nothing changed
    expect(counts).toEqual({ research: 2, signals: 1, overview: 2 });
    await tick(3, ["*"]);
    expect(counts).toEqual({ research: 3, signals: 2, overview: 3 });
    await tick(4); // an older server: everything, as before
    expect(counts).toEqual({ research: 4, signals: 3, overview: 4 });
  });
});

describe("a tick that moves the data and the broker counters together", () => {
  beforeEach(() => vi.stubGlobal("EventSource", FakeEventSource));
  afterEach(() => vi.unstubAllGlobals());

  it("refetches the broker views as well as the changed domain's queries", async () => {
    const counts = { research: 0, broker: 0, signals: 0 };
    function Probe() {
      useLiveUpdates();
      useQuery({ queryKey: ["research-campaigns"], queryFn: async () => ++counts.research });
      useQuery({ queryKey: ["broker"], queryFn: async () => ++counts.broker });
      useQuery({ queryKey: ["signals"], queryFn: async () => ++counts.signals });
      return null;
    }
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
    render(<QueryClientProvider client={client}><Probe /></QueryClientProvider>);
    const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    await flush();
    const source = FakeEventSource.last!;
    source.emit({ type: "tick", version: 1, market: 10, domains: ["*"] });
    await flush();
    expect(counts).toEqual({ research: 1, broker: 1, signals: 1 });
    source.emit({ type: "tick", version: 2, market: 11, domains: ["research"] }); // both counters moved
    await flush();
    expect(counts).toEqual({ research: 2, broker: 2, signals: 1 });
    source.emit({ type: "tick", version: 3, market: 11, domains: ["research"] }); // the data only
    await flush();
    expect(counts).toEqual({ research: 3, broker: 2, signals: 1 });
    source.emit({ type: "tick", version: 3, market: 12, domains: [] }); // the broker only
    await flush();
    expect(counts).toEqual({ research: 3, broker: 3, signals: 1 });
  });
});


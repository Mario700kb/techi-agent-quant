import { afterEach, expect, it, vi } from "vitest";
import { api, MAX_PARALLEL_READS, readGateState } from "../api/client";

afterEach(() => vi.unstubAllGlobals());

it("caps parallel reads and shares an identical read in flight (AQ #16)", async () => {
  let active = 0;
  let peak = 0;
  const urls: string[] = [];
  const release: Array<() => void> = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    urls.push(String(input));
    active += 1;
    peak = Math.max(peak, active);
    await new Promise<void>((resolve) => release.push(resolve));
    active -= 1;
    return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  const calls = [
    ...Array.from({ length: 30 }, (_, i) => api.signals({ instrument: `I${i}`, limit: 100 })),
    api.health(), api.health(), api.health(),  // identical: one request
  ];
  await vi.waitFor(() => expect(release.length).toBe(MAX_PARALLEL_READS));
  expect(readGateState().queued).toBeGreaterThan(0);
  while (release.length || readGateState().inFlight) {
    release.shift()?.();
    await new Promise((r) => setTimeout(r, 0));
  }
  await Promise.all(calls);
  expect(peak).toBe(MAX_PARALLEL_READS);
  expect(urls.filter((u) => u.endsWith("/health")).length).toBe(1);
  expect(readGateState()).toEqual({ inFlight: 0, queued: 0, shared: 0 });
});

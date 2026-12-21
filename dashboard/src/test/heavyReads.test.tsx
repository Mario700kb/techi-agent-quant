// Production, 2026-12-21: several heavy reads at once filled the database pool of the process that also runs the trading engines. They run one after
// another, a finished campaign is read once, and a read that still waits when its page is left is never sent. Synthetic data.
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { campaignRecord, oneByOne } from "../api/hooks";
import { askForLearning } from "../lib/learning";
import { mockApi, renderApp, scenarios } from "./render";

const later = () => { let done!: () => void; const p = new Promise<void>((r) => { done = r; }); return { p, done }; };

describe("heavy reads", () => {
  it("never overlap", async () => {
    const first = later();
    const second = vi.fn(async () => "b");
    const a = oneByOne(() => first.p.then(() => "a"));
    const b = oneByOne(second);
    await new Promise((r) => setTimeout(r, 10));
    expect(second).not.toHaveBeenCalled();
    first.done();
    expect([await a, await b]).toEqual(["a", "b"]);
  });

  it("a long queue never makes two run together, and one that hangs gives its place away", async () => {
    vi.useFakeTimers();
    try {
      const slow = later(), hangs = later(), started: string[] = [];
      void oneByOne(() => { started.push("slow"); return slow.p; });
      void oneByOne(() => { started.push("hangs"); return hangs.p; });
      void oneByOne(async () => { started.push("last"); });
      await vi.advanceTimersByTimeAsync(20_000);
      slow.done();
      await vi.advanceTimersByTimeAsync(20_000); // 40 s since it was queued, 20 s since it began: it still holds its place
      expect(started).toEqual(["slow", "hangs"]);
      await vi.advanceTimersByTimeAsync(11_000);
      expect(started).toEqual(["slow", "hangs", "last"]);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a failed one does not stop the next", async () => {
    const failed = oneByOne(() => Promise.reject(new Error("503")));
    const next = oneByOne(async () => 1);
    await expect(failed).rejects.toThrow("503");
    await expect(next).resolves.toBe(1);
  });

  it("one that still waits when the page is left is never sent", async () => {
    const first = later(), left = new AbortController();
    const read = vi.fn(async () => 1);
    void oneByOne(() => first.p);
    const waiting = oneByOne(read, left.signal);
    left.abort();
    first.done();
    await expect(waiting).rejects.toThrow("the page was left");
    expect(read).not.toHaveBeenCalled();
  });

  it("a finished campaign is not read again", () => {
    expect(campaignRecord("rc-1", false).staleTime).toBe(Infinity);
    expect(campaignRecord("rc-1", true).staleTime).toBeLessThanOrEqual(60_000);
  });
});

describe("the learning record", () => {
  beforeEach(() => { (globalThis as { keepFolds?: boolean }).keepFolds = true; }); // a page as the operator meets it
  afterEach(() => { (globalThis as { keepFolds?: boolean }).keepFolds = false; });

  it.each(["/", "/research", "/research?view=lessons", "/research?view=candidates", "/research?view=backtests", "/strategies", "/strategies?view=results", "/strategies?tab=learning", "/risk", "/health"])("%s does not read it by itself", async (path) => {
    askForLearning(false);
    const { calls } = mockApi(scenarios.loaded);
    renderApp(path);
    await screen.findAllByRole("heading", { level: 1 });
    await new Promise((r) => setTimeout(r, 150));
    expect(calls.filter((c) => c.url.includes("/research/learning"))).toHaveLength(0);
  });

  it("is read once the operator asks for it", async () => {
    askForLearning(false);
    const { calls } = mockApi(scenarios.loaded, { "research/learning": { lessons: [], hypotheses: [], comparison: { strategies: [] }, development: { records: [], rounds: [] } } });
    renderApp("/research?view=lessons");
    await userEvent.click(await screen.findByRole("button", { name: "Read the research record" }));
    expect(await screen.findByText("Lessons the next campaign uses")).toBeInTheDocument();
    expect(calls.filter((c) => c.url.includes("/research/learning"))).toHaveLength(1);
  });
});

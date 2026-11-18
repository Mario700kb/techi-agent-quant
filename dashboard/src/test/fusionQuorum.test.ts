import { describe, expect, it } from "vitest";
import type { SignalView } from "../api/types";
import { explainFusion } from "../pages/Signals";
import { scenarios } from "./render";

describe("fusion quorum explanation", () => {
  it("says when the quorum was not met", () => {
    const signal = structuredClone((scenarios.loaded.signals as { items: SignalView[] }).items[0]!);
    signal.fusion = { ...signal.fusion!, action: "HOLD", details: { ...(signal.fusion!.details ?? {}), quorum: { ok: false, min_agreeing_agents: 2 } } };
    expect(explainFusion(signal)).toContain("Quorum not met: a BUY or SELL needs at least 2 agents");
  });

  it("says nothing about the quorum when it was met", () => {
    const signal = structuredClone((scenarios.loaded.signals as { items: SignalView[] }).items[0]!);
    signal.fusion = { ...signal.fusion!, details: { ...(signal.fusion!.details ?? {}), quorum: { ok: true, min_agreeing_agents: 2 } } };
    expect(explainFusion(signal)).not.toContain("Quorum");
  });
});

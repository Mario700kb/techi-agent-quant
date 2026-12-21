import { describe, expect, it } from "vitest";
import { ageText } from "../components/Layout";

describe("the terminal age in the top bar (operator 2026-12-22)", () => {
  it("uses one format for both terminals: whole seconds, <1 s below a second", () => {
    expect([0.1, 0.94, 1, 1.4, 3, 59.6, 119, 120, 3599, 7200].map(ageText)).toEqual(["<1 s", "<1 s", "1 s", "1 s", "3 s", "60 s", "119 s", "2 min", "60 min", "2 h"]);
  });
});

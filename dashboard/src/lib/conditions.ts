// One entry condition of a strategy file as a short line.
import type { FactoryCondition } from "../api/types";
import { DASH } from "./format";

function operand(right: FactoryCondition["right"]): string {
  if (right === null || right === undefined) return DASH;
  if (typeof right === "object") return `${right.factor} × ${right.of}`;
  return String(right);
}

const OPS: Record<string, string> = { gt: ">", lt: "<", ge: "≥", le: "≤" };

export function conditionText(c: FactoryCondition): string {
  if (c.op === "between") {
    const s = c.bounds === "inclusive" ? "≤" : "<";
    return `${c.low} ${s} ${c.left} ${s} ${c.high}`;
  }
  return `${c.left} ${OPS[c.op] ?? c.op} ${operand(c.right)}`;
}

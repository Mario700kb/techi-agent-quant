import type { ScheduleAgentQuota } from "../api/types";

/** The server's rule (analysis_schedule.quota_problems) applied to the draft before saving: keep the two in step.
 *  Each scheduled run makes one call per chosen agent. */
export type QuotaProblem = { agent: string; code: "agent_not_ready" | "agent_limit_too_low" | "agent_budget_too_low"; need: number; have: number | null };

/** ``shared``: the runs the other schedule profiles keep on the same account (server ``analysis_schedule.shared_runs``). */
export function scheduleQuotaProblems(quotas: Record<string, ScheduleAgentQuota> | undefined, agents: string[], runs: number,
  shared: Record<string, number> = {}): QuotaProblem[] {
  if (!quotas) return [];
  const out: QuotaProblem[] = [];
  for (const agent of agents) {
    const q = quotas[agent];
    const need = runs + (shared[agent] ?? 0);
    if (!q || !q.account) {
      if (agent === "nvidia") out.push({ agent, code: "agent_not_ready", need, have: null });
      continue;
    }
    if (q.daily_call_limit !== null && q.daily_call_limit < need) {
      out.push({ agent, code: "agent_limit_too_low", need, have: q.daily_call_limit });
      continue;
    }
    if (q.daily_budget_usd !== null && q.per_call_usd !== null && q.per_call_usd * need > q.daily_budget_usd) {
      out.push({ agent, code: "agent_budget_too_low", need: q.per_call_usd * need, have: q.daily_budget_usd });
    }
  }
  return out;
}

/** 1 to the server's cap, whole numbers only (analysis_schedule.validate). */
export const runsInRange = (runs: number, cap: number) => Number.isInteger(runs) && runs >= 1 && runs <= cap;

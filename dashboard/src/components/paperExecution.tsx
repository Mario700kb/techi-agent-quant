// AF21-08 (v03.24.1): the four steps of a decision in the baseline PAPER ledger. The preliminary risk approval is never
// shown as an execution: the result is its own step and comes from recorded evidence only.
import type { PaperExecution, PaperStep, SignalView } from "../api/types";
import { DASH, formatNumber } from "../lib/format";
import { T, useT, type Vars } from "../lib/i18n";
import type { Tone } from "../lib/status";
import { KeyValue, ActionBadge, Badge, cx } from "./ui";

const STATUS: Record<PaperExecution["status"], { tone: Tone; label: string }> = {
  EXECUTED: { tone: "ok", label: "EXECUTED" }, REJECTED: { tone: "bad", label: "REJECTED" }, NOT_EXECUTED: { tone: "neutral", label: "NOT EXECUTED" },
  PENDING: { tone: "info", label: "PENDING" }, UNKNOWN: { tone: "warn", label: "UNKNOWN" },
};
/** code -> what it means. The recorded English text stays available next to it. */
export const PAPER_CODE: Record<string, string> = {
  opened: "A PAPER position was opened.",
  reward_risk_below_minimum: "The target is too close for the final stop: reward/risk is below the minimum.",
  stop_too_tight: "The stop is too close to the entry.",
  stop_too_far: "The stop is farther from the entry than the limit allows.",
  structure_stop_too_far: "Behind the nearest swing the stop would be farther than the limit allows.",
  no_stop_loss: "The plan has no valid stop loss.", no_take_profit: "The plan has no valid take profit.",
  no_fresh_quote: "There was no fresh price at the entry.", no_symbol_spec: "The broker data of the symbol were missing.",
  invalid_symbol_spec: "The broker data of the symbol were not usable.", atr_unavailable: "The volatility (ATR) could not be calculated.",
  bars_not_current: "The price bars were no longer current at the entry.", target_not_a_price: "The target is not a valid price.",
  tick_value_unavailable: "The value of a price step was not known, so the size could not be calculated.",
  sizing_check_failed: "The loss at the stop would exceed the risk budget.", invalid_volume: "The size could not be calculated.",
  volume_below_minimum: "The allowed size is below the minimum lot.", notional_below_minimum: "The order value is below the exchange minimum.",
  insufficient_margin: "Not enough free margin.", margin_usage_limit: "The margin limit would be exceeded.", margin_unavailable: "The margin could not be checked.",
  margin_model_unsupported: "The margin of this symbol cannot be calculated.", account_data_unavailable: "The account data were missing.", account_data_stale: "The account data were too old.",
  position_already_open: "A position in the same direction was already open.", kill_switch: "The kill switch was engaged.",
  entry_error: "A technical error stopped the entry.", entry_refused: "The final entry check refused the plan.",
  risk_rejected: "The preliminary risk check rejected the decision.", final_hold: "The final decision was HOLD.",
  veto_run: "This analysis only informs the crypto trend ledgers.", spot_no_short: "Binance Spot has no short selling: a SELL opens nothing.",
  spot_closed_long: "The SELL closed the open BUY.", simulated: "Simulated analysis: it never opens a position.",
  all_agents_hold: "All agents said HOLD.", below_threshold: "The score is below the threshold.", quorum_not_met: "Fewer than two agents agreed.",
  regime_disagreement: "The agents did not agree on the market regime.", hold: "The decision was HOLD.",
  pending: "The entry check has not finished yet.", not_recorded: "No entry result was recorded for this decision.",
};
const STEP: Record<PaperStep["key"], string> = { fusion: "AI Fusion decision", risk: "Preliminary risk approval", entry: "Final entry check", paper: "PAPER result" };
const STATE: Record<PaperStep["state"], { tone: Tone; label: string }> = {
  passed: { tone: "ok", label: "Passed" }, stopped: { tone: "bad", label: "Stopped here" }, not_reached: { tone: "neutral", label: "Not reached" },
  waiting: { tone: "info", label: "Waiting" }, unknown: { tone: "warn", label: "Not recorded" },
};
/** The preliminary risk result: never just "Approved". */
export const RISK_STEP: Record<string, string> = { approved: "Pre-approved", rejected: "Rejected", not_applicable: "Nothing to check" };

export function PaperStatus({ paper }: { paper: PaperExecution | null | undefined }) {
  const t = useT();
  if (!paper) return <span className="text-ink-3">{DASH}</span>;
  const style = STATUS[paper.status];
  return <Badge tone={style.tone} title={t(PAPER_CODE[paper.code] ?? paper.code)}>{t(style.label)}</Badge>;
}

export const paperReason = (paper: PaperExecution, t: (text: string, vars?: Vars) => string) => t(PAPER_CODE[paper.code] ?? "The final entry check refused the plan.");

export function PaperPath({ paper, signal }: { paper: PaperExecution | null | undefined; signal?: Pick<SignalView, "research_action"> }) {
  const t = useT();
  if (!paper) return null;
  const f = paper.facts;
  const rows: Array<[string, number | undefined, number]> = [
    ["Stop distance proposed", f.proposed_stop_distance, 2], ["Stop distance in force", f.effective_stop_distance, 2], ["Smallest stop distance", f.min_stop_distance, 2],
    ["Largest stop distance", f.max_stop_distance, 2], ["Target distance", f.target_distance, 2], ["Reward/risk", f.reward_risk, 2], ["Minimum reward/risk", f.min_reward_risk, 2],
  ];
  const known = rows.filter(([, v]) => typeof v === "number");
  return (
    <div className="space-y-3" role="group" aria-label={t("Decision steps")} data-testid="paper-path">
      <ol className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        {paper.steps.map((s, i) => (
          <li key={s.key} className={cx("min-w-0 rounded-lg border bg-surface-2/50 p-3", s.state === "stopped" ? "border-rose-500/50" : "border-line")}>
            <div className="text-xs text-ink-3">{i + 1} · {t(STEP[s.key])}</div>
            <div className="mt-1.5 flex flex-wrap items-center gap-2">
              {s.key === "fusion" && signal ? <ActionBadge action={signal.research_action} /> : s.key === "paper" ? <PaperStatus paper={paper} /> : <Badge tone={STATE[s.state].tone}>{t(STATE[s.state].label)}</Badge>}
            </div>
          </li>
        ))}
      </ol>
      <div className="text-sm text-ink-2">{paperReason(paper, t)}{paper.trade_status === "open" && <> <T>It is still open.</T></>}</div>
      {known.length > 0 && <KeyValue items={known.map(([label, v, digits]) => [label, <span key={label} className="num">{formatNumber(v, digits)}</span>])} />}
      {paper.reason && paper.code !== "opened" && <div className="text-xs text-ink-3 [overflow-wrap:anywhere]"><code>{paper.code}</code> · {paper.reason}</div>}
      <p className="text-[11px] text-ink-3"><T>Baseline PAPER only. Virtual plans of the experiments are shown separately under AI Diagnostics.</T></p>
    </div>
  );
}

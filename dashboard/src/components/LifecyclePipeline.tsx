// Workstream 3 (techi-lifecycle-policy/1): the automatic strategy lifecycle as the server's ONE policy describes it.
// Each step is "automatic" (the existing research orchestrator performs it) or waits for a named gate (operator start,
// a new AI budget, dataset admission, protected validation, promotion approval, trading activation). Read only: the
// dashboard shows the policy and the server's next step; it decides nothing.
import type { LifecycleNext, LifecyclePolicyStep } from "../api/types";
import { useT } from "../lib/i18n";
import { useServerText } from "../lib/serverText";
import { Badge } from "./ui";

export const LIFECYCLE_STEP_LABEL: Record<string, string> = {
  campaign: "Campaign", origin: "Origin", development: "Development screen", combined_stress: "Combined stress", robustness: "Robustness",
  learning: "Learning", candidate: "Candidate", recovery: "Recovery", robustness_resumption: "Robustness resumption", continuation: "Continuation",
  qualification: "Qualification", validation: "Validation", paper: "PAPER eligible", demo: "DEMO eligible",
};
export const LIFECYCLE_GATE_LABEL: Record<string, string> = {
  operator_start: "operator starts the campaign", operator_ai_budget: "new AI budget (operator)", dataset_admission: "compatible dataset registration",
  operator_recovery: "operator recovery decision", protected_validation: "protected validation (hold-out)", promotion_approval: "promotion approval",
  trading_activation: "trading activation (locks stay)",
};

/** One line: who takes the next step (the orchestrator, an operator button, or a gate). */
export function LifecycleNextText({ next }: { next: LifecycleNext }) {
  const t = useT();
  const st = useServerText();
  const step = next.step ? t(LIFECYCLE_STEP_LABEL[next.step] ?? next.step) : null;
  const text = next.kind === "automatic" ? `${t("automatic: the research orchestrator proceeds")}${step ? ` · ${step}` : ""}`
    : next.kind === "gate" ? `${t("waiting for a gate")}: ${t(LIFECYCLE_GATE_LABEL[next.gate ?? ""] ?? next.gate ?? "")}${step ? ` · ${step}` : ""}`
    : next.kind === "operator" ? `${t("operator action (automatic lifecycle off)")}${step ? ` · ${step}` : ""}`
    // kind "none": nothing can follow; the server's reason (e.g. no evaluated version: a new campaign is needed) is shown
    : `${t("nothing further")}${next.detail ? `: ${st(next.detail)}` : ""}`;
  const tone = next.kind === "automatic" ? "info" : next.kind === "none" ? "neutral" : "warn";
  return <span data-testid="lifecycle-next"><Badge tone={tone}>{t("Next step")}</Badge> {text}</span>;
}

/** The policy's steps in order: automatic steps and gated steps (with the gate as a tooltip). */
export function LifecyclePipeline({ steps, current }: { steps: LifecyclePolicyStep[]; current?: string | null }) {
  const t = useT();
  return (
    <div className="flex flex-wrap items-center gap-1" data-testid="lifecycle-pipeline">
      {steps.map((s) => (
        <Badge key={s.id} tone={s.automation === "automatic" ? (s.id === current ? "info" : "ok") : "warn"}
          title={s.automation === "gate" ? `${t("gate")}: ${t(LIFECYCLE_GATE_LABEL[s.gate ?? ""] ?? s.gate ?? "")}` : s.performed_by}>
          {`${t(LIFECYCLE_STEP_LABEL[s.id] ?? s.id)} · ${t(s.automation === "automatic" ? "automatic" : "gate")}`}
        </Badge>
      ))}
    </div>
  );
}

/** An agent's own reason for its HOLD (server: ai_diagnostics.AGENT_HOLD_REASONS). */
export const AGENT_HOLD_REASONS: Record<string, string> = {
  no_setup: "No setup",
  conflicting_signals: "Conflicting signals",
  setup_not_triggered: "Setup not triggered yet",
  stop_too_far: "Stop too far",
  costs_too_high: "Costs too high",
  low_volatility: "Low volatility",
  data_quality: "Data quality",
  other: "Another reason",
  not_stated: "No reason stated",
};

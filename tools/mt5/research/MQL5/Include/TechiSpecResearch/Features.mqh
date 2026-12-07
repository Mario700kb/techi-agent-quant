// TECHI Agent Quant: H8 native research interpreter (techi-spec-interpreter/1).
// Identity of the interpreter and its DECLARED feature table. The two tables below are read by
// maq_api.research.native_interpreter (tests/test_research_native_interpreter.py): FEATURES must equal the
// Python matrix and every UNSUPPORTED code must be one the loader (Spec.mqh) can raise. Change both sides together:
// a change is a new interpreter version and a new EX5 that needs its own Windows acceptance.
#ifndef TECHI_SPEC_RESEARCH_FEATURES_MQH
#define TECHI_SPEC_RESEARCH_FEATURES_MQH

#define TSR_EA_NAME "TechiSpecResearchEA"
#define TSR_EA_VERSION "1.00"
#define TSR_INTERPRETER "techi-spec-interpreter/1"
#define TSR_RUN_FORMAT "techi-spec-research-run/1"
#define TSR_SPEC_FILE "techi_research\\spec.json"
#define TSR_SPEC_MAX_BYTES 262144
// the protected hold-out (OD-06 A, 2026-08-10T00:00Z) as a UTC instant: the EA stops before it
#define TSR_PROTECTED_FROM_UTC 1786320000
#define TSR_MAGIC 77320001

// TECHI-FEATURES-BEGIN
string TSR_FEATURES[] =
  {
   "format:techi-strategy/1",
   "engine:agent_quant_mt5",
   "engine:gold_bot",
   "timeframe:M5",
   "timeframe:M15",
   "timeframe:H1",
   "indicator:ema",
   "indicator:sma",
   "indicator:rsi",
   "indicator:atr",
   "indicator:highest",
   "indicator:lowest",
   "indicator:sma_of_indicator",
   "indicator:exclude_current",
   "condition:gt",
   "condition:lt",
   "condition:ge",
   "condition:le",
   "condition:between",
   "operand:price",
   "operand:indicator",
   "operand:number",
   "operand:scaled",
   "exits:stop_loss_atr",
   "exits:take_profit_atr",
   "exits:max_bars",
   "exits:trailing_none",
   "risk:risk_per_trade",
   "risk:single_position",
   "risk:cooldown_bars",
   "risk:max_trades_per_day",
   "risk:max_daily_loss_block_new_entries",
   "risk:daily_loss_basis_realized_and_unrealized",
   "execution:next_open_market_entry",
   "execution:tester_tick_exits",
   "execution:gap_fill_first_executable_price",
   "execution:veto_ignored_strategy_only",
   "filters:weekend_close_buffer_minutes",
   "filters:spread_gate_above_hour_p95",
   "filters:rollover_median_spread_above_multiple",
   "filters:rollover_server_session_window",
   "costs:tester_costs_not_executed",
   "conventions:not_executed"
  };
// TECHI-FEATURES-END

// TECHI-UNSUPPORTED-BEGIN
string TSR_UNSUPPORTED[] =
  {
   "unsupported:format",
   "unsupported:engine",
   "unsupported:timeframe",
   "unsupported:indicator_kind",
   "unsupported:indicator_derived_source",
   "unsupported:filters.time_window",
   "unsupported:risk.on_daily_loss",
   "unsupported:risk.daily_loss_basis"
  };
// TECHI-UNSUPPORTED-END

#endif

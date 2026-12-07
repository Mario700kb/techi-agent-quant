// TECHI Agent Quant: H8 native research EA (techi-spec-interpreter/1). STRATEGY TESTER ONLY.
// Executes ONE registered, immutable techi-strategy/1 specification through the shared interpreter
// (Include/TechiSpecResearch/Interpreter.mqh): one EA for every supported specification, never one EA per strategy.
// The specification is the file MQL5\Files\techi_research\spec.json (the canonical JSON of the version); its
// SHA-256 and size must equal the inputs before anything runs. Init refuses outside the Strategy Tester and in
// optimization (fail closed); every order re-checks MQL_TESTER directly before OrderSend, so no order can reach a
// live or demo account. Unsupported specification elements are refused with explicit codes (run.json "refusal").
// Outputs: MQL5\Files\techi_research\spec_<sha256[:16]>\ of the tester agent: run.json, trades.csv, deals.csv,
// decisions.csv (collected by Collect-TechiEvidence.ps1, sealed by maq_api.research.windows_package).
// Research evidence only: a run never qualifies a strategy and never reads the protected hold-out (2026-08-10).
#property copyright "TECHI"
#property version "1.00"
#property description "TECHI spec research EA: techi-strategy/1 interpreter, Strategy Tester only, research evidence"
#property tester_file "techi_research\\spec.json"

#include <TechiSpecResearch/Interpreter.mqh>

// the registered version id = sha256 of the canonical specification bytes (lowercase hex)
input string InpSpecSha256 = "";
// the size of the specification file in bytes
input int InpSpecBytes = 0;
// the recorded D-SF-9 rule of the broker server (fixed_utc, fixed_+HH, fixed_-HH, gmt2_gmt3_us_dst, gmt2_gmt3_eu_dst)
input string InpTimezoneRule = "";
// commission per lot (round turn, account currency) used ONLY in the position size, as the research engine's sizing
input double InpSizingCommissionPerLot = 0.0;
// filters.rollover server_session_window only: the broker session of the registered cost profile ("none" otherwise):
// clock "server" (the D-SF-9 rule above) or "new_york", the daily break close / reopen minute of that clock, and the
// sha256 of the cost profile it was taken from. Never guessed: a session spec without them is refused.
input string InpSessionClock = "none";
input int InpSessionCloseMinute = 0;
input int InpSessionOpenMinute = 0;
input string InpSessionSourceSha256 = "";

int OnInit()
  {
   if(MQLInfoInteger(MQL_TESTER) == 0 || MQLInfoInteger(MQL_OPTIMIZATION) != 0)
     {
      Print("TECHI SPEC RESEARCH init REFUSED not_strategy_tester");
      return INIT_FAILED;
     }
   return TsrInit(InpSpecSha256, InpSpecBytes, InpTimezoneRule, InpSizingCommissionPerLot, InpSessionClock,
                  InpSessionCloseMinute, InpSessionOpenMinute, InpSessionSourceSha256);
  }

void OnTick()
  {
   TsrTick();
  }

double OnTester()
  {
   TsrFinish("tester");
   return TsrTesterResult();
  }

void OnDeinit(const int reason)
  {
   if(MQLInfoInteger(MQL_TESTER) == 0) return;
   TsrFinish("deinit");
   Print("TECHI SPEC RESEARCH deinit reason=" + IntegerToString(reason));
  }

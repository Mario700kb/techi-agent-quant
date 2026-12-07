// TECHI Agent Quant: H8 native research interpreter (techi-spec-interpreter/1).
// ONE reusable interpreter for every supported immutable techi-strategy/1 specification (not one EA per strategy).
// The specification is an input FILE (MQL5\Files\techi_research\spec.json, shipped to the tester agent by
// #property tester_file) whose SHA-256 must equal the input InpSpecSha256 (the registered version id) before
// anything runs. Strategy Tester only: init refuses outside MQL_TESTER and in optimization, and every order
// re-checks it (Broker.mqh). Deterministic: no random number, no local clock, no network, no DLL.
//
// Bar procedure (research_engine/engine.py run(), mirrored per bar of the specification timeframe; i = the bar
// whose first tick is being processed, t = i - 1 the bar that just closed):
//   1. the closed bar t is appended and every indicator computed at t (Series.mqh);
//   2. the decision at the close of t (engine._decide): only when no position was open at the end of bar t;
//      t >= ready, the first entry whose conditions all hold, then cooldown, max_trades_per_day, daily loss
//      (realised; flat at a decision), then the filters in engine._filters_block order: rollover (the trailing
//      median rule, or the broker session window from explicit, hashed run inputs), the weekend close buffer and the
//      spread gate (the last known bar spread of t above the trailing p95 of the next bar's UTC hour), with the
//      engine's skip names;
//   3. a new UTC day starts the day counters (balance at the day start, realised P&L, entries);
//   4. a position the tester closed (stop / target, on its own ticks) is recorded: exit bar i, cooldown until
//      i + cooldown_bars, its native net added to the day's realised P&L;
//   5. time exit: at the open of bar entry + max_bars (market close);
//   6. entry at the open of i (market, ask for buy / bid for sell) with stop and target from the fill and the ATR of
//      t; size = risk x balance / (stop distance x value per price unit + sizing commission), floored to the
//      volume step; below the minimum volume, above the maximum, without margin or inside the stops level: skipped.
// Native differences that are NOT the research engine's (reported, never hidden): fills, spreads, commission and
// swap are the tester's; stop / target trigger on the tester's ticks (no stop-first convention inside a bar; a
// target crossed by a gap fills at the tester's price); a position open at the end of the test is closed by the
// tester (exit_reason end_of_test); indicators seed at the first warm-up bar (3 x (ready + 1) bars before the test).
#ifndef TECHI_SPEC_RESEARCH_INTERPRETER_MQH
#define TECHI_SPEC_RESEARCH_INTERPRETER_MQH
#include "Series.mqh"
#include "Trailing.mqh"
#include "Broker.mqh"
#include "Report.mqh"

struct TsrTrade
  {
   long position;
   long signal_utc;
   long entry_bar_utc;
   int side;
   double sl;
   double tp;
   bool has_tp;
   double requested;
   string exit_reason;   // set by the EA for its own closes (time)
  };

TsrSpec g_tsr;
string g_tsr_status = "init";      // init | running | completed | refused | fault | holdout
string g_tsr_refusal = "";
string g_tsr_dir = "";
string g_tsr_in_sha = "";
int g_tsr_in_bytes = 0;
string g_tsr_in_rule = "";
double g_tsr_in_commission = 0.0;
// the broker session of filters.rollover server_session_window: explicit run inputs derived from the registered cost
// profile (never guessed): clock 0 none, 1 server (the D-SF-9 rule), 2 new_york; [close - before, open + after)
int g_tsr_session_clock = 0;
string g_tsr_in_session_clock = "";
int g_tsr_session_close = 0;
int g_tsr_session_open = 0;
string g_tsr_session_source = "";
string g_tsr_spec_sha = "";
int g_tsr_spec_bytes = 0;
bool g_tsr_started = false;
int g_tsr_warmup = 0;
long g_tsr_cur_bar = 0;
long g_tsr_first_tick_utc = 0;
long g_tsr_last_tick_utc = 0;
long g_tsr_first_bar_utc = 0;
bool g_tsr_holdout = false;
bool g_tsr_finished = false;
// trading state
bool g_tsr_has_pos = false;
bool g_tsr_last_tick_pos = false;
long g_tsr_pos_id = 0;
long g_tsr_pos_ticket = 0;
int g_tsr_pos_dir = 0;
double g_tsr_pos_vol = 0.0;
int g_tsr_pos_trade = -1;
int g_tsr_entry_index = -1;
int g_tsr_cooldown_until = -1;
long g_tsr_day = -1;
double g_tsr_day_start = 0.0;
double g_tsr_day_realised = 0.0;
int g_tsr_day_entries = 0;
bool g_tsr_friday_known = false;
long g_tsr_friday_close_sod = 0;
// records
TsrTrade g_tsr_trades[];
int g_tsr_nt = 0;
string g_tsr_decisions = "";
string g_tsr_skip_name[];
int g_tsr_skip_count[];
int g_tsr_signals = 0;
int g_tsr_entries = 0;
int g_tsr_bars_seen = 0;

void TsrLog(const string text)
  {
   Print("TECHI SPEC RESEARCH " + text);
  }

void TsrSkip(const string name)
  {
   const int n = ArraySize(g_tsr_skip_name);
   for(int i = 0; i < n; i++)
      if(g_tsr_skip_name[i] == name) { g_tsr_skip_count[i]++; return; }
   ArrayResize(g_tsr_skip_name, n + 1);
   ArrayResize(g_tsr_skip_count, n + 1);
   g_tsr_skip_name[n] = name;
   g_tsr_skip_count[n] = 1;
  }

void TsrDecisionLine(const int t, const int side, const string outcome, const string detail)
  {
   g_tsr_decisions += TsrIsoUtc(g_tsr_butc[t]) + "," + (side > 0 ? "buy" : "sell") + "," + outcome + "," +
                      TsrCsvSafe(detail) + "\n";
  }

bool TsrValidSha(const string text)
  {
   if(StringLen(text) != 64) return false;
   for(int i = 0; i < 64; i++)
     {
      const ushort c = StringGetCharacter(text, i);
      if(!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
     }
   return true;
  }

void TsrFinish(const string where);

// A refusal after a successful init (history, clock, order): the run stops and says why (fail closed).
void TsrStop(const string status, const string code)
  {
   if(g_tsr_status != "running") return;
   g_tsr_status = status;
   g_tsr_refusal = code;
   TsrLog(status + " " + code);
   TsrFinish("stop");
   ExpertRemove();
  }

int TsrRefuseInit(const string code)
  {
   g_tsr_status = "refused";
   g_tsr_refusal = code;
   TsrLog("init REFUSED " + code);
   TsrFinish("init");
   return INIT_PARAMETERS_INCORRECT;
  }

int TsrPeriodMinutes()
  {
   const ENUM_TIMEFRAMES p = Period();
   if(p == PERIOD_M5) return 5;
   if(p == PERIOD_M15) return 15;
   if(p == PERIOD_H1) return 60;
   return 0;
  }

// ---------------------------------------------------------------- init
int TsrInit(const string spec_sha256, const int spec_bytes, const string timezone_rule, const double sizing_commission,
            const string session_clock, const int session_close, const int session_open, const string session_source)
  {
   if(!TsrTesterOnly())
     {
      // outside the Strategy Tester nothing is read or written: the EA never runs on a live or demo chart
      TsrLog("init REFUSED not_strategy_tester");
      return INIT_FAILED;
     }
   g_tsr_in_sha = spec_sha256;
   g_tsr_in_bytes = spec_bytes;
   g_tsr_in_rule = timezone_rule;
   g_tsr_in_commission = sizing_commission;
   g_tsr_in_session_clock = session_clock;
   g_tsr_session_close = session_close;
   g_tsr_session_open = session_open;
   g_tsr_session_source = session_source;
   g_tsr_dir = "techi_research\\spec_" + (TsrValidSha(spec_sha256) ? StringSubstr(spec_sha256, 0, 16) : "invalid") + "\\";
   TsrSeriesReset();
   if(!TsrValidSha(spec_sha256)) return TsrRefuseInit("input_spec_sha256_invalid");
   if(!TsrShaSelfTest()) return TsrRefuseInit("sha256_selftest_failed");
   if(!TsrClockInit(timezone_rule)) return TsrRefuseInit("timezone_rule_invalid");
   if(!MathIsValidNumber(sizing_commission) || sizing_commission < 0.0 || sizing_commission > 1000.0)
      return TsrRefuseInit("sizing_commission_invalid");
   if(session_clock == "none") g_tsr_session_clock = 0;
   else if(session_clock == "server") g_tsr_session_clock = 1;
   else if(session_clock == "new_york") g_tsr_session_clock = 2;
   else return TsrRefuseInit("session_inputs_invalid");
   if(g_tsr_session_clock == 0 && (session_close != 0 || session_open != 0 || session_source != ""))
      return TsrRefuseInit("session_inputs_invalid");
   if(g_tsr_session_clock != 0 && (session_close < 0 || session_close > 1439 || session_open < 0 || session_open > 1439 ||
                                   !TsrValidSha(session_source)))
      return TsrRefuseInit("session_inputs_invalid");
   int n = 0;
   const int rc = TsrReadFile(TSR_SPEC_FILE, TSR_SPEC_MAX_BYTES, g_tsr_jb, n);
   if(rc == 1) return TsrRefuseInit("spec_file_missing");
   if(rc == 2) return TsrRefuseInit("spec_file_too_large");
   if(rc != 0) return TsrRefuseInit("spec_file_read_error");
   g_tsr_spec_bytes = n;
   g_tsr_spec_sha = TsrSha256(g_tsr_jb, n);
   if(g_tsr_spec_sha == "") return TsrRefuseInit("sha256_failed");
   if(n != spec_bytes) return TsrRefuseInit("spec_bytes_mismatch");
   if(g_tsr_spec_sha != spec_sha256) return TsrRefuseInit("spec_sha256_mismatch");
   const int root = TsrJsonParse(n);
   if(root < 0) return TsrRefuseInit("spec_invalid:json:" + g_tsr_jerr);
   if(!TsrSpecLoad(root, g_tsr)) return TsrRefuseInit(g_tsr.error);
   if(_Symbol != g_tsr.instrument) return TsrRefuseInit("symbol_mismatch");
   if(TsrPeriodMinutes() != g_tsr.tf_minutes) return TsrRefuseInit("period_mismatch");
   if(g_tsr.roll == TSR_ROLL_SESSION && g_tsr_session_clock == 0) return TsrRefuseInit("session_inputs_missing");
   if(g_tsr.roll != TSR_ROLL_SESSION && g_tsr_session_clock != 0) return TsrRefuseInit("session_inputs_unexpected");
   TsrTrailInit(g_tsr.needs_stats, g_tsr.roll == TSR_ROLL_MEDIAN, g_tsr.trailing_days);
   const double tick_size = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   const double tick_value = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   const double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   const double vmin = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   if(!(tick_size > 0.0) || !(tick_value > 0.0) || !(step > 0.0) || !(vmin > 0.0)) return TsrRefuseInit("symbol_spec_invalid");
   g_tsr_warmup = 3 * (g_tsr.ready + 1);
   g_tsr_status = "running";
   TsrLog("init OK " + g_tsr.strategy_id + " " + g_tsr.version + " spec " + g_tsr_spec_sha);
   return INIT_SUCCEEDED;
  }

// ---------------------------------------------------------------- bars
void TsrFridayCheck(const int t)
  {
   if(t < 1) return;
   if(g_tsr_butc[t] - g_tsr_butc[t - 1] >= 86400 && TsrUtcWeekday(g_tsr_butc[t - 1]) == 4)
     {
      g_tsr_friday_known = true;
      g_tsr_friday_close_sod = TsrUtcSecondOfDay(g_tsr_butc[t - 1] + (long)g_tsr.tf_minutes * 60);
     }
  }

bool TsrAppendRate(const MqlRates &r)
  {
   const long server = (long)r.time;
   const long utc = TsrServerToUtc(server);
   if(utc < 0) { TsrStop("fault", "clock_conversion_failed"); return false; }
   if(!TsrAppendBar(g_tsr, server, utc, r.open, r.high, r.low, r.close, (double)r.spread * _Point))
     {
      TsrStop("fault", "bar_order_or_memory");
      return false;
     }
   const int t = g_tsr_bn - 1;
   TsrFridayCheck(t);
   // engine order: bar t - 1 became history after its decision, then the window advances to bar t
   if(t >= 1) TsrTrailAdd(t - 1);
   TsrTrailAdvance(g_tsr_butc[t]);
   g_tsr_bars_seen++;
   return true;
  }

bool TsrWarmup(const long bar_open)
  {
   MqlRates rates[];
   ArraySetAsSeries(rates, false);
   const int got = CopyRates(_Symbol, _Period, 1, g_tsr_warmup, rates);
   if(got < g_tsr_warmup)
     {
      TsrStop("refused", "warmup_history_short:" + IntegerToString(got) + "<" + IntegerToString(g_tsr_warmup));
      return false;
     }
   for(int i = 0; i < got; i++)
     {
      if((long)rates[i].time >= bar_open) { TsrStop("fault", "warmup_bar_not_closed"); return false; }
      if(!TsrAppendRate(rates[i])) return false;
     }
   g_tsr_first_bar_utc = g_tsr_butc[0];
   g_tsr_started = true;
   return true;
  }

bool TsrAppendClosed(const long bar_open)
  {
   MqlRates rates[];
   ArraySetAsSeries(rates, false);
   const long last = g_tsr_bt[g_tsr_bn - 1];
   const int got = CopyRates(_Symbol, _Period, (datetime)(last + 1), (datetime)(bar_open - 1), rates);
   if(got <= 0) { TsrStop("fault", "closed_bar_missing"); return false; }
   for(int i = 0; i < got; i++)
      if(!TsrAppendRate(rates[i])) return false;
   return true;
  }

// ---------------------------------------------------------------- decision (engine._decide)
string TsrFiltersBlock(const int t, const long next_utc);

int TsrDecide(const int t, const long next_utc)
  {
   if(t < g_tsr.ready) return 0;
   const int side = TsrSignalSide(g_tsr, t);
   if(side == 0) return 0;
   g_tsr_signals++;
   string outcome = "";
   if(t <= g_tsr_cooldown_until) outcome = "cooldown";
   else if(g_tsr.has_max_trades && g_tsr_day_entries >= g_tsr.max_trades_per_day &&
           TsrUtcDay(next_utc) == TsrUtcDay(g_tsr_butc[t]))
      outcome = "max_trades_per_day";
   else if(g_tsr.has_daily_loss && g_tsr_day_realised <= -g_tsr.max_daily_loss * g_tsr_day_start) outcome = "daily_loss";
   else outcome = TsrFiltersBlock(t, next_utc);
   if(outcome != "")
     {
      TsrSkip(outcome);
      TsrDecisionLine(t, side, outcome, "");
      return 0;
     }
   return side;
  }

// engine.SpreadModel.in_session_block for the run's session inputs
bool TsrSessionBlock(const long utc)
  {
   if(g_tsr_session_clock == 1)
     {
      const int minute = (int)(TsrUtcSecondOfDay(utc + TsrOffset(utc)) / 60);
      return g_tsr_session_close - g_tsr.before_break <= minute || minute < g_tsr_session_open + g_tsr.after_open;
     }
   const int minute = (int)(TsrUtcSecondOfDay(utc + TsrNewYorkOffset(utc)) / 60);
   return g_tsr_session_close - g_tsr.before_break <= minute && minute < g_tsr_session_open + g_tsr.after_open;
  }

// engine._filters_block for the entry at the open of the next bar (decided at the close of t): "" = permitted
string TsrFiltersBlock(const int t, const long next_utc)
  {
   const int hour = TsrHourOf(next_utc);
   if(g_tsr.roll == TSR_ROLL_SESSION)
     {
      if(TsrSessionBlock(next_utc)) return "rollover_window";
     }
   else if(g_tsr.roll == TSR_ROLL_MEDIAN)
     {
      const int roll = TsrRolloverHour(hour, g_tsr.roll_multiple);
      if(roll < 0) return "no_spread_statistics";
      if(roll > 0) return "rollover_hour";
     }
   if(g_tsr.has_weekend && TsrUtcWeekday(next_utc) == 4)
     {
      if(!g_tsr_friday_known) return "weekend_close_unknown";
      if(next_utc >= TsrUtcDay(next_utc) * 86400 + g_tsr_friday_close_sod - (long)g_tsr.weekend_buffer * 60)
         return "weekend_buffer";
     }
   if(g_tsr.gate_p95)
     {
      double p95 = 0.0;
      if(!TsrHourP95(hour, p95)) return "no_spread_statistics";
      if(g_tsr_bs[t] > p95) return "spread_gate";  // the last known spread (bar t), never the coming bar's
     }
   return "";
  }

void TsrDayRoll(const long bar_utc)
  {
   const long day = TsrUtcDay(bar_utc);
   if(day == g_tsr_day) return;
   g_tsr_day = day;
   g_tsr_day_start = AccountInfoDouble(ACCOUNT_BALANCE);
   g_tsr_day_realised = 0.0;
   g_tsr_day_entries = 0;
  }

// ---------------------------------------------------------------- position state
void TsrDetectClose()
  {
   if(!g_tsr_has_pos) return;
   long ticket = 0, identifier = 0;
   int direction = 0;
   double volume = 0.0;
   if(TsrBrokerPosition(ticket, identifier, direction, volume)) return;
   double net = 0.0;
   TsrBrokerPositionNet(g_tsr_pos_id, net);
   g_tsr_day_realised += net;
   g_tsr_cooldown_until = g_tsr_bn + g_tsr.cooldown_bars;  // the exit bar is the bar being formed (index g_tsr_bn)
   g_tsr_has_pos = false;
   g_tsr_pos_id = 0;
   g_tsr_pos_ticket = 0;
   g_tsr_pos_trade = -1;
  }

void TsrTimeExit()
  {
   if(!g_tsr_has_pos || !g_tsr.has_max_bars || g_tsr_bn - g_tsr_entry_index < g_tsr.max_bars) return;
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick)) { TsrStop("fault", "time_exit_no_quote"); return; }
   string refusal = "";
   long deal = 0;
   double fill = 0.0;
   const double price = g_tsr_pos_dir > 0 ? tick.bid : tick.ask;
   if(!TsrBrokerSend(TSR_SEND_CLOSE, g_tsr_pos_dir, g_tsr_pos_vol, price, 0.0, 0.0, g_tsr_pos_ticket, refusal, deal, fill))
     {
      TsrStop("fault", "time_exit_refused:" + refusal);
      return;
     }
   if(g_tsr_pos_trade >= 0) g_tsr_trades[g_tsr_pos_trade].exit_reason = "time";
   TsrDetectClose();
  }

int TsrVolumeDigits(const double step)
  {
   int digits = 0;
   double scaled = step;
   while(digits < 8 && MathAbs(scaled - MathRound(scaled)) > 1e-9)
     {
      scaled *= 10.0;
      digits++;
     }
   return digits;
  }

void TsrEnter(const int side, const int t)
  {
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick)) { TsrSkip("no_quote"); TsrDecisionLine(t, side, "no_quote", ""); return; }
   const double fill = side > 0 ? tick.ask : tick.bid;
   const double a = g_tsr_sv[g_tsr.exit_atr].v[t];
   const double stop_dist = g_tsr.sl_atr * a;
   const double stop = side > 0 ? fill - stop_dist : fill + stop_dist;
   double target = 0.0;
   double tp_dist = 0.0;
   if(g_tsr.has_tp)
     {
      tp_dist = g_tsr.tp_atr * a;
      target = side > 0 ? fill + tp_dist : fill - tp_dist;
     }
   const double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   const double tick_size = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   const double tick_value = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   const double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   const double vmin = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   const double vmax = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   const double point = SymbolInfoDouble(_Symbol, SYMBOL_POINT);
   const int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   const double vpp = tick_value / tick_size;
   const double per_lot = stop_dist * vpp + g_tsr_in_commission;
   double volume = per_lot > 0.0 ? MathFloor(g_tsr.risk_per_trade * balance / per_lot / step + 1e-9) * step : 0.0;
   volume = NormalizeDouble(volume, TsrVolumeDigits(step));
   string outcome = "";
   string detail = "";
   double margin = 0.0;
   const double stops_level = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * point;
   if(!(stop_dist > 0.0)) outcome = "invalid_stop";
   else if(volume + 1e-12 < vmin) outcome = "below_min_volume";
   else if(vmax > 0.0 && volume > vmax + 1e-12) outcome = "above_max_volume";
   else if(!TsrBrokerMargin(side, volume, fill, margin) || margin > AccountInfoDouble(ACCOUNT_MARGIN_FREE)) outcome = "insufficient_margin";
   else if(stops_level > 0.0 && (stop_dist < stops_level || (g_tsr.has_tp && tp_dist < stops_level))) outcome = "stops_level";
   if(outcome == "")
     {
      string refusal = "";
      long deal = 0;
      double got = 0.0;
      const double sl = NormalizeDouble(stop, digits);
      const double tp = g_tsr.has_tp ? NormalizeDouble(target, digits) : 0.0;
      if(TsrBrokerSend(TSR_SEND_OPEN, side, volume, fill, sl, tp, 0, refusal, deal, got))
        {
         long ticket = 0, identifier = 0;
         int direction = 0;
         double pos_volume = 0.0;
         if(!TsrBrokerPosition(ticket, identifier, direction, pos_volume)) { TsrStop("fault", "position_not_found_after_entry"); return; }
         const int k = g_tsr_nt;
         ArrayResize(g_tsr_trades, k + 1, 1024);
         g_tsr_trades[k].position = identifier;
         g_tsr_trades[k].signal_utc = g_tsr_butc[t];
         g_tsr_trades[k].entry_bar_utc = TsrServerToUtc(g_tsr_cur_bar);
         g_tsr_trades[k].side = side;
         g_tsr_trades[k].sl = sl;
         g_tsr_trades[k].tp = tp;
         g_tsr_trades[k].has_tp = g_tsr.has_tp;
         g_tsr_trades[k].requested = fill;
         g_tsr_trades[k].exit_reason = "";
         g_tsr_nt = k + 1;
         g_tsr_has_pos = true;
         g_tsr_pos_id = identifier;
         g_tsr_pos_ticket = ticket;
         g_tsr_pos_dir = direction;
         g_tsr_pos_vol = pos_volume;
         g_tsr_pos_trade = k;
         g_tsr_entry_index = g_tsr_bn;
         g_tsr_day_entries++;
         g_tsr_entries++;
         TsrDecisionLine(t, side, "entered", "position " + IntegerToString(identifier));
         return;
        }
      outcome = "order_refused";
      detail = refusal;
     }
   TsrSkip(outcome);
   TsrDecisionLine(t, side, outcome, detail);
  }

// ---------------------------------------------------------------- tick
void TsrTick()
  {
   if(g_tsr_status != "running") return;
   const long server = (long)TimeCurrent();
   const long utc = TsrServerToUtc(server);
   if(utc < 0) { TsrStop("fault", "clock_conversion_failed"); return; }
   if(utc >= TSR_PROTECTED_FROM_UTC)
     {
      g_tsr_holdout = true;
      TsrStop("holdout", "holdout_boundary_reached");
      return;
     }
   if(g_tsr_first_tick_utc == 0) g_tsr_first_tick_utc = utc;
   g_tsr_last_tick_utc = utc;
   const long bar_open = (long)iTime(_Symbol, _Period, 0);
   if(bar_open <= 0) return;
   if(!g_tsr_started)
     {
      if(!TsrWarmup(bar_open)) return;
      g_tsr_cur_bar = bar_open;
      TsrDayRoll(TsrServerToUtc(bar_open));
      g_tsr_last_tick_pos = false;
      return;  // no decision at the first bar (the engine has no pending entry at its first bar either)
     }
   const bool new_bar = bar_open != g_tsr_cur_bar;
   int pending = 0;
   int signal_t = -1;
   if(new_bar)
     {
      if(!TsrAppendClosed(bar_open)) return;
      g_tsr_cur_bar = bar_open;
      const long bar_utc = TsrServerToUtc(bar_open);
      if(bar_utc < 0) { TsrStop("fault", "clock_conversion_failed"); return; }
      signal_t = g_tsr_bn - 1;
      if(!g_tsr_last_tick_pos) pending = TsrDecide(signal_t, bar_utc);
      TsrDayRoll(bar_utc);
     }
   TsrDetectClose();
   if(new_bar)
     {
      TsrTimeExit();
      if(g_tsr_status != "running") return;
      if(pending != 0 && !g_tsr_has_pos) TsrEnter(pending, signal_t);
     }
   g_tsr_last_tick_pos = g_tsr_has_pos;
  }

// ---------------------------------------------------------------- finish: the output files
string TsrExitReason(const TsrTrade &tr, const TsrDeal &d, const double point)
  {
   if(d.reason_code == DEAL_REASON_SL)
     {
      const bool gap = tr.side > 0 ? d.price < tr.sl - 0.5 * point : d.price > tr.sl + 0.5 * point;
      return gap ? "stop_gap" : "stop";
     }
   if(d.reason_code == DEAL_REASON_TP) return "target";
   if(d.reason_code == DEAL_REASON_EXPERT) return tr.exit_reason != "" ? tr.exit_reason : "expert";
   if(StringFind(d.comment, "end of test") >= 0) return "end_of_test";
   return "other_" + d.reason;
  }

void TsrFinish(const string where)
  {
   if(g_tsr_dir == "") return;
   if(g_tsr_status == "running" && (where == "tester" || where == "deinit")) g_tsr_status = "completed";
   const int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   const double point = SymbolInfoDouble(_Symbol, SYMBOL_POINT);
   TsrDeal deals[];
   const int nd = TsrBrokerDeals((long)TimeCurrent() + 86400, deals);
   // deals.csv: every native deal of the tester account (read only)
   string text = "ticket,order,position_id,time_server,time_utc,time_msc,type,entry,volume,price,commission,swap,profit,fee,"
                 "magic,reason,symbol,comment\n";
   for(int i = 0; i < nd; i++)
      text += IntegerToString(deals[i].ticket) + "," + IntegerToString(deals[i].order) + "," + IntegerToString(deals[i].position) +
              "," + IntegerToString(deals[i].time) + "," + TsrIsoUtc(TsrServerToUtc(deals[i].time)) + "," +
              IntegerToString(deals[i].time_msc) + "," + deals[i].type + "," + deals[i].entry + "," + TsrNum(deals[i].volume, 8) + "," +
              TsrNum(deals[i].price, digits) + "," + TsrMoney(deals[i].commission) + "," + TsrMoney(deals[i].swap) + "," +
              TsrMoney(deals[i].profit) + "," + TsrMoney(deals[i].fee) + "," + IntegerToString(deals[i].magic) + "," + deals[i].reason +
              "," + TsrCsvSafe(deals[i].symbol) + "," + TsrCsvSafe(deals[i].comment) + "\n";
   if(g_tsr_status != "init") TsrWriteFile(g_tsr_dir + "deals.csv", text);
   // trades.csv: one row per research position, native P&L from its deals
   text = "trade,dir,signal_utc,entry_utc,entry_price,volume,sl,tp,exit_utc,exit_price,exit_reason,native_profit,"
          "native_commission,native_swap,native_net,position_id,requested_price\n";
   double sum_profit = 0.0, sum_commission = 0.0, sum_swap = 0.0, sum_net = 0.0;
   double equity = 0.0, peak = 0.0, drawdown = 0.0;
   int closed = 0, open_at_end = 0;
   for(int k = 0; k < g_tsr_nt; k++)
     {
      double profit = 0.0, commission = 0.0, swap = 0.0, entry_price = 0.0, volume = 0.0;
      long entry_time = 0;
      int exit_deal = -1;
      for(int i = 0; i < nd; i++)
        {
         if(deals[i].position != g_tsr_trades[k].position || deals[i].magic != TSR_MAGIC) continue;
         profit += deals[i].profit;
         commission += deals[i].commission + deals[i].fee;
         swap += deals[i].swap;
         if(deals[i].entry_code == DEAL_ENTRY_IN && entry_time == 0)
           {
            entry_time = deals[i].time;
            entry_price = deals[i].price;
            volume = deals[i].volume;
           }
         if(deals[i].entry_code == DEAL_ENTRY_OUT || deals[i].entry_code == DEAL_ENTRY_OUT_BY) exit_deal = i;
        }
      if(exit_deal < 0)
        {
         // no exit deal at this finish call (the tester closes open positions at the end of the test)
         open_at_end++;
         text += IntegerToString(k + 1) + "," + (g_tsr_trades[k].side > 0 ? "buy" : "sell") + "," + TsrIsoUtc(g_tsr_trades[k].signal_utc) +
                 "," + TsrIsoUtc(TsrServerToUtc(entry_time)) + "," + TsrNum(entry_price, digits) + "," + TsrNum(volume, 8) + "," +
                 TsrNum(g_tsr_trades[k].sl, digits) + "," + (g_tsr_trades[k].has_tp ? TsrNum(g_tsr_trades[k].tp, digits) : "") +
                 ",,,open,,,,," + IntegerToString(g_tsr_trades[k].position) + "," + TsrNum(g_tsr_trades[k].requested, digits) + "\n";
         continue;
        }
      const double net = profit + commission + swap;
      closed++;
      sum_profit += profit;
      sum_commission += commission;
      sum_swap += swap;
      sum_net += net;
      equity += net;
      if(equity > peak) peak = equity;
      if(peak - equity > drawdown) drawdown = peak - equity;
      text += IntegerToString(k + 1) + "," + (g_tsr_trades[k].side > 0 ? "buy" : "sell") + "," + TsrIsoUtc(g_tsr_trades[k].signal_utc) +
              "," + TsrIsoUtc(TsrServerToUtc(entry_time)) + "," + TsrNum(entry_price, digits) + "," + TsrNum(volume, 8) + "," +
              TsrNum(g_tsr_trades[k].sl, digits) + "," + (g_tsr_trades[k].has_tp ? TsrNum(g_tsr_trades[k].tp, digits) : "") + "," +
              TsrIsoUtc(TsrServerToUtc(deals[exit_deal].time)) + "," + TsrNum(deals[exit_deal].price, digits) + "," +
              TsrExitReason(g_tsr_trades[k], deals[exit_deal], point) + "," + TsrMoney(profit) + "," + TsrMoney(commission) + "," +
              TsrMoney(swap) + "," + TsrMoney(net) + "," + IntegerToString(g_tsr_trades[k].position) + "," +
              TsrNum(g_tsr_trades[k].requested, digits) + "\n";
     }
   if(g_tsr_status != "init") TsrWriteFile(g_tsr_dir + "trades.csv", text);
   if(g_tsr_status != "init") TsrWriteFile(g_tsr_dir + "decisions.csv", "signal_utc,side,outcome,detail\n" + g_tsr_decisions);
   // run.json
   string skipped = "{";
   const int ns = ArraySize(g_tsr_skip_name);
   bool used[];
   ArrayResize(used, ns);
   for(int a = 0; a < ns; a++) used[a] = false;
   for(int pass = 0; pass < ns; pass++)
     {
      int best = -1;
      for(int b = 0; b < ns; b++)
         if(!used[b] && (best < 0 || StringCompare(g_tsr_skip_name[b], g_tsr_skip_name[best]) < 0)) best = b;
      used[best] = true;
      skipped += (pass > 0 ? "," : "") + TsrQ(g_tsr_skip_name[best]) + ":" + IntegerToString(g_tsr_skip_count[best]);
     }
   skipped += "}";
   string features = "[";
   for(int f = 0; f < ArraySize(TSR_FEATURES); f++) features += (f > 0 ? "," : "") + TsrQ(TSR_FEATURES[f]);
   features += "]";
   string codes = "[";
   for(int u = 0; u < ArraySize(TSR_UNSUPPORTED); u++) codes += (u > 0 ? "," : "") + TsrQ(TSR_UNSUPPORTED[u]);
   codes += "]";
   const bool spec_loaded = g_tsr.ok;
   string run = "{";
   run += "\"format\":" + TsrQ(TSR_RUN_FORMAT);
   run += ",\"status\":" + TsrQ(g_tsr_status);
   run += ",\"refusal\":" + (g_tsr_refusal == "" ? "null" : TsrQ(g_tsr_refusal));
   run += ",\"finish\":" + TsrQ(where);
   run += ",\"ea\":{\"name\":" + TsrQ(TSR_EA_NAME) + ",\"version\":" + TsrQ(TSR_EA_VERSION) + ",\"interpreter\":" + TsrQ(TSR_INTERPRETER) +
          ",\"magic\":" + IntegerToString(TSR_MAGIC) + ",\"features\":" + features + ",\"unsupported_codes\":" + codes + "}";
   run += ",\"terminal_build\":" + IntegerToString(TerminalInfoInteger(TERMINAL_BUILD));
   run += ",\"tester\":{\"symbol\":" + TsrQ(_Symbol) + ",\"period_minutes\":" + IntegerToString(TsrPeriodMinutes()) +
          ",\"deposit_currency\":" + TsrQ(AccountInfoString(ACCOUNT_CURRENCY)) + "}";
   run += ",\"inputs\":{\"InpSpecSha256\":" + TsrQ(g_tsr_in_sha) + ",\"InpSpecBytes\":" + IntegerToString(g_tsr_in_bytes) +
          ",\"InpTimezoneRule\":" + TsrQ(g_tsr_in_rule) + ",\"InpSizingCommissionPerLot\":" + TsrNum(g_tsr_in_commission, 6) +
          ",\"InpSessionClock\":" + TsrQ(g_tsr_in_session_clock) + ",\"InpSessionCloseMinute\":" + IntegerToString(g_tsr_session_close) +
          ",\"InpSessionOpenMinute\":" + IntegerToString(g_tsr_session_open) + ",\"InpSessionSourceSha256\":" + TsrQ(g_tsr_session_source) + "}";
   run += ",\"spec\":{\"sha256\":" + (g_tsr_spec_sha == "" ? "null" : TsrQ(g_tsr_spec_sha)) + ",\"bytes\":" + IntegerToString(g_tsr_spec_bytes) +
          ",\"sha256_verified\":" + (g_tsr_spec_sha != "" && g_tsr_spec_sha == g_tsr_in_sha ? "true" : "false") +
          ",\"strategy_id\":" + (spec_loaded ? TsrQ(g_tsr.strategy_id) : "null") + ",\"version\":" + (spec_loaded ? TsrQ(g_tsr.version) : "null") +
          ",\"timeframe\":" + (spec_loaded ? TsrQ(g_tsr.timeframe) : "null") + "}";
   run += ",\"warmup\":{\"bars\":" + IntegerToString(g_tsr_warmup) + ",\"ready_index\":" + IntegerToString(spec_loaded ? g_tsr.ready : -1) + "}";
   run += ",\"first_m1_bar_utc\":" + TsrQTime(g_tsr_first_bar_utc);
   run += ",\"first_bar_utc\":" + TsrQTime(g_tsr_first_bar_utc);
   run += ",\"first_tick_utc\":" + TsrQTime(g_tsr_first_tick_utc);
   run += ",\"last_tick_utc\":" + TsrQTime(g_tsr_last_tick_utc);
   run += ",\"holdout_boundary_utc\":" + TsrQTime(TSR_PROTECTED_FROM_UTC);
   run += ",\"holdout_boundary_reached\":" + (g_tsr_holdout ? "true" : "false");
   run += ",\"counters\":{\"bars\":" + IntegerToString(g_tsr_bars_seen) + ",\"signals\":" + IntegerToString(g_tsr_signals) +
          ",\"entries\":" + IntegerToString(g_tsr_entries) + ",\"skipped\":" + skipped + "}";
   run += ",\"summary\":{\"trades\":" + IntegerToString(closed) + ",\"open_at_finish\":" + IntegerToString(open_at_end) +
          ",\"native_profit\":" + TsrMoney(sum_profit) + ",\"native_commission\":" + TsrMoney(sum_commission) +
          ",\"native_swap\":" + TsrMoney(sum_swap) + ",\"native_net\":" + TsrMoney(sum_net) + ",\"max_drawdown\":" + TsrMoney(drawdown) + "}";
   run += ",\"write_fault\":" + (g_tsr_write_fault ? "true" : "false");
   run += ",\"outputs\":[\"run.json\",\"trades.csv\",\"deals.csv\",\"decisions.csv\"]";
   run += "}\n";
   TsrWriteFile(g_tsr_dir + "run.json", run);
   g_tsr_finished = true;
  }

double TsrTesterResult()
  {
   return g_tsr_status == "running" || g_tsr_status == "completed" ? AccountInfoDouble(ACCOUNT_BALANCE) : 0.0;
  }

#endif

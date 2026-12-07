// TECHI Agent Quant: H8 native research interpreter (techi-spec-interpreter/1).
// Strict loader of ONE registered techi-strategy/1 specification (the canonical JSON whose sha256 is the version
// id). Closed grammar: every object is checked against its key list (an unknown key is spec_invalid:<where>:<key>).
// A supported grammar element that this interpreter does not execute is refused with an explicit
// "unsupported:<element>" code (Features.mqh TSR_UNSUPPORTED), never ignored. The first refusal wins; the Python
// side (maq_api.research.native_interpreter.unsupported) lists the same codes in the same order.
// Structure and formulas follow the research engine (research_engine/engine.py, factory/indicators.py); the
// loader is a separate research copy: the frozen TechiStrategyEA (execution_reference) is not touched.
#ifndef TECHI_SPEC_RESEARCH_SPEC_MQH
#define TECHI_SPEC_RESEARCH_SPEC_MQH
#include "Json.mqh"
#include "Features.mqh"

#define TSR_IND_EMA 1
#define TSR_IND_SMA 2
#define TSR_IND_RSI 3
#define TSR_IND_ATR 4
#define TSR_IND_HIGHEST 5
#define TSR_IND_LOWEST 6

#define TSR_OPD_NONE 0
#define TSR_OPD_PRICE 1
#define TSR_OPD_INDICATOR 2
#define TSR_OPD_NUMBER 3
#define TSR_OPD_SCALED 4

#define TSR_OP_GT 1
#define TSR_OP_LT 2
#define TSR_OP_GE 3
#define TSR_OP_LE 4
#define TSR_OP_BETWEEN 5

#define TSR_MAX_IND 30

#define TSR_ROLL_NONE 0
#define TSR_ROLL_MEDIAN 1    // median_spread_above_multiple (trailing bar spreads)
#define TSR_ROLL_SESSION 2   // server_session_window (the broker session from the registered cost profile)

struct TsrIndicator
  {
   string id;
   int kind;
   int period;
   int src_type;          // TSR_OPD_PRICE or TSR_OPD_INDICATOR (unused by atr)
   int src;               // price field 0..3 (open, high, low, close) or indicator index
   string src_name;
   bool exclude_current;
   int ready;             // factory.indicators.ready_from / engine.compute_indicators
  };

struct TsrOperand
  {
   int type;
   int ref_type;          // TSR_OPD_SCALED: TSR_OPD_PRICE or TSR_OPD_INDICATOR
   int ref;
   double value;          // the number, or the factor of a scaled operand
  };

struct TsrCondition
  {
   int op;
   TsrOperand left;
   TsrOperand right;
   double low;
   double high;
   bool inclusive;
  };

struct TsrEntry
  {
   int side;              // 1 buy, -1 sell
   int n;
   TsrCondition c[20];
  };

struct TsrSpec
  {
   bool ok;
   string error;
   string strategy_id;
   string version;
   string instrument;
   string timeframe;
   int tf_minutes;
   int n_ind;
   TsrIndicator ind[TSR_MAX_IND];
   int order[TSR_MAX_IND];  // computation order (sources first)
   int n_entries;
   TsrEntry e[2];
   int exit_atr;
   double sl_atr;
   bool has_tp;
   double tp_atr;
   bool has_max_bars;
   int max_bars;
   double risk_per_trade;
   int max_positions;
   bool has_max_trades;
   int max_trades_per_day;
   bool has_daily_loss;
   double max_daily_loss;
   int cooldown_bars;
   bool has_weekend;
   int weekend_buffer;
   int roll;              // TSR_ROLL_*
   double roll_multiple;
   int before_break;
   int after_open;
   bool gate_p95;         // filters.spread_gate above_hour_p95
   int trailing_days;     // costs.spread_statistics.trailing_days (engine default 28)
   bool needs_stats;      // the trailing bar-spread statistics are read
   int ready;
  };

bool TsrFail(TsrSpec &s, const string code)
  {
   if(s.error == "") s.error = code;
   s.ok = false;
   return false;
  }

bool TsrKeys(TsrSpec &s, const int obj, const string where, const string allowed)
  {
   string bad = "";
   if(!TsrJsonOnlyKeys(obj, allowed, bad)) return TsrFail(s, "spec_invalid:" + where + ":" + bad);
   return true;
  }

int TsrPriceField(const string name)
  {
   if(name == "open") return 0;
   if(name == "high") return 1;
   if(name == "low") return 2;
   if(name == "close") return 3;
   return -1;
  }

int TsrFindIndicator(const TsrSpec &s, const string id)
  {
   for(int i = 0; i < s.n_ind; i++)
      if(s.ind[i].id == id) return i;
   return -1;
  }

bool TsrValidIdent(const string id)
  {
   const int n = StringLen(id);
   if(n < 1 || n > 32) return false;
   const ushort first = StringGetCharacter(id, 0);
   if(first < 'a' || first > 'z') return false;
   for(int i = 1; i < n; i++)
     {
      const ushort c = StringGetCharacter(id, i);
      if(!((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_')) return false;
     }
   return TsrPriceField(id) < 0;
  }

// ---------------------------------------------------------------- indicators
bool TsrLoadIndicator(TsrSpec &s, const int node, const int k)
  {
   if(!TsrKeys(s, node, "indicator", "kind,period,source,exclude_current,subtrahend,clock,at,timeframe")) return false;
   if(!TsrJsonAbsentOrNull(node, "timeframe") || !TsrJsonAbsentOrNull(node, "subtrahend") ||
      !TsrJsonAbsentOrNull(node, "clock") || !TsrJsonAbsentOrNull(node, "at"))
      return TsrFail(s, "unsupported:format");  // techi-strategy/2 fields (refused by the v1 grammar too)
   string kind = "";
   long period = 0;
   if(!TsrJsonStr(node, "kind", kind) || !TsrJsonInt(node, "period", period)) return TsrFail(s, "spec_invalid:indicator_shape");
   s.ind[k].id = g_tsr_jkey[node];
   if(kind == "ema") s.ind[k].kind = TSR_IND_EMA;
   else if(kind == "sma") s.ind[k].kind = TSR_IND_SMA;
   else if(kind == "rsi") s.ind[k].kind = TSR_IND_RSI;
   else if(kind == "atr") s.ind[k].kind = TSR_IND_ATR;
   else if(kind == "highest") s.ind[k].kind = TSR_IND_HIGHEST;
   else if(kind == "lowest") s.ind[k].kind = TSR_IND_LOWEST;
   else return TsrFail(s, "unsupported:indicator_kind");
   if(period < 1 || period > 1000) return TsrFail(s, "spec_invalid:indicator_period");
   s.ind[k].period = (int)period;
   s.ind[k].exclude_current = false;
   if(TsrJsonGet(node, "exclude_current") >= 0 && !TsrJsonBool(node, "exclude_current", s.ind[k].exclude_current))
      return TsrFail(s, "spec_invalid:indicator_exclude_current");
   s.ind[k].src_name = "close";
   if(TsrJsonGet(node, "source") >= 0 && !TsrJsonStr(node, "source", s.ind[k].src_name))
      return TsrFail(s, "spec_invalid:indicator_source");
   s.ind[k].src_type = TSR_OPD_PRICE;
   s.ind[k].src = 3;
   s.ind[k].ready = 0;
   return true;
  }

bool TsrResolveSources(TsrSpec &s)
  {
   for(int k = 0; k < s.n_ind; k++)
     {
      if(s.ind[k].kind == TSR_IND_ATR) continue;  // atr reads high / low / close; its source is unused
      const int field = TsrPriceField(s.ind[k].src_name);
      if(field >= 0) { s.ind[k].src = field; continue; }
      const int ref = TsrFindIndicator(s, s.ind[k].src_name);
      if(ref < 0) return TsrFail(s, "spec_invalid:unknown_source:" + s.ind[k].src_name);
      if(ref == k) return TsrFail(s, "spec_invalid:self_source");
      if(s.ind[k].kind != TSR_IND_SMA) return TsrFail(s, "unsupported:indicator_derived_source");
      s.ind[k].src_type = TSR_OPD_INDICATOR;
      s.ind[k].src = ref;
     }
   // computation order: an indicator after its source chain (a chain longer than the count is a cycle)
   bool placed[TSR_MAX_IND];
   for(int a = 0; a < s.n_ind; a++) placed[a] = false;
   int n = 0;
   for(int pass = 0; pass <= s.n_ind && n < s.n_ind; pass++)
      for(int k = 0; k < s.n_ind; k++)
        {
         if(placed[k]) continue;
         if(s.ind[k].src_type == TSR_OPD_INDICATOR && s.ind[k].kind != TSR_IND_ATR && !placed[s.ind[k].src]) continue;
         placed[k] = true;
         s.order[n] = k;
         n++;
        }
   if(n != s.n_ind) return TsrFail(s, "spec_invalid:source_cycle");
   for(int j = 0; j < s.n_ind; j++)
     {
      const int k = s.order[j];
      const int p = s.ind[k].period;
      const int kind = s.ind[k].kind;
      int ready = p - 1;
      if(kind == TSR_IND_ATR) ready = p;
      else if(s.ind[k].src_type == TSR_OPD_INDICATOR) ready = s.ind[s.ind[k].src].ready + p - 1;
      else
        {
         if(kind == TSR_IND_EMA) ready = 10 * p - 1;
         else if(kind == TSR_IND_RSI) ready = 10 * p;
         if(s.ind[k].exclude_current) ready += 1;
        }
      s.ind[k].ready = ready;
      if(ready > s.ready) s.ready = ready;
     }
   return true;
  }

// ---------------------------------------------------------------- conditions
bool TsrLoadOperand(TsrSpec &s, const int node, TsrOperand &o)
  {
   o.type = TSR_OPD_NONE;
   o.ref_type = TSR_OPD_NONE;
   o.ref = -1;
   o.value = 0.0;
   const int kind = TsrJsonKind(node);
   if(kind == TSR_J_NUMBER) { o.type = TSR_OPD_NUMBER; o.value = g_tsr_jnum[node]; return true; }
   if(kind == TSR_J_STRING)
     {
      const string name = g_tsr_jstr[node];
      const int field = TsrPriceField(name);
      if(field >= 0) { o.type = TSR_OPD_PRICE; o.ref = field; return true; }
      const int ref = TsrFindIndicator(s, name);
      if(ref < 0) return TsrFail(s, "spec_invalid:unknown_reference:" + name);
      o.type = TSR_OPD_INDICATOR;
      o.ref = ref;
      return true;
     }
   if(kind == TSR_J_OBJECT)
     {
      if(!TsrKeys(s, node, "scaled", "factor,of")) return false;
      string of = "";
      if(!TsrJsonNum(node, "factor", o.value) || !TsrJsonStr(node, "of", of)) return TsrFail(s, "spec_invalid:scaled_shape");
      o.type = TSR_OPD_SCALED;
      const int field = TsrPriceField(of);
      if(field >= 0) { o.ref_type = TSR_OPD_PRICE; o.ref = field; return true; }
      const int ref = TsrFindIndicator(s, of);
      if(ref < 0) return TsrFail(s, "spec_invalid:unknown_reference:" + of);
      o.ref_type = TSR_OPD_INDICATOR;
      o.ref = ref;
      return true;
     }
   return TsrFail(s, "spec_invalid:operand_type");
  }

bool TsrLoadCondition(TsrSpec &s, const int node, TsrCondition &c)
  {
   if(!TsrKeys(s, node, "condition", "op,left,right,low,high,bounds")) return false;
   string op = "";
   if(!TsrJsonStr(node, "op", op)) return TsrFail(s, "spec_invalid:condition_op");
   c.op = 0;
   if(op == "gt") c.op = TSR_OP_GT;
   else if(op == "lt") c.op = TSR_OP_LT;
   else if(op == "ge") c.op = TSR_OP_GE;
   else if(op == "le") c.op = TSR_OP_LE;
   else if(op == "between") c.op = TSR_OP_BETWEEN;
   else return TsrFail(s, "spec_invalid:condition_op:" + op);
   const int left = TsrJsonGet(node, "left");
   if(TsrJsonKind(left) != TSR_J_STRING) return TsrFail(s, "spec_invalid:condition_left");
   if(!TsrLoadOperand(s, left, c.left)) return false;
   c.low = 0.0;
   c.high = 0.0;
   c.inclusive = false;
   c.right.type = TSR_OPD_NONE;
   c.right.ref_type = TSR_OPD_NONE;
   c.right.ref = -1;
   c.right.value = 0.0;
   if(c.op == TSR_OP_BETWEEN)
     {
      string bounds = "";
      if(!TsrJsonAbsentOrNull(node, "right") || !TsrJsonNum(node, "low", c.low) || !TsrJsonNum(node, "high", c.high) ||
         !TsrJsonStr(node, "bounds", bounds))
         return TsrFail(s, "spec_invalid:between_shape");
      if(bounds == "inclusive") c.inclusive = true;
      else if(bounds != "exclusive") return TsrFail(s, "spec_invalid:between_bounds");
      if(!(c.low < c.high)) return TsrFail(s, "spec_invalid:between_order");
      return true;
     }
   if(!TsrJsonAbsentOrNull(node, "low") || !TsrJsonAbsentOrNull(node, "high") || !TsrJsonAbsentOrNull(node, "bounds"))
      return TsrFail(s, "spec_invalid:comparison_shape");
   const int right = TsrJsonGet(node, "right");
   if(right < 0 || g_tsr_jkind[right] == TSR_J_NULL) return TsrFail(s, "spec_invalid:comparison_right");
   return TsrLoadOperand(s, right, c.right);
  }

// ---------------------------------------------------------------- blocks
bool TsrLoadExits(TsrSpec &s, const int exits)
  {
   if(!TsrKeys(s, exits, "exits", "atr,stop_loss_atr,take_profit_atr,max_bars,trailing,stop_level,take_profit_r,at_time,"
               "min_stop_distance,max_stop_distance"))
      return false;
   if(!TsrJsonAbsentOrNull(exits, "stop_level") || !TsrJsonAbsentOrNull(exits, "take_profit_r") ||
      !TsrJsonAbsentOrNull(exits, "at_time") || !TsrJsonAbsentOrNull(exits, "min_stop_distance") ||
      !TsrJsonAbsentOrNull(exits, "max_stop_distance"))
      return TsrFail(s, "unsupported:format");
   string atr_name = "", text = "";
   if(!TsrJsonStr(exits, "atr", atr_name)) return TsrFail(s, "spec_invalid:exits_atr");
   s.exit_atr = TsrFindIndicator(s, atr_name);
   if(s.exit_atr < 0 || s.ind[s.exit_atr].kind != TSR_IND_ATR) return TsrFail(s, "spec_invalid:exits_atr");
   if(!TsrJsonNum(exits, "stop_loss_atr", s.sl_atr) || !(s.sl_atr > 0.0) || s.sl_atr > 20.0)
      return TsrFail(s, "spec_invalid:exits_stop_loss_atr");
   s.has_tp = !TsrJsonAbsentOrNull(exits, "take_profit_atr");
   s.tp_atr = 0.0;
   if(s.has_tp && (!TsrJsonNum(exits, "take_profit_atr", s.tp_atr) || !(s.tp_atr > 0.0) || s.tp_atr > 50.0))
      return TsrFail(s, "spec_invalid:exits_take_profit_atr");
   s.has_max_bars = !TsrJsonAbsentOrNull(exits, "max_bars");
   s.max_bars = 0;
   if(s.has_max_bars)
     {
      long mb = 0;
      if(!TsrJsonInt(exits, "max_bars", mb) || mb < 1 || mb > 10000) return TsrFail(s, "spec_invalid:exits_max_bars");
      s.max_bars = (int)mb;
     }
   if(TsrJsonGet(exits, "trailing") >= 0 && (!TsrJsonStr(exits, "trailing", text) || text != "none"))
      return TsrFail(s, "spec_invalid:exits_trailing");
   return true;
  }

bool TsrLoadRisk(TsrSpec &s, const int risk)
  {
   if(!TsrKeys(s, risk, "risk", "risk_per_trade,max_positions,max_trades_per_day,max_daily_loss,cooldown_bars,"
               "daily_loss_basis,on_daily_loss"))
      return false;
   long mp = 0, value = 0;
   string text = "";
   if(!TsrJsonNum(risk, "risk_per_trade", s.risk_per_trade) || !(s.risk_per_trade > 0.0) ||
      !TsrJsonInt(risk, "max_positions", mp) || mp < 1 || mp > 10)
      return TsrFail(s, "spec_invalid:risk_shape");
   s.max_positions = (int)mp;
   s.has_max_trades = !TsrJsonAbsentOrNull(risk, "max_trades_per_day");
   s.max_trades_per_day = 0;
   if(s.has_max_trades)
     {
      if(!TsrJsonInt(risk, "max_trades_per_day", value) || value < 1 || value > 500)
         return TsrFail(s, "spec_invalid:max_trades_per_day");
      s.max_trades_per_day = (int)value;
     }
   s.has_daily_loss = !TsrJsonAbsentOrNull(risk, "max_daily_loss");
   s.max_daily_loss = 0.0;
   if(s.has_daily_loss && (!TsrJsonNum(risk, "max_daily_loss", s.max_daily_loss) || !(s.max_daily_loss > 0.0)))
      return TsrFail(s, "spec_invalid:max_daily_loss");
   s.cooldown_bars = 0;
   if(!TsrJsonAbsentOrNull(risk, "cooldown_bars"))
     {
      if(!TsrJsonInt(risk, "cooldown_bars", value) || value < 0 || value > 10000) return TsrFail(s, "spec_invalid:cooldown_bars");
      s.cooldown_bars = (int)value;
     }
   if(!TsrJsonAbsentOrNull(risk, "daily_loss_basis"))
     {
      if(!TsrJsonStr(risk, "daily_loss_basis", text)) return TsrFail(s, "spec_invalid:daily_loss_basis");
      if(text != "realized_and_unrealized") return TsrFail(s, "unsupported:risk.daily_loss_basis");
     }
   if(!TsrJsonAbsentOrNull(risk, "on_daily_loss"))
     {
      if(!TsrJsonStr(risk, "on_daily_loss", text)) return TsrFail(s, "spec_invalid:on_daily_loss");
      if(text != "block_new_entries") return TsrFail(s, "unsupported:risk.on_daily_loss");
     }
   return true;
  }

bool TsrLoadExecution(TsrSpec &s, const int node)
  {
   if(node < 0) return true;
   if(!TsrKeys(s, node, "execution", "closed_bars_only,entry,buy,sell,intrabar_conflict,gap_fill,veto")) return false;
   string text = "";
   if(TsrJsonGet(node, "closed_bars_only") >= 0 && TsrJsonKind(TsrJsonGet(node, "closed_bars_only")) != TSR_J_TRUE)
      return TsrFail(s, "spec_invalid:execution_closed_bars_only");
   if(TsrJsonGet(node, "entry") >= 0 && (!TsrJsonStr(node, "entry", text) || text != "next_executable_price"))
      return TsrFail(s, "spec_invalid:execution_entry");
   if(TsrJsonGet(node, "intrabar_conflict") >= 0 && (!TsrJsonStr(node, "intrabar_conflict", text) || text != "sl_first"))
      return TsrFail(s, "spec_invalid:execution_intrabar_conflict");
   if(!TsrJsonAbsentOrNull(node, "gap_fill") && (!TsrJsonStr(node, "gap_fill", text) || text != "first_executable_price"))
      return TsrFail(s, "spec_invalid:execution_gap_fill");
   string sides[2] = {"buy", "sell"};
   string entry_side[2] = {"ask", "bid"};
   string exit_side[2] = {"bid", "ask"};
   for(int i = 0; i < 2; i++)
     {
      const int side = TsrJsonGet(node, sides[i]);
      if(side < 0) continue;
      string e1 = "", e2 = "";
      if(!TsrKeys(s, side, "execution_side", "entry,exit")) return false;
      if(!TsrJsonStr(side, "entry", e1) || !TsrJsonStr(side, "exit", e2) || e1 != entry_side[i] || e2 != exit_side[i])
         return TsrFail(s, "spec_invalid:execution_sides");
     }
   // execution.veto: the AI-veto variant; research (as the research engine) executes the strategy only
   const int veto = TsrJsonGet(node, "veto");
   if(veto >= 0 && g_tsr_jkind[veto] != TSR_J_NULL && !TsrKeys(s, veto, "execution_veto", "deadline_seconds,entry,on_late"))
      return false;
   return true;
  }

bool TsrLoadFilters(TsrSpec &s, const int node)
  {
   s.has_weekend = false;
   s.weekend_buffer = 0;
   s.roll = TSR_ROLL_NONE;
   s.roll_multiple = 0.0;
   s.before_break = 0;
   s.after_open = 0;
   s.gate_p95 = false;
   if(node < 0 || g_tsr_jkind[node] == TSR_J_NULL) return true;
   if(!TsrKeys(s, node, "filters", "rollover,weekend_close_buffer_minutes,spread_gate,time_window")) return false;
   if(!TsrJsonAbsentOrNull(node, "time_window")) return TsrFail(s, "unsupported:filters.time_window");
   const int roll = TsrJsonGet(node, "rollover");
   if(roll >= 0 && g_tsr_jkind[roll] != TSR_J_NULL)
     {
      string rule = "", source = "";
      if(!TsrJsonStr(roll, "rule", rule)) return TsrFail(s, "spec_invalid:rollover_rule");
      if(rule == "server_session_window")
        {
         long before = 0, after = 0;
         if(!TsrKeys(s, roll, "rollover_session", "rule,before_break_minutes,after_open_minutes,source")) return false;
         if(!TsrJsonInt(roll, "before_break_minutes", before) || !TsrJsonInt(roll, "after_open_minutes", after) ||
            before < 1 || before > 180 || after < 1 || after > 180)
            return TsrFail(s, "spec_invalid:rollover_session");
         if(TsrJsonGet(roll, "source") >= 0 && (!TsrJsonStr(roll, "source", source) || source != "broker_session"))
            return TsrFail(s, "spec_invalid:rollover_session");
         s.roll = TSR_ROLL_SESSION;
         s.before_break = (int)before;
         s.after_open = (int)after;
        }
      else if(rule == "median_spread_above_multiple")
        {
         if(!TsrKeys(s, roll, "rollover_median", "rule,multiple,source")) return false;
         if(!TsrJsonNum(roll, "multiple", s.roll_multiple) || !(s.roll_multiple > 1.0) || s.roll_multiple > 20.0)
            return TsrFail(s, "spec_invalid:rollover_median");
         if(TsrJsonGet(roll, "source") >= 0 && (!TsrJsonStr(roll, "source", source) || source != "spread_statistics"))
            return TsrFail(s, "spec_invalid:rollover_median");
         s.roll = TSR_ROLL_MEDIAN;
        }
      else return TsrFail(s, "spec_invalid:rollover_rule:" + rule);
     }
   if(!TsrJsonAbsentOrNull(node, "weekend_close_buffer_minutes"))
     {
      long buffer = 0;
      if(!TsrJsonInt(node, "weekend_close_buffer_minutes", buffer) || buffer < 1 || buffer > 600)
         return TsrFail(s, "spec_invalid:weekend_buffer");
      s.has_weekend = true;
      s.weekend_buffer = (int)buffer;
     }
   if(!TsrJsonAbsentOrNull(node, "spread_gate"))
     {
      string gate = "";
      if(!TsrJsonStr(node, "spread_gate", gate) || gate != "above_hour_p95") return TsrFail(s, "spec_invalid:spread_gate");
      s.gate_p95 = true;
     }
   return true;
  }

// costs: a cost assumption of the research engine, never executed here (the tester charges its own spread,
// commission and swap). Only costs.spread_statistics.trailing_days is read: the window of the trailing bar-spread
// statistics of the spread gate and the median rollover rule (engine: 28 days when absent).
bool TsrLoadCosts(TsrSpec &s, const int costs)
  {
   s.trailing_days = 28;
   if(costs >= 0 && g_tsr_jkind[costs] != TSR_J_OBJECT) return TsrFail(s, "spec_invalid:costs");
   const int stats = costs >= 0 ? TsrJsonGet(costs, "spread_statistics") : -1;
   if(stats >= 0 && g_tsr_jkind[stats] != TSR_J_NULL)
     {
      long days = 0;
      if(!TsrJsonInt(stats, "trailing_days", days) || days < 5 || days > 365) return TsrFail(s, "spec_invalid:spread_statistics");
      s.trailing_days = (int)days;
     }
   s.needs_stats = s.gate_p95 || s.roll == TSR_ROLL_MEDIAN;
   if(s.needs_stats && (stats < 0 || g_tsr_jkind[stats] == TSR_J_NULL)) return TsrFail(s, "spec_invalid:spread_statistics_required");
   return true;
  }

// ---------------------------------------------------------------- the specification
bool TsrSpecLoad(const int spec, TsrSpec &s)
  {
   s.ok = false;
   s.error = "";
   s.n_ind = 0;
   s.n_entries = 0;
   s.ready = 0;
   if(TsrJsonKind(spec) != TSR_J_OBJECT) return TsrFail(s, "spec_invalid:not_an_object");
   string text = "";
   // the grammar first: a techi-strategy/2 document is refused as a whole (it may hold keys v1 does not know)
   if(!TsrJsonStr(spec, "format", text)) return TsrFail(s, "spec_invalid:format");
   if(text != "techi-strategy/1") return TsrFail(s, "unsupported:format");
   if(!TsrKeys(s, spec, "spec", "format,strategy_id,version,status,engine,instrument,timeframe,type,description,indicators,"
               "entries,exits,risk,execution,costs,filters,optimisation,conventions"))
      return false;
   if(!TsrJsonStr(spec, "engine", text)) return TsrFail(s, "spec_invalid:engine");
   if(text != "agent_quant_mt5" && text != "gold_bot") return TsrFail(s, "unsupported:engine");
   if(!TsrJsonStr(spec, "timeframe", s.timeframe)) return TsrFail(s, "spec_invalid:timeframe");
   s.tf_minutes = 0;
   if(s.timeframe == "M5") s.tf_minutes = 5;
   else if(s.timeframe == "M15") s.tf_minutes = 15;
   else if(s.timeframe == "H1") s.tf_minutes = 60;
   else return TsrFail(s, "unsupported:timeframe");
   if(!TsrJsonStr(spec, "strategy_id", s.strategy_id) || StringLen(s.strategy_id) < 4) return TsrFail(s, "spec_invalid:strategy_id");
   if(!TsrJsonStr(spec, "version", s.version)) return TsrFail(s, "spec_invalid:version");
   if(!TsrJsonStr(spec, "instrument", s.instrument)) return TsrFail(s, "spec_invalid:instrument");
   if(!TsrJsonStr(spec, "status", text)) return TsrFail(s, "spec_invalid:status");
   if(!TsrJsonStr(spec, "type", text)) return TsrFail(s, "spec_invalid:type");
   if(TsrJsonGet(spec, "optimisation") >= 0 && (!TsrJsonStr(spec, "optimisation", text) || text != "none"))
      return TsrFail(s, "spec_invalid:optimisation");
   // indicators
   const int inds = TsrJsonGet(spec, "indicators");
   if(TsrJsonKind(inds) != TSR_J_OBJECT || g_tsr_jcount[inds] < 1 || g_tsr_jcount[inds] > TSR_MAX_IND)
      return TsrFail(s, "spec_invalid:indicators");
   for(int c = g_tsr_jfirst[inds]; c >= 0; c = g_tsr_jnext[c])
     {
      if(!TsrValidIdent(g_tsr_jkey[c])) return TsrFail(s, "spec_invalid:indicator_id");
      if(!TsrLoadIndicator(s, c, s.n_ind)) return false;
      s.n_ind++;
     }
   if(!TsrResolveSources(s)) return false;
   // filters before the entries: an unsupported filter is named even when other blocks are fine
   if(!TsrLoadFilters(s, TsrJsonGet(spec, "filters"))) return false;
   // entries
   const int entries = TsrJsonGet(spec, "entries");
   if(TsrJsonKind(entries) != TSR_J_ARRAY || g_tsr_jcount[entries] < 1 || g_tsr_jcount[entries] > 2)
      return TsrFail(s, "spec_invalid:entries");
   for(int en = g_tsr_jfirst[entries]; en >= 0; en = g_tsr_jnext[en])
     {
      if(!TsrKeys(s, en, "entry", "side,all,once_per")) return false;
      if(!TsrJsonAbsentOrNull(en, "once_per")) return TsrFail(s, "unsupported:format");
      string side = "";
      if(!TsrJsonStr(en, "side", side) || (side != "buy" && side != "sell")) return TsrFail(s, "spec_invalid:entry_side");
      const int d = side == "buy" ? 1 : -1;
      for(int other = 0; other < s.n_entries; other++)
         if(s.e[other].side == d) return TsrFail(s, "spec_invalid:entry_side_duplicate");
      const int all = TsrJsonGet(en, "all");
      if(TsrJsonKind(all) != TSR_J_ARRAY || g_tsr_jcount[all] < 1 || g_tsr_jcount[all] > 20)
         return TsrFail(s, "spec_invalid:entry_conditions");
      const int slot = s.n_entries;
      s.e[slot].side = d;
      s.e[slot].n = 0;
      for(int cn = g_tsr_jfirst[all]; cn >= 0; cn = g_tsr_jnext[cn])
        {
         if(!TsrLoadCondition(s, cn, s.e[slot].c[s.e[slot].n])) return false;
         s.e[slot].n++;
        }
      s.n_entries++;
     }
   if(!TsrLoadExits(s, TsrJsonGet(spec, "exits"))) return false;
   if(!TsrLoadRisk(s, TsrJsonGet(spec, "risk"))) return false;
   if(!TsrLoadExecution(s, TsrJsonGet(spec, "execution"))) return false;
   if(!TsrLoadCosts(s, TsrJsonGet(spec, "costs"))) return false;
   // conventions: documentation of decisions, not executed (as the research engine)
   const int conv = TsrJsonGet(spec, "conventions");
   if(conv >= 0 && g_tsr_jkind[conv] != TSR_J_ARRAY) return TsrFail(s, "spec_invalid:conventions");
   s.ok = true;
   return true;
  }

#endif

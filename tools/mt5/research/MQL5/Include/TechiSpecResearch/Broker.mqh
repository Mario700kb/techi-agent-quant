// TECHI Agent Quant: H8 native research interpreter (techi-spec-interpreter/1).
// The Strategy Tester order adapter: the ONLY file of the research interpreter with trade calls
// (maq_api tests: test_research_native_interpreter.py checks it). Every order passes TsrBrokerSend, which refuses
// outside the Strategy Tester and in optimization and re-checks MQL_TESTER on the line directly before OrderSend:
// an order can only reach the tester's simulated broker, never a live or demo account. Deal history reads are
// read-only (HistorySelect + enumeration) for deals.csv / trades.csv at the end of the run.
#ifndef TECHI_SPEC_RESEARCH_BROKER_MQH
#define TECHI_SPEC_RESEARCH_BROKER_MQH
#include "Features.mqh"

#define TSR_SEND_OPEN 1
#define TSR_SEND_CLOSE 2

struct TsrDeal
  {
   long ticket;
   long order;
   long position;
   long time;
   long time_msc;
   string type;
   string entry;
   long entry_code;
   long reason_code;
   double volume;
   double price;
   double commission;
   double swap;
   double profit;
   double fee;
   long magic;
   string reason;
   string symbol;
   string comment;
  };

bool TsrTesterOnly()
  {
   return MQLInfoInteger(MQL_TESTER) != 0 && MQLInfoInteger(MQL_OPTIMIZATION) == 0;
  }

// The research position of this EA (symbol + magic): true when one exists.
bool TsrBrokerPosition(long &ticket, long &identifier, int &direction, double &volume)
  {
   ticket = 0;
   identifier = 0;
   direction = 0;
   volume = 0.0;
   const int total = PositionsTotal();
   for(int i = 0; i < total; i++)
     {
      const ulong t = PositionGetTicket(i);
      if(t == 0 || !PositionSelectByTicket(t)) continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol || PositionGetInteger(POSITION_MAGIC) != TSR_MAGIC) continue;
      ticket = (long)t;
      identifier = PositionGetInteger(POSITION_IDENTIFIER);
      direction = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? 1 : -1;
      volume = PositionGetDouble(POSITION_VOLUME);
      return true;
     }
   return false;
  }

bool TsrBrokerMargin(const int direction, const double volume, const double price, double &margin)
  {
   margin = 0.0;
   return OrderCalcMargin(direction > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, _Symbol, volume, price, margin);
  }

ENUM_ORDER_TYPE_FILLING TsrBrokerFilling()
  {
   const long modes = SymbolInfoInteger(_Symbol, SYMBOL_FILLING_MODE);
   if((modes & SYMBOL_FILLING_FOK) != 0) return ORDER_FILLING_FOK;
   if((modes & SYMBOL_FILLING_IOC) != 0) return ORDER_FILLING_IOC;
   return ORDER_FILLING_RETURN;
  }

// The single order call. op TSR_SEND_OPEN (market, with sl and tp) or TSR_SEND_CLOSE (market, by position ticket).
bool TsrBrokerSend(const int op, const int direction, const double volume, const double price, const double sl,
                   const double tp, const long position, string &refusal, long &deal, double &fill)
  {
   refusal = "";
   deal = 0;
   fill = 0.0;
   if(!TsrTesterOnly()) { refusal = "not_strategy_tester"; return false; }
   if(direction != 1 && direction != -1) { refusal = "direction"; return false; }
   MqlTradeRequest q;
   MqlTradeResult a;
   ZeroMemory(q);
   ZeroMemory(a);
   q.action = TRADE_ACTION_DEAL;
   q.symbol = _Symbol;
   q.magic = (ulong)TSR_MAGIC;
   q.volume = volume;
   q.price = price;
   q.deviation = 0;
   q.type_filling = TsrBrokerFilling();
   q.comment = "techi-spec-research";
   if(op == TSR_SEND_OPEN)
     {
      if(!(sl > 0.0)) { refusal = "stop_required"; return false; }
      q.type = direction > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      q.sl = sl;
      q.tp = tp;
     }
   else if(op == TSR_SEND_CLOSE)
     {
      if(position <= 0) { refusal = "position_required"; return false; }
      q.position = (ulong)position;
      q.type = direction > 0 ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
     }
   else { refusal = "operation"; return false; }
   if(MQLInfoInteger(MQL_TESTER) == 0) { refusal = "not_strategy_tester"; return false; }
   const bool sent = OrderSend(q, a);
   deal = (long)a.deal;
   fill = a.price;
   const bool done = sent && (a.retcode == TRADE_RETCODE_DONE || a.retcode == TRADE_RETCODE_DONE_PARTIAL);
   if(!done) refusal = "retcode_" + IntegerToString((long)a.retcode);
   return done;
  }

string TsrDealType(const long t)
  {
   if(t == DEAL_TYPE_BUY) return "buy";
   if(t == DEAL_TYPE_SELL) return "sell";
   if(t == DEAL_TYPE_BALANCE) return "balance";
   if(t == DEAL_TYPE_CREDIT) return "credit";
   if(t == DEAL_TYPE_CHARGE) return "charge";
   if(t == DEAL_TYPE_CORRECTION) return "correction";
   if(t == DEAL_TYPE_COMMISSION) return "commission";
   return "other_" + IntegerToString(t);
  }

string TsrDealEntry(const long e)
  {
   if(e == DEAL_ENTRY_IN) return "in";
   if(e == DEAL_ENTRY_OUT) return "out";
   if(e == DEAL_ENTRY_INOUT) return "inout";
   if(e == DEAL_ENTRY_OUT_BY) return "out_by";
   return "other_" + IntegerToString(e);
  }

string TsrDealReason(const long r)
  {
   if(r == DEAL_REASON_EXPERT) return "expert";
   if(r == DEAL_REASON_SL) return "sl";
   if(r == DEAL_REASON_TP) return "tp";
   if(r == DEAL_REASON_SO) return "so";
   if(r == DEAL_REASON_CLIENT) return "client";
   if(r == DEAL_REASON_ROLLOVER) return "rollover";
   if(r == DEAL_REASON_VMARGIN) return "vmargin";
   return "other_" + IntegerToString(r);
  }

// READ-ONLY: every deal of the tester account up to `to_server` into `out`; returns the count or -1.
int TsrBrokerDeals(const long to_server, TsrDeal &out[])
  {
   ArrayResize(out, 0);
   if(!HistorySelect(0, (datetime)to_server)) return -1;
   const int n = HistoryDealsTotal();
   if(ArrayResize(out, n) != n) return -1;
   int m = 0;
   for(int i = 0; i < n; i++)
     {
      const ulong t = HistoryDealGetTicket(i);
      if(t == 0) continue;
      out[m].ticket = (long)t;
      out[m].order = HistoryDealGetInteger(t, DEAL_ORDER);
      out[m].position = HistoryDealGetInteger(t, DEAL_POSITION_ID);
      out[m].time = HistoryDealGetInteger(t, DEAL_TIME);
      out[m].time_msc = HistoryDealGetInteger(t, DEAL_TIME_MSC);
      out[m].type = TsrDealType(HistoryDealGetInteger(t, DEAL_TYPE));
      out[m].entry_code = HistoryDealGetInteger(t, DEAL_ENTRY);
      out[m].entry = TsrDealEntry(out[m].entry_code);
      out[m].reason_code = HistoryDealGetInteger(t, DEAL_REASON);
      out[m].reason = TsrDealReason(out[m].reason_code);
      out[m].volume = HistoryDealGetDouble(t, DEAL_VOLUME);
      out[m].price = HistoryDealGetDouble(t, DEAL_PRICE);
      out[m].commission = HistoryDealGetDouble(t, DEAL_COMMISSION);
      out[m].swap = HistoryDealGetDouble(t, DEAL_SWAP);
      out[m].profit = HistoryDealGetDouble(t, DEAL_PROFIT);
      out[m].fee = HistoryDealGetDouble(t, DEAL_FEE);
      out[m].magic = HistoryDealGetInteger(t, DEAL_MAGIC);
      out[m].symbol = HistoryDealGetString(t, DEAL_SYMBOL);
      out[m].comment = HistoryDealGetString(t, DEAL_COMMENT);
      m++;
     }
   ArrayResize(out, m);
   return m;
  }

// READ-ONLY: profit + commission + swap + fee of every deal of one closed position (its native net).
bool TsrBrokerPositionNet(const long identifier, double &net)
  {
   net = 0.0;
   if(!HistorySelectByPosition(identifier)) return false;
   const int n = HistoryDealsTotal();
   bool closed = false;
   for(int i = 0; i < n; i++)
     {
      const ulong t = HistoryDealGetTicket(i);
      if(t == 0) continue;
      net += HistoryDealGetDouble(t, DEAL_PROFIT) + HistoryDealGetDouble(t, DEAL_COMMISSION) +
             HistoryDealGetDouble(t, DEAL_SWAP) + HistoryDealGetDouble(t, DEAL_FEE);
      const long entry = HistoryDealGetInteger(t, DEAL_ENTRY);
      if(entry == DEAL_ENTRY_OUT || entry == DEAL_ENTRY_OUT_BY) closed = true;
     }
   return closed;
  }

#endif

// TECHI Agent Quant: H8 native research interpreter (techi-spec-interpreter/1).
// The closed bars of the specification timeframe (from the first warm-up bar on) and every indicator series,
// computed INCREMENTALLY when a bar closes. The formulas and their operation order are those of
// maq_api.factory.indicators (C-01..C-05) so that, on the same bars from the same first bar, the values are the
// research engine's (IEEE-754 doubles, no reordering): EMA seeded with the SMA of the first n values, Wilder RSI
// seeded with the simple means of the first n gains / losses, ATR = running-sum SMA of the true range, SMA of a
// series defined only when all n values are, highest / lowest over t-n+1..t (t-n..t-1 with exclude_current).
// Point in time: a value at bar t reads bars 0..t only and is never changed afterwards.
#ifndef TECHI_SPEC_RESEARCH_SERIES_MQH
#define TECHI_SPEC_RESEARCH_SERIES_MQH
#include "Spec.mqh"

#define TSR_RESERVE 65536

struct TsrSeries
  {
   double v[];
   bool ok[];
  };

int g_tsr_bn = 0;            // closed bars stored
long g_tsr_bt[];             // server open time
long g_tsr_butc[];           // UTC open time
double g_tsr_bo[];
double g_tsr_bh[];
double g_tsr_bl[];
double g_tsr_bc[];
double g_tsr_bs[];           // the bar spread column (MqlRates.spread x point): filters only, never a cost
double g_tsr_tr[];
bool g_tsr_trok[];
TsrSeries g_tsr_sv[TSR_MAX_IND];
// incremental state per indicator
double g_tsr_ema[TSR_MAX_IND];
double g_tsr_gain[TSR_MAX_IND];
double g_tsr_loss[TSR_MAX_IND];
double g_tsr_sum[TSR_MAX_IND];
int g_tsr_cnt[TSR_MAX_IND];

double TsrPrice(const int field, const int t)
  {
   if(field == 0) return g_tsr_bo[t];
   if(field == 1) return g_tsr_bh[t];
   if(field == 2) return g_tsr_bl[t];
   return g_tsr_bc[t];
  }

bool TsrGrow(const int n)
  {
   if(ArrayResize(g_tsr_bt, n, TSR_RESERVE) != n || ArrayResize(g_tsr_butc, n, TSR_RESERVE) != n ||
      ArrayResize(g_tsr_bo, n, TSR_RESERVE) != n || ArrayResize(g_tsr_bh, n, TSR_RESERVE) != n ||
      ArrayResize(g_tsr_bl, n, TSR_RESERVE) != n || ArrayResize(g_tsr_bc, n, TSR_RESERVE) != n || ArrayResize(g_tsr_bs, n, TSR_RESERVE) != n ||
      ArrayResize(g_tsr_tr, n, TSR_RESERVE) != n || ArrayResize(g_tsr_trok, n, TSR_RESERVE) != n)
      return false;
   for(int k = 0; k < TSR_MAX_IND; k++)
      if(ArrayResize(g_tsr_sv[k].v, n, TSR_RESERVE) != n || ArrayResize(g_tsr_sv[k].ok, n, TSR_RESERVE) != n) return false;
   return true;
  }

void TsrSeriesReset()
  {
   g_tsr_bn = 0;
   for(int k = 0; k < TSR_MAX_IND; k++)
     {
      g_tsr_ema[k] = 0.0;
      g_tsr_gain[k] = 0.0;
      g_tsr_loss[k] = 0.0;
      g_tsr_sum[k] = 0.0;
      g_tsr_cnt[k] = 0;
     }
  }

// value of a source at bar t: a price field (always defined), an indicator series or the true range
bool TsrSourceAt(const int src_type, const int src, const int t, double &value)
  {
   if(src_type == TSR_OPD_PRICE) { value = TsrPrice(src, t); return true; }
   if(src_type == TSR_OPD_INDICATOR) { value = g_tsr_sv[src].v[t]; return g_tsr_sv[src].ok[t]; }
   value = g_tsr_tr[t];
   return g_tsr_trok[t];
  }

void TsrSet(const int k, const int t, const bool ok, const double value)
  {
   g_tsr_sv[k].ok[t] = ok;
   g_tsr_sv[k].v[t] = ok ? value : 0.0;
  }

double TsrRsiValue(const double avg_gain, const double avg_loss)
  {
   if(avg_loss == 0.0) return avg_gain == 0.0 ? 50.0 : 100.0;
   return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss);
  }

double TsrPositive(const double value)
  {
   return value > 0.0 ? value : 0.0;
  }

// factory.indicators.sma_series, one step: add the value at t, remove the value at t-n, defined when all n are
void TsrSmaStep(const int k, const int src_type, const int src, const int n, const int t)
  {
   double value = 0.0;
   if(TsrSourceAt(src_type, src, t, value))
     {
      g_tsr_sum[k] += value;
      g_tsr_cnt[k]++;
     }
   if(t >= n)
     {
      double old = 0.0;
      if(TsrSourceAt(src_type, src, t - n, old))
        {
         g_tsr_sum[k] -= old;
         g_tsr_cnt[k]--;
        }
     }
   const bool ok = t >= n - 1 && g_tsr_cnt[k] == n;
   TsrSet(k, t, ok, ok ? g_tsr_sum[k] / (double)n : 0.0);
  }

void TsrIndicatorStep(const TsrSpec &s, const int k, const int t)
  {
   const int n = s.ind[k].period;
   const int kind = s.ind[k].kind;
   const int field = s.ind[k].src;
   if(kind == TSR_IND_ATR) { TsrSmaStep(k, TSR_OPD_NONE, 0, n, t); return; }
   if(s.ind[k].src_type == TSR_OPD_INDICATOR) { TsrSmaStep(k, TSR_OPD_INDICATOR, field, n, t); return; }
   if(kind == TSR_IND_SMA) { TsrSmaStep(k, TSR_OPD_PRICE, field, n, t); return; }
   if(kind == TSR_IND_EMA)
     {
      if(t < n - 1) { TsrSet(k, t, false, 0.0); return; }
      if(t == n - 1)
        {
         double current = 0.0;
         for(int j = 0; j < n; j++) current += TsrPrice(field, j);
         g_tsr_ema[k] = current / (double)n;
        }
      else
        {
         const double alpha = 2.0 / ((double)n + 1.0);
         g_tsr_ema[k] = alpha * TsrPrice(field, t) + (1.0 - alpha) * g_tsr_ema[k];
        }
      TsrSet(k, t, true, g_tsr_ema[k]);
      return;
     }
   if(kind == TSR_IND_RSI)
     {
      if(t < n) { TsrSet(k, t, false, 0.0); return; }
      if(t == n)
        {
         double gains = 0.0, losses = 0.0;
         for(int j = 1; j <= n; j++)
           {
            gains += TsrPositive(TsrPrice(field, j) - TsrPrice(field, j - 1));
            losses += TsrPositive(TsrPrice(field, j - 1) - TsrPrice(field, j));
           }
         g_tsr_gain[k] = gains / (double)n;
         g_tsr_loss[k] = losses / (double)n;
        }
      else
        {
         const double change = TsrPrice(field, t) - TsrPrice(field, t - 1);
         g_tsr_gain[k] = (g_tsr_gain[k] * (double)(n - 1) + TsrPositive(change)) / (double)n;
         g_tsr_loss[k] = (g_tsr_loss[k] * (double)(n - 1) + TsrPositive(-change)) / (double)n;
        }
      TsrSet(k, t, true, TsrRsiValue(g_tsr_gain[k], g_tsr_loss[k]));
      return;
     }
   // highest / lowest of a price field
   const int shift = s.ind[k].exclude_current ? 1 : 0;
   const int end = t - shift;
   const int start = end - n + 1;
   if(start < 0) { TsrSet(k, t, false, 0.0); return; }
   double best = TsrPrice(field, start);
   for(int j = start + 1; j <= end; j++)
     {
      const double v = TsrPrice(field, j);
      if(kind == TSR_IND_HIGHEST ? v > best : v < best) best = v;
     }
   TsrSet(k, t, true, best);
  }

// Appends one closed bar and computes every indicator at it. False: memory, or a bar not after the previous one.
bool TsrAppendBar(const TsrSpec &s, const long server, const long utc, const double o, const double h, const double l,
                  const double c, const double spread)
  {
   if(g_tsr_bn > 0 && (server <= g_tsr_bt[g_tsr_bn - 1] || utc <= g_tsr_butc[g_tsr_bn - 1])) return false;
   const int t = g_tsr_bn;
   if(!TsrGrow(t + 1)) return false;
   g_tsr_bt[t] = server;
   g_tsr_butc[t] = utc;
   g_tsr_bo[t] = o;
   g_tsr_bh[t] = h;
   g_tsr_bl[t] = l;
   g_tsr_bc[t] = c;
   g_tsr_bs[t] = spread;
   g_tsr_trok[t] = false;
   g_tsr_tr[t] = 0.0;
   if(t >= 1)
     {
      const double prev = g_tsr_bc[t - 1];
      double tr = h - l;
      const double up = MathAbs(h - prev);
      const double down = MathAbs(l - prev);
      if(up > tr) tr = up;
      if(down > tr) tr = down;
      g_tsr_tr[t] = tr;
      g_tsr_trok[t] = true;
     }
   g_tsr_bn = t + 1;
   for(int j = 0; j < s.n_ind; j++) TsrIndicatorStep(s, s.order[j], t);
   return true;
  }

// ---------------------------------------------------------------- conditions (engine.condition_true)
bool TsrOperandAt(const TsrOperand &o, const int t, double &value)
  {
   value = 0.0;
   if(o.type == TSR_OPD_NUMBER) { value = o.value; return true; }
   if(o.type == TSR_OPD_PRICE) { value = TsrPrice(o.ref, t); return true; }
   if(o.type == TSR_OPD_INDICATOR) { value = g_tsr_sv[o.ref].v[t]; return g_tsr_sv[o.ref].ok[t]; }
   if(o.type == TSR_OPD_SCALED)
     {
      double base = 0.0;
      if(o.ref_type == TSR_OPD_PRICE) base = TsrPrice(o.ref, t);
      else
        {
         if(!g_tsr_sv[o.ref].ok[t]) return false;
         base = g_tsr_sv[o.ref].v[t];
        }
      value = o.value * base;
      return true;
     }
   return false;
  }

bool TsrConditionTrue(const TsrCondition &c, const int t)
  {
   double left = 0.0;
   if(!TsrOperandAt(c.left, t, left)) return false;
   if(c.op == TSR_OP_BETWEEN)
     {
      if(c.inclusive) return c.low <= left && left <= c.high;
      return c.low < left && left < c.high;
     }
   double right = 0.0;
   if(!TsrOperandAt(c.right, t, right)) return false;
   if(c.op == TSR_OP_GT) return left > right;
   if(c.op == TSR_OP_LT) return left < right;
   if(c.op == TSR_OP_GE) return left >= right;
   return left <= right;
  }

// The first entry (specification order) whose conditions all hold at bar t: 1 buy, -1 sell, 0 none.
int TsrSignalSide(const TsrSpec &s, const int t)
  {
   for(int i = 0; i < s.n_entries; i++)
     {
      bool all = true;
      for(int j = 0; j < s.e[i].n && all; j++)
         if(!TsrConditionTrue(s.e[i].c[j], t)) all = false;
      if(all) return s.e[i].side;
     }
   return 0;
  }

#endif

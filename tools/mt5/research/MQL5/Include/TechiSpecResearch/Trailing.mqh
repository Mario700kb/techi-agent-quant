// TECHI Agent Quant: H8 native research interpreter (techi-spec-interpreter/1).
// research_engine.engine.TrailingSpreads, exactly: the bar spreads of the trailing window (costs.spread_statistics
// .trailing_days) kept sorted per UTC hour of the bar open and overall, built from earlier bars only. The window is
// advanced to the decision bar's open (items older than open - days are removed) and the decision bar itself is added
// only after its decision, as the engine does (advance(bar i) .. decide(i) .. add(bar i)). Quantile index
// min(n - 1, max(0, ceil(0.95 n) - 1)); median as statistics.median (mean of the two middle values for even n).
// Used by filters.spread_gate (above_hour_p95) and filters.rollover median_spread_above_multiple only.
#ifndef TECHI_SPEC_RESEARCH_TRAILING_MQH
#define TECHI_SPEC_RESEARCH_TRAILING_MQH
#include "Series.mqh"

struct TsrSorted
  {
   double v[];
   int n;
  };

TsrSorted g_tsr_hour[24];
TsrSorted g_tsr_all;
bool g_tsr_trail_on = false;
bool g_tsr_trail_all = false;    // the overall list is kept only for the median rollover rule
long g_tsr_trail_window = 0;     // seconds
int g_tsr_trail_head = 0;        // first bar index in the window
int g_tsr_trail_added = 0;       // bars 0 .. added - 1 have been added

void TsrTrailInit(const bool on, const bool keep_all, const int days)
  {
   g_tsr_trail_on = on;
   g_tsr_trail_all = keep_all;
   g_tsr_trail_window = (long)days * 86400;
   g_tsr_trail_head = 0;
   g_tsr_trail_added = 0;
   for(int h = 0; h < 24; h++) { ArrayResize(g_tsr_hour[h].v, 0, 1024); g_tsr_hour[h].n = 0; }
   ArrayResize(g_tsr_all.v, 0, 16384);
   g_tsr_all.n = 0;
  }

int TsrHourOf(const long utc)
  {
   return (int)(TsrUtcSecondOfDay(utc) / 3600);
  }

// bisect.insort (after equal values)
void TsrSortedInsert(TsrSorted &s, const double x)
  {
   int lo = 0, hi = s.n;
   while(lo < hi)
     {
      const int mid = (lo + hi) / 2;
      if(x < s.v[mid]) hi = mid;
      else lo = mid + 1;
     }
   ArrayResize(s.v, s.n + 1, 4096);
   for(int j = s.n; j > lo; j--) s.v[j] = s.v[j - 1];
   s.v[lo] = x;
   s.n++;
  }

// del a[bisect_left(a, x)]
void TsrSortedRemove(TsrSorted &s, const double x)
  {
   int lo = 0, hi = s.n;
   while(lo < hi)
     {
      const int mid = (lo + hi) / 2;
      if(s.v[mid] < x) lo = mid + 1;
      else hi = mid;
     }
   if(lo >= s.n) return;
   for(int j = lo; j < s.n - 1; j++) s.v[j] = s.v[j + 1];
   s.n--;
  }

// bar t is history from now on (after its close and its decision)
void TsrTrailAdd(const int t)
  {
   if(!g_tsr_trail_on || t != g_tsr_trail_added) return;
   TsrSortedInsert(g_tsr_hour[TsrHourOf(g_tsr_butc[t])], g_tsr_bs[t]);
   if(g_tsr_trail_all) TsrSortedInsert(g_tsr_all, g_tsr_bs[t]);
   g_tsr_trail_added = t + 1;
  }

// TrailingSpreads.advance(now): remove every added bar older than now - window
void TsrTrailAdvance(const long now_utc)
  {
   if(!g_tsr_trail_on) return;
   while(g_tsr_trail_head < g_tsr_trail_added && g_tsr_butc[g_tsr_trail_head] < now_utc - g_tsr_trail_window)
     {
      const int t = g_tsr_trail_head;
      TsrSortedRemove(g_tsr_hour[TsrHourOf(g_tsr_butc[t])], g_tsr_bs[t]);
      if(g_tsr_trail_all) TsrSortedRemove(g_tsr_all, g_tsr_bs[t]);
      g_tsr_trail_head++;
     }
  }

// TrailingSpreads.hour_p95(hour); false when the hour has no value yet
bool TsrHourP95(const int hour, double &value)
  {
   value = 0.0;
   const int n = g_tsr_hour[hour].n;
   if(n == 0) return false;
   int index = (int)MathCeil(0.95 * (double)n) - 1;
   if(index < 0) index = 0;
   if(index > n - 1) index = n - 1;
   value = g_tsr_hour[hour].v[index];
   return true;
  }

double TsrMedian(const TsrSorted &s)
  {
   const int i = s.n / 2;
   if(s.n % 2 == 1) return s.v[i];
   return (s.v[i - 1] + s.v[i]) / 2.0;
  }

// TrailingSpreads.rollover(hour, multiple): 1 rollover hour, 0 not, -1 no statistics
int TsrRolloverHour(const int hour, const double multiple)
  {
   if(g_tsr_hour[hour].n == 0 || g_tsr_all.n == 0) return -1;
   return TsrMedian(g_tsr_hour[hour]) > multiple * TsrMedian(g_tsr_all) ? 1 : 0;
  }

#endif

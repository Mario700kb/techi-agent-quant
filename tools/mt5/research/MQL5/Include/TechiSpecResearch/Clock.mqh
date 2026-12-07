// TECHI Agent Quant: H8 native research interpreter (techi-spec-interpreter/1).
// Broker server clock -> UTC by a recorded D-SF-9 rule, exactly as maq_api.factory.timezone: fixed_utc,
// fixed_+HH / fixed_-HH (01..12), gmt2_gmt3_us_dst (second Sunday of March .. first Sunday of November) and
// gmt2_gmt3_eu_dst (last Sunday of March .. last Sunday of October), switches at 00:00 UTC of the change Sunday.
// In the Strategy Tester TimeGMT() returns the server time, so the rule is an input and "auto" does not exist.
#ifndef TECHI_SPEC_RESEARCH_CLOCK_MQH
#define TECHI_SPEC_RESEARCH_CLOCK_MQH

#define TSR_RULE_NONE -1
#define TSR_RULE_FIXED 0
#define TSR_RULE_US 1
#define TSR_RULE_EU 2

int g_tsr_rule_kind = TSR_RULE_NONE;
long g_tsr_rule_fixed = 0;
string g_tsr_rule_name = "";

bool TsrClockInit(const string rule)
  {
   g_tsr_rule_kind = TSR_RULE_NONE;
   g_tsr_rule_fixed = 0;
   g_tsr_rule_name = rule;
   if(rule == "fixed_utc") { g_tsr_rule_kind = TSR_RULE_FIXED; return true; }
   if(rule == "gmt2_gmt3_us_dst") { g_tsr_rule_kind = TSR_RULE_US; return true; }
   if(rule == "gmt2_gmt3_eu_dst") { g_tsr_rule_kind = TSR_RULE_EU; return true; }
   if(StringLen(rule) == 9 && StringSubstr(rule, 0, 6) == "fixed_")
     {
      const ushort sign = StringGetCharacter(rule, 6);
      const ushort d1 = StringGetCharacter(rule, 7);
      const ushort d2 = StringGetCharacter(rule, 8);
      if((sign != '+' && sign != '-') || d1 < '0' || d1 > '9' || d2 < '0' || d2 > '9') return false;
      const int hours = (int)(d1 - '0') * 10 + (int)(d2 - '0');
      if(hours < 1 || hours > 12) return false;
      g_tsr_rule_kind = TSR_RULE_FIXED;
      g_tsr_rule_fixed = (sign == '+' ? 1 : -1) * (long)hours * 3600;
      return true;
     }
   return false;
  }

long TsrDate(const int year, const int month, const int day)
  {
   MqlDateTime s;
   s.year = year;
   s.mon = month;
   s.day = day;
   s.hour = 0;
   s.min = 0;
   s.sec = 0;
   s.day_of_week = 0;
   s.day_of_year = 0;
   return (long)StructToTime(s);
  }

int TsrDayOfWeek(const long t)
  {
   MqlDateTime s;
   TimeToStruct((datetime)t, s);
   return s.day_of_week;  // 0 = Sunday
  }

// factory.timezone._nth_sunday
long TsrNthSunday(const int year, const int month, const int n)
  {
   const long first = TsrDate(year, month, 1);
   const int dow = TsrDayOfWeek(first);
   return first + (long)((7 - dow) % 7) * 86400 + (long)(n - 1) * 7 * 86400;
  }

// factory.timezone._last_sunday
long TsrLastSunday(const int year, const int month)
  {
   const long next_first = month == 12 ? TsrDate(year + 1, 1, 1) : TsrDate(year, month + 1, 1);
   const long last = next_first - 86400;
   return last - (long)TsrDayOfWeek(last) * 86400;
  }

// Server time minus UTC at the UTC instant `utc` (seconds).
long TsrOffset(const long utc)
  {
   if(g_tsr_rule_kind == TSR_RULE_FIXED) return g_tsr_rule_fixed;
   MqlDateTime s;
   TimeToStruct((datetime)utc, s);
   long start = 0, end = 0;
   if(g_tsr_rule_kind == TSR_RULE_US)
     {
      start = TsrNthSunday(s.year, 3, 2);
      end = TsrNthSunday(s.year, 11, 1);
     }
   else
     {
      start = TsrLastSunday(s.year, 3);
      end = TsrLastSunday(s.year, 10);
     }
   return (start <= utc && utc < end) ? 3 * 3600 : 2 * 3600;
  }

// The UTC instant of a server-clock time; -1 when the time is not valid under the rule (fail closed).
long TsrServerToUtc(const long server)
  {
   if(g_tsr_rule_kind == TSR_RULE_NONE) return -1;
   if(g_tsr_rule_kind == TSR_RULE_FIXED) return server - g_tsr_rule_fixed;
   const long guesses[3] = {2 * 3600, 3 * 3600, 0};
   for(int i = 0; i < 3; i++)
     {
      const long utc = server - guesses[i];
      if(TsrOffset(utc) == guesses[i]) return utc;
     }
   return -1;
  }

// America/New_York minus UTC at the UTC instant (zoneinfo rules since 2007): EDT from the second Sunday of March
// 02:00 EST (07:00 UTC) to the first Sunday of November 02:00 EDT (06:00 UTC), else EST.
long TsrNewYorkOffset(const long utc)
  {
   MqlDateTime s;
   TimeToStruct((datetime)utc, s);
   const long start = TsrNthSunday(s.year, 3, 2) + 7 * 3600;
   const long end = TsrNthSunday(s.year, 11, 1) + 6 * 3600;
   return (start <= utc && utc < end) ? -4 * 3600 : -5 * 3600;
  }

long TsrUtcDay(const long utc)
  {
   return utc >= 0 ? utc / 86400 : -1 - (-utc - 1) / 86400;
  }

// Seconds since 00:00 UTC of the day.
long TsrUtcSecondOfDay(const long utc)
  {
   return utc - TsrUtcDay(utc) * 86400;
  }

// Python weekday of a UTC instant: Monday = 0 .. Sunday = 6.
int TsrUtcWeekday(const long utc)
  {
   return (TsrDayOfWeek(utc) + 6) % 7;
  }

string TsrTwo(const int v)
  {
   return v < 10 ? "0" + IntegerToString(v) : IntegerToString(v);
  }

// ISO 8601 UTC, e.g. 2024-03-01T00:15:00Z; empty for an unknown instant.
string TsrIsoUtc(const long utc)
  {
   if(utc <= 0) return "";
   MqlDateTime s;
   TimeToStruct((datetime)utc, s);
   return IntegerToString(s.year) + "-" + TsrTwo(s.mon) + "-" + TsrTwo(s.day) + "T" + TsrTwo(s.hour) + ":" +
          TsrTwo(s.min) + ":" + TsrTwo(s.sec) + "Z";
  }

#endif

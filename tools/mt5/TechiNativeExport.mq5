//+------------------------------------------------------------------+
//| TechiNativeExport.mq5                                            |
//| Strategy Factory: NATIVE M5 / M15 / H1 history + indicator export |
//| for the parity checks of maq-api factory native-parity.          |
//|                                                                  |
//| READ ONLY: a script (OnStart only), no include, no trade         |
//| function; it changes no setting and refuses to run on an account |
//| that is not DEMO. It writes one CSV (techi-mt5-export/2) to      |
//| <data folder>/MQL5/Files:                                        |
//|   - closed bars only (broker server time), the forming bar is    |
//|     never written; tick volume, real volume, spread (points)     |
//|   - the terminal's own iMA(20/50, EMA, close), iRSI(14, close),  |
//|     iATR(14) of the SAME timeframe                               |
//|   - symbol specification and time-zone provenance at the export  |
//| It refuses any interval with a bar ending after the in-sample    |
//| end of the registered M5 export (OOS_FROM_SERVER below): the     |
//| out-of-sample and hold-out windows are never exported.           |
//| The account login is never written. SHA256 is computed on the    |
//| host (certutil -hashfile <file> SHA256), never here.             |
//| TechiFactoryExport.mq5 (format 1, the registered M5 path) is     |
//| unchanged.                                                       |
//+------------------------------------------------------------------+
#property copyright "TECHI"
#property version   "1.00"
#property description "TECHI: native M5/M15/H1 bars and MT5 indicator values of the in-sample window (read only, DEMO only)"
#property script_show_inputs

// Defaults: H1 of the in-sample window plus the EMA50 warm-up (runbook MT5_NATIVE_DATA_EXPORT_RUNBOOK.md)
input string          InpSymbol    = "XAUUSD";
input ENUM_TIMEFRAMES InpTimeframe = PERIOD_H1;               // PERIOD_M5, PERIOD_M15 or PERIOD_H1 only
input datetime        InpFrom      = D'2023.11.20 00:00';     // server time; warm-up start
input datetime        InpTo        = D'2025.09.25 11:00';     // server time; open of the last in-sample bar
input string          InpFile      = "";                      // empty: techi_native_<symbol>_<tf>_<server>.csv

// The first out-of-sample M5 bar of the registered export (sha256 1b8fb2df...c63c), broker server
// clock: 2025-09-25 09:45 UTC = 12:45 server (GMT+3). No exported bar may END after it. Not an input:
// changing it needs a code review.
const datetime OOS_FROM_SERVER = D'2025.09.25 12:45';
// No warm-up before this server time is needed (H1 EMA50: 10 x 50 bars from 2023-11-20 is enough).
const datetime WARMUP_FLOOR    = D'2023.11.01 00:00';

string F(double value, int digits)
  {
   if(value == EMPTY_VALUE || !MathIsValidNumber(value))
      return("");
   return(DoubleToString(value, digits));
  }

string T(datetime value)
  {
   return(TimeToString(value, TIME_DATE | TIME_SECONDS));
  }

bool Copy(int handle, datetime from, datetime to, double &out[], int expected, string name)
  {
   if(handle == INVALID_HANDLE)
     {
      PrintFormat("REFUSED: %s handle invalid (%d)", name, GetLastError());
      return(false);
     }
   for(int attempt = 0; attempt < 120 && BarsCalculated(handle) <= 0; attempt++)
      Sleep(500);
   ArraySetAsSeries(out, false);
   int got = CopyBuffer(handle, 0, from, to, out);
   IndicatorRelease(handle);
   if(got != expected)
     {
      PrintFormat("REFUSED: %s returned %d values for %d bars (%d); raise Tools > Options > Charts > "
                  "Max bars in chart and run again", name, got, expected, GetLastError());
      return(false);
     }
   return(true);
  }

void OnStart()
  {
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
     {
      Print("REFUSED: this export runs on a DEMO account only");
      return;
     }
   if(InpTimeframe != PERIOD_M5 && InpTimeframe != PERIOD_M15 && InpTimeframe != PERIOD_H1)
     {
      Print("REFUSED: the timeframe must be PERIOD_M5, PERIOD_M15 or PERIOD_H1");
      return;
     }
   if(InpFrom >= InpTo || InpFrom < WARMUP_FLOOR)
     {
      PrintFormat("REFUSED: the interval must start at or after %s and before InpTo", T(WARMUP_FLOOR));
      return;
     }
   int period = PeriodSeconds(InpTimeframe);
   if(InpTo + period > OOS_FROM_SERVER)
     {
      PrintFormat("REFUSED: a bar opening at %s ends after %s (out-of-sample): use the runbook's InpTo",
                  T(InpTo), T(OOS_FROM_SERVER));
      return;
     }
   if(!SymbolSelect(InpSymbol, true))
     {
      PrintFormat("REFUSED: symbol %s not available (%d)", InpSymbol, GetLastError());
      return;
     }
   MqlRates rates[];
   ArraySetAsSeries(rates, false);
   int n = -1;
   for(int attempt = 0; attempt < 60 && n <= 0; attempt++)  // the terminal may still load history
     {
      n = CopyRates(InpSymbol, InpTimeframe, InpFrom, InpTo, rates);
      if(n <= 0)
         Sleep(1000);
     }
   if(n <= 0)
     {
      PrintFormat("REFUSED: CopyRates returned %d (%d)", n, GetLastError());
      return;
     }
   // never export the forming bar
   datetime forming = iTime(InpSymbol, InpTimeframe, 0);
   if(rates[n - 1].time >= forming)
      n--;
   if(n <= 0)
     {
      Print("REFUSED: no closed bar in the range");
      return;
     }
   for(int i = 1; i < n; i++)
      if(rates[i].time <= rates[i - 1].time)
        {
         PrintFormat("REFUSED: bar times not increasing at %s", T(rates[i].time));
         return;
        }
   if(rates[n - 1].time + period > OOS_FROM_SERVER)
     {
      PrintFormat("REFUSED: the last bar %s ends after %s (out-of-sample)", T(rates[n - 1].time), T(OOS_FROM_SERVER));
      return;
     }
   if(rates[0].time > InpFrom + 7 * 86400)
     {
      PrintFormat("REFUSED: history starts at %s, not near %s: scroll the chart back (Home key) or raise "
                  "Max bars in chart, then run again", T(rates[0].time), T(InpFrom));
      return;
     }
   datetime from = rates[0].time, to = rates[n - 1].time;

   double ema20[], ema50[], rsi14[], atr14[];
   if(!Copy(iMA(InpSymbol, InpTimeframe, 20, 0, MODE_EMA, PRICE_CLOSE), from, to, ema20, n, "iMA(20)"))
      return;
   if(!Copy(iMA(InpSymbol, InpTimeframe, 50, 0, MODE_EMA, PRICE_CLOSE), from, to, ema50, n, "iMA(50)"))
      return;
   if(!Copy(iRSI(InpSymbol, InpTimeframe, 14, PRICE_CLOSE), from, to, rsi14, n, "iRSI(14)"))
      return;
   if(!Copy(iATR(InpSymbol, InpTimeframe, 14), from, to, atr14, n, "iATR(14)"))
      return;

   string server = AccountInfoString(ACCOUNT_SERVER);
   string tf = EnumToString(InpTimeframe);
   string name = InpFile;
   if(name == "")
     {
      string clean = server;
      StringReplace(clean, " ", "_");
      name = "techi_native_" + InpSymbol + "_" + StringSubstr(tf, 7) + "_" + clean + ".csv";
     }
   int fh = FileOpen(name, FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(fh == INVALID_HANDLE)
     {
      PrintFormat("REFUSED: cannot write %s (%d)", name, GetLastError());
      return;
     }
   // one reading of both clocks: the offset below is the one at the export only (DST is not known here)
   datetime server_now = TimeTradeServer();
   datetime gmt_now = TimeGMT();
   int digits = (int)SymbolInfoInteger(InpSymbol, SYMBOL_DIGITS);
   FileWriteString(fh, "# format=techi-mt5-export/2\n");
   FileWriteString(fh, "# company=" + AccountInfoString(ACCOUNT_COMPANY) + "\n");
   FileWriteString(fh, "# server=" + server + "\n");
   FileWriteString(fh, "# account_kind=demo\n");
   FileWriteString(fh, "# account_trade_mode=ACCOUNT_TRADE_MODE_DEMO\n");
   FileWriteString(fh, "# symbol=" + InpSymbol + "\n");
   FileWriteString(fh, "# timeframe=" + tf + "\n");
   FileWriteString(fh, "# digits=" + IntegerToString(digits) + "\n");
   FileWriteString(fh, "# point=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_POINT), 10) + "\n");
   FileWriteString(fh, "# contract_size=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_TRADE_CONTRACT_SIZE), 4) + "\n");
   FileWriteString(fh, "# tick_size=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_TRADE_TICK_SIZE), 10) + "\n");
   FileWriteString(fh, "# tick_value=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_TRADE_TICK_VALUE), 10) + "\n");
   FileWriteString(fh, "# volume_min=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_VOLUME_MIN), 4) + "\n");
   FileWriteString(fh, "# volume_step=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_VOLUME_STEP), 4) + "\n");
   FileWriteString(fh, "# currency_profit=" + SymbolInfoString(InpSymbol, SYMBOL_CURRENCY_PROFIT) + "\n");
   FileWriteString(fh, "# exported_server_time=" + T(server_now) + "\n");
   FileWriteString(fh, "# exported_gmt=" + T(gmt_now) + "\n");
   FileWriteString(fh, "# server_minus_gmt_seconds_at_export=" + IntegerToString((long)(server_now - gmt_now)) + "\n");
   FileWriteString(fh, "# timezone_provenance=TimeTradeServer()-TimeGMT() at the export (PC clock); history rule = recorded D-SF-9\n");
   FileWriteString(fh, "# time_basis=broker_server_time\n");
   FileWriteString(fh, "# timezone_status=TIMEZONE_UNVERIFIED\n");
   FileWriteString(fh, "# requested_from=" + T(InpFrom) + "\n");
   FileWriteString(fh, "# requested_to=" + T(InpTo) + "\n");
   FileWriteString(fh, "# oos_from_server_guard=" + T(OOS_FROM_SERVER) + "\n");
   FileWriteString(fh, "# first_bar=" + T(from) + "\n");
   FileWriteString(fh, "# last_bar=" + T(to) + "\n");
   FileWriteString(fh, "# rows=" + IntegerToString(n) + "\n");
   FileWriteString(fh, "# forming_bar_excluded=true\n");
   FileWriteString(fh, "# indicators=iMA(20,0,MODE_EMA,PRICE_CLOSE);iMA(50,0,MODE_EMA,PRICE_CLOSE);iRSI(14,PRICE_CLOSE);iATR(14)\n");
   FileWriteString(fh, "# terminal_build=" + IntegerToString(TerminalInfoInteger(TERMINAL_BUILD)) + "\n");
   FileWriteString(fh, "# exporter=TechiNativeExport 1.00\n");
   FileWriteString(fh, "time,open,high,low,close,tick_volume,spread_points,real_volume,mt5_ema20,mt5_ema50,mt5_rsi14,mt5_atr14\n");
   for(int i = 0; i < n; i++)
     {
      string line = T(rates[i].time) + ","
                    + DoubleToString(rates[i].open, digits) + "," + DoubleToString(rates[i].high, digits) + ","
                    + DoubleToString(rates[i].low, digits) + "," + DoubleToString(rates[i].close, digits) + ","
                    + IntegerToString(rates[i].tick_volume) + "," + IntegerToString(rates[i].spread) + ","
                    + IntegerToString(rates[i].real_volume) + ","
                    + F(ema20[i], 8) + "," + F(ema50[i], 8) + "," + F(rsi14[i], 8) + "," + F(atr14[i], 8) + "\n";
      FileWriteString(fh, line);
     }
   FileClose(fh);
   PrintFormat("TECHI native export: %d closed %s bars %s .. %s -> MQL5/Files/%s", n, tf, T(from), T(to), name);
  }
//+------------------------------------------------------------------+

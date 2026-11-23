//+------------------------------------------------------------------+
//| TechiFactoryExport.mq5                                           |
//| Strategy Factory SF-2: one-off history + indicator export.       |
//|                                                                  |
//| READ ONLY: a script, not an expert; it places no order, changes  |
//| no setting and refuses to run on an account that is not DEMO.    |
//| It writes one CSV to <data folder>/MQL5/Files:                   |
//|   - closed bars (broker server time), spread in points           |
//|   - the terminal's own iMA(20/50, EMA), iRSI(14), iATR(14) values |
//|     for the evidence of C-01/C-02/C-03 (compared, never assumed) |
//|   - the symbol specification (swap included) for C-18             |
//| The account login is never written.                              |
//+------------------------------------------------------------------+
#property copyright "TECHI"
#property version   "1.00"
#property description "TECHI Strategy Factory: export closed bars and MT5 indicator values (read only, DEMO only)"
#property script_show_inputs

input string          InpSymbol    = "XAUUSD";
input ENUM_TIMEFRAMES InpTimeframe = PERIOD_M5;
input datetime        InpFrom      = D'2024.01.01 00:00';
input datetime        InpTo        = D'2026.11.20 00:00';
input string          InpFile      = "techi_factory_XAUUSD_M5.csv";

string F(double value, int digits)
  {
   if(value == EMPTY_VALUE || !MathIsValidNumber(value))
      return("");
   return(DoubleToString(value, digits));
  }

bool Copy(int handle, datetime from, datetime to, double &out[], int expected, string name)
  {
   if(handle == INVALID_HANDLE)
     {
      PrintFormat("REFUSED: %s handle invalid (%d)", name, GetLastError());
      return(false);
     }
   for(int attempt = 0; attempt < 60 && BarsCalculated(handle) <= 0; attempt++)
      Sleep(500);
   ArraySetAsSeries(out, false);
   int got = CopyBuffer(handle, 0, from, to, out);
   if(got != expected)
     {
      PrintFormat("REFUSED: %s returned %d values for %d bars (%d)", name, got, expected, GetLastError());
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
   if(!SymbolSelect(InpSymbol, true))
     {
      PrintFormat("REFUSED: symbol %s not available (%d)", InpSymbol, GetLastError());
      return;
     }
   MqlRates rates[];
   ArraySetAsSeries(rates, false);
   int n = CopyRates(InpSymbol, InpTimeframe, InpFrom, InpTo, rates);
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

   int fh = FileOpen(InpFile, FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(fh == INVALID_HANDLE)
     {
      PrintFormat("REFUSED: cannot write %s (%d)", InpFile, GetLastError());
      return;
     }
   int digits = (int)SymbolInfoInteger(InpSymbol, SYMBOL_DIGITS);
   FileWriteString(fh, "# format=techi-mt5-export/1\n");
   FileWriteString(fh, "# company=" + AccountInfoString(ACCOUNT_COMPANY) + "\n");
   FileWriteString(fh, "# server=" + AccountInfoString(ACCOUNT_SERVER) + "\n");
   FileWriteString(fh, "# account_kind=demo\n");
   FileWriteString(fh, "# symbol=" + InpSymbol + "\n");
   FileWriteString(fh, "# timeframe=" + EnumToString(InpTimeframe) + "\n");
   FileWriteString(fh, "# digits=" + IntegerToString(digits) + "\n");
   FileWriteString(fh, "# point=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_POINT), 10) + "\n");
   FileWriteString(fh, "# contract_size=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_TRADE_CONTRACT_SIZE), 4) + "\n");
   FileWriteString(fh, "# tick_size=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_TRADE_TICK_SIZE), 10) + "\n");
   FileWriteString(fh, "# tick_value=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_TRADE_TICK_VALUE), 10) + "\n");
   FileWriteString(fh, "# volume_min=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_VOLUME_MIN), 4) + "\n");
   FileWriteString(fh, "# volume_step=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_VOLUME_STEP), 4) + "\n");
   FileWriteString(fh, "# currency_profit=" + SymbolInfoString(InpSymbol, SYMBOL_CURRENCY_PROFIT) + "\n");
   FileWriteString(fh, "# swap_mode=" + IntegerToString(SymbolInfoInteger(InpSymbol, SYMBOL_SWAP_MODE)) + "\n");
   FileWriteString(fh, "# swap_long=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_SWAP_LONG), 6) + "\n");
   FileWriteString(fh, "# swap_short=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_SWAP_SHORT), 6) + "\n");
   FileWriteString(fh, "# swap_rollover3days=" + IntegerToString(SymbolInfoInteger(InpSymbol, SYMBOL_SWAP_ROLLOVER3DAYS)) + "\n");
   FileWriteString(fh, "# exported_server_time=" + TimeToString(TimeTradeServer(), TIME_DATE | TIME_SECONDS) + "\n");
   FileWriteString(fh, "# exported_gmt=" + TimeToString(TimeGMT(), TIME_DATE | TIME_SECONDS) + "\n");
   FileWriteString(fh, "# server_minus_gmt_seconds_at_export=" + IntegerToString((long)(TimeTradeServer() - TimeGMT())) + "\n");
   FileWriteString(fh, "# time_basis=broker_server_time\n");
   // the offset above is measured at the export only; the historical rule (DST) is NOT known here
   FileWriteString(fh, "# timezone_status=TIMEZONE_UNVERIFIED\n");
   FileWriteString(fh, "# requested_from=" + TimeToString(InpFrom, TIME_DATE | TIME_SECONDS) + "\n");
   FileWriteString(fh, "# requested_to=" + TimeToString(InpTo, TIME_DATE | TIME_SECONDS) + "\n");
   FileWriteString(fh, "# first_bar=" + TimeToString(from, TIME_DATE | TIME_SECONDS) + "\n");
   FileWriteString(fh, "# last_bar=" + TimeToString(to, TIME_DATE | TIME_SECONDS) + "\n");
   FileWriteString(fh, "# terminal_build=" + IntegerToString(TerminalInfoInteger(TERMINAL_BUILD)) + "\n");
   FileWriteString(fh, "# exporter=TechiFactoryExport 1.00\n");
   FileWriteString(fh, "time,open,high,low,close,tick_volume,spread_points,real_volume,mt5_ema20,mt5_ema50,mt5_rsi14,mt5_atr14\n");
   for(int i = 0; i < n; i++)
     {
      string line = TimeToString(rates[i].time, TIME_DATE | TIME_SECONDS) + ","
                    + DoubleToString(rates[i].open, digits) + "," + DoubleToString(rates[i].high, digits) + ","
                    + DoubleToString(rates[i].low, digits) + "," + DoubleToString(rates[i].close, digits) + ","
                    + IntegerToString(rates[i].tick_volume) + "," + IntegerToString(rates[i].spread) + ","
                    + IntegerToString(rates[i].real_volume) + ","
                    + F(ema20[i], 8) + "," + F(ema50[i], 8) + "," + F(rsi14[i], 8) + "," + F(atr14[i], 8) + "\n";
      FileWriteString(fh, line);
     }
   FileClose(fh);
   PrintFormat("TECHI export: %d closed bars %s .. %s -> MQL5/Files/%s", n,
               TimeToString(from), TimeToString(to), InpFile);
  }
//+------------------------------------------------------------------+

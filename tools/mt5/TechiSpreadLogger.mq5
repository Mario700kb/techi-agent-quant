//+------------------------------------------------------------------+
//| TechiSpreadLogger.mq5                                            |
//| Strategy Factory SF-2C: record the LIVE quotes this account      |
//| receives (bid/ask as shown in Market Watch), for C-16.           |
//|                                                                  |
//| READ ONLY: a script, not an expert; it places no order, changes  |
//| no setting and refuses to run on an account that is not DEMO.    |
//| It writes two files to <data folder>/MQL5/Files:                 |
//|   - <InpFile>: every quote change, in the exact format of an MT5 |
//|     tick export (Symbols -> Ticks -> Export), broker server time |
//|     with milliseconds, so `maq-api factory spread-profile` reads |
//|     it unchanged;                                                |
//|   - <InpFile>.meta: server, company, account currency, leverage, |
//|     start/end (server and GMT). The account login is never written.|
//| Use: compare this log with the tick history exported afterwards  |
//| for the same period from the same terminal: equal quotes mean the|
//| history is the account's executable price; a constant difference |
//| is the account type's markup, measured (never assumed).          |
//+------------------------------------------------------------------+
#property copyright "TECHI"
#property version   "1.00"
#property description "TECHI Strategy Factory: log the live bid/ask of this DEMO account (read only)"
#property script_show_inputs

input string InpSymbol  = "XAUUSD";
input int    InpMinutes = 60;      // how long to record (stop the script any time)
input int    InpPollMs  = 20;      // how often the current quote is read
input string InpFile    = "techi_spread_log_XAUUSD.csv";

string Stamp(const MqlTick &t)
  {
   string s = TimeToString(t.time, TIME_DATE | TIME_SECONDS);   // "YYYY.MM.DD HH:MM:SS"
   StringReplace(s, " ", "\t");
   return(s + "." + StringFormat("%03d", (int)(t.time_msc % 1000)));
  }

void OnStart()
  {
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
     {
      Print("REFUSED: this logger runs on a DEMO account only");
      return;
     }
   if(InpMinutes < 1 || InpMinutes > 10080 || InpPollMs < 5 || InpPollMs > 1000)
     {
      Print("REFUSED: InpMinutes 1..10080 and InpPollMs 5..1000");
      return;
     }
   if(!SymbolSelect(InpSymbol, true))
     {
      PrintFormat("REFUSED: symbol %s not available (%d)", InpSymbol, GetLastError());
      return;
     }
   int fh = FileOpen(InpFile, FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(fh == INVALID_HANDLE)
     {
      PrintFormat("REFUSED: cannot write %s (%d)", InpFile, GetLastError());
      return;
     }
   int digits = (int)SymbolInfoInteger(InpSymbol, SYMBOL_DIGITS);
   datetime started_server = TimeTradeServer(), started_gmt = TimeGMT();
   FileWriteString(fh, "<DATE>\t<TIME>\t<BID>\t<ASK>\t<LAST>\t<VOLUME>\t<FLAGS>\r\n");
   long last_msc = 0;
   double last_bid = 0, last_ask = 0;
   long rows = 0;
   datetime until = TimeLocal() + InpMinutes * 60;
   while(!IsStopped() && TimeLocal() < until)
     {
      MqlTick t;
      if(SymbolInfoTick(InpSymbol, t) && t.bid > 0 && t.ask > 0
         && (t.time_msc != last_msc || t.bid != last_bid || t.ask != last_ask))
        {
         FileWriteString(fh, Stamp(t) + "\t" + DoubleToString(t.bid, digits) + "\t"
                         + DoubleToString(t.ask, digits) + "\t\t\t6\r\n");
         last_msc = t.time_msc;
         last_bid = t.bid;
         last_ask = t.ask;
         rows++;
         if(rows % 1000 == 0)
            FileFlush(fh);
        }
      Sleep(InpPollMs);
     }
   FileClose(fh);
   int mh = FileOpen(InpFile + ".meta", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(mh != INVALID_HANDLE)
     {
      FileWriteString(mh, "# format=techi-live-quote-log/1\n");
      FileWriteString(mh, "# company=" + AccountInfoString(ACCOUNT_COMPANY) + "\n");
      FileWriteString(mh, "# server=" + AccountInfoString(ACCOUNT_SERVER) + "\n");
      FileWriteString(mh, "# account_kind=demo\n");
      FileWriteString(mh, "# account_currency=" + AccountInfoString(ACCOUNT_CURRENCY) + "\n");
      FileWriteString(mh, "# account_leverage=" + IntegerToString(AccountInfoInteger(ACCOUNT_LEVERAGE)) + "\n");
      FileWriteString(mh, "# symbol=" + InpSymbol + "\n");
      FileWriteString(mh, "# digits=" + IntegerToString(digits) + "\n");
      FileWriteString(mh, "# poll_ms=" + IntegerToString(InpPollMs) + "\n");
      FileWriteString(mh, "# started_server_time=" + TimeToString(started_server, TIME_DATE | TIME_SECONDS) + "\n");
      FileWriteString(mh, "# started_gmt=" + TimeToString(started_gmt, TIME_DATE | TIME_SECONDS) + "\n");
      FileWriteString(mh, "# ended_server_time=" + TimeToString(TimeTradeServer(), TIME_DATE | TIME_SECONDS) + "\n");
      FileWriteString(mh, "# ended_gmt=" + TimeToString(TimeGMT(), TIME_DATE | TIME_SECONDS) + "\n");
      FileWriteString(mh, "# rows=" + IntegerToString(rows) + "\n");
      FileWriteString(mh, "# exporter=TechiSpreadLogger 1.00\n");
      FileClose(mh);
     }
   PrintFormat("TechiSpreadLogger: %I64d quotes written to %s", rows, InpFile);
  }

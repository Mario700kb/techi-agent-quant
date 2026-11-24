//+------------------------------------------------------------------+
//| TechiMarginCheck.mq5                                             |
//| Strategy Factory: confirm the account identity and leverage and  |
//| the EFFECTIVE XAUUSD margin per volume, with OrderCalcMargin.    |
//|                                                                  |
//| READ ONLY: a script, not an expert; it places no order (margin   |
//| is only calculated), changes no setting and refuses to run on an |
//| account that is not DEMO. It writes one text file to             |
//| <data folder>/MQL5/Files. The account login is never written.    |
//| Note: OrderCalcMargin gives the margin for the current moment;   |
//| broker high-margin periods (end of day, weekend, news) may apply |
//| a lower leverage to NEW positions at that time.                  |
//+------------------------------------------------------------------+
#property copyright "TECHI"
#property version   "1.00"
#property description "TECHI Strategy Factory: account leverage and effective XAUUSD margin (read only, DEMO only)"
#property script_show_inputs

input string InpSymbol = "XAUUSD";
input string InpFile   = "techi_margin_XAUUSD.txt";

void OnStart()
  {
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)
     {
      Print("REFUSED: this check runs on a DEMO account only");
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
   double bid = SymbolInfoDouble(InpSymbol, SYMBOL_BID), ask = SymbolInfoDouble(InpSymbol, SYMBOL_ASK);
   double contract = SymbolInfoDouble(InpSymbol, SYMBOL_TRADE_CONTRACT_SIZE);
   double init_buy = 0, maint_buy = 0, init_sell = 0, maint_sell = 0;
   SymbolInfoMarginRate(InpSymbol, ORDER_TYPE_BUY, init_buy, maint_buy);
   SymbolInfoMarginRate(InpSymbol, ORDER_TYPE_SELL, init_sell, maint_sell);
   FileWriteString(fh, "# format=techi-margin-check/1\n");
   FileWriteString(fh, "# company=" + AccountInfoString(ACCOUNT_COMPANY) + "\n");
   FileWriteString(fh, "# server=" + AccountInfoString(ACCOUNT_SERVER) + "\n");
   FileWriteString(fh, "# account_kind=demo\n");
   FileWriteString(fh, "# account_currency=" + AccountInfoString(ACCOUNT_CURRENCY) + "\n");
   FileWriteString(fh, "# account_leverage=" + IntegerToString(AccountInfoInteger(ACCOUNT_LEVERAGE)) + "\n");
   FileWriteString(fh, "# account_margin_mode=" + IntegerToString(AccountInfoInteger(ACCOUNT_MARGIN_MODE)) + "\n");
   FileWriteString(fh, "# margin_call_level=" + DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN_SO_CALL), 2) + "\n");
   FileWriteString(fh, "# stop_out_level=" + DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN_SO_SO), 2) + "\n");
   FileWriteString(fh, "# symbol=" + InpSymbol + "\n");
   FileWriteString(fh, "# calc_mode=" + IntegerToString(SymbolInfoInteger(InpSymbol, SYMBOL_TRADE_CALC_MODE)) + "\n");
   FileWriteString(fh, "# contract_size=" + DoubleToString(contract, 4) + "\n");
   FileWriteString(fh, "# margin_initial=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_MARGIN_INITIAL), 4) + "\n");
   FileWriteString(fh, "# margin_hedged=" + DoubleToString(SymbolInfoDouble(InpSymbol, SYMBOL_MARGIN_HEDGED), 4) + "\n");
   FileWriteString(fh, "# margin_rate_buy=" + DoubleToString(init_buy, 6) + "/" + DoubleToString(maint_buy, 6) + "\n");
   FileWriteString(fh, "# margin_rate_sell=" + DoubleToString(init_sell, 6) + "/" + DoubleToString(maint_sell, 6) + "\n");
   FileWriteString(fh, "# bid=" + DoubleToString(bid, digits) + " ask=" + DoubleToString(ask, digits) + "\n");
   FileWriteString(fh, "# server_time=" + TimeToString(TimeTradeServer(), TIME_DATE | TIME_SECONDS) + "\n");
   FileWriteString(fh, "# gmt=" + TimeToString(TimeGMT(), TIME_DATE | TIME_SECONDS) + "\n");
   FileWriteString(fh, "# exporter=TechiMarginCheck 1.00\n");
   FileWriteString(fh, "side,volume,price,margin,effective_leverage\n");
   double volumes[] = {0.01, 0.05, 0.10, 1.0, 10.0, 25.0, 30.0, 50.0, 60.0, 100.0};
   for(int side = 0; side < 2; side++)
     {
      ENUM_ORDER_TYPE type = side == 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL;
      double price = side == 0 ? ask : bid;
      for(int i = 0; i < ArraySize(volumes); i++)
        {
         double margin = 0;
         if(!OrderCalcMargin(type, InpSymbol, volumes[i], price, margin))
           {
            FileWriteString(fh, StringFormat("%s,%.2f,%s,ERROR %d,\n", side == 0 ? "buy" : "sell", volumes[i],
                                             DoubleToString(price, digits), GetLastError()));
            continue;
           }
         double notional = volumes[i] * contract * price;
         FileWriteString(fh, StringFormat("%s,%.2f,%s,%.2f,%.1f\n", side == 0 ? "buy" : "sell", volumes[i],
                                          DoubleToString(price, digits), margin, margin > 0 ? notional / margin : 0.0));
        }
     }
   FileClose(fh);
   PrintFormat("TechiMarginCheck: written to %s", InpFile);
  }

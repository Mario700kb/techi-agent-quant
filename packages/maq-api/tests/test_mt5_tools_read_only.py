"""Every MQL5 tool in tools/mt5 is a read-only DEMO-only script: no trade function, no trade include, no
expert/indicator event handler, no login. TechiNativeExport.mq5 writes exactly what the format-2 reader
requires, and its out-of-sample guard is the registered export's in-sample end."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from maq_api.factory import mt5_export

REPO = Path(__file__).resolve().parents[3]
TOOLS = sorted((REPO / "tools" / "mt5").glob("*.mq5"))
NATIVE = REPO / "tools" / "mt5" / "TechiNativeExport.mq5"

# identifiers of the MQL5 trade API (orders, positions, deals, trade requests) and of expert advisors
FORBIDDEN = re.compile(
    r"\b(OrderSend|OrderSendAsync|OrderCheck|OrderModify|OrderDelete|OrderClose|OrderSelect|"
    r"OrderGetTicket|OrdersTotal|PositionOpen|PositionClose|PositionClosePartial|PositionModify|"
    r"PositionSelect|PositionSelectByTicket|PositionGetTicket|PositionsTotal|HistorySelect|"
    r"HistoryDealSelect|HistoryOrderSelect|CTrade|CPositionInfo|COrderInfo|CDealInfo|MqlTradeRequest|"
    r"MqlTradeResult|MqlTradeCheckResult|MqlTradeTransaction|TRADE_ACTION_[A-Z_]+|ACCOUNT_LOGIN|"
    r"OnTick|OnTrade|OnTradeTransaction|OnTimer|OnInit|OnDeinit|OnCalculate|OnChartEvent|OnTester|"
    r"EventSetTimer|TerminalClose|ChartApplyTemplate|AccountInfoInteger\(ACCOUNT_LOGIN)\b"
)


def test_the_native_exporter_exists() -> None:
    assert {p.name for p in TOOLS} >= {"TechiFactoryExport.mq5", "TechiNativeExport.mq5"}


@pytest.mark.parametrize("path", TOOLS, ids=[p.name for p in TOOLS])
def test_every_mt5_tool_is_a_read_only_demo_script(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    found = sorted({m.group(0) for m in FORBIDDEN.finditer(text)})
    assert found == [], (path.name, found)
    assert "#include" not in text and "#import" not in text, path.name  # no trade library, no DLL
    assert "#property script_show_inputs" in text and re.search(r"\bvoid OnStart\(\)", text), (
        path.name
    )
    assert "ACCOUNT_TRADE_MODE_DEMO" in text and "REFUSED" in text, path.name
    # the DEMO check is the first statement of OnStart
    body = text[text.index("void OnStart()") :]
    first = body[body.index("{") + 1 :].lstrip()
    assert first.startswith(
        "if(AccountInfoInteger(ACCOUNT_TRADE_MODE) != ACCOUNT_TRADE_MODE_DEMO)"
    ), path.name


def test_the_native_exporter_writes_what_the_format_2_reader_requires() -> None:
    text = NATIVE.read_text(encoding="utf-8")
    assert '"# format=' + mt5_export.FORMAT_NATIVE + '\\n"' in text
    for key in mt5_export.NATIVE_REQUIRED:
        assert f'"# {key}=' in text, key
    assert '"# account_kind=demo\\n"' in text and '"# forming_bar_excluded=true\\n"' in text
    assert '"# time_basis=broker_server_time\\n"' in text
    assert '"' + ",".join(mt5_export.COLUMNS) + '\\n"' in text
    # indicators of the same timeframe, applied price close, the C-01..C-03 parameters
    for call in ("iMA(InpSymbol, InpTimeframe, 20, 0, MODE_EMA, PRICE_CLOSE)",
                 "iMA(InpSymbol, InpTimeframe, 50, 0, MODE_EMA, PRICE_CLOSE)",
                 "iRSI(InpSymbol, InpTimeframe, 14, PRICE_CLOSE)", "iATR(InpSymbol, InpTimeframe, 14)"):  # fmt: skip
        assert call in text, call
    # the forming bar is dropped, and M5/M15/H1 only
    assert "iTime(InpSymbol, InpTimeframe, 0)" in text
    assert (
        "InpTimeframe != PERIOD_M5 && InpTimeframe != PERIOD_M15 && InpTimeframe != PERIOD_H1"
        in text
    )


def test_the_out_of_sample_guard_is_the_registered_in_sample_end() -> None:
    """2025-09-25 09:45 UTC (the first out-of-sample M5 bar, protocol split of 1b8fb2df...) is 12:45 on the
    IC Markets server clock (gmt2_gmt3_us_dst: GMT+3 in September); the defaults stay inside the window."""
    from datetime import UTC, datetime, timedelta

    from maq_api.factory import timezone as tz

    text = NATIVE.read_text(encoding="utf-8")
    guard = re.search(r"const datetime OOS_FROM_SERVER = D'([\d.: ]+)';", text)
    assert guard is not None
    server = datetime.strptime(guard.group(1), "%Y.%m.%d %H:%M")
    assert tz.to_utc("gmt2_gmt3_us_dst", server) == datetime(2025, 9, 25, 9, 45, tzinfo=UTC)
    assert "if(InpTo + period > OOS_FROM_SERVER)" in text
    assert "if(rates[n - 1].time + period > OOS_FROM_SERVER)" in text
    to = re.search(r"input datetime\s+InpTo\s+= D'([\d.: ]+)';", text)
    assert to is not None and re.search(r"input ENUM_TIMEFRAMES InpTimeframe = PERIOD_H1;", text)
    assert datetime.strptime(to.group(1), "%Y.%m.%d %H:%M") + timedelta(hours=1) <= server
    assert "ACCOUNT_LOGIN" not in text and "login" not in text.lower().replace(
        "the account login is never written", ""
    )


def test_the_scan_catches_trade_code() -> None:
    for snippet in ("CTrade trade;", "OrderSend(request, result);", "PositionSelect(_Symbol)",
                    "request.action = TRADE_ACTION_DEAL;", "void OnTick()", "AccountInfoInteger(ACCOUNT_LOGIN)"):  # fmt: skip
        assert FORBIDDEN.search(snippet), snippet
    for allowed in (
        "OrderCalcMargin(type, InpSymbol, v, p, m)",
        "SYMBOL_TRADE_TICK_VALUE",
        "ACCOUNT_TRADE_MODE_DEMO",
    ):
        assert not FORBIDDEN.search(allowed), allowed

"""The metals' daily break at the broker's day change (MetaQuotes-Demo: 23:00 server time)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from maq_api.services.freshness import Freshness, classify, market_session

WED_2123 = datetime(2026, 11, 18, 21, 23, 31, tzinfo=UTC)  # a Wednesday, server UTC+2
LAST_TICK = datetime(2026, 11, 18, 20, 59, 59, tzinfo=UTC)


def test_the_real_case_is_market_closed_not_stale() -> None:
    verdict = classify("XAUUSD", LAST_TICK, now=WED_2123, threshold_seconds=120,
                       server_offset_hours=2)  # fmt: skip
    assert verdict.state is Freshness.MARKET_CLOSED and verdict.reason == "daily_break"
    assert verdict.session.opens_at == datetime(2026, 11, 18, 23, 0, tzinfo=UTC)  # 01:00 server


def test_without_the_server_offset_it_stays_stale() -> None:
    verdict = classify("XAUUSD", LAST_TICK, now=WED_2123, threshold_seconds=120)
    assert verdict.state is Freshness.STALE


def test_a_fresh_quote_inside_the_window_is_still_a_price() -> None:
    verdict = classify("XAUUSD", WED_2123 - timedelta(seconds=3), now=WED_2123,
                       threshold_seconds=120, server_offset_hours=2)  # fmt: skip
    assert verdict.state is Freshness.FRESH


def test_fx_is_not_affected_and_summer_time_moves_the_window() -> None:
    assert market_session("EURUSD", WED_2123, 2).state == "open"
    summer = datetime(2026, 7, 15, 20, 30, tzinfo=UTC)  # server UTC+3: 23:30
    assert market_session("XAUUSD", summer, 3).state == "closed"
    assert market_session("XAUUSD", summer, 2).state == "open"  # 22:30 server

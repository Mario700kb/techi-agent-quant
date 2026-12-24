"""Phase 2.5: market-data freshness (fresh / stale / market closed / unavailable), in UTC.

Every case uses a fixed clock, so the result does not depend on the day the suite runs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from maq_api.services.freshness import (
    AssetClass,
    Freshness,
    asset_class,
    bars_current,
    classify,
    closed,
    market_session,
    new_york_offset,
    threshold_for,
)
from maq_api.services.market import MarketMonitor
from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from tests.fakes.mt5_server import SimulatedTerminal

# 2026-11-11 is a Wednesday (New York on EST, UTC-5, after 1 Nov 2026).
WEDNESDAY_NOON = datetime(2026, 11, 11, 12, tzinfo=UTC)
SATURDAY = datetime(2026, 11, 14, 12, tzinfo=UTC)


def at(base: datetime, **delta: float) -> datetime:
    return base - timedelta(**delta)


class TestCalendar:
    def test_new_york_dst_rules(self) -> None:
        assert new_york_offset(datetime(2026, 7, 1, tzinfo=UTC)) == timedelta(hours=-4)
        assert new_york_offset(datetime(2026, 12, 1, tzinfo=UTC)) == timedelta(hours=-5)
        # 2026: DST starts 8 March 07:00 UTC, ends 1 November 06:00 UTC.
        assert new_york_offset(datetime(2026, 3, 8, 6, 59, tzinfo=UTC)) == timedelta(hours=-5)
        assert new_york_offset(datetime(2026, 3, 8, 7, 0, tzinfo=UTC)) == timedelta(hours=-4)
        assert new_york_offset(datetime(2026, 11, 1, 5, 59, tzinfo=UTC)) == timedelta(hours=-4)
        assert new_york_offset(datetime(2026, 11, 1, 6, 0, tzinfo=UTC)) == timedelta(hours=-5)

    def test_fx_weekend_is_friday_to_sunday_17_new_york(self) -> None:
        # Winter: 17:00 New York = 22:00 UTC.
        assert market_session("EURUSD", datetime(2026, 11, 13, 21, 59, tzinfo=UTC)).state == "open"
        closed = market_session("EURUSD", datetime(2026, 11, 13, 22, 0, tzinfo=UTC))
        assert closed.state == "closed" and closed.reason == "weekend"
        assert closed.opens_at == datetime(2026, 11, 15, 22, 0, tzinfo=UTC)
        assert market_session("EURUSD", SATURDAY).state == "closed"
        assert market_session("EURUSD", datetime(2026, 11, 15, 22, 0, tzinfo=UTC)).state == "open"
        # Summer: 17:00 New York = 21:00 UTC.
        assert market_session("GBPUSD", datetime(2026, 7, 10, 21, 0, tzinfo=UTC)).state == "closed"
        assert market_session("GBPUSD", datetime(2026, 7, 10, 20, 59, tzinfo=UTC)).state == "open"

    def test_metals_daily_break_and_holidays(self) -> None:
        brk = market_session("XAUUSD.a", datetime(2026, 11, 11, 22, 30, tzinfo=UTC))
        assert brk.state == "closed" and brk.reason == "daily_break"
        assert brk.opens_at == datetime(2026, 11, 11, 23, 0, tzinfo=UTC)
        assert market_session("EURUSD", datetime(2026, 11, 11, 22, 30, tzinfo=UTC)).state == "open"
        christmas = market_session("EURUSD", datetime(2026, 12, 25, 15, tzinfo=UTC))
        assert christmas.state == "closed" and christmas.reason == "holiday"

    def test_crypto_never_closes_and_unknown_classes_have_no_calendar(self) -> None:
        # B-4 / T-FRESH-05: an MT5 "BTCUSD" has no calendar of its own (unknown), only Binance
        # Spot symbols that are TRADING are always open.
        assert market_session("BTCUSD", SATURDAY).state == "unknown"
        assert market_session("BTCUSDT", SATURDAY, engine="binance_spot",
                              exchange_status="TRADING").state == "always_open"  # fmt: skip
        assert market_session("US500", SATURDAY).state == "unknown"

    @pytest.mark.parametrize(
        ("symbol", "kind"),
        [("EURUSD", AssetClass.FX_MAJOR), ("XAUUSD.a", AssetClass.METAL),
         ("EURGBP", AssetClass.FX), ("#EURUSDm", AssetClass.FX_MAJOR),
         ("BTCUSD", AssetClass.OTHER), ("GER40", AssetClass.OTHER)],  # BTCUSD on MT5: B-4
    )  # fmt: skip
    def test_asset_classes(self, symbol: str, kind: AssetClass) -> None:
        assert asset_class(symbol) is kind


class TestThresholds:
    def test_symbol_specific_thresholds(self) -> None:
        assert threshold_for("EURUSD", 120) == 120
        assert threshold_for("EURGBP", 120) == 180  # crosses tick less often
        assert threshold_for("BTCUSD", 120) == 300
        assert threshold_for("XAUUSD.a", 120, {"XAUUSD": 45}) == 45  # override by base name
        assert threshold_for("EURUSD", 120, {"EURUSD": 30}) == 30


class TestClassify:
    def test_fresh_within_the_threshold(self) -> None:
        v = classify("EURUSD", at(WEDNESDAY_NOON, seconds=30), now=WEDNESDAY_NOON,
                     threshold_seconds=120)  # fmt: skip
        assert v.state is Freshness.FRESH and v.current and v.age_seconds == 30

    def test_stale_while_the_market_is_open(self) -> None:
        v = classify("EURUSD", at(WEDNESDAY_NOON, minutes=10), now=WEDNESDAY_NOON,
                     threshold_seconds=120)  # fmt: skip
        assert v.state is Freshness.STALE and v.reason == "too_old" and not v.current

    def test_old_quote_on_a_weekend_is_market_closed_not_a_price(self) -> None:
        friday_close = datetime(2026, 11, 13, 21, 59, tzinfo=UTC)
        v = classify("EURUSD", friday_close, now=SATURDAY, threshold_seconds=120)
        assert v.state is Freshness.MARKET_CLOSED and v.reason == "weekend" and not v.current

    def test_live_ticks_on_a_calendar_holiday_are_still_fresh(self) -> None:
        # The broker decides: if it streams ticks, they are current prices.
        now = datetime(2026, 12, 25, 15, tzinfo=UTC)
        v = classify("EURUSD", at(now, seconds=5), now=now, threshold_seconds=120)
        assert v.state is Freshness.FRESH

    @pytest.mark.parametrize(("now", "opens"), [
        ("2026-12-24T18:46", "2026-12-27T23:00"),  # the early close; 25 December is a Friday
        ("2026-12-24T23:30", "2026-12-27T23:00"),  # the evening before the holiday belongs to it
        ("2026-12-25T12:00", "2026-12-27T23:00"),
        ("2026-12-31T23:30", "2027-01-03T23:00"),
        ("2024-12-24T19:00", "2024-12-25T23:00"),  # as observed in the broker's bars
        ("2024-12-31T23:30", "2025-01-01T23:00"),
        ("2019-12-25T10:00", "2019-12-25T23:00"),
    ])  # fmt: skip
    def test_the_metals_closure_at_christmas_and_new_year(self, now: str, opens: str) -> None:
        when = datetime.fromisoformat(now).replace(tzinfo=UTC)
        v = classify("XAUUSD", at(when, minutes=30), now=when, threshold_seconds=120, server_offset_hours=2)
        assert v.state is Freshness.MARKET_CLOSED and v.reason == "holiday" and closed(v)
        assert v.session.opens_at == datetime.fromisoformat(opens).replace(tzinfo=UTC)
        live = classify("XAUUSD", at(when, seconds=5), now=when, threshold_seconds=120, server_offset_hours=2)
        assert live.current and not closed(live)  # the broker decides

    @pytest.mark.parametrize("now", ["2026-12-24T18:44", "2026-12-28T10:00", "2026-12-31T15:00", "2027-01-04T10:00"])
    def test_an_old_quote_on_a_trading_day_stays_stale(self, now: str) -> None:
        when = datetime.fromisoformat(now).replace(tzinfo=UTC)
        v = classify("XAUUSD", at(when, minutes=30), now=when, threshold_seconds=120, server_offset_hours=2)
        assert v.state is Freshness.STALE and not closed(v)

    def test_scalping_and_fx_keep_the_earlier_calendar(self) -> None:
        eve = datetime(2026, 12, 24, 19, tzinfo=UTC)
        assert market_session("XAUUSD", eve).state == "open"
        assert classify("EURUSD", at(eve, minutes=30), now=eve, threshold_seconds=120).state is Freshness.STALE

    def test_future_timestamps_mean_a_wrong_server_offset(self) -> None:
        # Gateway started with offset 0 on a UTC+2 server: ticks look two hours ahead.
        v = classify("EURUSD", WEDNESDAY_NOON + timedelta(hours=2), now=WEDNESDAY_NOON,
                     threshold_seconds=120)  # fmt: skip
        assert v.state is Freshness.UNAVAILABLE and v.reason == "future_timestamp"
        assert "server-offset-hours" in v.detail and not v.current

    def test_no_quote_and_kept_quotes(self) -> None:
        missing = classify("EURUSD", None, now=WEDNESDAY_NOON, threshold_seconds=120)
        assert missing.state is Freshness.UNAVAILABLE and missing.reason == "no_quote"
        kept = classify("EURUSD", at(WEDNESDAY_NOON, seconds=5), now=WEDNESDAY_NOON,
                        threshold_seconds=120, connected=False)  # fmt: skip
        assert kept.state is Freshness.STALE and kept.reason == "not_connected"

    def test_bars_must_be_recent(self) -> None:
        ok, _ = bars_current("EURUSD", "M15", at(WEDNESDAY_NOON, minutes=20), now=WEDNESDAY_NOON)
        assert ok
        old, why = bars_current("EURUSD", "M15", at(WEDNESDAY_NOON, hours=3), now=WEDNESDAY_NOON)
        assert not old and "limit" in why
        future, why = bars_current(
            "EURUSD", "H1", WEDNESDAY_NOON + timedelta(hours=2), now=WEDNESDAY_NOON
        )
        assert not future and "future" in why
        assert bars_current("EURUSD", "H1", None, now=WEDNESDAY_NOON) == (False, "no bars")


def _terminal(now: datetime) -> SimulatedTerminal:
    sim = SimulatedTerminal(now=now)
    sim.add_symbol("EURUSD", bid=1.08500, ask=1.08512)
    sim.add_symbol("XAUUSD", bid=2650.10, ask=2650.45, digits=2, point=0.01)
    return sim


class TestMonitorAndApi:
    def test_future_dated_quotes_are_unavailable_and_their_prices_withheld(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        # The terminal clock runs two hours ahead (server time read as UTC, offset 0).
        sim = _terminal(datetime.now(UTC).replace(microsecond=0) + timedelta(hours=2))
        client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
        monitor: MarketMonitor = client.app.state.context.monitor  # type: ignore[attr-defined]
        asyncio.run(monitor.poll_once())
        market = client.get("/api/v1/market").json()
        quote = {q["instrument"]: q for q in market["instruments"]}["EURUSD"]
        assert quote["freshness"] == "unavailable"
        assert quote["freshness_reason"] == "future_timestamp"
        assert quote["bid"] is None and quote["ask"] is None  # never shown as a current price
        assert market["summary"].get("fresh", 0) == 0
        broker = client.get("/api/v1/broker").json()
        assert "future" in (broker["detail"] or "")

    def test_fresh_quotes_carry_threshold_and_session(
        self, make_client: Callable[..., TestClient]
    ) -> None:
        sim = _terminal(datetime.now(UTC).replace(microsecond=0))
        client = make_client(
            broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)),
            stale_overrides={"XAUUSD": 45},
        )
        asyncio.run(client.app.state.context.monitor.poll_once())  # type: ignore[attr-defined]
        quotes = {q["instrument"]: q for q in client.get("/api/v1/market").json()["instruments"]}
        assert quotes["EURUSD"]["freshness"] == "fresh"
        assert quotes["EURUSD"]["threshold_seconds"] == 120
        assert quotes["XAUUSD"]["threshold_seconds"] == 45
        assert quotes["EURUSD"]["session"] in ("open", "closed")

    def test_settings_parse_the_threshold_map(self) -> None:
        from maq_api.settings import ApiSettings

        settings = ApiSettings.from_env(
            {"MAQ_API_STALE_SECONDS_MAP": "xauusd=60, EURGBP=300, bad, X=abc",
             "MAQ_API_PROVIDER_TIMEOUTS": "Claude=90,deepseek=2000"}
        )  # fmt: skip
        assert settings.stale_overrides == {"XAUUSD": 60, "EURGBP": 300}
        assert settings.provider_timeouts == {"claude": 90, "deepseek": 900}  # capped

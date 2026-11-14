"""Phase 2.5: the trade server's UTC offset (configured, auto-detected, checked on every tick)."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway import cli
from maq_mt5_gateway.app import create_app
from maq_mt5_gateway.clock import ServerClock, estimate_offset
from tests.fakes.mt5_server import SimulatedTerminal

NOW = datetime(2026, 11, 11, 12, tzinfo=UTC)  # a Wednesday
TOKEN = "c" * 32


class TestEstimate:
    def test_whole_hour_offsets_from_agreeing_symbols(self) -> None:
        raw = [NOW + timedelta(hours=2, seconds=-3), NOW + timedelta(hours=2, seconds=-40)]
        hours, why = estimate_offset(raw, NOW)
        assert hours == 2.0 and "residual" in why

    def test_refuses_to_guess(self) -> None:
        assert estimate_offset([NOW], NOW)[0] is None  # one symbol is not enough
        weekend = [NOW - timedelta(hours=40), NOW - timedelta(hours=40, seconds=5)]
        assert estimate_offset(weekend, NOW)[0] is None  # no recent ticks
        apart = [NOW + timedelta(hours=2), NOW + timedelta(hours=1)]
        assert estimate_offset(apart, NOW)[0] is None  # symbols disagree
        quiet = [NOW + timedelta(hours=2, minutes=12), NOW + timedelta(hours=2, minutes=11)]
        assert estimate_offset(quiet, NOW)[0] is None  # far from a half-hour boundary

    def test_half_hour_offsets(self) -> None:
        raw = [NOW + timedelta(hours=5, minutes=30), NOW + timedelta(hours=5, minutes=29)]
        assert estimate_offset(raw, NOW)[0] == 5.5


class TestServerClock:
    def test_future_ticks_suggest_a_corrected_offset(self) -> None:
        clock = ServerClock(configured_offset_hours=0.0)
        clock.observe("EURUSD", NOW + timedelta(hours=2), now=NOW)
        view = clock.view()
        assert view["suggested_offset_hours"] == 2.0
        assert "--server-offset-hours 2" in view["warning"]

    def test_old_ticks_are_not_a_clock_problem(self) -> None:
        clock = ServerClock(configured_offset_hours=2.0, source="auto")
        clock.observe("EURUSD", NOW - timedelta(hours=40), now=NOW)  # weekend
        assert clock.view()["suggested_offset_hours"] is None
        assert clock.view()["warning"] is None


class TestCli:
    def test_offset_argument(self) -> None:
        assert cli.offset_hours("auto") == "auto"
        assert cli.offset_hours("3") == 3.0
        assert cli.offset_hours("-3.5") == -3.5
        for bad in ("15", "2.25", "two"):
            with pytest.raises(argparse.ArgumentTypeError):
                cli.offset_hours(bad)
        assert cli.parse_args(["--server-offset-hours", "auto"]).server_offset_hours == "auto"

    async def test_detect_offset_from_a_utc_plus_2_terminal(self) -> None:
        sim = SimulatedTerminal(now=datetime.now(UTC).replace(microsecond=0) + timedelta(hours=2))
        for name in ("EURUSD", "GBPUSD", "XAUUSD.a"):
            sim.add_symbol(name, bid=1.1, ask=1.1001)
        broker = Mt5Broker(sim, clock=ManualClock(sim.now))  # offset 0: raw server times
        await broker.connect()
        hours, _ = await cli.detect_offset(broker)
        assert hours == 2.0
        broker.set_server_time_offset(timedelta(hours=hours))
        tick = await broker.tick("EURUSD")
        assert abs((tick.time - datetime.now(UTC)).total_seconds()) < 60
        with pytest.raises(ValueError):
            broker.set_server_time_offset(timedelta(hours=20))
        await broker.close()


async def test_status_reports_server_time_and_platform() -> None:
    sim = SimulatedTerminal(now=datetime.now(UTC).replace(microsecond=0) + timedelta(hours=3))
    sim.add_symbol("EURUSD", bid=1.1, ask=1.1001)
    broker = Mt5Broker(sim, clock=ManualClock(sim.now))
    await broker.connect()
    app = create_app(
        broker, token=TOKEN, server_clock=ServerClock(0.0, "auto_unverified", "weekend")
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://gw",
        headers={"Authorization": f"Bearer {TOKEN}"},
    ) as client:  # fmt: skip
        assert (await client.get("/ticks/EURUSD")).status_code == 200
        status = (await client.get("/status")).json()
    server_time = status["server_time"]
    assert server_time["offset_source"] == "auto_unverified"
    assert server_time["suggested_offset_hours"] == 3.0
    assert server_time["last_tick_symbol"] == "EURUSD"
    assert status["platform"]
    await broker.close()

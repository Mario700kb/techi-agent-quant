"""Phase 2.5: the trade server's UTC offset (configured, auto-detected, checked on every tick)."""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn

import maq_brokers.mt5 as mt5_module
import maq_mt5_gateway.clock as gateway_clock
from maq_api.services.freshness import Freshness, classify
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

    async def test_timed_out_detection_uses_the_verified_servers_rule(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime(2027, 3, 15, 12, tzinfo=UTC)
        clock = ServerClock(configured_offset_hours=2.0, utc_clock=ManualClock(now))
        broker = Mt5Broker(SimulatedTerminal(), server_time_offset=timedelta(hours=2))

        async def unresponsive(*args: Any) -> tuple[float | None, str]:
            await asyncio.Event().wait()
            raise AssertionError("the probe should be cancelled")

        monkeypatch.setattr(cli, "detect_offset", unresponsive)
        monkeypatch.setattr(cli, "CLOCK_DETECTION_TIMEOUT", 0)
        try:
            await cli.calibrate_clock(
                broker,
                clock,
                trigger="admin_login",
                auto=True,
                server="ICMarketsSC-Demo",
            )
            assert broker.server_time_offset == timedelta(hours=3)
            assert clock.source == "server_rule" and "in time" in (clock.detail or "")
        finally:
            await broker.close()

    @pytest.mark.parametrize("offset_mode", ["auto", "2"])
    def test_running_gateway_follows_transitions_only_in_auto_mode(
        self,
        offset_mode: str,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        before = datetime(2027, 3, 12, 12, tzinfo=UTC)
        utc_clock = ManualClock(before)
        terminal = SimulatedTerminal(now=before + timedelta(hours=2))
        assert terminal.account is not None
        terminal.account["server"] = "ICMarketsSC-Demo"
        for symbol in ("EURUSD", "GBPUSD"):
            terminal.add_symbol(symbol)

        def make_broker(**options: Any) -> Mt5Broker:
            return Mt5Broker(terminal, clock=utc_clock, **options)

        def make_clock(**options: Any) -> ServerClock:
            return ServerClock(utc_clock=utc_clock, **options)

        async def exercise_gateway(server: uvicorn.Server) -> None:
            transport = httpx.ASGITransport(app=server.config.app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://gw",
                headers={"Authorization": f"Bearer {TOKEN}"},
            ) as client:
                for now, server_offset, detections in (
                    (before, 2, 1),
                    (datetime(2027, 3, 15, 12, tzinfo=UTC), 3, 2),
                    (datetime(2027, 3, 29, 12, tzinfo=UTC), 3, 2),
                    (datetime(2027, 11, 8, 12, tzinfo=UTC), 2, 3),
                ):
                    utc_clock.set(now)
                    terminal.now = now + timedelta(hours=server_offset)
                    tick = await client.get("/ticks/EURUSD")
                    assert tick.status_code == 200
                    quoted = datetime.fromisoformat(tick.json()["time"])
                    verdict = classify("EURUSD", quoted, now=now, threshold_seconds=120)
                    status = (await client.get("/status")).json()["server_time"]
                    if offset_mode == "auto":
                        assert quoted == now and verdict.state is Freshness.FRESH
                        assert status["configured_offset_hours"] == server_offset
                        assert status["detections"] == detections
                        assert status["detection_trigger"] == (
                            "startup" if detections == 1 else "dst_transition"
                        )
                    else:
                        assert quoted == now + timedelta(hours=server_offset - 2)
                        assert status["configured_offset_hours"] == 2
                        assert status["offset_source"] == "manual"

        token_file = tmp_path / "gateway-test-token"
        token_file.write_text(TOKEN, encoding="utf-8")
        monkeypatch.delenv(cli.TOKEN_ENV, raising=False)
        monkeypatch.setenv(f"{cli.TOKEN_ENV}_FILE", str(token_file))
        monkeypatch.setattr(mt5_module, "Mt5Broker", make_broker)
        monkeypatch.setattr(gateway_clock, "ServerClock", make_clock)
        monkeypatch.setattr(uvicorn.Server, "serve", exercise_gateway)
        assert cli.main(["--server-offset-hours", offset_mode, "--require-secret-files"]) == 0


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

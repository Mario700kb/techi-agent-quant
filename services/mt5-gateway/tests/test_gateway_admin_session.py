"""ADR-0018 §5: POST /admin/session switches the terminal to a DEMO account, nothing else.

v03.4.8: the DEMO server allowlist is checked before ``mt5.login`` (F-04), one switch runs at a
time and data is refused while the account is not verified (F-01), and every failed login is
undone or ends in a fail-closed ``degraded`` session (F-03). Synthetic accounts and passwords only.
"""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from maq_brokers.mt5 import Mt5Broker
from maq_core.clock import ManualClock
from maq_mt5_gateway import cli
from maq_mt5_gateway.app import create_app
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

T0 = datetime(2026, 11, 18, 12, tzinfo=UTC)
TOKEN = "g" * 32
ADMIN = "a" * 32
PASSWORD = "synthetic-demo-pass"
READ = {"Authorization": f"Bearer {TOKEN}"}
#: "Lying-Demo" is allowlisted but its account reports REAL: the post-login check must still hold.
SERVERS = frozenset({"Old-Demo", "New-Demo", "Lying-Demo"})
BOOT = (11111111, "old-pass", "Old-Demo")


def terminal() -> SimulatedTerminal:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("EURUSD", bid=1.1, ask=1.1001)
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 11111111,
                   "server": "Old-Demo"}  # fmt: skip
    sim.add_account(11111111, "old-pass", "Old-Demo")
    sim.add_account(22222222, PASSWORD, "New-Demo")
    sim.add_account(33333333, PASSWORD, "Real-Server", trade_mode=c.ACCOUNT_TRADE_MODE_REAL)
    sim.add_account(44444444, PASSWORD, "Lying-Demo", trade_mode=c.ACCOUNT_TRADE_MODE_REAL)
    return sim


async def make(
    sim: SimulatedTerminal, **kwargs: Any
) -> tuple[httpx.AsyncClient, Mt5Broker, list[int]]:
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    fatal: list[int] = []
    kwargs.setdefault("demo_servers", SERVERS)
    app = create_app(broker, token=TOKEN, admin_token=ADMIN, on_fatal=fatal.append, **kwargs)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw")
    return client, broker, fatal


def admin(login: int, server: str, password: str = PASSWORD) -> dict[str, Any]:
    return {"json": {"login": login, "password": password, "server": server},
            "headers": {"Authorization": f"Bearer {ADMIN}"}}  # fmt: skip


async def session_state(client: httpx.AsyncClient) -> str:
    return str((await client.get("/status", headers=READ)).json()["session"]["state"])


async def test_switches_to_a_demo_account_with_the_admin_token_only() -> None:
    sim = terminal()
    client, broker, fatal = await make(sim)
    refused = await client.post("/admin/session", json=admin(22222222, "New-Demo")["json"],
                                headers=READ)  # fmt: skip
    assert refused.status_code == 401 and sim.login_calls == []  # the read token is not enough
    ok = await client.post("/admin/session", **admin(22222222, "New-Demo"))
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"account_kind": "demo", "server": "New-Demo", "login_masked": "*****222",
                         "currency": "USD"}  # fmt: skip
    assert PASSWORD not in ok.text and "22222222" not in ok.text
    status = (await client.get("/status", headers=READ)).json()
    assert status["login_masked"] == "*****222" and status["admin_session"] is True
    assert status["session"]["state"] == "idle"
    assert status["demo_servers"] == sorted(SERVERS)
    assert fatal == []
    await client.aclose()
    await broker.close()


async def test_a_wrong_password_is_reported_without_echo() -> None:
    sim = terminal()
    client, broker, _ = await make(sim)
    failed = await client.post("/admin/session", **admin(22222222, "New-Demo", "wrong-pass"))
    assert failed.status_code == 502 and failed.json()["error"] == "login_failed"
    assert "wrong-pass" not in failed.text
    await client.aclose()
    await broker.close()


async def test_a_real_account_is_undone_and_the_previous_demo_restored() -> None:
    sim = terminal()
    client, broker, fatal = await make(sim, bootstrap_account=BOOT)
    refused = await client.post("/admin/session", **admin(44444444, "Lying-Demo"))
    assert refused.status_code == 423
    assert refused.json() == {"error": "account_not_demo", "account_kind": "real",
                              "restored_previous": True}  # fmt: skip
    assert sim.account is not None and sim.account["login"] == 11111111  # back on the DEMO account
    assert fatal == [] and await session_state(client) == "idle"
    await client.aclose()
    await broker.close()


async def test_a_real_account_without_a_previous_demo_stops_the_gateway() -> None:
    sim = terminal()
    client, broker, fatal = await make(sim)  # no bootstrap account to return to
    sim.accounts[11111111]["password"] = "unknown-to-the-gateway"
    refused = await client.post("/admin/session", **admin(44444444, "Lying-Demo"))
    assert refused.status_code == 423 and refused.json()["restored_previous"] is False
    assert fatal == [3]  # exit 3: the supervisor writes the non-DEMO sentinel
    data = await client.get("/account", headers=READ)
    assert data.status_code == 423  # and no data is served for it meanwhile
    assert data.json()["error"] == "account_degraded"
    await client.aclose()
    await broker.close()


async def test_the_route_does_not_exist_without_an_admin_token() -> None:
    sim = terminal()
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    app = create_app(broker, token=TOKEN)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://gw"
    ) as client:
        assert (
            await client.post("/admin/session", **admin(22222222, "New-Demo"))
        ).status_code == 404
    await broker.close()


@pytest.mark.parametrize("admin_token", ["short", TOKEN])
def test_the_admin_token_must_be_long_and_separate(admin_token: str) -> None:
    sim = terminal()
    with pytest.raises(ValueError, match="admin token"):
        create_app(Mt5Broker(sim, clock=ManualClock(T0)), token=TOKEN, admin_token=admin_token)


def test_cli_refuses_an_admin_token_equal_to_the_read_token(monkeypatch: pytest.MonkeyPatch,
                                                            capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setenv("MAQ_GATEWAY_TOKEN", TOKEN)
    monkeypatch.setenv("MAQ_GATEWAY_ADMIN_TOKEN", TOKEN)
    assert cli.main([]) == 2
    assert "must be at least 16 characters and differ" in capsys.readouterr().err


# --------------------------------------------------------------------------- F-04 allowlist
class TestServerAllowlist:
    async def test_a_server_off_the_allowlist_never_reaches_the_terminal(self) -> None:
        sim = terminal()
        client, broker, fatal = await make(sim, bootstrap_account=BOOT)
        refused = await client.post("/admin/session", **admin(33333333, "Real-Server"))
        assert refused.status_code == 403 and refused.json()["error"] == "server_not_allowed"
        assert sim.login_calls == []  # mt5.login was never called: the password stayed here
        assert PASSWORD not in refused.text and "33333333" not in refused.text
        assert sim.account is not None and sim.account["login"] == 11111111
        assert fatal == [] and await session_state(client) == "idle"
        await client.aclose()
        await broker.close()

    @pytest.mark.parametrize("server", ["new-demo", "New-Demo ", "New-Demo-Live", "X-Demo"])
    async def test_the_match_is_exact_never_a_suffix_or_case_rule(self, server: str) -> None:
        sim = terminal()
        client, broker, _ = await make(sim)
        refused = await client.post("/admin/session", **admin(22222222, server))
        assert refused.status_code in (403, 422)  # 422: the request model's own pattern
        assert sim.login_calls == []
        await client.aclose()
        await broker.close()

    async def test_the_default_allowlist_is_the_two_demo_servers(self) -> None:
        sim = terminal()
        broker = Mt5Broker(sim, clock=ManualClock(T0))
        await broker.connect()
        app = create_app(broker, token=TOKEN, admin_token=ADMIN)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://gw") as client:  # fmt: skip
            status = (await client.get("/status", headers=READ)).json()
            assert status["demo_servers"] == ["ICMarketsSC-Demo", "MetaQuotes-Demo"]
            refused = await client.post("/admin/session", **admin(22222222, "New-Demo"))
            assert refused.status_code == 403 and sim.login_calls == []
        await broker.close()

    def test_cli_refuses_a_bootstrap_login_off_the_allowlist_before_connecting(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        connects: list[str] = []
        monkeypatch.setattr(Mt5Broker, "connect", lambda self: connects.append("x"))
        monkeypatch.setenv("MAQ_GATEWAY_TOKEN", TOKEN)
        monkeypatch.setenv("MAQ_MT5_PASSWORD", PASSWORD)
        assert cli.main(["--login", "33333333", "--server", "ICMarketsSC-MT5-3"]) == 2
        assert "DEMO server on the allowlist" in capsys.readouterr().err
        assert cli.main(["--login", "33333333"]) == 2  # no server: the terminal would choose
        assert connects == []

    @pytest.mark.parametrize("value", ["", " , ", "Bad*Name"])
    def test_cli_refuses_an_unusable_allowlist(self, value: str, monkeypatch: pytest.MonkeyPatch,
                                               capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
        monkeypatch.setenv("MAQ_GATEWAY_TOKEN", TOKEN)
        assert cli.main(["--demo-servers", value]) == 2
        assert "MAQ_MT5_DEMO_SERVERS" in capsys.readouterr().err


# --------------------------------------------------------------------------- F-03 recovery
class TestFailedLoginRecovery:
    async def test_unreadable_login_confirmation_recalibrates_only_the_restored_account(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        sim = terminal()
        original_account_info = sim.account_info
        target_reads = 0
        detections: list[tuple[str, str | None]] = []

        def account_info() -> Any:
            nonlocal target_reads
            info = original_account_info()
            if info is not None and info.login == 22222222:
                target_reads += 1
                if target_reads == 2:  # the route's verification, after login's account read
                    return None
            return info

        async def recalibrate(trigger: str, server: str | None) -> None:
            detections.append((trigger, server))

        monkeypatch.setattr(sim, "account_info", account_info)
        client, broker, fatal = await make(sim, bootstrap_account=BOOT, recalibrate=recalibrate)
        try:
            response = await client.post("/admin/session", **admin(22222222, "New-Demo"))
            assert response.status_code == 502 and response.json()["restored_previous"] is True
            assert fatal == [] and await session_state(client) == "idle"
            assert detections == [("admin_restore", "Old-Demo")]
        finally:
            await client.aclose()
            await broker.close()

    async def test_a_failed_login_that_disconnected_the_terminal_restores_last_good(self) -> None:
        sim = terminal()
        sim.login_failure_disconnects = True  # like MT5: the old account is logged out first
        client, broker, fatal = await make(sim, bootstrap_account=BOOT)
        failed = await client.post("/admin/session", **admin(22222222, "New-Demo", "wrong-pass"))
        assert failed.status_code == 502
        assert failed.json()["restored_previous"] is True
        assert failed.json()["session_state"] == "idle"
        assert sim.account is not None and sim.account["login"] == 11111111  # verified restore
        assert sim.login_calls == [(22222222, "New-Demo"), (11111111, "Old-Demo")]
        assert (await client.get("/account", headers=READ)).status_code == 200
        assert fatal == []
        await client.aclose()
        await broker.close()

    async def test_a_failed_login_that_left_the_account_in_place_needs_no_second_login(
        self,
    ) -> None:
        sim = terminal()  # an unknown server: the terminal never left the old account
        client, broker, _ = await make(sim, bootstrap_account=BOOT)
        failed = await client.post("/admin/session", **admin(22222222, "New-Demo", "wrong-pass"))
        assert failed.status_code == 502 and failed.json()["restored_previous"] is True
        assert sim.login_calls == [(22222222, "New-Demo")]  # verified in place
        assert await session_state(client) == "idle"
        await client.aclose()
        await broker.close()

    async def test_without_last_good_the_account_before_the_switch_counts(self) -> None:
        sim = terminal()  # no bootstrap: the terminal's own DEMO login is the previous account
        client, broker, _ = await make(sim)
        failed = await client.post("/admin/session", **admin(22222222, "New-Demo", "wrong-pass"))
        assert failed.status_code == 502 and failed.json()["restored_previous"] is True
        assert await session_state(client) == "idle"
        await client.aclose()
        await broker.close()

    async def test_a_failed_restore_degrades_and_refuses_data_until_a_verified_login(
        self,
    ) -> None:
        sim = terminal()
        sim.login_failure_disconnects = True
        client, broker, fatal = await make(sim, bootstrap_account=BOOT)
        sim.accounts[11111111]["password"] = "changed-at-the-broker"  # the restore fails too
        failed = await client.post("/admin/session", **admin(22222222, "New-Demo", "wrong-pass"))
        assert failed.status_code == 502
        assert failed.json()["restored_previous"] is False
        assert failed.json()["session_state"] == "degraded"
        assert fatal == []  # no account at all is not a non-DEMO account: degraded, no exit
        for path in ("/account", "/positions", "/ticks/EURUSD", "/events"):
            refused = await client.get(path, headers=READ)
            assert refused.status_code == 423, path
            assert refused.json()["error"] == "account_degraded"
        status = (await client.get("/status", headers=READ)).json()
        assert status["session"]["state"] == "degraded" and status["account_connected"] is False
        # only a verified DEMO login through the admin route clears it
        ok = await client.post("/admin/session", **admin(22222222, "New-Demo"))
        assert ok.status_code == 200
        assert await session_state(client) == "idle"
        assert (await client.get("/account", headers=READ)).status_code == 200
        await client.aclose()
        await broker.close()

    async def test_a_login_that_lands_on_another_account_is_undone(self) -> None:
        sim = terminal()
        client, broker, _ = await make(sim, bootstrap_account=BOOT)
        real_login = sim.login

        def half_switch(login: int, password: str = "", server: str = "",
                        timeout: int = 60_000) -> bool:  # fmt: skip
            if login == 22222222:  # "succeeds" but the terminal reports another account
                sim.login_calls.append((login, server))
                sim.account = {**sim.account, "login": 55555555, "server": "New-Demo"}  # type: ignore[dict-item]
                return True
            return real_login(login, password, server, timeout)

        sim.login = half_switch  # type: ignore[method-assign]
        failed = await client.post("/admin/session", **admin(22222222, "New-Demo"))
        assert failed.status_code == 502 and failed.json()["restored_previous"] is True
        assert "does not report the requested account" in failed.json()["detail"]
        assert sim.account is not None and sim.account["login"] == 11111111
        await client.aclose()
        await broker.close()

    async def test_a_failed_login_that_leaves_a_real_account_stops_the_gateway(self) -> None:
        sim = terminal()
        client, broker, fatal = await make(sim)  # nothing to restore

        def half_real(login: int, password: str = "", server: str = "",
                      timeout: int = 60_000) -> bool:  # fmt: skip
            sim.login_calls.append((login, server))
            sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_REAL}  # type: ignore[dict-item]
            sim.error = (-10005, "IPC timeout")
            return False

        sim.login = half_real  # type: ignore[method-assign]
        failed = await client.post("/admin/session", **admin(22222222, "New-Demo"))
        assert failed.status_code == 502 and failed.json()["restored_previous"] is False
        assert fatal == [3]
        assert (await client.get("/account", headers=READ)).status_code == 423
        await client.aclose()
        await broker.close()


# --------------------------------------------------------------------------- F-01 concurrency
class TestOneSwitchAtATime:
    async def test_a_second_switch_is_refused_and_data_waits_for_the_first(self) -> None:
        sim = terminal()
        client, broker, _ = await make(sim, bootstrap_account=BOOT)
        entered, release = threading.Event(), threading.Event()
        real_login = sim.login

        def slow_login(*args: Any, **kwargs: Any) -> bool:
            entered.set()
            release.wait(5)
            return real_login(*args, **kwargs)

        sim.login = slow_login  # type: ignore[method-assign]
        first = asyncio.create_task(client.post("/admin/session", **admin(22222222, "New-Demo")))
        await asyncio.to_thread(entered.wait, 5)
        second = await client.post("/admin/session", **admin(11111111, "Old-Demo", "old-pass"))
        assert second.status_code == 409 and second.json()["error"] == "session_busy"
        assert second.json()["session_state"] == "switching"
        data = await client.get("/positions", headers=READ)
        assert data.status_code == 423 and data.json()["error"] == "account_switching"
        status = (await client.get("/status", headers=READ)).json()  # answers, account unread
        assert status["session"]["state"] == "switching" and status["account_connected"] is False
        release.set()
        assert (await first).status_code == 200
        assert sim.account is not None and sim.account["login"] == 22222222  # not undone
        assert len([call for call in sim.login_calls if call[0] == 11111111]) == 0
        assert (await client.get("/positions", headers=READ)).status_code == 200
        await client.aclose()
        await broker.close()

    async def test_a_read_that_overlaps_the_start_of_a_switch_is_not_served(self) -> None:
        sim = terminal()
        client, broker, _ = await make(sim, bootstrap_account=BOOT)
        entered, release = threading.Event(), threading.Event()
        real_positions = sim.positions_get

        def slow_positions(**filters: Any) -> Any:
            entered.set()
            release.wait(5)
            return real_positions(**filters)

        sim.positions_get = slow_positions  # type: ignore[method-assign]
        read = asyncio.create_task(client.get("/positions", headers=READ))
        await asyncio.to_thread(entered.wait, 5)
        switch = asyncio.create_task(client.post("/admin/session", **admin(22222222, "New-Demo")))
        for _ in range(50):  # until the switch has started (the session state moved)
            if (await session_state(client)) == "switching":
                break
            await asyncio.sleep(0.01)
        release.set()
        overlapped = await read
        assert overlapped.status_code == 423  # its data may belong to either account
        assert (await switch).status_code == 200
        await client.aclose()
        await broker.close()

    async def test_writes_are_refused_while_the_account_is_unverified(
        self, unlocked_boundary: None
    ) -> None:
        sim = terminal()
        sim.login_failure_disconnects = True
        client, broker, _ = await make(sim, bootstrap_account=BOOT)
        sim.accounts[11111111]["password"] = "changed-at-the-broker"
        await client.post("/admin/session", **admin(22222222, "New-Demo", "wrong-pass"))
        order = {"client_order_id": "t-1", "symbol": "EURUSD", "side": "BUY", "volume": 0.1,
                 "sl": 1.0, "origin": "strategy"}  # fmt: skip
        refused = await client.post("/orders", json=order, headers=READ)
        assert refused.status_code == 423 and refused.json()["error"] == "account_degraded"
        assert sim.sent_requests == []
        await client.aclose()
        await broker.close()


async def test_an_unexpected_error_mid_switch_never_leaves_the_session_switching() -> None:
    sim = terminal()
    client, broker, _ = await make(sim, bootstrap_account=BOOT)

    def crash(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("terminal IPC crashed")

    sim.login = crash  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await client.post("/admin/session", **admin(22222222, "New-Demo"))
    assert await session_state(client) == "degraded"
    assert (await client.get("/account", headers=READ)).status_code == 423
    await client.aclose()
    await broker.close()

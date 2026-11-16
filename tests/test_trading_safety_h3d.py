"""R5-H3-D trading safety: mode locks, allowlists, fresh account checks, unknown outcomes.

Everything here runs against synthetic brokers (``PaperBroker``, the simulated MT5
trade server, in-process fakes). No test reaches a real terminal or broker.

Two kinds of tests:

* **As shipped** (no fixture): the code constants stay locked and every broker
  write is refused. These prove the defaults.
* **Behind the locks** (``unlocked_boundary``): the three constants are lifted
  *in the test only* while every other rule keeps running. These prove the defences
  that will still stand when a lock is lifted one day: DEMO only, allowlists, AI
  refused, fresh account reads, the kill switch, unknown-outcome handling.
"""

from __future__ import annotations

import ast
import json
import logging
import subprocess
import sys
import textwrap
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from maq_brokers import BrokerConnectionError, PaperBroker
from maq_brokers.mt5 import Mt5Broker
from maq_core import safety
from maq_core.clock import ManualClock
from maq_core.domain import OrderRequest, OrderResult, OrderStatus, Position, Side
from maq_core.safety import (
    BrokerWriteRefused,
    ExecutionPolicy,
    RefusalCode,
    Venue,
    WriteAction,
    WriteOrigin,
    WriteRequest,
    evaluate_write,
)
from maq_engine import EventStore, OrderLimits, OrderManager
from maq_engine.events import ExecutionRefused
from maq_mt5_gateway.app import GatewayKillSwitch, create_app
from maq_risk import RiskKernel, RiskLimits
from maq_risk.kill_switch import KillSwitch
from maq_risk.testing import ASK, BID, EURUSD, T0, make_account, make_context, make_proposal
from tests.factories import TEST_DEMO_LOGIN, TEST_DEMO_SERVER
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

REPO_ROOT = Path(__file__).resolve().parents[1]
TOKEN = "t" * 32


def codes(refused: BrokerWriteRefused) -> set[str]:
    return set(refused.codes)


def order(key: str = "maq-h3d-1", **extra: Any) -> OrderRequest:
    data: dict[str, Any] = {
        "client_order_id": key,
        "symbol": "EURUSD",
        "side": "BUY",
        "volume": 0.1,
        "sl": 1.0900,
        "origin": "operator_ticket",
    }
    return OrderRequest.model_validate(data | extra)


def request(**overrides: Any) -> WriteRequest:
    base: dict[str, Any] = {
        "action": WriteAction.SUBMIT,
        "venue": Venue.BROKER,
        "source": "test.h3d",
        "symbol": "EURUSD",
        "account_kind": "demo",
        "stop_loss": 1.09,
        "volume": 0.1,
        "origin": WriteOrigin.OPERATOR_TICKET,
        "account_server": TEST_DEMO_SERVER,
        "account_login": TEST_DEMO_LOGIN,
    }
    return WriteRequest(**(base | overrides))


# =============================================================================
# 1. The shipped state: every lock on, nothing configured
# =============================================================================
class TestShippedState:
    def test_all_trading_modes_are_off_in_code(self) -> None:
        assert safety.BROKER_WRITES_LOCKED is True
        assert safety.MANUAL_DEMO_WRITES_ENABLED is False
        assert safety.AUTO_DEMO_WRITES_ENABLED is False
        assert safety.execution_policy() is None
        assert not safety.broker_writes_permitted()
        for origin in WriteOrigin:
            assert not safety.mode_enabled(origin), origin

    def test_describe_reports_modes_and_ai(self) -> None:
        info = safety.describe()
        assert info["manual_demo_writes_enabled"] is False
        assert info["auto_demo_writes_enabled"] is False
        assert info["ai_direct_execution"] == "denied"
        assert info["execution_policy_configured"] is False

    @pytest.mark.parametrize("origin", list(WriteOrigin))
    def test_every_origin_is_refused_as_shipped(self, origin: WriteOrigin) -> None:
        decision = evaluate_write(request(origin=origin))
        assert not decision.allowed
        assert RefusalCode.PHASE_LOCK in {r.code for r in decision.refusals}

    def test_lifting_only_the_master_lock_still_refuses(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # One constant is never enough: the mode lock and the missing policy remain.
        monkeypatch.setattr(safety, "BROKER_WRITES_LOCKED", False)
        assert not safety.broker_writes_permitted()
        decision = evaluate_write(request())
        assert {r.code for r in decision.refusals} == {
            RefusalCode.MODE_LOCKED,
            RefusalCode.NO_EXECUTION_POLICY,
        }

    def test_an_order_states_its_origin_and_defaults_to_automated(self) -> None:
        plain = OrderRequest.model_validate(
            {"client_order_id": "k", "symbol": "EURUSD", "side": "BUY", "volume": 0.1}
        )
        assert plain.origin is WriteOrigin.STRATEGY
        with pytest.raises(ValueError, match="relayed"):
            order(origin="relayed")


# =============================================================================
# 2. The boundary behind the locks
# =============================================================================
class TestBoundaryBehindTheLocks:
    def test_an_allowlisted_demo_operator_ticket_passes(self, unlocked_boundary: object) -> None:
        assert evaluate_write(request()).allowed

    @pytest.mark.parametrize("venue", [Venue.BROKER, Venue.PAPER])
    def test_ai_origin_is_refused_even_with_every_lock_lifted(
        self, unlocked_boundary: object, venue: Venue
    ) -> None:
        decision = evaluate_write(request(origin=WriteOrigin.AI, venue=venue))
        assert not decision.allowed
        assert [r.code for r in decision.refusals] == [RefusalCode.ORIGIN_AI]

    def test_manual_and_automated_modes_are_separate(
        self, unlocked_boundary: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(safety, "AUTO_DEMO_WRITES_ENABLED", False)
        assert evaluate_write(request(origin=WriteOrigin.OPERATOR_TICKET)).allowed
        strategy = evaluate_write(request(origin=WriteOrigin.STRATEGY))
        assert [r.code for r in strategy.refusals] == [RefusalCode.MODE_LOCKED]
        monkeypatch.setattr(safety, "AUTO_DEMO_WRITES_ENABLED", True)
        monkeypatch.setattr(safety, "MANUAL_DEMO_WRITES_ENABLED", False)
        ticket = evaluate_write(request(origin=WriteOrigin.OPERATOR_TICKET))
        assert [r.code for r in ticket.refusals] == [RefusalCode.MODE_LOCKED]
        assert evaluate_write(request(origin=WriteOrigin.STRATEGY)).allowed

    def test_relayed_writes_need_some_enabled_mode(
        self, unlocked_boundary: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        relayed = request(action=WriteAction.CLOSE, origin=WriteOrigin.RELAYED)
        assert evaluate_write(relayed).allowed
        monkeypatch.setattr(safety, "MANUAL_DEMO_WRITES_ENABLED", False)
        monkeypatch.setattr(safety, "AUTO_DEMO_WRITES_ENABLED", False)
        assert [r.code for r in evaluate_write(relayed).refusals] == [RefusalCode.MODE_LOCKED]

    @pytest.mark.parametrize(
        ("server", "login"),
        [
            (TEST_DEMO_SERVER, "99999999"),  # another login on the same server
            ("Other-Demo", TEST_DEMO_LOGIN),  # the same login on another server
            (TEST_DEMO_SERVER, None),
            (None, TEST_DEMO_LOGIN),
            ("", ""),
        ],
    )
    def test_only_allowlisted_accounts(
        self, unlocked_boundary: object, server: str | None, login: str | None
    ) -> None:
        decision = evaluate_write(request(account_server=server, account_login=login))
        assert [r.code for r in decision.refusals] == [RefusalCode.ACCOUNT_NOT_ALLOWLISTED]
        if login:
            assert all(login not in r.message for r in decision.refusals)  # never echoed

    def test_server_names_match_case_insensitively(self, unlocked_boundary: object) -> None:
        assert evaluate_write(request(account_server=TEST_DEMO_SERVER.upper())).allowed

    def test_a_real_account_is_refused_even_when_allowlisted(
        self, unlocked_boundary: object
    ) -> None:
        decision = evaluate_write(request(account_kind="real"))
        assert [r.code for r in decision.refusals] == [RefusalCode.ACCOUNT_REAL]

    @pytest.mark.parametrize("symbol", ["XAUUSD", "eurusd", "EURUSD.pro"])
    def test_only_allowlisted_symbols_can_be_opened(
        self, unlocked_boundary: object, symbol: str
    ) -> None:
        decision = evaluate_write(request(symbol=symbol))
        assert [r.code for r in decision.refusals] == [RefusalCode.SYMBOL_NOT_ALLOWLISTED]
        # Closing a position on any symbol reduces risk: the symbol list does not block it.
        close = request(action=WriteAction.CLOSE, symbol=symbol, origin=WriteOrigin.RELAYED)
        assert evaluate_write(close).allowed

    @pytest.mark.parametrize(
        ("volume", "code"),
        [
            (1.01, RefusalCode.VOLUME_LIMIT),
            (50.0, RefusalCode.VOLUME_LIMIT),
            (0.0, RefusalCode.INVALID_VOLUME),
            (-0.1, RefusalCode.INVALID_VOLUME),
            (float("nan"), RefusalCode.INVALID_VOLUME),
            (float("inf"), RefusalCode.INVALID_VOLUME),
        ],
    )
    def test_volume_limits(
        self, unlocked_boundary: object, volume: float, code: RefusalCode
    ) -> None:
        decision = evaluate_write(request(volume=volume))
        assert [r.code for r in decision.refusals] == [code]
        assert evaluate_write(request(volume=1.0)).allowed  # exactly the maximum

    @pytest.mark.parametrize("stop_loss", [None, 0.0, -1.0, float("nan")])
    def test_a_modify_can_never_remove_the_stop(
        self, unlocked_boundary: object, stop_loss: float | None
    ) -> None:
        modify = request(action=WriteAction.MODIFY, stop_loss=stop_loss,
                         origin=WriteOrigin.RELAYED)  # fmt: skip
        assert [r.code for r in evaluate_write(modify).refusals] == [RefusalCode.MISSING_STOP_LOSS]

    def test_without_a_policy_nothing_is_written(self, unlocked_boundary: object) -> None:
        restore = safety.set_execution_policy(None)
        try:
            decision = evaluate_write(request())
        finally:
            restore()
        assert [r.code for r in decision.refusals] == [RefusalCode.NO_EXECUTION_POLICY]


class TestExecutionPolicy:
    def test_from_mapping(self) -> None:
        policy = ExecutionPolicy.from_mapping(
            {"demo_accounts": [{"server": "S", "login": 123}], "symbols": ["EURUSD"],
             "max_volume_per_order": 0.5}
        )  # fmt: skip
        assert policy.allows_account("s", "123") and not policy.allows_account("S", "124")

    @pytest.mark.parametrize(
        "data",
        [
            {"demo_accounts": [], "symbols": ["EURUSD"], "max_volume_per_order": 1},
            {"demo_accounts": [{"server": "S", "login": "1"}], "symbols": [],
             "max_volume_per_order": 1},
            {"demo_accounts": [{"server": "S", "login": "1"}], "symbols": ["EURUSD"],
             "max_volume_per_order": 0},
            {"demo_accounts": [{"server": "S", "login": "1"}], "symbols": ["EURUSD"],
             "max_volume_per_order": True},
            {"demo_accounts": [{"server": "S", "login": "1"}], "symbols": ["EURUSD"],
             "max_volume_per_order": 1, "live": True},
            {"demo_accounts": [{"server": "S"}], "symbols": ["EURUSD"],
             "max_volume_per_order": 1},
            {"demo_accounts": [{"server": " ", "login": "1"}], "symbols": ["EURUSD"],
             "max_volume_per_order": 1},
            {"demo_accounts": "S:1", "symbols": ["EURUSD"], "max_volume_per_order": 1},
        ],
    )  # fmt: skip
    def test_bad_policies_are_refused(self, data: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            ExecutionPolicy.from_mapping(data)


# =============================================================================
# 3. The MT5 adapter: a fresh account read before every order_send
# =============================================================================
@pytest.fixture
async def terminal_broker() -> AsyncIterator[tuple[Mt5Broker, SimulatedTerminal]]:
    terminal = SimulatedTerminal(now=T0)
    terminal.account.update(server=TEST_DEMO_SERVER, login=int(TEST_DEMO_LOGIN))
    terminal.add_symbol("EURUSD", bid=BID, ask=ASK)
    terminal.set_rates("EURUSD", [1.1 + i * 0.0001 for i in range(30)])
    broker = Mt5Broker(terminal, clock=ManualClock(T0))
    await broker.connect()
    yield broker, terminal
    await broker.close()


class TestAdapter:
    async def test_an_allowlisted_demo_order_goes_through_behind_the_locks(
        self, unlocked_boundary: object, terminal_broker: tuple[Mt5Broker, SimulatedTerminal]
    ) -> None:
        broker, terminal = terminal_broker
        result = await broker.submit(order())
        assert result.status is OrderStatus.FILLED
        assert len(terminal.sent_requests) == 1

    @pytest.mark.parametrize(
        ("change", "code"),
        [
            ({"trade_mode": c.ACCOUNT_TRADE_MODE_REAL}, "account_real"),
            ({"trade_mode": c.ACCOUNT_TRADE_MODE_CONTEST}, "account_contest"),
            ({"login": 99999999}, "account_not_allowlisted"),
            ({"server": "Other-Demo"}, "account_not_allowlisted"),
        ],
    )
    async def test_a_stale_account_cache_never_authorizes_a_write(
        self,
        unlocked_boundary: object,
        terminal_broker: tuple[Mt5Broker, SimulatedTerminal],
        change: dict[str, Any],
        code: str,
    ) -> None:
        broker, terminal = terminal_broker
        opened = await broker.submit(order())  # a position opened while all was well
        assert opened.position_id is not None and len(terminal.sent_requests) == 1
        assert (await broker.account()).kind.value == "demo"  # the cached read says DEMO
        terminal.account.update(change)  # the terminal switched since that read
        with pytest.raises(BrokerWriteRefused) as raised:
            await broker.submit(order("maq-h3d-2", side="SELL", sl=1.1100))
        assert code in codes(raised.value)
        with pytest.raises(BrokerWriteRefused):
            await broker.modify_position(opened.position_id, sl=1.0950, tp=None)
        with pytest.raises(BrokerWriteRefused):
            await broker.close_position(opened.position_id, client_order_id="maq-h3d-c")
        assert len(terminal.sent_requests) == 1  # nothing after the switch

    async def test_an_account_read_failure_at_write_time_sends_nothing(
        self, unlocked_boundary: object, terminal_broker: tuple[Mt5Broker, SimulatedTerminal]
    ) -> None:
        broker, terminal = terminal_broker
        await broker.account()
        terminal.account = None  # the terminal lost its account (disconnect)
        with pytest.raises(BrokerConnectionError):
            await broker.submit(order())
        assert terminal.sent_requests == []

    async def test_the_adapter_refuses_ai_origin_and_stopless_modifies(
        self, unlocked_boundary: object, terminal_broker: tuple[Mt5Broker, SimulatedTerminal]
    ) -> None:
        broker, terminal = terminal_broker
        with pytest.raises(BrokerWriteRefused) as raised:
            await broker.submit(order(origin="ai"))
        assert "origin_ai" in codes(raised.value)  # refused before any terminal read
        assert terminal.sent_requests == []
        opened = await broker.submit(order())
        assert opened.position_id is not None
        with pytest.raises(BrokerWriteRefused) as raised:
            await broker.modify_position(opened.position_id, sl=None, tp=1.2)  # delete the stop?
        assert codes(raised.value) == {"missing_stop_loss"}
        assert len(terminal.sent_requests) == 1  # only the opening order
        [position] = await broker.positions()
        assert position.sl == pytest.approx(1.0900)  # the stop is still there

    async def test_locked_writes_do_not_even_read_the_terminal(
        self, terminal_broker: tuple[Mt5Broker, SimulatedTerminal]
    ) -> None:
        broker, terminal = terminal_broker
        calls: list[str] = []
        original = terminal.account_info

        def counting() -> Any:
            calls.append("account_info")
            return original()

        terminal.account_info = counting  # type: ignore[method-assign]
        with pytest.raises(BrokerWriteRefused):
            await broker.submit(order())
        assert calls == [] and terminal.sent_requests == []

    def test_every_order_send_is_preceded_by_a_fresh_account_check(self) -> None:
        tree = ast.parse((REPO_ROOT / "packages/maq-brokers/src/maq_brokers/mt5.py").read_text())
        functions = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)}
        for name in ("cancel", "modify_position", "_send"):
            body = ast.unparse(functions[name])
            assert "self._confirm_account(" in body, name
            assert body.index("self._confirm_account(") < body.index("'order_send'"), name


# =============================================================================
# 4. The gateway: fresh account, kill switch, audit log
# =============================================================================
@pytest.fixture
def kill_switch_file(tmp_path: Path) -> Path:
    return tmp_path / "gateway-kill-switch"


def gateway_client(broker: Mt5Broker, switch: GatewayKillSwitch | None) -> httpx.AsyncClient:
    app = create_app(broker, token=TOKEN, kill_switch=switch)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://gw",
        headers={"Authorization": f"Bearer {TOKEN}"},
    )


class TestGateway:
    async def test_writes_go_through_only_with_a_released_kill_switch(
        self,
        unlocked_boundary: object,
        terminal_broker: tuple[Mt5Broker, SimulatedTerminal],
        kill_switch_file: Path,
    ) -> None:
        broker, terminal = terminal_broker
        body = order().model_dump(mode="json")
        async with gateway_client(broker, None) as client:  # not configured: fail closed
            response = await client.post("/orders", json=body)
            assert response.status_code == 423 and response.json()["error"] == "kill_switch"
        kill_switch_file.write_text("engaged by the operator")
        async with gateway_client(broker, GatewayKillSwitch(kill_switch_file)) as client:
            response = await client.post("/orders", json=body)
            assert response.status_code == 423
            assert terminal.sent_requests == []
            kill_switch_file.unlink()  # released
            response = await client.post("/orders", json=body)
            assert response.status_code == 200 and response.json()["status"] == "FILLED"
        assert len(terminal.sent_requests) == 1

    def test_an_unreadable_kill_switch_counts_as_engaged(
        self, kill_switch_file: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def denied(self: Path, *args: Any, **kwargs: Any) -> bool:
            raise PermissionError("denied")

        monkeypatch.setattr(Path, "exists", denied)
        problem = GatewayKillSwitch(kill_switch_file).problem()
        assert problem is not None and "cannot be read" in problem

    async def test_a_switch_to_a_real_account_inside_the_cache_window_is_refused(
        self,
        unlocked_boundary: object,
        terminal_broker: tuple[Mt5Broker, SimulatedTerminal],
        kill_switch_file: Path,
    ) -> None:
        broker, terminal = terminal_broker
        async with gateway_client(broker, GatewayKillSwitch(kill_switch_file)) as client:
            assert (await client.get("/account")).status_code == 200  # cached as DEMO (30 s)
            terminal.account["trade_mode"] = c.ACCOUNT_TRADE_MODE_REAL
            response = await client.post("/orders", json=order().model_dump(mode="json"))
            assert response.status_code == 403
            assert "account_real" in response.json()["codes"]
            # the data routes noticed the switch as well (the write refreshed the cache)
            assert (await client.get("/positions")).status_code == 423
        assert terminal.sent_requests == []

    async def test_ai_origin_orders_are_refused_by_the_gateway(
        self,
        unlocked_boundary: object,
        terminal_broker: tuple[Mt5Broker, SimulatedTerminal],
        kill_switch_file: Path,
    ) -> None:
        broker, terminal = terminal_broker
        async with gateway_client(broker, GatewayKillSwitch(kill_switch_file)) as client:
            body = order(origin="ai").model_dump(mode="json")
            response = await client.post("/orders", json=body)
            assert response.status_code == 403 and "origin_ai" in response.json()["codes"]
        assert terminal.sent_requests == []

    async def test_write_attempts_are_logged_without_the_login(
        self,
        unlocked_boundary: object,
        terminal_broker: tuple[Mt5Broker, SimulatedTerminal],
        kill_switch_file: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        broker, _ = terminal_broker
        caplog.set_level(logging.INFO, logger="maq_mt5_gateway.writes")
        async with gateway_client(broker, GatewayKillSwitch(kill_switch_file)) as client:
            await client.post("/orders", json=order().model_dump(mode="json"))
            await client.post("/orders", json=order("maq-h3d-2", symbol="XAUUSD").model_dump(
                mode="json"))  # fmt: skip
        text = caplog.text
        assert "write authorized: submit maq-h3d-1 EURUSD" in text
        assert "write refused: submit maq-h3d-2 XAUUSD" in text
        assert TEST_DEMO_LOGIN not in text and TOKEN not in text

    async def test_locked_gateway_answers_403_without_reading_the_terminal(
        self, terminal_broker: tuple[Mt5Broker, SimulatedTerminal], kill_switch_file: Path
    ) -> None:
        broker, terminal = terminal_broker
        calls: list[str] = []
        original = terminal.account_info

        def counting() -> Any:
            calls.append("account_info")
            return original()

        terminal.account_info = counting  # type: ignore[method-assign]
        async with gateway_client(broker, GatewayKillSwitch(kill_switch_file)) as client:
            response = await client.post("/orders", json=order().model_dump(mode="json"))
        assert response.status_code == 403 and "phase_lock" in response.json()["codes"]
        assert calls == [] and terminal.sent_requests == []

    def test_the_cli_refuses_a_bad_policy_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from maq_mt5_gateway.cli import main

        bad = tmp_path / "policy.json"
        bad.write_text(json.dumps({"demo_accounts": [], "symbols": ["EURUSD"],
                                   "max_volume_per_order": 1}))  # fmt: skip
        monkeypatch.setenv("MAQ_GATEWAY_TOKEN", TOKEN)
        assert main(["--execution-policy", str(bad)]) == 2
        assert "bad execution policy" in capsys.readouterr().err
        assert safety.execution_policy() is None


# =============================================================================
# 5. The order manager: unknown outcomes, reconciliation, kill switch, limits
# =============================================================================
class Flaky:
    """A PaperBroker behind a broker venue whose sends and look-ups can fail."""

    def __init__(self, inner: PaperBroker) -> None:
        self.inner = inner
        self.fail_submit: str | None = None  # "before" | "after"
        self.fail_find = False
        self.hide_orders = False  # the broker "forgets" orders (history lag, comment rewrite)
        self.submit_calls = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    async def submit(self, request: OrderRequest) -> OrderResult:
        self.submit_calls += 1
        if self.fail_submit == "before":
            raise BrokerConnectionError("gateway timeout before the reply")
        result = await self.inner.submit(request)
        if self.fail_submit == "after":
            raise BrokerConnectionError("gateway timeout: the reply was lost")
        return result

    async def find_order(self, client_order_id: str) -> OrderResult | None:
        if self.fail_find:
            raise BrokerConnectionError("broker disconnected")
        if self.hide_orders:
            return None
        return await self.inner.find_order(client_order_id)


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(T0)


@pytest.fixture
def store() -> Iterator[EventStore]:
    with EventStore() as opened:
        yield opened


@pytest.fixture
def paper(clock: ManualClock) -> PaperBroker:
    broker = PaperBroker([EURUSD], clock=clock)
    broker.set_quote("EURUSD", BID, ASK)
    return broker


@pytest.fixture
def flaky(paper: PaperBroker) -> Flaky:
    return Flaky(paper)


@pytest.fixture
def kill_switch(tmp_path: Path) -> KillSwitch:
    return KillSwitch(tmp_path / "kill_switch.json")


def manager(
    broker: Any, store: EventStore, clock: ManualClock, kill_switch: KillSwitch, **kwargs: Any
) -> OrderManager:
    return OrderManager(
        broker,
        store,
        clock,
        account_kind="demo",
        account_server=TEST_DEMO_SERVER,
        account_login=TEST_DEMO_LOGIN,
        kill_switch=kill_switch.state,
        **kwargs,
    )


def refusals(store: EventStore) -> list[ExecutionRefused]:
    return [e for e in store.events() if isinstance(e, ExecutionRefused)]


class TestOrderManagerAsShipped:
    async def test_an_operator_ticket_to_a_broker_is_refused_and_logged(
        self, flaky: Flaky, store: EventStore, clock: ManualClock, kill_switch: KillSwitch
    ) -> None:
        oms = manager(flaky, store, clock, kill_switch)
        with pytest.raises(BrokerWriteRefused) as raised:
            await oms.submit(order())
        assert {"phase_lock", "mode_locked", "no_execution_policy"} <= codes(raised.value)
        assert flaky.submit_calls == 0
        assert [e.kind for e in store.events()] == ["safety.execution_refused"]


class TestUnknownOutcomes:
    async def test_a_timeout_is_never_a_rejection(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:
        oms = manager(flaky, store, clock, kill_switch)
        flaky.fail_submit = "after"  # executed at the broker, reply lost
        flaky.hide_orders = True  # and the broker's history does not show it yet
        first = await oms.submit(order())
        assert first.status is OrderStatus.SUBMITTED and "unknown" in first.message
        clock.advance(minutes=5)
        report = await oms.reconcile()
        assert report.settled == [] and report.needs_review == ["maq-h3d-1"]
        assert all(r.status is not OrderStatus.REJECTED for r in [first])

    async def test_new_orders_are_blocked_while_an_outcome_is_unknown(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:
        oms = manager(flaky, store, clock, kill_switch)
        flaky.fail_submit = "after"  # executed, reply lost
        flaky.hide_orders = True  # and the broker history lags behind
        assert (await oms.submit(order())).status is OrderStatus.SUBMITTED
        flaky.fail_submit = None
        clock.advance(seconds=30)
        with pytest.raises(BrokerWriteRefused) as raised:
            await oms.submit(order("maq-h3d-2", side="SELL", sl=1.1100))
        assert codes(raised.value) == {"unresolved_orders"}
        assert flaky.submit_calls == 1
        # reconciliation finds the fill, and only then are new orders accepted
        flaky.hide_orders = False
        report = await oms.reconcile()
        assert [r.status for r in report.settled] == [OrderStatus.FILLED]
        retried = await oms.submit(order("maq-h3d-2", side="SELL", sl=1.1100))
        assert retried.status is OrderStatus.FILLED and flaky.submit_calls == 2

    async def test_a_broker_disconnect_never_turns_into_a_decision(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:
        oms = manager(flaky, store, clock, kill_switch)
        flaky.fail_submit = "before"
        flaky.fail_find = True
        await oms.submit(order())
        clock.advance(hours=2)
        report = await oms.reconcile()
        # every look-up failed: still unknown, and not even "needs review"
        assert report.still_unknown == ["maq-h3d-1"] and report.needs_review == []
        with pytest.raises(ValueError, match="not an unresolved order"):
            await oms.resolve_not_executed("maq-h3d-1", operator="op", reason="gave up")

    async def test_operator_resolution_looks_again_and_cannot_fail_open(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        paper: PaperBroker,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:
        oms = manager(flaky, store, clock, kill_switch)
        flaky.fail_submit = "after"
        flaky.hide_orders = True
        await oms.submit(order())
        clock.advance(minutes=2)
        await oms.reconcile()
        # 1. the broker cannot answer: nothing is resolved
        flaky.fail_find = True
        with pytest.raises(BrokerConnectionError):
            await oms.resolve_not_executed("maq-h3d-1", operator="op", reason="no trace")
        flaky.fail_find = False
        # 2. not found as an order, but a position carries the key: it WAS executed
        [position] = await paper.positions()
        assert position.client_order_id == "maq-h3d-1"
        with pytest.raises(ValueError, match="open position"):
            await oms.resolve_not_executed("maq-h3d-1", operator="op", reason="no trace")
        assert [r.client_order_id for r in oms.unresolved()] == ["maq-h3d-1"]
        # 3. a late broker record wins over the operator
        flaky.hide_orders = False
        result = await oms.resolve_not_executed("maq-h3d-1", operator="op", reason="no trace")
        assert result.status is OrderStatus.FILLED
        assert oms.unresolved() == []

    @pytest.mark.parametrize(("operator", "reason"), [("", "x"), ("op", " ")])
    async def test_a_resolution_needs_an_operator_and_a_reason(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
        operator: str,
        reason: str,
    ) -> None:
        oms = manager(flaky, store, clock, kill_switch)
        flaky.fail_submit = "before"
        await oms.submit(order())
        clock.advance(minutes=2)
        await oms.reconcile()
        with pytest.raises(ValueError, match="operator and a reason"):
            await oms.resolve_not_executed("maq-h3d-1", operator=operator, reason=reason)

    async def test_unresolved_state_and_blocking_survive_a_restart(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:
        oms = manager(flaky, store, clock, kill_switch)
        flaky.fail_submit = "before"
        await oms.submit(order())
        clock.advance(minutes=2)
        await oms.reconcile()
        restarted = manager(flaky, store, clock, kill_switch)
        assert [r.client_order_id for r in restarted.unresolved()] == ["maq-h3d-1"]
        flaky.fail_submit = None
        with pytest.raises(BrokerWriteRefused) as raised:
            await restarted.submit(order("maq-h3d-2", side="SELL", sl=1.1100))
        assert "unresolved_orders" in codes(raised.value)
        assert flaky.submit_calls == 1  # the restart sent nothing again
        resolved = await restarted.resolve_not_executed("maq-h3d-1", operator="op",
                                                        reason="checked the terminal")  # fmt: skip
        assert resolved.status is OrderStatus.REJECTED
        again = manager(flaky, store, clock, kill_switch)
        assert again.unresolved() == []
        assert store.verify().ok  # the whole history is an intact hash chain


class TestGuards:
    async def test_duplicate_requests(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:
        oms = manager(flaky, store, clock, kill_switch)
        first = await oms.submit(order())
        assert await oms.submit(order()) == first  # the same key: never a second send
        assert flaky.submit_calls == 1
        with pytest.raises(BrokerWriteRefused) as raised:  # a new key, an identical ticket
            await oms.submit(order("maq-h3d-dup"))
        assert codes(raised.value) == {"duplicate_order"}
        assert refusals(store)[-1].codes == ["duplicate_order"]
        clock.advance(seconds=11)
        assert (await oms.submit(order("maq-h3d-dup"))).status is OrderStatus.FILLED

    async def test_rate_limits_count_from_the_log(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:
        limits = OrderLimits(per_minute=2, per_day=3, duplicate_window=timedelta(0))
        oms = manager(flaky, store, clock, kill_switch, limits=limits)
        await oms.submit(order("k1", volume=0.1))
        await oms.submit(order("k2", volume=0.2))
        with pytest.raises(BrokerWriteRefused) as raised:
            await oms.submit(order("k3", volume=0.3))
        assert codes(raised.value) == {"rate_limited"}
        clock.advance(minutes=1)
        restarted = manager(flaky, store, clock, kill_switch, limits=limits)  # no reset
        await restarted.submit(order("k3", volume=0.3))
        clock.advance(minutes=5)
        with pytest.raises(BrokerWriteRefused) as raised:
            await restarted.submit(order("k4", volume=0.4))  # 3 today: the daily limit
        assert codes(raised.value) == {"rate_limited"}
        assert flaky.submit_calls == 3

    async def test_the_kill_switch_stops_new_orders_but_not_closes(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        paper: PaperBroker,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:
        oms = manager(flaky, store, clock, kill_switch, magic=None)
        await oms.submit(order())
        kill_switch.engage(reason="operator stop", now=T0)
        with pytest.raises(BrokerWriteRefused) as raised:
            await oms.submit(order("maq-h3d-2", side="SELL", sl=1.1100))
        assert codes(raised.value) == {"kill_switch"}
        [position] = await paper.positions()
        closed = await oms.close_position(position, reason="kill switch")
        assert closed.status is OrderStatus.FILLED
        assert await paper.positions() == []

    async def test_an_unreadable_kill_switch_file_counts_as_engaged(
        self,
        unlocked_boundary: object,
        flaky: Flaky,
        store: EventStore,
        clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:
        kill_switch.path.write_text("{not json")
        oms = manager(flaky, store, clock, kill_switch)
        with pytest.raises(BrokerWriteRefused) as raised:
            await oms.submit(order())
        assert codes(raised.value) == {"kill_switch"}
        assert flaky.submit_calls == 0

    async def test_every_reason_is_logged_together(
        self, flaky: Flaky, store: EventStore, clock: ManualClock, kill_switch: KillSwitch
    ) -> None:
        kill_switch.engage(reason="operator stop", now=T0)
        oms = manager(flaky, store, clock, kill_switch)
        with pytest.raises(BrokerWriteRefused):
            await oms.submit(order(origin="ai"))
        [refused] = refusals(store)
        assert {"phase_lock", "origin_ai", "kill_switch"} <= set(refused.codes)
        assert store.verify().ok

    async def test_ai_orders_are_refused_even_on_paper(
        self, paper: PaperBroker, store: EventStore, clock: ManualClock, kill_switch: KillSwitch
    ) -> None:
        oms = manager(paper, store, clock, kill_switch)
        with pytest.raises(BrokerWriteRefused) as raised:
            await oms.submit(order(origin="ai"))
        assert codes(raised.value) == {"origin_ai"}
        assert await paper.positions() == []

    async def test_flatten_uses_the_kill_switch_origin(
        self, flaky: Flaky, paper: PaperBroker, store: EventStore, clock: ManualClock,
        kill_switch: KillSwitch, monkeypatch: pytest.MonkeyPatch,
    ) -> None:  # fmt: skip
        await paper.submit(order("maq-open", magic=0))
        seen: list[WriteOrigin] = []
        original = safety.evaluate_write

        def spy(write: WriteRequest) -> safety.Authorization:
            seen.append(write.origin)
            return original(write)

        monkeypatch.setattr(safety, "evaluate_write", spy)
        oms = manager(flaky, store, clock, kill_switch)
        await oms.flatten("kill switch")
        assert seen == [WriteOrigin.KILL_SWITCH]  # and refused: the locks are on
        assert len(await paper.positions()) == 1


# =============================================================================
# 6. Exposure limits in the risk kernel
# =============================================================================
def held(volume: float) -> Position:
    return Position(position_id="p1", symbol="EURUSD", side=Side.BUY, volume=volume,
                    open_price=ASK, open_time=T0)  # fmt: skip


class TestExposure:
    def test_no_limit_means_no_exposure_check(self) -> None:
        decision = RiskKernel(RiskLimits()).evaluate(make_proposal(), make_context())
        assert decision.approved
        assert "symbol_exposure" not in {c.name for c in decision.checks}

    def test_an_order_is_capped_to_the_remaining_symbol_exposure(self) -> None:
        # equity 10,000 x 2.0 = 20,000 notional; one lot of EURUSD is ~110,010
        kernel = RiskKernel(RiskLimits(max_symbol_exposure=2.0))
        decision = kernel.evaluate(make_proposal(), make_context(positions=[held(0.1)]))
        assert decision.approved
        assert decision.volume <= 0.08 + 1e-9  # 20,000 - 11,001 leaves ~0.081 lot
        assert any("symbol exposure" in a for a in decision.adjustments)

    def test_an_order_is_rejected_when_the_symbol_is_already_at_the_limit(self) -> None:
        kernel = RiskKernel(RiskLimits(max_symbol_exposure=1.0))
        decision = kernel.evaluate(make_proposal(), make_context(positions=[held(0.1)]))
        assert not decision.approved
        failed = {c.name for c in decision.checks if not c.passed}
        assert "symbol_exposure" in failed and decision.volume == 0.0

    def test_other_symbols_do_not_count(self) -> None:
        other = held(5.0).model_copy(update={"symbol": "GBPUSD"})
        kernel = RiskKernel(RiskLimits(max_symbol_exposure=2.0))
        decision = kernel.evaluate(make_proposal(), make_context(positions=[other]))
        assert decision.approved and decision.volume > 0.0

    @pytest.mark.parametrize("value", [0.0, -1.0, float("nan"), 101.0])
    def test_bad_exposure_limits_are_refused(self, value: float) -> None:
        with pytest.raises(ValueError):
            RiskLimits(max_symbol_exposure=value)

    @staticmethod
    def small_account(equity: float) -> Any:
        return make_context(
            account=make_account(balance=equity, equity=equity),
            initial_balance=equity,
            day_start_balance=equity,
        )

    def test_the_account_equity_bounds_the_exposure(self) -> None:
        kernel = RiskKernel(RiskLimits(max_symbol_exposure=2.0))
        # equity 1,000 -> 2,000 notional allowed: 0.018 lot, floored to the 0.01 minimum
        fits = kernel.evaluate(make_proposal(), self.small_account(1_000.0))
        assert fits.approved and fits.volume == pytest.approx(0.01)
        assert any("symbol exposure" in a for a in fits.adjustments)
        # equity 500 -> 1,000 notional allowed: less than one minimum lot (~1,100)
        too_small = kernel.evaluate(make_proposal(), self.small_account(500.0))
        assert not too_small.approved and too_small.volume == 0.0
        [failed] = [c for c in too_small.checks if not c.passed]
        assert failed.name == "volume" and "symbol exposure" in failed.detail


# =============================================================================
# 7. AI analysis has no path to execution
# =============================================================================
def test_the_analysis_service_loads_no_write_path() -> None:
    script = textwrap.dedent(
        """
        import sys
        import maq_api.services.analysis  # noqa: F401
        forbidden = ["maq_engine.orders", "maq_engine.pipeline", "execution.mt5_executor"]
        print(",".join(m for m in forbidden if m in sys.modules))
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True,
        cwd=REPO_ROOT,
    )  # fmt: skip
    assert result.stdout.strip() == ""


# =============================================================================
# 8. Commit review additions: kill-switch semantics, every boundary, origin trust
# =============================================================================
class TestKillSwitchSemantics:
    """Kill switches stop what can add risk (new orders, modifies) and never what removes it."""

    async def test_gateway_switch_refuses_submit_and_modify_but_not_close_or_cancel(
        self,
        unlocked_boundary: object,
        terminal_broker: tuple[Mt5Broker, SimulatedTerminal],
        kill_switch_file: Path,
    ) -> None:
        broker, terminal = terminal_broker
        async with gateway_client(broker, GatewayKillSwitch(kill_switch_file)) as client:
            opened = (await client.post("/orders", json=order().model_dump(mode="json"))).json()
            pending = order("maq-h3d-p", side="BUY", type="LIMIT", price=1.0950, sl=1.0900)
            assert (await client.post("/orders", json=pending.model_dump(mode="json"))).json()[
                "status"
            ] == "ACCEPTED"
            sent_before = len(terminal.sent_requests)
            kill_switch_file.write_text("engaged")
            new = order("maq-h3d-n", side="SELL", sl=1.1100).model_dump(mode="json")
            assert (await client.post("/orders", json=new)).status_code == 423
            modify = await client.post(f"/positions/{opened['position_id']}/modify",
                                       json={"sl": 1.0950})  # fmt: skip
            assert modify.status_code == 423
            assert len(terminal.sent_requests) == sent_before  # neither was sent
            cancel = await client.delete("/orders/maq-h3d-p")
            assert cancel.status_code == 200 and cancel.json()["status"] == "CANCELLED"
            close = await client.post(f"/positions/{opened['position_id']}/close",
                                      json={"client_order_id": "maq-h3d-c"})  # fmt: skip
            assert close.status_code == 200 and close.json()["status"] == "FILLED"
        assert await broker.positions() == [] and await broker.working_orders() == []

    async def test_an_unconfigured_gateway_switch_still_lets_positions_be_closed(
        self, unlocked_boundary: object, terminal_broker: tuple[Mt5Broker, SimulatedTerminal],
        kill_switch_file: Path,
    ) -> None:  # fmt: skip
        broker, _ = terminal_broker
        async with gateway_client(broker, GatewayKillSwitch(kill_switch_file)) as client:
            opened = (await client.post("/orders", json=order().model_dump(mode="json"))).json()
        async with gateway_client(broker, None) as client:  # no kill switch configured
            new = order("maq-h3d-n", side="SELL", sl=1.1100).model_dump(mode="json")
            assert (await client.post("/orders", json=new)).status_code == 423
            close = await client.post(f"/positions/{opened['position_id']}/close",
                                      json={"client_order_id": "maq-h3d-c"})  # fmt: skip
            assert close.status_code == 200

    async def test_a_refused_flatten_cancel_is_audited_and_does_not_escape(
        self, flaky: Flaky, paper: PaperBroker, store: EventStore, clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:  # fmt: skip
        # As shipped (locked): a working order exists, flatten runs, nothing is sent.
        await paper.submit(order("maq-work", type="LIMIT", price=1.0950, origin="strategy"))
        oms = manager(flaky, store, clock, kill_switch)
        closed, cancelled = await oms.flatten("kill switch")
        assert (closed, cancelled) == ([], 0)
        [refused] = refusals(store)
        assert refused.action == "cancel" and "phase_lock" in refused.codes
        assert "reconcile.issue" in [e.kind for e in store.events()]
        assert [w.client_order_id for w in await paper.working_orders()] == ["maq-work"]


class TestMasterLockOnEveryBoundary:
    """As shipped, every reachable write path refuses with ``phase_lock`` and sends nothing."""

    async def test_the_mt5_adapter(
        self, terminal_broker: tuple[Mt5Broker, SimulatedTerminal]
    ) -> None:
        broker, terminal = terminal_broker
        calls = [
            broker.submit(order()),
            broker.close_position("1", client_order_id="maq-c"),
            broker.modify_position("1", sl=1.08, tp=None),
            broker.cancel("maq-x"),
        ]
        for call in calls:
            with pytest.raises(BrokerWriteRefused) as raised:
                await call
            assert "phase_lock" in codes(raised.value)
        assert terminal.sent_requests == []

    async def test_the_gateway_client_before_any_request(self) -> None:
        from maq_brokers.gateway import Mt5GatewayBroker

        seen: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return httpx.Response(200, json={"events": [], "last": 0})

        client = Mt5GatewayBroker("http://gw", token=TOKEN, follow_events=False,
                                  transport=httpx.MockTransport(handler))  # fmt: skip
        await client.connect()
        before = len(seen)
        for call in (
            client.submit(order()),
            client.close_position("1", client_order_id="k"),
            client.modify_position("1", sl=1.08, tp=None),
            client.cancel("k"),
        ):
            with pytest.raises(BrokerWriteRefused) as raised:
                await call
            assert "phase_lock" in codes(raised.value)
        assert len(seen) == before
        await client.close()

    async def test_the_gateway_routes(
        self, terminal_broker: tuple[Mt5Broker, SimulatedTerminal], kill_switch_file: Path
    ) -> None:
        broker, terminal = terminal_broker
        async with gateway_client(broker, GatewayKillSwitch(kill_switch_file)) as client:
            for response in (
                await client.post("/orders", json=order().model_dump(mode="json")),
                await client.delete("/orders/maq-x"),
                await client.post("/positions/1/close", json={"client_order_id": "maq-c"}),
                await client.post("/positions/1/modify", json={"sl": 1.08}),
            ):
                assert response.status_code == 403 and "phase_lock" in response.json()["codes"]
        assert terminal.sent_requests == []

    async def test_the_order_manager(
        self, flaky: Flaky, paper: PaperBroker, store: EventStore, clock: ManualClock,
        kill_switch: KillSwitch,
    ) -> None:  # fmt: skip
        await paper.submit(order("maq-open", origin="strategy"))
        [position] = await paper.positions()
        oms = manager(flaky, store, clock, kill_switch)
        for call in (oms.submit(order()), oms.close_position(position, reason="test")):
            with pytest.raises(BrokerWriteRefused) as raised:
                await call
            assert "phase_lock" in codes(raised.value)
        assert flaky.submit_calls == 0 and len(await paper.positions()) == 1

    def test_every_gateway_route_and_client_method_checks_first(self) -> None:
        app_src = (REPO_ROOT / "services/mt5-gateway/src/maq_mt5_gateway/app.py").read_text()
        tree = ast.parse(app_src)
        routes = {n.name: ast.unparse(n) for n in ast.walk(tree)
                  if isinstance(n, ast.AsyncFunctionDef)
                  and n.name in {"submit", "cancel", "close_position", "modify_position"}}  # fmt: skip
        assert set(routes) == {"submit", "cancel", "close_position", "modify_position"}
        for name, body in routes.items():
            assert body.index("await guard(") < body.index("await broker."), name
        client_src = (REPO_ROOT / "packages/maq-brokers/src/maq_brokers/gateway.py").read_text()
        client = {n.name: ast.unparse(n) for n in ast.walk(ast.parse(client_src))
                  if isinstance(n, ast.AsyncFunctionDef)
                  and n.name in {"submit", "cancel", "close_position", "modify_position"}}  # fmt: skip
        for name, body in client.items():
            assert body.index("self._authorize(") < body.index("self._request("), name


def test_no_production_code_claims_an_operator_ticket_yet() -> None:
    """RR-1/H3D-8: the origin is trusted, not proven. Until a reviewed order-intent
    service exists, no production module may construct an ``operator_ticket``: the
    only legitimate source of that origin is an operator-confirmed dashboard ticket.
    Adding one means extending this allowlist in a reviewed change."""
    allowed = {"packages/maq-core/src/maq_core/safety.py"}
    roots = ["packages", "services", "execution", "orchestrator", "agents", "deepseek",
             "fusion", "risk", "scripts", "tools", "validation"]  # fmt: skip
    offenders = []
    for root in roots:
        for path in sorted((REPO_ROOT / root).rglob("*.py")):
            rel = path.relative_to(REPO_ROOT).as_posix()
            if "/tests/" in rel or rel in allowed:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "OPERATOR_TICKET" in text or "operator_ticket" in text:
                offenders.append(rel)
    assert offenders == []

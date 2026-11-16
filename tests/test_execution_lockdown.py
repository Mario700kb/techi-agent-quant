"""Phase 1 execution lockdown: every known order-capable path refuses to write to a broker.

None of these tests use the ``simulated_broker_writes`` fixture: they run with
the lock exactly as it ships. Each one asserts that the fake terminal received
no ``order_send`` at all, not only that a status says so.

Matrix (path -> expectation):

=====================================  ===========================================
legacy executor ``execute_signal``     refused, nothing sent (even dry_run=False)
legacy ``manage_positions``            refused, nothing sent
legacy ``_send_with_filling_fallback`` raises ``BrokerWriteRefused``
legacy ``flatten_positions``           recorded only, nothing sent (live=True)
``run_loop.py --live``                 exits 2 before anything runs
``run_loop.execute_trade`` live=True   dry run
``run_loop`` kill switch FLATTEN       nothing sent; unknown positions != empty
``orchestrator.run_once`` (run_cycle,  dry run forced, whatever the config says
run_portfolio)
``run_paper_cycle``                    never calls the executor
``Mt5Broker`` submit/close/modify/     ``BrokerWriteRefused``, nothing sent
cancel
``Mt5GatewayBroker`` (client)          refused before any HTTP request
MT5 gateway HTTP write routes          403 ``execution_locked``
``OrderManager`` / pipeline            refused before persisting; flatten recorded
=====================================  ===========================================
"""

from __future__ import annotations

import ast
import importlib.util
import logging
import shutil
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
import yaml

from execution import mt5_executor
from execution.mt5_executor import execute_signal, flatten_positions, manage_positions
from maq_brokers import PaperBroker
from maq_brokers.gateway import Mt5GatewayBroker
from maq_brokers.mt5 import Mt5Broker
from maq_brokers.safety import ReadOnlyBroker, venue_of
from maq_core import safety
from maq_core.clock import ManualClock
from maq_core.config import load_config
from maq_core.domain import OrderRequest, Position, Side
from maq_core.safety import (
    BrokerWriteRefused,
    RefusalCode,
    Venue,
    WriteAction,
    WriteRequest,
    evaluate_write,
    require_broker_write,
)
from maq_engine import EventStore, OrderManager
from maq_engine.events import ExecutionRefused, OrderRequested
from maq_mt5_gateway.app import create_app
from maq_risk.kill_switch import KillSwitch
from maq_risk.models import KillSwitchMode
from tests.factories import TEST_DEMO_LOGIN, TEST_DEMO_SERVER, research_signal
from tests.fakes import mt5 as c
from tests.fakes.mt5 import FakeMT5
from tests.fakes.mt5_server import SimulatedTerminal

REPO_ROOT = Path(__file__).resolve().parents[1]
T0 = datetime(2026, 11, 3, 12, tzinfo=UTC)
TOKEN = "t" * 32
MAGIC = 20250121


def load_script(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def live_cfg(**overrides: Any) -> dict[str, Any]:
    """The most permissive execution config a file could hold: enabled, not a dry run."""
    cfg: dict[str, Any] = {
        "enabled": True,
        "dry_run": False,
        "use_signal_volume": False,
        "use_risk_sizing": True,
        "default_volume": 0.01,
        "magic": MAGIC,
        "comment": "multi-agent-quant",
        "deviation": 20,
        "max_spread_pips": 3.0,
        "enforce_safety": True,
        "position_management": {"enabled": False},
    }
    cfg.update(overrides)
    return cfg


def buy_signal(**overrides: Any) -> dict[str, Any]:
    signal: dict[str, Any] = {
        "symbol": "EURUSD",
        "action": "BUY",
        "volume": 0.1,
        "entry": {"type": "market", "price": None},
        "risk": {"stop_loss_pips": 20, "take_profit_pips": 40, "risk_fraction_of_initial": 0.01},
    }
    signal.update(overrides)
    return signal


@pytest.fixture
def mt5(fake_mt5: FakeMT5) -> FakeMT5:
    fake_mt5.add_symbol("EURUSD", bid=1.08500, ask=1.08510)
    fake_mt5.account = {**(fake_mt5.account or {}), "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO}
    return fake_mt5


# =============================================================================
# The authorization boundary itself
# =============================================================================
class TestAuthorizationBoundary:
    def request(self, **overrides: Any) -> WriteRequest:
        base: dict[str, Any] = {
            "action": WriteAction.SUBMIT,
            "venue": Venue.BROKER,
            "source": "test",
            "symbol": "EURUSD",
            "account_kind": "demo",
            "stop_loss": 1.08,
            "volume": 0.1,
            # R5-H3-D: the synthetic allowlisted DEMO account of `unlocked_boundary`
            "account_server": TEST_DEMO_SERVER,
            "account_login": TEST_DEMO_LOGIN,
        }
        return WriteRequest(**(base | overrides))

    # As shipped: the master lock, both mode locks and the missing execution policy.
    LOCKED: ClassVar[list[RefusalCode]] = [
        RefusalCode.PHASE_LOCK,
        RefusalCode.MODE_LOCKED,
        RefusalCode.NO_EXECUTION_POLICY,
    ]

    def test_the_lock_is_on_and_is_a_code_constant(self) -> None:
        assert safety.BROKER_WRITES_LOCKED is True
        assert safety.broker_writes_permitted() is False
        assert safety.execution_mode() is safety.ExecutionMode.MONITORING
        assert "live" not in {mode.value for mode in safety.ExecutionMode}

    @pytest.mark.parametrize("action", list(WriteAction))
    def test_every_broker_write_is_refused_even_when_everything_else_is_valid(
        self, action: WriteAction
    ) -> None:
        decision = evaluate_write(self.request(action=action))
        assert not decision.allowed
        assert [r.code for r in decision.refusals] == self.LOCKED

    def test_paper_venue_is_allowed(self) -> None:
        assert evaluate_write(self.request(venue=Venue.PAPER)).allowed

    @pytest.mark.parametrize(
        ("kind", "code"),
        [
            ("real", RefusalCode.ACCOUNT_REAL),
            ("REAL", RefusalCode.ACCOUNT_REAL),
            ("contest", RefusalCode.ACCOUNT_CONTEST),
            (None, RefusalCode.ACCOUNT_UNKNOWN),
            ("", RefusalCode.ACCOUNT_UNKNOWN),
            ("paper", RefusalCode.ACCOUNT_UNKNOWN),
            ("weird", RefusalCode.ACCOUNT_UNKNOWN),
        ],
    )
    def test_account_rules_hold_even_without_the_lock(
        self, unlocked_boundary: object, kind: str | None, code: RefusalCode
    ) -> None:
        decision = evaluate_write(self.request(account_kind=kind))
        assert not decision.allowed
        assert [r.code for r in decision.refusals] == [code]

    @pytest.mark.parametrize("stop_loss", [None, 0.0, -1.0, float("nan"), float("inf")])
    def test_an_order_needs_a_stop_loss_even_without_the_lock(
        self, unlocked_boundary: object, stop_loss: float | None
    ) -> None:
        decision = evaluate_write(self.request(stop_loss=stop_loss))
        assert [r.code for r in decision.refusals] == [RefusalCode.MISSING_STOP_LOSS]

    @pytest.mark.parametrize("volume", [None, 0.0, -0.1, float("nan")])
    def test_an_order_needs_a_volume(self, unlocked_boundary: object, volume: float | None) -> None:
        decision = evaluate_write(self.request(volume=volume))
        assert [r.code for r in decision.refusals] == [RefusalCode.INVALID_VOLUME]

    def test_closing_on_a_demo_account_needs_no_stop(self, unlocked_boundary: object) -> None:
        decision = evaluate_write(self.request(action=WriteAction.CLOSE, stop_loss=None))
        assert decision.allowed

    def test_a_refusal_lists_every_reason(self) -> None:
        decision = evaluate_write(self.request(account_kind="real", stop_loss=None, symbol=None))
        assert {r.code for r in decision.refusals} == {
            RefusalCode.PHASE_LOCK,
            RefusalCode.MODE_LOCKED,
            RefusalCode.NO_EXECUTION_POLICY,
            RefusalCode.ACCOUNT_REAL,
            RefusalCode.MISSING_STOP_LOSS,
            RefusalCode.MISSING_SYMBOL,
        }

    def test_refusals_are_raised_journaled_and_reported(self) -> None:
        seen: list[safety.RefusalRecord] = []
        remove = safety.add_refusal_listener(seen.append)
        try:
            with pytest.raises(BrokerWriteRefused) as raised:
                require_broker_write(self.request(source="test.journal"))
        finally:
            remove()
        assert raised.value.codes == ["phase_lock", "mode_locked", "no_execution_policy"]
        assert seen and seen[-1].source == "test.journal"
        assert safety.recent_refusals()[-1].source == "test.journal"

    def test_a_broken_listener_does_not_turn_a_refusal_into_an_allow(self) -> None:
        def broken(_: safety.RefusalRecord) -> None:
            raise RuntimeError("audit sink down")

        remove = safety.add_refusal_listener(broken)
        try:
            with pytest.raises(BrokerWriteRefused):
                require_broker_write(self.request())
        finally:
            remove()

    def test_refused_is_not_a_broker_error(self) -> None:
        from maq_brokers.base import BrokerError

        assert not issubclass(BrokerWriteRefused, BrokerError)

    def test_describe_reports_the_lock(self) -> None:
        summary = safety.describe()
        assert summary["broker_writes_locked"] is True
        assert summary["mode"] == "monitoring"


class TestConfigurationCannotUnlock:
    def test_shipped_execution_config_is_disabled(self) -> None:
        config = load_config(REPO_ROOT / "config")
        assert config.execution.enabled is False
        assert config.execution.dry_run is True

    def test_env_overrides_enabling_execution_still_refuse(
        self, monkeypatch: pytest.MonkeyPatch, mt5: FakeMT5, mt5_cfg: dict[str, Any]
    ) -> None:
        monkeypatch.setenv("MAQ_EXECUTION__ENABLED", "true")
        monkeypatch.setenv("MAQ_EXECUTION__DRY_RUN", "false")
        config = load_config(REPO_ROOT / "config")
        assert config.execution.enabled and not config.execution.dry_run
        cfg = config.execution.model_dump()
        result = execute_signal(buy_signal(), cfg, mt5_cfg, positions=[])
        assert result.status == "refused"
        assert mt5.sent_requests == []


# =============================================================================
# Legacy MT5 executor
# =============================================================================
class TestLegacyExecutor:
    def test_execute_signal_refuses_with_dry_run_off(
        self, mt5: FakeMT5, mt5_cfg: dict[str, Any]
    ) -> None:
        result = execute_signal(buy_signal(), live_cfg(), mt5_cfg, positions=[])
        assert result.status == "refused"
        assert result.errors == [
            "execution_refused:phase_lock",
            "execution_refused:mode_locked",
            "execution_refused:no_execution_policy",
        ]
        assert result.order_request is not None  # what it would have sent, for the record
        assert mt5.sent_requests == []

    @pytest.mark.parametrize(
        ("trade_mode", "code"),
        [
            (c.ACCOUNT_TRADE_MODE_REAL, "account_real"),
            (c.ACCOUNT_TRADE_MODE_CONTEST, "account_contest"),
            (None, "account_unknown"),
            (7, "account_unknown"),
        ],
    )
    def test_non_demo_accounts_are_named_in_the_refusal(
        self, mt5: FakeMT5, mt5_cfg: dict[str, Any], trade_mode: int | None, code: str
    ) -> None:
        mt5.account = {**(mt5.account or {}), "trade_mode": trade_mode}
        result = execute_signal(buy_signal(), live_cfg(), mt5_cfg, positions=[])
        assert result.status == "refused"
        assert f"execution_refused:{code}" in (result.errors or [])
        assert mt5.sent_requests == []

    def test_position_management_refuses(self, mt5: FakeMT5) -> None:
        mt5.add_position("EURUSD", type=c.POSITION_TYPE_SELL, ticket=7)
        cfg = live_cfg(position_management={"enabled": True, "close_on_opposite": True})
        management, _, _ = manage_positions(
            buy_signal(),
            [dict(p) for p in mt5.positions],
            mt5.symbols["EURUSD"],
            {"bid": 1.085, "ask": 1.0851},
            cfg,
            account_kind="demo",
        )
        assert [m["status"] for m in management] == ["refused"]
        assert mt5.sent_requests == []

    def test_the_send_helper_raises(self, mt5: FakeMT5) -> None:
        request = {"symbol": "EURUSD", "volume": 0.1, "sl": 1.08, "type_filling": 1}
        with pytest.raises(BrokerWriteRefused):
            mt5_executor._send_with_filling_fallback(request, mt5.symbols["EURUSD"])
        assert mt5.sent_requests == []

    def test_flatten_with_live_true_sends_nothing(self, mt5: FakeMT5) -> None:
        mt5.add_position("EURUSD", ticket=1, magic=MAGIC)
        results = flatten_positions([dict(p) for p in mt5.positions], live_cfg(), live=True)
        assert [r["status"] for r in results] == ["refused"]
        assert "phase_lock" in results[0]["error"]
        assert mt5.sent_requests == []

    def test_there_is_exactly_one_order_send_call_and_it_is_guarded(self) -> None:
        source = (REPO_ROOT / "execution" / "mt5_executor.py").read_text()
        tree = ast.parse(source)
        callers = [
            fn.name
            for fn in ast.walk(tree)
            if isinstance(fn, ast.FunctionDef)
            for node in ast.walk(fn)
            if isinstance(node, ast.Attribute) and node.attr == "order_send"
        ]
        assert callers == ["_order_send"]
        guarded = next(
            fn
            for fn in ast.walk(tree)
            if isinstance(fn, ast.FunctionDef) and fn.name == "_order_send"
        )
        assert "require_broker_write" in ast.unparse(guarded)


class TestLegacySizingAndStops:
    """Rules that hold even once the lock is lifted (tested with it lifted)."""

    @pytest.mark.usefixtures("simulated_broker_writes")
    @pytest.mark.parametrize(
        "symbol_overrides",
        [{"trade_tick_value": 0.0}, {"trade_tick_size": 0.0}],
    )
    def test_missing_broker_data_never_falls_back_to_a_default_lot(
        self, mt5: FakeMT5, mt5_cfg: dict[str, Any], symbol_overrides: dict[str, float]
    ) -> None:
        mt5.symbols["EURUSD"].update(symbol_overrides)
        result = execute_signal(buy_signal(), live_cfg(), mt5_cfg, positions=[])
        assert result.status == "invalid"
        assert result.errors == ["sizing_failed:missing_tick_value"]
        assert mt5.sent_requests == []

    @pytest.mark.usefixtures("simulated_broker_writes")
    def test_missing_balance_never_falls_back(self, mt5: FakeMT5, mt5_cfg: dict[str, Any]) -> None:
        mt5.account = {
            k: v for k, v in (mt5.account or {}).items() if k not in ("balance", "equity")
        }
        result = execute_signal(buy_signal(), live_cfg(), mt5_cfg, positions=[])
        assert result.status in ("invalid", "error")
        assert mt5.sent_requests == []

    @pytest.mark.usefixtures("simulated_broker_writes")
    def test_an_order_without_a_stop_is_never_sent(
        self, mt5: FakeMT5, mt5_cfg: dict[str, Any]
    ) -> None:
        # The trading department's order format: SL only as a price, here missing.
        signal = buy_signal(risk={"stop_loss_pips": 0, "take_profit_pips": 0,
                                  "risk_fraction_of_initial": 0.01})  # fmt: skip
        result = execute_signal(signal, live_cfg(), mt5_cfg, positions=[])
        assert result.status == "invalid"
        assert mt5.sent_requests == []

    @pytest.mark.usefixtures("simulated_broker_writes")
    def test_a_stop_on_the_wrong_side_is_never_sent(
        self, mt5: FakeMT5, mt5_cfg: dict[str, Any]
    ) -> None:
        signal = buy_signal(sl_price=1.0900, tp_price=1.0950)  # BUY with SL above the ask
        result = execute_signal(signal, live_cfg(), mt5_cfg, positions=[])
        assert result.status == "invalid"
        assert result.errors == ["missing_stop_loss"]
        assert mt5.sent_requests == []

    @pytest.mark.usefixtures("simulated_broker_writes")
    def test_sizing_disabled_is_refused(self, mt5: FakeMT5, mt5_cfg: dict[str, Any]) -> None:
        cfg = live_cfg(use_risk_sizing=False, use_signal_volume=False)
        result = execute_signal(buy_signal(), cfg, mt5_cfg, positions=[])
        assert result.status == "invalid"
        assert result.errors == ["sizing_disabled"]
        assert mt5.sent_requests == []


# =============================================================================
# Entry-point scripts
# =============================================================================
@pytest.fixture(scope="module")
def run_loop() -> Any:
    return load_script("run_loop")


class TestRunLoop:
    def test_live_flag_refuses_to_start(
        self, run_loop: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr("sys.argv", ["run_loop.py", "--live", "--max-cycles", "1"])
        monkeypatch.setattr(run_loop, "setup_logging", lambda *a, **k: None)
        monkeypatch.setattr(
            run_loop, "create_trading_agent", lambda *a, **k: pytest.fail("must not get this far")
        )
        with pytest.raises(SystemExit) as stopped:
            run_loop.main()
        assert stopped.value.code == 2

    def test_execute_trade_live_is_a_dry_run(
        self, run_loop: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[dict[str, Any]] = []

        def capture(signal: Any, cfg: dict[str, Any], mt5_cfg: Any, positions: Any = None) -> Any:
            seen.append(cfg)
            return mt5_executor.ExecutionResult(status="dry_run")

        monkeypatch.setattr(run_loop, "execute_signal", capture)
        decision = {"decision": "EXECUTE", "order": {"symbol": "EURUSD", "action": "BUY",
                    "volume": 0.1, "sl_price": 1.08, "tp_price": 1.10}}  # fmt: skip
        run_loop.execute_trade(decision, REPO_ROOT / "config", {}, [], logging.getLogger(),
                               live=True)  # fmt: skip
        assert seen[0]["dry_run"] is True

    def test_kill_switch_flatten_sends_nothing(
        self, run_loop: Any, tmp_path: Path, mt5: FakeMT5, mt5_cfg: dict[str, Any]
    ) -> None:
        mt5.add_position("EURUSD", ticket=1, magic=MAGIC)
        switch = KillSwitch(tmp_path / "kill.json")
        switch.engage(KillSwitchMode.FLATTEN, "test", now=T0)
        state, flattened = run_loop.enforce_kill_switch(
            switch, None, mt5_cfg=mt5_cfg, execution_cfg=live_cfg(), live=True,
            logger=logging.getLogger(),
        )  # fmt: skip
        assert state is not None and state.mode is KillSwitchMode.FLATTEN
        assert flattened == T0
        assert mt5.sent_requests == []

    def test_unreadable_positions_postpone_the_flatten(
        self, run_loop: Any, tmp_path: Path, mt5: FakeMT5, mt5_cfg: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:  # fmt: skip
        monkeypatch.setattr(mt5, "positions_get", lambda **_: None)
        switch = KillSwitch(tmp_path / "kill.json")
        switch.engage(KillSwitchMode.FLATTEN, "test", now=T0)
        state, flattened = run_loop.enforce_kill_switch(
            switch, None, mt5_cfg=mt5_cfg, execution_cfg=live_cfg(), live=True,
            logger=logging.getLogger(),
        )  # fmt: skip
        assert state is not None  # still halted
        assert flattened is None  # not marked done: tried again next cycle
        assert not mt5.initialized

    def test_the_cli_and_the_loop_share_one_kill_switch_file(self, run_loop: Any) -> None:
        from maq_risk.kill_switch import default_path

        assert run_loop.kill_switch_for(REPO_ROOT).path == default_path()


class TestPortfolioReads:
    def test_a_failed_positions_read_is_an_error_not_an_empty_list(
        self, mt5: FakeMT5, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from data.portfolio_state import (
            PortfolioUnavailableError,
            get_open_orders,
            get_open_positions,
        )

        monkeypatch.setattr(mt5, "positions_get", lambda **_: None)
        monkeypatch.setattr(mt5, "orders_get", lambda **_: None)
        with pytest.raises(PortfolioUnavailableError):
            get_open_positions()
        with pytest.raises(PortfolioUnavailableError):
            get_open_orders()


class TestCycleEntryPoints:
    """orchestrator.run_once backs run_cycle.py and run_portfolio.py (via run_scan_once)."""

    @pytest.fixture
    def config_dir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        target = tmp_path / "config"
        shutil.copytree(REPO_ROOT / "config", target)
        execution = yaml.safe_load((target / "execution_config.yaml").read_text())
        execution.update(enabled=True, dry_run=False)  # the most permissive file possible
        (target / "execution_config.yaml").write_text(yaml.safe_dump(execution))
        monkeypatch.chdir(tmp_path)  # run_once writes state files relative to the cwd
        return target

    @pytest.fixture
    def cycle(self, monkeypatch: pytest.MonkeyPatch, mt5_cfg: dict[str, Any]) -> list[Any]:
        from orchestrator import cycle

        class Agent:
            name, model = "deepseek", "fake"

            def generate_signal(self, snapshot: dict[str, Any]) -> dict[str, Any]:
                return research_signal()

        monkeypatch.setattr(cycle, "load_yaml", _with_terminal(cycle.load_yaml, mt5_cfg))
        monkeypatch.setattr(cycle.mt5_connection, "initialize", lambda **_: None)
        monkeypatch.setattr(cycle.mt5_connection, "shutdown", lambda: None)
        monkeypatch.setattr(cycle, "get_open_positions", lambda: [])
        monkeypatch.setattr(cycle, "get_open_orders", lambda: [])
        monkeypatch.setattr(cycle, "get_deals_today", lambda: [])
        monkeypatch.setattr(
            cycle, "build_snapshot", lambda *a, **k: {"timestamp": "t", "account": {"balance": 1e4}}
        )
        monkeypatch.setattr(cycle, "load_agents", lambda _: [Agent()])
        monkeypatch.setattr(cycle, "load_deepseek_config", lambda _: {})
        calls: list[Any] = []

        def capture(signal: Any, cfg: dict[str, Any], mt5_cfg: Any, positions: Any = None) -> Any:
            calls.append(dict(cfg))
            return mt5_executor.ExecutionResult(status="dry_run")

        monkeypatch.setattr(cycle, "execute_signal", capture)
        return calls

    def test_run_once_forces_a_dry_run(self, config_dir: Path, cycle: list[Any]) -> None:
        from orchestrator.cycle import run_once

        result = run_once(config_dir)
        assert [cfg["dry_run"] for cfg in cycle] == [True]
        assert result["execution"]["status"] == "dry_run"

    def test_run_once_records_agent_timing_for_the_dashboard(
        self, config_dir: Path, cycle: list[Any]
    ) -> None:
        from orchestrator.cycle import run_once

        result = run_once(config_dir, execute=False)
        [record] = result["agent_runs"]
        assert record["agent"] == "deepseek" and record["status"] == "ok"
        assert record["latency_ms"] >= 0 and record["error"] is None
        assert "account_kind" in result  # None here: the fake snapshot has no trade_mode

    def test_run_once_without_execute_never_calls_the_executor(
        self, config_dir: Path, cycle: list[Any]
    ) -> None:
        from orchestrator.cycle import run_once

        result = run_once(config_dir, execute=False)
        assert cycle == []
        assert result["execution"] is None

    def test_scan_goes_through_run_once(self, config_dir: Path, cycle: list[Any]) -> None:
        from orchestrator.scan import run_scan_once

        scan = run_scan_once(config_dir, symbols=["EURUSD"])
        assert scan["errors"] == []
        assert [cfg["dry_run"] for cfg in cycle] == [True]

    def test_paper_cycle_never_executes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        paper = load_script("run_paper_cycle")
        seen: dict[str, Any] = {}

        def fake_run_once(**kwargs: Any) -> dict[str, Any]:
            seen.update(kwargs)
            return {"final_signal": {"action": "HOLD"}}

        class FakePaper:
            def __init__(self, *_: Any) -> None:
                pass

            def apply_signal(self, *_: Any) -> Any:
                from validation.paper_trader import PaperTradeResult

                return PaperTradeResult("skipped", {}, [], [])

        monkeypatch.setattr(paper, "run_once", fake_run_once)
        monkeypatch.setattr(paper, "PaperTrader", FakePaper)
        monkeypatch.setattr(paper, "setup_logging", lambda *a, **k: None)
        monkeypatch.setattr("sys.argv", ["run_paper_cycle.py"])
        paper.main()
        assert seen["execute"] is False


def _with_terminal(load_yaml: Any, mt5_cfg: dict[str, Any]) -> Any:
    def load(path: Path) -> dict[str, Any]:
        data = load_yaml(path)
        if Path(path).name == "tool_config.yaml":
            data["mt5"] = {**data.get("mt5", {}), **mt5_cfg}
            data["database"] = {"enabled": False}
        return data

    return load


# =============================================================================
# maq-brokers, the gateway, the order manager
# =============================================================================
@pytest.fixture
async def mt5_broker() -> AsyncIterator[tuple[Mt5Broker, SimulatedTerminal]]:
    terminal = SimulatedTerminal(now=T0)
    terminal.add_symbol("EURUSD", bid=1.1, ask=1.1001)
    terminal.set_rates("EURUSD", [1.1 + i * 0.0001 for i in range(30)])
    broker = Mt5Broker(terminal, clock=ManualClock(T0))
    await broker.connect()
    yield broker, terminal
    await broker.close()


def order(**extra: Any) -> OrderRequest:
    return OrderRequest.model_validate(
        {"client_order_id": "maq-lock-1", "symbol": "EURUSD", "side": "BUY", "volume": 0.1,
         "sl": 1.09} | extra
    )  # fmt: skip


class TestMt5Broker:
    async def test_every_write_is_refused_and_nothing_reaches_the_terminal(
        self, mt5_broker: tuple[Mt5Broker, SimulatedTerminal]
    ) -> None:
        broker, terminal = mt5_broker
        assert (await broker.account()).kind.value == "demo"  # even a demo account
        with pytest.raises(BrokerWriteRefused):
            await broker.submit(order())
        with pytest.raises(BrokerWriteRefused):
            await broker.close_position("1", client_order_id="maq-close")
        with pytest.raises(BrokerWriteRefused):
            await broker.modify_position("1", sl=1.0, tp=None)
        with pytest.raises(BrokerWriteRefused):
            await broker.cancel("maq-lock-1")
        assert terminal.sent_requests == []

    async def test_reads_still_work(self, mt5_broker: tuple[Mt5Broker, SimulatedTerminal]) -> None:
        broker, _ = mt5_broker
        assert (await broker.tick("EURUSD")).bid == 1.1
        assert await broker.positions() == []

    def test_every_order_send_in_the_adapter_is_behind_authorize(self) -> None:
        path = REPO_ROOT / "packages/maq-brokers/src/maq_brokers/mt5.py"
        tree = ast.parse(path.read_text())
        functions = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)}
        senders = {name for name, fn in functions.items() if "'order_send'" in ast.unparse(fn)}
        assert senders == {"cancel", "modify_position", "_send"}
        via_send = {name for name, fn in functions.items() if "self._send(" in ast.unparse(fn)}
        assert via_send == {"submit", "close_position"}
        for name in (senders - {"_send"}) | via_send:
            body = ast.unparse(functions[name])
            # Authorization comes before the first call that talks to the terminal.
            assert body.index("self._authorize(") < body.index("await "), name


class TestGateway:
    async def test_http_write_routes_answer_403(
        self, mt5_broker: tuple[Mt5Broker, SimulatedTerminal]
    ) -> None:
        broker, terminal = mt5_broker
        app = create_app(broker, token=TOKEN)
        headers = {"Authorization": f"Bearer {TOKEN}"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://gw", headers=headers
        ) as client:
            calls = [
                client.post("/orders", json=order().model_dump(mode="json")),
                client.delete("/orders/maq-lock-1"),
                client.post("/positions/1/close", json={"client_order_id": "maq-c"}),
                client.post("/positions/1/modify", json={"sl": 1.0}),
            ]
            for call in calls:
                response = await call
                assert response.status_code == 403
                assert response.json()["error"] == "execution_locked"
                assert "phase_lock" in response.json()["codes"]
            assert (await client.get("/positions")).status_code == 200
        assert terminal.sent_requests == []

    async def test_client_refuses_before_any_request(self) -> None:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={"events": [], "last": 0})

        broker = Mt5GatewayBroker(
            "http://gw", token=TOKEN, transport=httpx.MockTransport(handler), follow_events=False
        )
        await broker.connect()
        before = len(requests)
        with pytest.raises(BrokerWriteRefused):
            await broker.submit(order())
        with pytest.raises(BrokerWriteRefused):
            await broker.close_position("1", client_order_id="k")
        with pytest.raises(BrokerWriteRefused):
            await broker.modify_position("1", sl=1.0, tp=None)
        with pytest.raises(BrokerWriteRefused):
            await broker.cancel("k")
        assert len(requests) == before
        await broker.close()

    async def test_a_403_from_the_gateway_becomes_a_refusal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/orders":
                return httpx.Response(403, json={"error": "execution_locked",
                                                 "codes": ["phase_lock"]})  # fmt: skip
            return httpx.Response(200, json={"events": [], "last": 0})

        broker = Mt5GatewayBroker(
            "http://gw", token=TOKEN, transport=httpx.MockTransport(handler), follow_events=False
        )
        await broker.connect()
        monkeypatch.setattr(safety, "evaluate_write",
                            lambda r: safety.Authorization(r, allowed=True))  # fmt: skip
        with pytest.raises(BrokerWriteRefused) as raised:
            await broker.submit(order())
        assert raised.value.codes == ["phase_lock"]
        await broker.close()


class TestOrderManager:
    async def test_a_broker_venue_is_refused_before_anything_is_logged(
        self, mt5_broker: tuple[Mt5Broker, SimulatedTerminal], tmp_path: Path
    ) -> None:
        broker, terminal = mt5_broker
        with EventStore(tmp_path / "events.db") as store:
            oms = OrderManager(broker, store, ManualClock(T0), account_kind="demo")
            with pytest.raises(BrokerWriteRefused):
                await oms.submit(order())
            events = list(store.events())
            assert not any(isinstance(e, OrderRequested) for e in events)
            [refused] = [e for e in events if isinstance(e, ExecutionRefused)]
            assert refused.codes == ["phase_lock", "mode_locked", "no_execution_policy"]
            assert refused.action == "submit"
        assert terminal.sent_requests == []

    async def test_flatten_is_recorded_not_sent(
        self, mt5_broker: tuple[Mt5Broker, SimulatedTerminal], tmp_path: Path
    ) -> None:
        broker, terminal = mt5_broker
        terminal.positions.append(
            {"ticket": 9, "symbol": "EURUSD", "type": 0, "volume": 0.1, "price_open": 1.1,
             "price_current": 1.1, "sl": 0.0, "tp": 0.0, "profit": 0.0, "swap": 0.0,
             "magic": MAGIC, "comment": "", "time": 0, "time_msc": 0, "identifier": 9}
        )  # fmt: skip
        with EventStore(tmp_path / "events.db") as store:
            oms = OrderManager(broker, store, ManualClock(T0), magic=MAGIC)
            closed, cancelled = await oms.flatten("kill switch")
            assert (closed, cancelled) == ([], 0)
            kinds = [e.kind for e in store.events()]
            assert "safety.execution_refused" in kinds and "reconcile.issue" in kinds
        assert terminal.sent_requests == []

    async def test_paper_broker_is_a_simulated_venue(self, tmp_path: Path) -> None:
        from maq_risk.testing import EURUSD

        paper = PaperBroker([EURUSD], clock=ManualClock(T0))
        assert venue_of(paper) is Venue.PAPER
        assert venue_of(ReadOnlyBroker(paper)) is Venue.PAPER

        class Subclass(PaperBroker):
            pass

        assert venue_of(Subclass([EURUSD])) is Venue.BROKER  # only the exact simulator

    def test_read_only_broker_has_no_write_methods(self) -> None:
        for name in ("submit", "close_position", "modify_position", "cancel"):
            assert not hasattr(ReadOnlyBroker, name)

    def test_position_model_is_unchanged(self) -> None:
        # Guard against a refactor that adds a write shortcut onto domain models.
        assert not any(hasattr(Position, n) for n in ("close", "modify"))
        assert Side.BUY.opposite is Side.SELL


def test_trading_agent_tools_are_read_only() -> None:
    from tools.tool_registry import list_tools

    names = {tool["name"] for tool in list_tools()}
    forbidden = ("send", "place", "submit", "close", "modify", "cancel", "execute", "flatten")
    assert not [n for n in names if any(word in n for word in forbidden)]


class TestScriptWiring:
    """run_cycle.py and run_portfolio.py add no execution path of their own."""

    def test_run_cycle_goes_through_run_once_only(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any
    ) -> None:
        script = load_script("run_cycle")
        seen: list[dict[str, Any]] = []

        def fake_run_once(**kwargs: Any) -> dict[str, Any]:
            seen.append(kwargs)
            return {"fusion": {"action": "HOLD", "agreement_ratio": 0.5}, "final_signal": {}}

        monkeypatch.setattr(script, "run_once", fake_run_once)
        monkeypatch.setattr(script, "setup_logging", lambda *a, **k: None)
        monkeypatch.setattr(script, "save_cycle", lambda result, directory: tmp_path / "c.json")
        monkeypatch.setattr(
            "sys.argv", ["run_cycle.py", "--agents", "deepseek", "--symbol", "EURUSD"]
        )
        script.main()
        assert seen[0]["include_agents"] == ["deepseek"] and seen[0]["symbol"] == "EURUSD"
        assert "execute" not in seen[0]  # run_once's own dry-run enforcement applies
        assert not hasattr(script, "execute_signal")

    def test_run_portfolio_goes_through_the_scan_only(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        script = load_script("run_portfolio")
        seen: list[dict[str, Any]] = []

        def fake_scan(**kwargs: Any) -> dict[str, Any]:
            seen.append(kwargs)
            return {"timestamp": "t", "symbols": kwargs["symbols"], "results": [], "errors": []}

        monkeypatch.setattr(script, "run_scan_once", fake_scan)
        monkeypatch.setattr(script, "setup_logging", lambda *a, **k: None)
        monkeypatch.setattr("sys.argv", ["run_portfolio.py", "--symbols", "EURUSD,XAUUSD"])
        script.main()
        assert seen[0]["symbols"] == ["EURUSD", "XAUUSD"]
        assert not hasattr(script, "execute_signal")

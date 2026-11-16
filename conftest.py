"""Repository-wide pytest setup (loaded for every test directory)."""

import os
import sys
from collections.abc import Iterator

import pytest
from hypothesis import settings

from tests.factories import TEST_DEMO_LOGIN, TEST_DEMO_SERVER
from tests.fakes.mt5 import FakeMT5

# Reusable contract suites live in package modules, not test files; let pytest
# rewrite their asserts so failures show the values involved.
pytest.register_assert_rewrite("maq_brokers.testing")

# HYPOTHESIS_PROFILE=thorough runs the property tests with 100,000 examples each.
settings.register_profile("ci", max_examples=200, deadline=None)
settings.register_profile("thorough", max_examples=100_000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

# Tests never reach a real MetaTrader 5 terminal. Even on Windows, where the
# official package is installed, the fake replaces it before any project module
# imports it. Only the opt-in integration run (MT5_INTEGRATION=1) keeps the real one.
MT5_INTEGRATION = os.environ.get("MT5_INTEGRATION") == "1"
if not MT5_INTEGRATION:
    sys.modules["MetaTrader5"] = FakeMT5()


@pytest.fixture
def simulated_broker_writes(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[object]]:
    """TEST ONLY: lift the Phase 1 execution lock for tests of *simulated* terminals.

    Adapter mechanics (filling-mode retries, idempotency, reconciliation) are
    tested against ``tests/fakes`` terminals, which need writes to get through.
    Production code has no equivalent switch: the lock is a code constant
    (``maq_core.safety.BROKER_WRITES_LOCKED``). Refuses to run when the real
    MetaTrader5 package is loaded. Yields the write requests it let through.
    """
    from maq_core import safety

    loaded = sys.modules.get("MetaTrader5")
    if loaded is not None and not isinstance(loaded, FakeMT5):
        pytest.fail("simulated_broker_writes must never run with the real MetaTrader5 package")

    allowed: list[object] = []

    def allow(request: safety.WriteRequest) -> safety.Authorization:
        allowed.append(request)
        return safety.Authorization(request, allowed=True)

    monkeypatch.setattr(safety, "BROKER_WRITES_LOCKED", False)
    # R5-H3-D: a write also needs its mode constant; simulated terminals get both.
    monkeypatch.setattr(safety, "MANUAL_DEMO_WRITES_ENABLED", True)
    monkeypatch.setattr(safety, "AUTO_DEMO_WRITES_ENABLED", True)
    monkeypatch.setattr(safety, "evaluate_write", allow)
    yield allowed


@pytest.fixture
def unlocked_boundary(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    """TEST ONLY (R5-H3-D): lift the three code constants but keep the real boundary.

    Unlike ``simulated_broker_writes``, every rule still runs: DEMO only, AI origin
    refused, the execution policy (a synthetic DEMO account, EURUSD/GBPUSD, at most
    1.0 lot per order), stops and volumes. Used to prove that the defences behind
    the locks hold on their own. Refuses to run with the real MetaTrader5 package.
    Yields the installed policy.
    """
    from maq_core import safety

    loaded = sys.modules.get("MetaTrader5")
    if loaded is not None and not isinstance(loaded, FakeMT5):
        pytest.fail("unlocked_boundary must never run with the real MetaTrader5 package")
    monkeypatch.setattr(safety, "BROKER_WRITES_LOCKED", False)
    monkeypatch.setattr(safety, "MANUAL_DEMO_WRITES_ENABLED", True)
    monkeypatch.setattr(safety, "AUTO_DEMO_WRITES_ENABLED", True)
    policy = safety.ExecutionPolicy(
        demo_accounts=frozenset({(TEST_DEMO_SERVER, TEST_DEMO_LOGIN)}),
        symbols=frozenset({"EURUSD", "GBPUSD"}),
        max_volume_per_order=1.0,
    )
    restore = safety.set_execution_policy(policy)
    try:
        yield policy
    finally:
        restore()

"""v03.7.0 read-only deal history: gateway ``/deals``, incremental idempotent sync, identity check, reconciliation.

Real gateway app on a local socket, backed by a simulated MT5 terminal. SYNTHETIC deals only; no broker, no write.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from maq_api import execution_ledger as ledger
from maq_api.db.models import BrokerAccount, ExecutionDeal, TradingTerminal
from maq_api.db.session import Database
from maq_api.services import terminal_reconcile as rec
from maq_api.services.terminal_monitor import TerminalMonitors
from maq_brokers.gateway import DealsUnsupported, Mt5GatewayBroker
from tests.fakes import mt5 as c

from .test_api_gateway_link import TOKEN, FakeGateway, free_port, make_terminal
from .test_terminal_monitors import EA, config

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def deal(sim: Any, ticket: int, *, type_: int, entry: int, minutes_ago: int, magic: int = 4242,
         profit: float = 0.0, position: int = 900001, fee: float = -0.5) -> dict[str, Any]:  # fmt: skip
    seconds = int(sim.now.timestamp()) - minutes_ago * 60
    row = {"ticket": ticket, "order": ticket + 100000, "time": seconds, "time_msc": seconds * 1000, "type": type_,
           "entry": entry, "magic": magic, "position_id": position, "reason": c.DEAL_REASON_EXPERT, "volume": 0.1,
           "price": 2650.5, "commission": -0.35, "swap": 0.0, "profit": profit, "fee": fee, "symbol": "XAUUSD.a",
           "comment": ""}  # fmt: skip
    sim.deals.append(row)
    return row


@pytest.fixture
def gateway() -> Iterator[FakeGateway]:
    sim = make_terminal()
    sim.account = {**sim.account, "server": "Sim-Demo", "login": 77001234}
    deal(sim, 700001, type_=c.DEAL_TYPE_BUY, entry=c.DEAL_ENTRY_IN, minutes_ago=90)
    deal(sim, 700002, type_=c.DEAL_TYPE_SELL, entry=c.DEAL_ENTRY_OUT, minutes_ago=30, profit=12.5)
    sim.deals.append(
        {**sim.deals[0], "ticket": 700003, "type": 2, "entry": 0, "symbol": ""}
    )  # a balance deal
    fake = FakeGateway(sim, free_port())
    fake.start()
    yield fake
    fake.stop()


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    event_loop = asyncio.new_event_loop()
    yield event_loop
    event_loop.close()


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{tmp_path / 'deals.db'}")
    database.upgrade()
    with database.session() as s:
        s.add(TradingTerminal(id=EA, role="ea_scalping", label="EA scalping (dev)", environment="demo",
                              installed=True))  # fmt: skip
        s.add(
            BrokerAccount(
                id="acc-ea",
                label="ea demo",
                server="Sim-Demo",
                login="77001234",
                account_kind="demo",
            )
        )
    yield database
    database.dispose()


def test_the_gateway_serves_broker_deals_read_only(gateway: FakeGateway) -> None:
    rows = httpx.get(
        f"{gateway.url}/deals", headers={"Authorization": f"Bearer {TOKEN}"}, timeout=5
    ).json()
    assert [r["ticket"] for r in rows] == [700001, 700002]  # the balance deal is not a trade deal
    first = rows[0]
    assert (
        first["order_ticket"] == 800001
        and first["position_id"] == "900001"
        and first["magic"] == 4242
    )
    assert first["entry"] == "in" and first["side"] == "BUY" and first["fee"] == -0.5
    assert rows[1]["entry"] == "out" and rows[1]["profit"] == 12.5
    assert (
        httpx.get(f"{gateway.url}/deals", timeout=5).status_code == 401
    )  # the read token is required


def test_deals_sync_incrementally_idempotently_and_never_overwrite(loop: asyncio.AbstractEventLoop, db: Database,
                                                                    gateway: FakeGateway) -> None:  # fmt: skip
    monitors = TerminalMonitors.build({EA: config(EA, gateway.url)}, lambda: None)
    monitor = monitors.monitors[EA]
    health = loop.run_until_complete(monitor.poll_once())
    assert health.deals_supported is True and [d.ticket for d in health.deals] == [700001, 700002]
    now = health.checked_at
    unbound = rec.record_all(db, monitors, now=now)[EA]["deals"]
    assert unbound["available"] is False and "identity unbound" in unbound["reason"]
    with db.session() as s:
        ledger.bind_account(s, EA, "acc-ea", actor=None, reason="dev binding", now=now)
    first = rec.record_all(db, monitors, now=now)[EA]["deals"]
    assert (first["imported"], first["missing"], first["matched"], first["conflict"]) == (
        2,
        2,
        0,
        0,
    )
    with db.session() as s:
        rows = {d.ticket: d for d in s.query(ExecutionDeal).all()}
        assert set(rows) == {700001, 700002} and rows[700001].order_ticket == 800001
        assert rows[700001].position_id == "900001" and rows[700001].magic == 4242
        assert rows[700001].raw["fee"] == -0.5 and rows[700002].entry == "out"
        assert (
            rows[700001].strategy_version_id is None and rows[700001].execution_source is None
        )  # never guessed
    newest = max(d.time for d in health.deals)
    assert monitor.deal_since == newest - rec.DEAL_OVERLAP  # the next read starts from the cursor
    again = rec.record_all(db, monitors, now=now)[EA]["deals"]
    assert (again["imported"], again["matched"]) == (0, 2)
    # the broker reports another value for a recorded ticket: a conflict, never an overwrite
    gateway.sim.deals[1]["profit"] = 99.0
    now = loop.run_until_complete(monitor.poll_once(force=True)).checked_at
    conflict = rec.record_all(db, monitors, now=now)[EA]["deals"]
    assert conflict["conflict"] == 1 and conflict["imported"] == 0
    with db.session() as s:
        assert float(s.get(ExecutionDeal, rows[700002].id).profit) == 12.5
    # a recorded deal the broker no longer lists inside the read window
    gateway.sim.deals.pop(1)
    now = loop.run_until_complete(monitor.poll_once(force=True)).checked_at
    assert rec.record_all(db, monitors, now=now)[EA]["deals"]["ledger_only"] == 1
    loop.run_until_complete(monitors.close())


def test_a_stale_or_other_account_never_compares_deals(loop: asyncio.AbstractEventLoop, db: Database,
                                                      gateway: FakeGateway) -> None:  # fmt: skip
    monitors = TerminalMonitors.build({EA: config(EA, gateway.url)}, lambda: None)
    health = loop.run_until_complete(monitors.monitors[EA].poll_once())
    now = health.checked_at
    with db.session() as s:
        ledger.bind_account(s, EA, "acc-ea", actor=None, reason="dev binding", now=now)
    stale = rec.record_all(db, monitors, now=now + timedelta(seconds=31))[EA]["deals"]
    assert stale["available"] is False and "identity stale" in stale["reason"]
    gateway.sim.account = {**gateway.sim.account, "login": 77009999}
    now = loop.run_until_complete(monitors.monitors[EA].poll_once(force=True)).checked_at
    other = rec.record_all(db, monitors, now=now)[EA]["deals"]
    assert other["available"] is False and "identity mismatch" in other["reason"]
    with db.session() as s:
        assert s.query(ExecutionDeal).count() == 0
    loop.run_until_complete(monitors.close())


def test_an_older_gateway_is_unsupported_and_primary_is_not_read_while_recording_is_off(
    loop: asyncio.AbstractEventLoop, gateway: FakeGateway, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_route(self: Any, since: Any = None) -> Any:
        raise DealsUnsupported("GET /deals: 404 Not Found")

    monkeypatch.setattr(Mt5GatewayBroker, "deals", no_route)
    monitors = TerminalMonitors.build({EA: config(EA, gateway.url)}, lambda: None)
    health = loop.run_until_complete(monitors.monitors[EA].poll_once())
    assert health.state == "connected" and health.deals_supported is False and health.deals is None
    out = rec.reconcile_deals(None, EA, health, None, None, now=health.checked_at, record=False)  # type: ignore[arg-type]
    assert out == {"available": False, "reason": rec.DEALS_UNSUPPORTED}
    loop.run_until_complete(monitors.close())
    primary = config("primary", gateway.url)
    off = TerminalMonitors.build({"primary": primary}, lambda: None)
    assert off.deal_reader("primary") is None
    assert rec.reconcile_deals(
        None, "primary", None, None, None, now=health.checked_at, record=False
    )["reason"] == (  # type: ignore[arg-type]
        rec.DEALS_NOT_READ_PRIMARY
    )
    on = TerminalMonitors.build({"primary": primary}, lambda: None, primary_deals=True)
    reader = on.deal_reader("primary")
    assert (
        reader is not None and reader.deals_only and not on.monitors
    )  # deals only; no second full monitor

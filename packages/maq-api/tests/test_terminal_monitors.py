"""MT-5: per-terminal gateway configuration, independent monitors, fail-closed identity, permissions and reconciliation.

The gateways are the real gateway app (``maq_mt5_gateway``) on local sockets, each backed by its own simulated MT5
terminal. They are isolated development gateways: no broker, no MT5 installation, no network. SYNTHETIC accounts only.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api import execution_ledger as ledger
from maq_api import terminal_gateways as tg
from maq_api.db.models import AccountPositionSnapshot, BrokerAccount, TradingTerminal
from maq_api.db.session import Database
from maq_api.services import terminal_reconcile as rec
from maq_api.services.terminal_monitor import TerminalMonitor, TerminalMonitors, TerminalRefused
from maq_api.settings import ApiSettings, SettingsError
from maq_api.terminals import assess, binding
from tests.fakes import mt5 as c

from .test_api_gateway_link import TOKEN, FakeGateway, free_port, make_terminal

EA = "ea-scalping"


def config(terminal_id: str, url: str, **kw: Any) -> tg.TerminalGatewayConfig:
    return tg.TerminalGatewayConfig(
        terminal_id, url, TOKEN, timeout_seconds=2.0, heartbeat_max_age_seconds=30, **kw
    )


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    """One event loop per test: a gateway client stays bound to the loop it was opened on."""
    event_loop = asyncio.new_event_loop()
    yield event_loop
    event_loop.close()


@pytest.fixture
def gateways() -> Iterator[tuple[FakeGateway, FakeGateway]]:
    a, b = make_terminal(), make_terminal()
    a.account = {**a.account, "server": "Sim-Demo", "login": 77001234}
    b.account = {**b.account, "server": "Sim2-Demo", "login": 88005678}
    first, second = FakeGateway(a, free_port()), FakeGateway(b, free_port())
    first.start()
    second.start()
    yield first, second
    first.stop()
    second.stop()


# ---------------------------------------------------------------------------- configuration
def write(tmp_path: Path, name: str, content: str) -> str:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)
    return str(path)


def settings_with(tmp_path: Path, terminals: list[dict[str, Any]], **kw: Any) -> ApiSettings:
    base = ApiSettings.from_env({"MAQ_HOME": str(tmp_path)})
    from dataclasses import replace

    file = write(tmp_path, "gateways.json", json.dumps({"terminals": terminals}))
    return replace(base, terminal_gateways_file=file, **kw)


def test_primary_keeps_its_configuration_and_the_file_is_opt_in(tmp_path: Path) -> None:
    from dataclasses import replace

    base = replace(ApiSettings.from_env({"MAQ_HOME": str(tmp_path)}), gateway_url="https://mt5:8765",
                   gateway_token="primary-token-0123456789")  # fmt: skip
    configs = tg.load(base)
    assert list(configs) == ["primary"] and configs["primary"].source == "settings"
    assert tg.load(replace(base, gateway_url=None, gateway_token=None)) == {}
    assert "token" not in json.dumps(configs["primary"].view())


def test_a_terminal_file_entry_is_loaded_with_its_own_secret(tmp_path: Path) -> None:
    token = write(tmp_path, "tok", "ea-token-0123456789abcdef\n")
    s = settings_with(tmp_path, [{"terminal_id": EA, "url": "https://mt5-ea:8765", "token_file": token,
                                  "kill_switch_file": str(tmp_path / "ks"), "restrictions": ["halt_new"],
                                  "heartbeat_max_age_seconds": 45}])  # fmt: skip
    configs = tg.load(s)
    assert configs[EA].token == "ea-token-0123456789abcdef" and configs[EA].restrictions == {
        "halt_new"
    }
    assert configs[EA].heartbeat_max_age_seconds == 45 and "ea-token" not in repr(configs[EA])


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"allow_writes": True}, "unknown key"),
        ({"token": "inline-token-0123456789"}, "unknown key"),
        ({"terminal_id": "primary"}, "never by this file"),
        ({"terminal_id": "Bad_ID"}, "terminal_id must match"),
        ({"restrictions": ["unlock"]}, "restrictions must be a subset"),
        ({"heartbeat_max_age_seconds": 5}, "heartbeat_max_age_seconds"),
        ({"url": "ftp://mt5-ea"}, "gateway URL refused"),
        ({"url": "https://mt5:8765"}, "used by another terminal"),
        ({"token_file": "SAME_AS_PRIMARY"}, "token is used by another"),
    ],
)
def test_the_terminal_file_is_strict(tmp_path: Path, entry: dict[str, Any], message: str) -> None:
    good = write(tmp_path, "tok", "ea-token-0123456789abcdef")
    same = write(tmp_path, "same", "primary-token-0123456789")
    row = {"terminal_id": EA, "url": "https://mt5-ea:8765", "token_file": good, **entry}
    if row.get("token_file") == "SAME_AS_PRIMARY":
        row["token_file"] = same
    s = settings_with(
        tmp_path, [row], gateway_url="https://mt5:8765", gateway_token="primary-token-0123456789"
    )
    with pytest.raises(SettingsError, match=message):
        tg.load(s)


def test_two_terminals_never_share_a_gateway(tmp_path: Path) -> None:
    t1, t2 = (
        write(tmp_path, "t1", "token-one-0123456789ab"),
        write(tmp_path, "t2", "token-two-0123456789ab"),
    )
    rows = [{"terminal_id": EA, "url": "https://mt5-ea:8765", "token_file": t1},
            {"terminal_id": "ea-lab", "url": "https://mt5-ea:8765", "token_file": t2}]  # fmt: skip
    with pytest.raises(SettingsError, match="used by another terminal"):
        tg.load(settings_with(tmp_path, rows))
    rows[1]["url"], rows[1]["token_file"] = "https://mt5-lab:8765", t1
    with pytest.raises(SettingsError, match="token is used by another"):
        tg.load(settings_with(tmp_path, rows))


# ---------------------------------------------------------------------------- permissions
def test_terminal_permissions_only_tighten_the_global_locks(tmp_path: Path) -> None:
    flags = (False, True)
    restriction_sets = [frozenset(r) for n in range(len(tg.RESTRICTIONS) + 1)
                        for r in itertools.combinations(sorted(tg.RESTRICTIONS), n)]  # fmt: skip
    for locked, manual, auto, halted in itertools.product(flags, flags, flags, flags):
        locks = {"broker_writes_locked": locked, "manual_demo_writes_enabled": manual,
                 "auto_demo_writes_enabled": auto, "real_trading": False}  # fmt: skip
        globally = not locked and (manual or auto)
        loosest = tg.permissions(config(EA, "http://x"), locks=locks, halted=(False, "released"))[
            "effective"
        ]
        for restrictions in restriction_sets:
            cfg = config(EA, "http://x", restrictions=restrictions)
            eff = tg.permissions(cfg, locks=locks, halted=(halted, "x"))["effective"]
            assert eff["real"] is False
            for key, value in eff.items():
                assert not value or globally, (
                    locks,
                    restrictions,
                    key,
                )  # never more than the global locks
                assert not value or loosest[key], (
                    locks,
                    restrictions,
                    key,
                )  # never more than no restriction
    production = tg.permissions(config(EA, "http://x"))  # the code constants of this build
    assert production["global"]["broker_writes_locked"] is True
    assert not any(production["effective"].values())


def test_the_terminal_kill_switch_fails_closed(tmp_path: Path) -> None:
    assert tg.kill_switch_state(None)[0] is True
    assert tg.kill_switch_state(config(EA, "http://x"))[0] is True  # none configured
    path = tmp_path / "ks"
    cfg = config(EA, "http://x", kill_switch_file=str(path))
    assert tg.kill_switch_state(cfg) == (False, "terminal kill switch released")
    path.write_text("halt")
    assert tg.kill_switch_state(cfg) == (True, "terminal kill switch engaged")


# ---------------------------------------------------------------------------- independent monitors
def test_two_gateways_are_monitored_independently(loop: asyncio.AbstractEventLoop,
                                                  gateways: tuple[FakeGateway, FakeGateway]) -> None:  # fmt: skip
    first, second = gateways
    first.sim.add_position("XAUUSD.a", volume=0.2, price_open=2650.0, magic=0)
    a, b = TerminalMonitor(config(EA, first.url)), TerminalMonitor(config("ea-lab", second.url))
    ha, hb = loop.run_until_complete(a.poll_once()), loop.run_until_complete(b.poll_once())
    assert ha.state == hb.state == "connected", (ha.detail, hb.detail)
    assert ha.identity == {"server": "Sim-Demo", "login_masked": "*****234", "company": ha.identity["company"],
                           "account_kind": "demo"}  # fmt: skip
    assert hb.identity["server"] == "Sim2-Demo" and hb.identity["login_masked"] == "*****678"
    assert len(ha.positions) == 1 and hb.positions == [] and ha.gateway_execution == "locked"
    now = datetime.now(UTC)
    assert ha.live(now) and ha.view(now)["heartbeat_age_seconds"] is not None
    second.stop()  # one gateway disappears
    hb = loop.run_until_complete(b.poll_once(force=True))
    assert (
        hb.state in ("unavailable", "disconnected") and hb.positions is None and hb.account is None
    )
    assert hb.next_retry_at is not None and hb.consecutive_failures == 1
    assert not hb.live(datetime.now(UTC)) and hb.view(datetime.now(UTC))["positions_count"] is None
    ha = loop.run_until_complete(a.poll_once(force=True))  # the other terminal is untouched
    assert ha.state == "connected" and len(ha.positions) == 1
    # a missing heartbeat: no new answer for longer than the limit is stale, never connected
    later = now + timedelta(seconds=31)
    assert (
        not ha.live(later)
        and ha.view(later)["state"] == "stale"
        and ha.view(later)["account"] is None
    )
    loop.run_until_complete(a.close())


def test_an_account_change_or_a_real_account_keeps_nothing(loop: asyncio.AbstractEventLoop,
                                                           gateways: tuple[FakeGateway, FakeGateway]) -> None:  # fmt: skip
    first, _ = gateways
    first.sim.add_position("XAUUSD.a", volume=0.1, price_open=2650.0, magic=4242)
    monitor = TerminalMonitor(config(EA, first.url))
    health = loop.run_until_complete(monitor.poll_once())
    assert health.state == "connected" and len(health.positions) == 1
    first.sim.account = {**first.sim.account, "login": 77009999}
    first.sim.positions.clear()
    health = loop.run_until_complete(monitor.poll_once(force=True))
    assert health.identity_changes == 1 and health.identity["login_masked"] == "*****999"
    assert health.positions == []  # re-read for the new account, nothing carried over
    first.sim.account = {**first.sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_REAL}
    health = loop.run_until_complete(monitor.poll_once(force=True))
    assert health.state in ("rejected", "error", "disconnected") and health.positions is None
    assert health.account is None and not health.live(datetime.now(UTC))
    loop.run_until_complete(monitor.close())


def test_selection_is_explicit_with_more_than_one_terminal(
    gateways: tuple[FakeGateway, FakeGateway],
) -> None:
    first, second = gateways
    one = TerminalMonitors.build({EA: config(EA, first.url)}, lambda: None)
    assert one.select(None) == EA
    both = TerminalMonitors.build({EA: config(EA, first.url), "ea-lab": config("ea-lab", second.url)},
                                  lambda: None, primary_heartbeat_max_age=60)  # fmt: skip
    with pytest.raises(TerminalRefused, match="explicit_terminal_required"):
        both.select(None)
    with pytest.raises(TerminalRefused, match="terminal_not_configured"):
        both.select("nope")
    assert both.select("primary") == "primary" and both.health("nope").configured is False


# ---------------------------------------------------------------------------- identity, reconciliation, recording
@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{tmp_path / 'mt5.db'}")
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
        s.add(
            BrokerAccount(
                id="acc-other",
                label="other",
                server="Sim-Demo",
                login="77005555",
                account_kind="demo",
            )
        )
    yield database
    database.dispose()


def test_identity_reconciliation_and_opt_in_recording(loop: asyncio.AbstractEventLoop, db: Database,
                                                      gateways: tuple[FakeGateway, FakeGateway]) -> None:  # fmt: skip
    first, _ = gateways
    first.sim.add_position("XAUUSD.a", volume=0.2, price_open=2650.0, magic=0)
    first.sim.add_position("XAUUSD.a", volume=0.1, price_open=2651.0, magic=4242)
    monitors = TerminalMonitors.build({EA: config(EA, first.url)}, lambda: None)
    loop.run_until_complete(monitors.monitors[EA].poll_once())
    now = datetime.now(UTC)
    with db.session() as s:  # unbound: nothing is compared or recorded
        health = monitors.health(EA)
        check = assess(None, installed=True, health=health, now=now)
        assert check.status == "unbound"
        assert (
            rec.reconcile(s, EA, health, None, check, now=now, record=True)["snapshot"]["recorded"]
            is False
        )
    with db.session() as s:
        ledger.bind_account(s, EA, "acc-ea", actor=None, reason="dev binding", now=now)
    with db.session() as s:
        bound = binding(s, EA)
        check = assess(bound, installed=True, health=monitors.health(EA), now=now)
        assert check.status == "verified"
        out = rec.reconcile(
            s, EA, monitors.health(EA), bound, check, now=now
        )  # a read never records
        assert out["snapshot"] == {"recorded": False, "reason": "a read never records"}
        assert out["positions"]["count"] == 2 and out["positions"]["attributed"] == 0
        reasons = {i["magic"]: i["unattributed_reason"] for i in out["positions"]["items"]}
        assert "magic 0" in reasons[0] and "no strategy with this magic" in reasons[4242]
        assert out["deals"] == {"available": False, "reason": "no deal reader for this terminal"}
        assert out["closed"]["available"] is True and out["closed"]["not_in_ledger"] == 0
    first_run = rec.record_all(db, monitors, now=now)
    assert first_run[EA]["snapshot"] == {"recorded": True, "reason": None}
    assert (
        rec.record_all(db, monitors, now=now)[EA]["snapshot"]["reason"] == "unchanged (throttled)"
    )
    # a heartbeat older than the limit: stale, nothing is recorded
    late = rec.record_all(db, monitors, now=now + timedelta(seconds=31))
    assert late[EA]["identity"] == "stale" and late[EA]["snapshot"]["recorded"] is False
    # the terminal reports another account than its binding: mismatch, fail closed
    with pytest.raises(ledger.LedgerRefused, match="binding_too_soon"), db.session() as s:
        ledger.bind_account(s, EA, "acc-other", actor=None, reason="same instant", now=now)
    with db.session() as s:
        ledger.bind_account(
            s,
            EA,
            "acc-other",
            actor=None,
            reason="rebind to another account",
            now=now + timedelta(seconds=1),
        )
    mismatch = rec.record_all(db, monitors, now=now)
    assert (
        mismatch[EA]["identity"] == "mismatch" and mismatch[EA]["positions"]["available"] is False
    )
    with db.session() as s:
        rows = s.query(AccountPositionSnapshot).all()
        assert len(rows) == 1 and rows[0].account_id == "acc-ea"  # never a cross-account snapshot
    loop.run_until_complete(monitors.close())


def test_a_position_is_attributed_to_the_run_that_opened_it(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from maq_api.ea.ownership import Run

    at = datetime(2031, 3, 5, 10, tzinfo=UTC)
    monkeypatch.setattr(rec.ownership, "runs", lambda s, t: [Run("pf-1", 1, "a" * 64, 4242, at - timedelta(hours=1), None)])
    position = SimpleNamespace(position_id="1", symbol="XAUUSD", side=SimpleNamespace(value="buy"), volume=0.1,
                               magic=4242, open_time=at)  # fmt: skip
    [row] = rec.attribute_positions(None, EA, [position])  # type: ignore[arg-type]
    assert row["attribution"] == {
        "execution_source": "ea",
        "portfolio_id": "pf-1",
        "strategy_version_id": "a" * 64,
    }


# ---------------------------------------------------------------------------- the endpoint
def test_the_endpoint_shows_each_terminal_on_its_own(make_client: Callable[..., TestClient], tmp_path: Path,
                                                     loop: asyncio.AbstractEventLoop,
                                                     gateways: tuple[FakeGateway, FakeGateway]) -> None:  # fmt: skip
    first, _ = gateways
    token = write(tmp_path, "ea-token", TOKEN)
    file = write(tmp_path, "gw.json", json.dumps({"terminals": [
        {"terminal_id": EA, "url": first.url, "token_file": token, "heartbeat_max_age_seconds": 30}]}))  # fmt: skip
    client = make_client(terminal_gateways_file=file)
    context = client.app.state.context  # type: ignore[attr-defined]
    loop.run_until_complete(context.terminals.monitors[EA].poll_once())
    data = client.get("/api/v1/terminals").json()
    ea = next(t for t in data["terminals"] if t["terminal_id"] == EA)
    assert EA in data["configured_gateways"] and ea["monitor"]["state"] == "connected"
    assert (
        ea["identity"]["status"] == "not_installed"
    )  # declared in code, not registered: never verified
    assert ea["exposure"] is None and ea["permissions"]["effective"]["new_orders"] is False
    assert ea["gateway"]["heartbeat_max_age_seconds"] == 30 and "token" not in json.dumps(
        ea["gateway"]
    )
    detail = client.get(f"/api/v1/terminals/{EA}").json()
    assert detail["reconciliation"]["positions"]["available"] is False
    assert detail["monitor"]["identity"]["server"] == "Sim-Demo"
    loop.run_until_complete(context.terminals.close())


# ---------------------------------------------------------------------------- stored link states (MT-1)
def test_each_terminal_stores_its_own_link_state_on_change(
    tmp_path: Path, gateways: tuple[FakeGateway, FakeGateway], loop: asyncio.AbstractEventLoop
) -> None:
    from sqlalchemy import select

    from maq_api.db.models import BrokerStatus, SystemEvent
    from maq_api.services.events import EventRecorder

    _, second = gateways
    db = Database(f"sqlite:///{tmp_path / 's.db'}")
    db.upgrade()
    monitors = TerminalMonitors.build({EA: config(EA, second.url)}, lambda: None)
    recorder = EventRecorder(1000)
    assert monitors.record_states(db, recorder) == 0  # not polled yet is not a state
    loop.run_until_complete(monitors.monitors[EA].poll_once())
    assert monitors.record_states(db, recorder) == 1 and monitors.record_states(db, recorder) == 0
    assert monitors.record_states(db, recorder, datetime.now(UTC) + timedelta(minutes=5)) == 1  # it stopped polling
    second.stop()
    loop.run_until_complete(monitors.monitors[EA].poll_once(force=True))
    assert monitors.record_states(db, recorder) == 1
    with db.session() as session:
        rows = [(r.venue, r.state) for r in session.scalars(select(BrokerStatus).order_by(BrokerStatus.id))]
        events = session.scalars(select(SystemEvent.code).order_by(SystemEvent.id)).all()
    assert [s for _, s in rows][:2] == ["connected", "stale"] and rows[2][1] in ("disconnected", "unavailable")
    assert {v for v, _ in rows} == {"mt5:ea-scalping"}
    assert events == ["terminal_connected", "terminal_stale"]  # one event per loss, however the link flaps afterwards
    later = datetime.now(UTC) + timedelta(minutes=11)
    assert monitors.record_states(db, recorder, later) == 1  # repeated, so that an old row means a silent api
    assert TerminalMonitors.build({}, lambda: None).record_states(db, recorder) == 0  # the terminal left the configuration
    with db.session() as session:
        assert session.scalars(select(BrokerStatus.state).order_by(BrokerStatus.id.desc())).first() == "not_configured"
    loop.run_until_complete(monitors.close())
    db.dispose()


def test_the_running_api_stores_the_second_terminals_state(
    tmp_path: Path, gateways: tuple[FakeGateway, FakeGateway]
) -> None:
    """The real start-up with its background tasks, not a direct call."""
    import time
    from dataclasses import replace

    from sqlalchemy import select

    from maq_api.app import create_app
    from maq_api.db.models import BrokerStatus

    token = write(tmp_path, "ea-token", TOKEN)
    settings = settings_with(tmp_path, [{"terminal_id": EA, "url": gateways[1].url, "token_file": token}])
    settings = replace(settings, database_url=f"sqlite:///{tmp_path / 'run.db'}", background_tasks=True)
    with TestClient(create_app(settings)) as client:
        database = client.app.state.context.database  # type: ignore[attr-defined]
        deadline = time.monotonic() + 20
        states: list[tuple[str, str]] = []
        while not states and time.monotonic() < deadline:
            time.sleep(0.2)
            with database.session() as session:
                states = [(r.venue, r.state) for r in session.scalars(select(BrokerStatus)) if r.venue.startswith("mt5:")]
    assert states == [("mt5:ea-scalping", "connected")]


@pytest.mark.skipif(not os.environ.get("MAQ_TEST_POSTGRES_URL"), reason="set MAQ_TEST_POSTGRES_URL (database name *_test)")
def test_the_host_check_measures_an_outage_from_its_beginning() -> None:
    """The host tool's own query on PostgreSQL: a link that changes between two bad states is still one outage."""
    from sqlalchemy import text

    from deploy.techi_ops.monitor import SCALPING_QUERY, TERMINALS_QUERY
    from maq_api.db.models import BrokerStatus

    from .test_migrations_roundtrip import postgres_guard, reset_postgres

    url = os.environ["MAQ_TEST_POSTGRES_URL"]
    reset_postgres(postgres_guard(url))
    db = Database(url)
    db.upgrade()
    now = datetime.now(UTC)

    def ask() -> dict[str, Any]:
        with db.session() as session:
            return session.execute(text(TERMINALS_QUERY)).scalar_one()["terminals"] or {}

    assert ask() == {}
    rows = [("mt5:a", "connected", 200), *(("mt5:a", "disconnected" if n % 2 else "unavailable", 120 - 4 * n) for n in range(30)),
            ("mt5:b", "disconnected", 50), ("mt5:b", "connected", 40), ("mt5:back", "disconnected", 9000), ("mt5:back", "not_configured", 8000), ("mt5:back", "disconnected", 1), ("mt5:gone", "disconnected", 90), ("mt5:gone", "not_configured", 80),
            ("mt5-gateway", "disconnected", 500)]  # fmt: skip
    with db.session() as session:
        for venue, state, minutes in rows:
            session.add(BrokerStatus(venue=venue, state=state, ts=now - timedelta(minutes=minutes)))
            session.flush()
    found = ask()
    assert found.pop("mt5:back")["age_s"] < 120  # configured again a minute ago: the old outage is over
    assert set(found) == {"mt5:a", "mt5:b"} and found["mt5:b"]["state"] == "connected"
    assert found["mt5:a"]["state"] == "disconnected" and 119 < found["mt5:a"]["age_s"] / 60 < 121 and found["mt5:a"]["seen_s"] / 60 < 5
    with db.session() as session:
        assert session.execute(text(SCALPING_QUERY)).scalar_one() == {"status": None, "overdue": 0, "open": 0}
    db.dispose()


def test_the_running_api_closes_the_last_terminal_that_left(tmp_path: Path) -> None:
    """No further terminal is configured any more: exactly then nobody else would end its last row."""
    import time
    from dataclasses import replace

    from sqlalchemy import select

    from maq_api.app import create_app
    from maq_api.db.models import BrokerStatus

    settings = replace(ApiSettings.from_env({"MAQ_HOME": str(tmp_path)}), database_url=f"sqlite:///{tmp_path / 'left.db'}", background_tasks=True)
    db = Database(settings.database_url)
    db.upgrade()
    with db.session() as session:
        session.add(BrokerStatus(venue="mt5:ea-scalping", state="connected", ts=datetime.now(UTC) - timedelta(hours=1)))
    db.dispose()
    with TestClient(create_app(settings)) as client:
        database = client.app.state.context.database  # type: ignore[attr-defined]
        deadline, states = time.monotonic() + 20, ["connected"]
        while states[-1] == "connected" and time.monotonic() < deadline:
            time.sleep(0.2)
            with database.session() as session:
                states = list(session.scalars(select(BrokerStatus.state).where(BrokerStatus.venue == "mt5:ea-scalping").order_by(BrokerStatus.id)))
    assert states == ["connected", "not_configured"]


def test_a_rejected_account_is_always_an_event(tmp_path: Path) -> None:
    from sqlalchemy import select

    from maq_api.db.models import BrokerStatus, SystemEvent
    from maq_api.services.events import EventRecorder

    db = Database(f"sqlite:///{tmp_path / 'r.db'}")
    db.upgrade()
    monitors = TerminalMonitors.build({EA: config(EA, "http://127.0.0.1:1")}, lambda: None)
    health = monitors.monitors[EA].health
    for state in ("disconnected", "rejected"):
        health.state, health.consecutive_failures = state, health.consecutive_failures + 1
        monitors.record_states(db, EventRecorder(1000))
    later = datetime.now(UTC)
    for n in range(1, 7):  # an hour of the same rejection: the row is repeated, the event is not
        monitors.record_states(db, EventRecorder(1000), later + timedelta(minutes=10 * n, seconds=n))
    for state in ("disconnected", "rejected"):  # rejected again after something else: that is news
        health.state = state
        monitors.record_states(db, EventRecorder(1000), later + timedelta(minutes=70))
    with db.session() as session:
        assert session.scalars(select(SystemEvent.code).order_by(SystemEvent.id)).all() == ["terminal_disconnected", "terminal_rejected", "terminal_rejected"]
        assert len(session.scalars(select(BrokerStatus.id).where(BrokerStatus.state == "rejected")).all()) == 8
    db.dispose()

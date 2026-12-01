"""MT-1..MT-3 over migration 0021 (SQLite here; PostgreSQL in test_execution_ledger_postgres.py). Isolated fixtures and
a mock gateway snapshot only: no broker, no order, no production balance."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DatabaseError, IntegrityError

from maq_api import execution_ledger as ledger
from maq_api import terminals
from maq_api.db.models import (
    AccountRiskLimit,
    BrokerAccount,
    ConfigAuditEvent,
    ExecutionDeal,
    TerminalAccountBinding,
    TradingTerminal,
)
from maq_api.db.session import Database
from maq_api.execution_ledger import LedgerRefused
from maq_api.terminals import IdentityCheck

NOW = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
VERIFIED = IdentityCheck("verified", "ok")


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{tmp_path / 'mt.db'}")
    database.upgrade()
    with database.session() as s:
        s.add(BrokerAccount(id="acc-1", label="IC demo", server="ICMarketsSC-Demo", login="12345361", is_active=True,
                            account_kind="demo"))  # fmt: skip
        s.add(BrokerAccount(id="acc-2", label="second demo", server="ICMarketsSC-Demo", login="77777001",
                            account_kind="demo"))  # fmt: skip
        s.add(BrokerAccount(id="acc-real", label="real", server="ICMarketsSC-Live", login="99999001",
                            account_kind="real"))  # fmt: skip
    yield database
    database.dispose()


def refused(code: str, error: pytest.ExceptionInfo[Any]) -> None:
    assert error.value.code == code, str(error.value)


def bind(db: Database, account: str = "acc-1", terminal: str = "primary") -> None:
    with db.session() as s:
        ledger.bind_account(s, terminal, account, actor=None, reason="gateway login", now=NOW)


# ---------------------------------------------------------------------------- MT-1 schema facts
def test_the_migration_seeds_only_the_primary_terminal_and_refuses_real_installation(
    db: Database,
) -> None:
    with db.session() as s:
        rows = s.scalars(select(TradingTerminal)).all()
        assert [(t.id, t.role, t.environment, t.installed) for t in rows] == [
            ("primary", "ai_quant", "demo", True)
        ]
        assert (
            s.scalars(select(TerminalAccountBinding)).all() == []
        )  # no account is bound by the migration
    with pytest.raises(IntegrityError), db.session() as s:
        s.add(
            TradingTerminal(
                id="real-1", role="ea_scalping", label="r", environment="real", installed=True
            )
        )
    with db.session() as s:  # REAL is representable while not installed
        s.add(
            TradingTerminal(
                id="real-1", role="ea_scalping", label="r", environment="real", installed=False
            )
        )
    with pytest.raises(IntegrityError), db.session() as s:
        s.add(AccountRiskLimit(account_id="acc-1", scope="ea", max_risk_per_trade=0.0025, max_open_risk=0.01,
                               max_account_drawdown=0.03, max_exposure_lots=1, max_positions=1, enforced=True))  # fmt: skip


def test_registry_rows_are_never_deleted_and_bindings_close_once(db: Database) -> None:
    bind(db)
    with db.session() as s:  # one row in each append-only table (row triggers fire on rows)
        ledger.record_deal(s, "primary", "acc-1", DEAL, environment="demo", now=NOW)
        s.add(AccountRiskLimit(account_id="acc-1", scope="ea", max_risk_per_trade=0.0025, max_open_risk=0.01,
                               max_account_drawdown=0.03, max_exposure_lots=1, max_positions=1))  # fmt: skip
    for statement in ("DELETE FROM trading_terminals", "UPDATE trading_terminals SET role = 'ea_scalping'",
                      "DELETE FROM terminal_account_bindings", "UPDATE terminal_account_bindings SET account_id = 'acc-2'",
                      "DELETE FROM account_risk_limits", "UPDATE execution_deals SET profit = 0"):  # fmt: skip
        with pytest.raises(DatabaseError), db.engine.begin() as c:
            c.execute(text(statement))


# ---------------------------------------------------------------------------- MT-2 bindings
def test_binding_is_audited_one_live_per_terminal_and_per_account(db: Database) -> None:
    bind(db)
    with db.session() as s:
        live = ledger.live_binding(s, "primary")
        assert live is not None and live.account_id == "acc-1" and live.audit_event_id is not None
        assert s.get(ConfigAuditEvent, live.audit_event_id).action == "terminal.bind_account"  # type: ignore[union-attr]
        again = ledger.bind_account(s, "primary", "acc-1", actor=None, reason="same", now=NOW)
        assert again.id == live.id  # idempotent
    with db.session() as s:  # re-bind closes the previous binding
        ledger.bind_account(
            s, "primary", "acc-2", actor=None, reason="switch", now=NOW + timedelta(hours=1)
        )
    with db.session() as s:
        history = s.scalars(
            select(TerminalAccountBinding).order_by(TerminalAccountBinding.id)
        ).all()
        assert [(b.account_id, b.unbound_at is not None) for b in history] == [
            ("acc-1", True),
            ("acc-2", False),
        ]
        s.add(
            TradingTerminal(
                id="ea-scalping", role="ea_scalping", label="EA", environment="demo", installed=True
            )
        )
    with pytest.raises(LedgerRefused) as error, db.session() as s:
        ledger.bind_account(s, "ea-scalping", "acc-2", actor=None, reason="cross", now=NOW)
    refused("account_bound_elsewhere", error)


@pytest.mark.parametrize(
    ("terminal", "account", "code"),
    [("nope", "acc-1", "unknown_terminal"), ("primary", "acc-real", "real_prohibited"),
     ("primary", "missing", "unknown_account")],
)  # fmt: skip
def test_binding_fails_closed(db: Database, terminal: str, account: str, code: str) -> None:
    with pytest.raises(LedgerRefused) as error, db.session() as s:
        ledger.bind_account(s, terminal, account, actor=None, reason="test", now=NOW)
    refused(code, error)


# ---------------------------------------------------------------------------- MT-2 snapshots, deals, orders
def position(**kw: Any) -> Any:
    base = {"position_id": "1001", "symbol": "XAUUSD", "side": SimpleNamespace(value="buy"), "volume": 0.1,
            "magic": 75000101, "profit": 12.0, "swap": 0.0, "commission": -0.35}  # fmt: skip
    return SimpleNamespace(**{**base, **kw})


def test_snapshots_need_a_verified_fresh_identity_and_are_throttled(db: Database) -> None:
    bind(db)
    with db.session() as s:
        first = ledger.record_position_snapshot(s, "primary", "acc-1", identity=VERIFIED, observed_at=NOW,
                                                positions=[position()], equity=20000.0, now=NOW)  # fmt: skip
        assert first is not None and first.positions[0]["magic"] == 75000101
        assert (
            ledger.record_position_snapshot(
                s,
                "primary",
                "acc-1",
                identity=VERIFIED,
                observed_at=NOW + timedelta(seconds=30),
                positions=[position()],
                now=NOW + timedelta(seconds=30),
            )
            is None
        )  # unchanged, throttled
        changed = ledger.record_position_snapshot(s, "primary", "acc-1", identity=VERIFIED,
                                                  observed_at=NOW + timedelta(seconds=40), positions=[position(volume=0.2)],
                                                  now=NOW + timedelta(seconds=40))  # fmt: skip
        assert changed is not None
    for kw, code in (({"identity": IdentityCheck("mismatch", "x")}, "identity_unverified"),
                     ({"observed_at": NOW - timedelta(minutes=5)}, "stale_snapshot")):  # fmt: skip
        args = {
            "identity": VERIFIED,
            "observed_at": NOW,
            "positions": [position()],
            "now": NOW,
            **kw,
        }
        with pytest.raises(LedgerRefused) as error, db.session() as s:
            ledger.record_position_snapshot(s, "primary", "acc-1", **args)
        refused(code, error)
    with pytest.raises(LedgerRefused) as error, db.session() as s:
        ledger.record_position_snapshot(
            s, "primary", "acc-2", identity=VERIFIED, observed_at=NOW, positions=[], now=NOW
        )
    refused("cross_account_refused", error)


DEAL = {"ticket": 555001, "symbol": "XAUUSD", "side": "buy", "entry": "in", "volume": 0.1, "price": 2650.5,
        "profit": 0.0, "commission": -0.35, "magic": 75000101, "time_utc": "2026-12-01T17:00:00Z"}  # fmt: skip


def test_deals_are_duplicate_proof_and_never_cross_accounts(db: Database) -> None:
    bind(db)
    with db.session() as s:
        status, row = ledger.record_deal(s, "primary", "acc-1", DEAL, environment="demo", execution_source="ea",
                                         strategy_version_id="v" * 64, now=NOW)  # fmt: skip
        assert status == "imported" and row.magic == 75000101
        assert (
            ledger.record_deal(s, "primary", "acc-1", DEAL, environment="demo", now=NOW)[0]
            == "unchanged"
        )
    for kw, code in (({"deal": {**DEAL, "profit": 5.0}}, "deal_conflict"),
                     ({"environment": "real"}, "real_prohibited"),
                     ({"account": "acc-2"}, "cross_account_refused"),
                     ({"deal": {k: v for k, v in DEAL.items() if k != "price"}}, "incomplete_deal")):  # fmt: skip
        with pytest.raises(LedgerRefused) as error, db.session() as s:
            ledger.record_deal(s, "primary", kw.get("account", "acc-1"), kw.get("deal", DEAL),
                               environment=kw.get("environment", "demo"), now=NOW)  # fmt: skip
        refused(code, error)
    with db.session() as s:
        assert len(s.scalars(select(ExecutionDeal)).all()) == 1


def test_order_events_are_idempotent_and_ea_orders_carry_magic(db: Database) -> None:
    bind(db)
    common = {"client_order_id": "techi-0001-abc", "symbol": "XAUUSD", "side": "buy", "volume": 0.1,
              "environment": "demo", "now": NOW}  # fmt: skip
    with db.session() as s:
        assert ledger.record_order_event(s, "primary", "acc-1", state="requested", execution_source="strategy_router",
                                         strategy_version_id="v" * 64, **common)[0] == "imported"  # fmt: skip
        assert ledger.record_order_event(s, "primary", "acc-1", state="requested", execution_source="strategy_router",
                                         **common)[0] == "unchanged"  # fmt: skip
    with pytest.raises(LedgerRefused) as error, db.session() as s:
        ledger.record_order_event(
            s, "primary", "acc-1", state="requested", execution_source="ea", **common
        )
    refused("magic_required", error)
    with pytest.raises(LedgerRefused) as error, db.session() as s:
        ledger.record_order_event(s, "primary", "acc-1", state="requested", execution_source="strategy_router",
                                  **{**common, "client_order_id": "x"})  # fmt: skip
    refused("invalid_client_order_id", error)


# ---------------------------------------------------------------------------- MT-3 views
def snapshot(server: str = "ICMarketsSC-Demo") -> Any:
    return SimpleNamespace(state=SimpleNamespace(value="connected"), checked_at=NOW, last_ok_at=NOW, latency_ms=10.0,
                           positions=[position()],
                           identity=SimpleNamespace(server=server, login_masked="*****361", account_kind="demo"))  # fmt: skip


def test_the_view_is_unbound_until_a_binding_is_recorded(db: Database) -> None:
    with db.session() as s:
        data = terminals.view(s, snapshot(), now=NOW)
        primary = data["terminals"][0]
        assert (
            primary["identity"]["status"] == "unbound"
            and data["routing"]["implicit_refusal"] == "terminal_unbound"
        )
        assert data["legacy_active_account"]["account_id"] == "acc-1"  # a hint, never a binding
    bind(db)
    with db.session() as s:
        data = terminals.view(s, snapshot(), now=NOW)
        assert (
            data["terminals"][0]["identity"]["status"] == "verified"
            and data["routing"]["implicit_route"] == "primary"
        )
        assert (
            terminals.view(s, snapshot("Other"), now=NOW)["terminals"][0]["identity"]["status"]
            == "mismatch"
        )


def test_the_detail_shows_genuine_data_and_says_when_none_exists(db: Database) -> None:
    with db.session() as s:
        empty = terminals.detail(s, None, "primary", now=NOW)
        assert (
            empty is not None and empty["positions"]["available"] is False and empty["deals"] == []
        )
        assert empty["performance"]["available"] is False and empty["risk"]["declared_limits"] == []
        assert empty["risk"]["current_settings"]["ai_quant"]["default_risk_per_trade"] == 0.01
    bind(db)
    with db.session() as s:
        ledger.record_position_snapshot(
            s,
            "primary",
            "acc-1",
            identity=VERIFIED,
            observed_at=NOW,
            positions=[position()],
            now=NOW,
        )
        ledger.record_deal(
            s, "primary", "acc-1", DEAL, environment="demo", strategy_version_id="v" * 64, now=NOW
        )
        s.add(AccountRiskLimit(account_id="acc-1", scope="ea", max_risk_per_trade=0.0025, max_open_risk=0.01,
                               max_account_drawdown=0.03, max_exposure_lots=1, max_positions=1))  # fmt: skip
    with db.session() as s:
        d = terminals.detail(s, snapshot(), "primary", now=NOW + timedelta(minutes=10))
        assert d is not None and d["positions"]["available"] and d["positions"]["stale"] is True
        assert d["performance"]["by_strategy"] == {"v" * 64: {"deals": 1, "net": -0.35}}
        assert (
            d["risk"]["declared_limits"][0]["enforced"] is False and len(d["binding_history"]) == 1
        )
        assert terminals.detail(s, None, "nope") is None


def test_the_detail_endpoint_is_authenticated_and_read_only(client: Any, make_client: Any) -> None:
    assert client.get("/api/v1/terminals/primary").json()["terminal_id"] == "primary"
    assert client.get("/api/v1/terminals/unknown-1").status_code == 404
    assert make_client(authenticated=False).get("/api/v1/terminals/primary").status_code == 401
    assert client.post("/api/v1/terminals/primary", json={}).status_code in {403, 405}

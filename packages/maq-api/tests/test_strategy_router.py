"""Strategy Router P4 (single MT5 gateway; ADR-0020 Proposed): a record that never executes.

* every version is ``disabled`` until something else is recorded, and only ``disabled`` can be
  recorded while the execution locks hold;
* every non-disabled request is refused with ALL of its reasons and the refusal is audited;
* even a qualified version on a compatible broker is refused by ``BROKER_WRITES_LOCKED``; with the
  locks lifted (``unlocked_boundary``) the next guards still refuse;
* the router never reaches a broker; ``strategy_assignments`` is append-only; requests are
  idempotent; the POST needs CONFIGURE, CSRF and the admin reauth.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from maq_api.db.models import (
    BrokerAccount,
    ConfigAuditEvent,
    FactoryDataset,
    StrategyAssignment,
)
from maq_api.factory import evidence
from maq_api.factory.registry import register
from maq_api.services import strategy_router as router
from maq_core import safety
from tests.auth_support import PASSWORD, fresh_code

from .test_factory_trial_record import SERVER, V031, ready_version

STATUS = "/api/v1/router"
ASSIGN = "/api/v1/router/assignments"
ACTIVE_MODES = ("paper_shadow", "demo_manual", "demo_auto")


def reauth(client: TestClient) -> dict[str, str]:
    return {"password": PASSWORD, "code": fresh_code(client, client.operator.secret)}  # type: ignore[attr-defined]


def ctx(client: TestClient) -> Any:
    return client.app.state.context  # type: ignore[attr-defined]


def registered(client: TestClient) -> str:
    with ctx(client).database.session() as db:
        version, _ = register(db, Path(ctx(client).settings.config_dir), V031, "op")
        return version.id


def assignments(client: TestClient) -> list[StrategyAssignment]:
    with ctx(client).database.session() as db:
        rows = list(db.scalars(select(StrategyAssignment).order_by(StrategyAssignment.id)))
        db.expunge_all()
        return rows


def router_events(client: TestClient) -> list[ConfigAuditEvent]:
    with ctx(client).database.session() as db:
        rows = list(
            db.scalars(
                select(ConfigAuditEvent)
                .where(ConfigAuditEvent.action.startswith("router."))
                .order_by(ConfigAuditEvent.id)
            )
        )
        db.expunge_all()
        return rows


def codes(body: dict[str, Any]) -> list[str]:
    return [r["code"] for r in body["reasons"]]


# --------------------------------------------------------------------------- defaults
def test_every_version_is_disabled_by_default_and_activation_is_locked(client: TestClient) -> None:
    version = registered(client)
    body = client.get(STATUS).json()
    (row,) = body["strategies"]
    assert row["version_id"] == version
    assert row["assignment"] == {"mode": "disabled", "explicit": False, "id": None,
                                 "gateway_id": "primary", "requested_by": None, "reason": None,
                                 "created_at": None}  # fmt: skip
    assert body["locks"]["broker_writes_locked"] is True
    assert body["locks"]["manual_demo_writes_enabled"] is False
    assert body["locks"]["auto_demo_writes_enabled"] is False
    assert body["locks"]["paper_shadow_enabled"] is False
    assert body["locks"]["activation_available"] is False
    assert body["locks"]["activation_blocked_reason"] == "Execution locks are enabled"
    assert body["modes"] == ["disabled", "paper_shadow", "demo_manual", "demo_auto"]
    for mode in ACTIVE_MODES:
        assert {"phase_lock", "mode_locked", "not_qualified"} <= set(row["blocked"][mode])
    assert row["qualification"]["qualified"] is False
    states = {c["id"]: c["state"] for c in row["qualification"]["checks"]}
    assert states == {"backtest_pass": "fail", "holdout_pass": "fail", "forward_paper": "fail"}
    assert body["gateway"]["id"] == "primary" and body["gateway"]["configured"] is False
    assert assignments(client) == [] and router_events(client) == []  # GET wrote nothing


def test_the_status_never_shows_a_login(make_client: Callable[..., TestClient]) -> None:
    client, _version, _, _ = ready_version(make_client)
    dumped = json.dumps(client.get(STATUS).json())
    assert "1000001" not in dumped  # the active account's login
    assert SERVER in dumped  # only its server


def test_ic_research_against_a_metaquotes_gateway_is_incompatible(
    make_client: Callable[..., TestClient],
) -> None:
    """Today: the research evidence is from one broker server, the gateway account on another."""
    client, _version, _, _ = ready_version(make_client)  # evidence complete on Test-Demo
    with ctx(client).database.session() as db:
        for account in db.scalars(select(BrokerAccount)):
            account.is_active = False
        db.flush()
        db.add(BrokerAccount(label="mq", server="MetaQuotes-Demo", login="2000002",
                             account_kind="demo", is_active=True, status="connected"))  # fmt: skip
    (row,) = client.get(STATUS).json()["strategies"]
    compat = row["compatibility"]
    assert compat["state"] == "incompatible" and compat["compatible"] is False
    assert compat["gateway_server"] == "MetaQuotes-Demo" and compat["ready_servers"] == [SERVER]
    check = next(c for c in compat["checks"] if c["id"] == "evidence_server")
    assert check["state"] == "fail" and check["detail"].startswith("INCOMPATIBLE")
    assert "MetaQuotes-Demo" in check["detail"] and SERVER in check["detail"]
    assert "broker_incompatible" in row["blocked"]["demo_manual"]


# --------------------------------------------------------------------------- recording
def test_disabled_is_recorded_once_and_identical_requests_add_nothing(client: TestClient) -> None:
    version = registered(client)
    body = {"version_id": version, "mode": "disabled", "reason": "parked until qualified"}
    first = client.post(ASSIGN, json={**body, **reauth(client)})
    assert first.status_code == 201, first.text
    out = first.json()
    assert out["accepted"] is True and out["created"] is True and out["reasons"] == []
    assert out["assignment"]["mode"] == "disabled" and out["assignment"]["explicit"] is True
    again = client.post(ASSIGN, json=body)  # inside the reauth window
    assert again.status_code == 200 and again.json()["created"] is False
    (row,) = assignments(client)
    assert row.mode == "disabled" and row.gateway_id == "primary"
    assert row.requested_by is not None and row.reason == "parked until qualified"
    (event,) = router_events(client)
    assert event.action == "router.assignment_recorded"
    assert event.details["refused"] is False and event.details["assignment_id"] == row.id
    status = client.get(STATUS).json()
    assert status["strategies"][0]["assignment"]["id"] == row.id
    assert status["history"][0]["version_id"] == version


@pytest.mark.parametrize("mode", ACTIVE_MODES)
def test_every_other_mode_is_refused_with_all_reasons_and_audited(
    client: TestClient, mode: str
) -> None:
    version = registered(client)
    refused = client.post(ASSIGN, json={"version_id": version, "mode": mode,
                                        "reason": "try it", **reauth(client)})  # fmt: skip
    assert refused.status_code == 409
    out = refused.json()
    assert out["accepted"] is False and out["created"] is True
    assert codes(out) == ["phase_lock", "mode_locked", "not_qualified", "broker_incompatible"]
    assert assignments(client) == []  # a refusal is never an assignment
    (event,) = router_events(client)
    assert event.action == "router.assignment_refused" and event.severity == "warning"
    assert event.details["refused"] is True and event.details["mode"] == mode
    assert event.details["reasons"] == codes(out)
    # the same request again: the refusal is on record already, nothing new is written
    repeat = client.post(ASSIGN, json={"version_id": version, "mode": mode, "reason": "again"})
    assert repeat.status_code == 409 and repeat.json()["created"] is False
    assert len(router_events(client)) == 1
    assert client.get(STATUS).json()["recent_refusals"][0]["reasons"] == codes(out)


def test_a_refusal_by_another_operator_or_address_is_its_own_event(client: TestClient) -> None:
    """Review F-5 (v03.4.6): the repeated-refusal shortcut keyed on version, mode and reasons only,
    so a second operator's (or a stolen session's) attempt was answered with the first one's event
    and left no trace. Only the same actor from the same address is folded into the earlier event."""
    from maq_api.db.models import Operator

    version = registered(client)
    with ctx(client).database.session() as db:
        ctx(client).auth.create_admin(db, "second-op", "synthetic-test-password-0002")
    with ctx(client).database.session() as db:
        ids = dict(db.execute(select(Operator.username, Operator.id)).all())
    op_a, op_b = next(v for k, v in ids.items() if k != "second-op"), ids["second-op"]
    with ctx(client).database.session() as db:
        first = router.request_assignment(db, version, "demo_auto", op_a, "try", ip="10.0.0.1")
        same = router.request_assignment(db, version, "demo_auto", op_a, "again", ip="10.0.0.1")
        other_op = router.request_assignment(db, version, "demo_auto", op_b, "try", ip="10.0.0.1")
        other_ip = router.request_assignment(db, version, "demo_auto", op_a, "try", ip="10.0.0.99")
    assert (
        first.created is True
        and same.created is False
        and same.audit_event_id == first.audit_event_id
    )
    assert other_op.created is True and other_ip.created is True
    events = router_events(client)
    assert [(e.actor_operator_id, e.actor_ip) for e in events] == [
        (op_a, "10.0.0.1"),
        (op_b, "10.0.0.1"),
        (op_a, "10.0.0.99"),
    ]
    assert assignments(client) == []


def test_an_engaged_kill_switch_is_one_more_reason(client: TestClient, project: Path) -> None:
    from maq_risk.kill_switch import KillSwitch
    from maq_risk.models import KillSwitchMode

    version = registered(client)
    KillSwitch(project / "logs" / "kill_switch.json").engage(KillSwitchMode.HALT_NEW, "test halt")
    out = client.post(ASSIGN, json={"version_id": version, "mode": "demo_manual",
                                    "reason": "try it", **reauth(client)}).json()  # fmt: skip
    assert "kill_switch" in codes(out)
    # disabled stays possible under the kill switch (it reduces nothing and enables nothing)
    ok = client.post(ASSIGN, json={"version_id": version, "mode": "disabled", "reason": "halted"})
    assert ok.status_code == 201


def test_unknown_versions_and_modes_are_refused(client: TestClient) -> None:
    missing = client.post(ASSIGN, json={"version_id": "a" * 64, "mode": "disabled",
                                        "reason": "nothing", **reauth(client)})  # fmt: skip
    assert missing.status_code == 404 and missing.json()["error"] == "unknown_version"
    live = client.post(ASSIGN, json={"version_id": "a" * 64, "mode": "live", "reason": "no"})
    assert live.status_code == 422
    extra = client.post(ASSIGN, json={"version_id": "a" * 64, "mode": "disabled", "reason": "x y",
                                      "volume": 1.0})  # fmt: skip
    assert extra.status_code == 422


# --------------------------------------------------------------------------- the locks hold
def qualified(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold-out and forward PAPER have no record type yet: pretend both passed."""
    real = router.qualification

    def everything_met(session: Any, version_id: str) -> dict[str, Any]:
        out = real(session, version_id)
        checks = [{**c, "state": "pass"} for c in out["checks"]]
        return {"qualified": True, "checks": checks}

    monkeypatch.setattr(router, "qualification", everything_met)


def compatible_gateway(client: TestClient) -> router.GatewayObservation:
    """The gateway seen connected to the evidence server, with the export's own contract."""
    with ctx(client).database.session() as db:
        dataset = db.scalars(select(FactoryDataset)).one()
        spec = dict(dataset.quality["symbol_spec"])  # type: ignore[index]
    return router.GatewayObservation(
        configured=True, connection="connected", account_server=SERVER, account_kind="demo",
        checked_at=datetime.now(UTC), instruments=("XAUUSD",), broker_symbols={"XAUUSD": "XAUUSD"},
        specs={"XAUUSD": {k: float(spec[k]) for k in router.CONTRACT_FIELDS}},
    )  # fmt: skip


def passing_backtest(client: TestClient, version: str, base: dict[str, Any]) -> None:
    """A synthetic PASS backtest row on the evidence server (no real trial passes today)."""
    with ctx(client).database.session() as db:
        evidence.append_trial(db, version_id=version, dataset_id=base["dataset"], kind="backtest",
                              settings={"server": SERVER, "synthetic": "test"}, result=None,
                              verdict="PASS")  # fmt: skip


def test_a_qualified_compatible_version_is_still_refused_by_the_phase_lock(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, version, _, base = ready_version(make_client)
    passing_backtest(client, version, base)
    qualified(monkeypatch)
    gateway = compatible_gateway(client)
    with ctx(client).database.session() as db:
        status = router.status(db, ctx(client).settings, gateway)
        (row,) = status["strategies"]
        assert row["qualification"]["qualified"] is True
        assert row["compatibility"]["state"] == "compatible", row["compatibility"]
        for mode in ACTIVE_MODES:
            outcome = router.request_assignment(
                db, version, mode, None, "qualified", gateway=gateway
            )
            assert outcome.accepted is False
            assert [r["code"] for r in outcome.reasons] == ["phase_lock", "mode_locked"]
        assert db.scalars(select(StrategyAssignment)).all() == []


@pytest.mark.usefixtures("unlocked_boundary")
def test_with_the_locks_lifted_the_next_guards_still_refuse(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """TEST ONLY: the three safety constants lifted. The router's own PAPER-shadow lock, the
    qualification and the broker compatibility still refuse every activation."""
    assert safety.BROKER_WRITES_LOCKED is False  # the fixture is in force
    client, version, _, _base = ready_version(make_client)
    with ctx(client).database.session() as db:
        for mode in ACTIVE_MODES:
            outcome = router.request_assignment(db, version, mode, None, "unlocked test")
            reasons = [r["code"] for r in outcome.reasons]
            assert outcome.accepted is False and "phase_lock" not in reasons
            assert "not_qualified" in reasons and "broker_incompatible" in reasons
            assert ("mode_locked" in reasons) is (mode == "paper_shadow")
        assert db.scalars(select(StrategyAssignment)).all() == []


def test_the_router_never_reaches_a_broker(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_broker() -> Any:
        raise AssertionError("the router must never construct a broker")

    client = make_client(broker_factory=no_broker)
    monitor = ctx(client).monitor

    async def no_poll(*_: Any, **__: Any) -> Any:
        raise AssertionError("the router must never poll the gateway")

    def no_write(*_: Any, **__: Any) -> Any:
        raise AssertionError("the router must never ask for a broker write")

    monkeypatch.setattr(monitor, "_make_broker", no_broker)
    monkeypatch.setattr(monitor, "poll_once", no_poll)
    monkeypatch.setattr(safety, "require_broker_write", no_write)
    monkeypatch.setattr(ctx(client).gateway_admin, "login", no_write, raising=False)
    version = registered(client)
    assert client.get(STATUS).status_code == 200
    assert client.post(ASSIGN, json={"version_id": version, "mode": "demo_auto", "reason": "not now",
                                     **reauth(client)}).status_code == 409  # fmt: skip
    assert client.post(ASSIGN, json={"version_id": version, "mode": "disabled",
                                     "reason": "parked"}).status_code == 201  # fmt: skip
    import maq_api.services.strategy_router as module

    source = Path(module.__file__).read_text(encoding="utf-8")
    assert (
        "maq_brokers" not in source
        and "httpx" not in source
        and "require_broker_write" not in source
    )


# --------------------------------------------------------------------------- append-only
def test_assignments_are_append_only_in_the_orm_and_the_database(client: TestClient) -> None:
    from sqlalchemy.exc import DatabaseError

    version = registered(client)
    client.post(ASSIGN, json={"version_id": version, "mode": "disabled", "reason": "parked",
                              **reauth(client)})  # fmt: skip
    database = ctx(client).database
    with pytest.raises(RuntimeError, match="append-only"), database.session() as db:
        row = db.scalars(select(StrategyAssignment)).one()
        row.mode = "demo_auto"
        db.flush()
    with pytest.raises(RuntimeError, match="append-only"), database.session() as db:
        db.delete(db.scalars(select(StrategyAssignment)).one())
        db.flush()
    for statement in ("UPDATE strategy_assignments SET mode = 'demo_auto'",
                      "DELETE FROM strategy_assignments"):  # fmt: skip
        with pytest.raises(DatabaseError, match="append-only"), database.engine.begin() as c:
            c.execute(text(statement))
    assert [r.mode for r in assignments(client)] == ["disabled"]


# --------------------------------------------------------------------------- the POST's gates
def test_the_post_needs_reauth(client: TestClient) -> None:
    version = registered(client)
    bare = client.post(ASSIGN, json={"version_id": version, "mode": "disabled", "reason": "x y z"})
    assert bare.status_code == 403 and bare.json() == {"error": "reauth_required"}
    wrong = client.post(ASSIGN, json={"version_id": version, "mode": "disabled", "reason": "x y z",
                                      "password": "wrong-password", "code": "000000"})  # fmt: skip
    assert wrong.status_code == 401
    assert assignments(client) == [] and router_events(client) == []


def test_the_post_needs_the_csrf_token(client: TestClient) -> None:
    version = registered(client)
    body = {"version_id": version, "mode": "disabled", "reason": "x y z", **reauth(client)}
    forged = client.post(ASSIGN, json=body, headers={"X-CSRF-Token": "forged"})
    assert forged.status_code == 403
    assert assignments(client) == []


def test_anonymous_clients_cannot_read_or_write(make_client: Callable[..., TestClient]) -> None:
    anonymous = make_client(authenticated=False)
    assert anonymous.get(STATUS).status_code == 401
    assert anonymous.post(ASSIGN, json={}).status_code == 401


def test_the_routes_are_classified_as_read_and_configure() -> None:
    from maq_api.app import ALLOWED_WRITE_ROUTES
    from maq_api.permissions import PUBLIC_ROUTES, ROUTE_PERMISSIONS, Permission

    assert ROUTE_PERMISSIONS[("GET", STATUS)] is Permission.READ
    assert ROUTE_PERMISSIONS[("POST", ASSIGN)] is Permission.CONFIGURE
    assert ("POST", ASSIGN) in ALLOWED_WRITE_ROUTES
    assert len(PUBLIC_ROUTES) == 4


# --------------------------------------------------------------------------- v03.4.7: codes, F-03, R-1
def _check_of(compat: dict[str, Any], check_id: str) -> dict[str, Any]:
    return next(c for c in compat["checks"] if c["id"] == check_id)


def test_every_coded_check_detail_renders_its_english_text(
    make_client: Callable[..., TestClient],
) -> None:
    """Server message codes: a check carries ``detail_msg`` (code + params) next to the
    unchanged English ``detail``; rendering the code gives exactly that text."""
    from maq_api import messages

    client, _version, _, _ = ready_version(make_client)
    (row,) = client.get(STATUS).json()["strategies"]
    checks = row["qualification"]["checks"] + row["compatibility"]["checks"]
    coded = [c for c in checks if c["detail_msg"] is not None]
    assert len(coded) >= 6
    for check in coded:
        assert check["detail_msg"]["code"] in messages.TEMPLATES
        assert messages.render(check["detail_msg"]) == check["detail"]
    holdout = next(c for c in checks if c["id"] == "holdout_pass")
    assert holdout["detail_msg"] == {"code": "router.holdout_unavailable", "params": {}}
    assert holdout["detail"].startswith("not available: a backtest trial never contains")
    evidence_check = _check_of(row["compatibility"], "evidence_server")
    assert evidence_check["detail_msg"] == {
        "code": "router.evidence_complete",
        "params": {"server": SERVER},
    }


def test_f03_an_unknown_gateway_server_is_unknown_never_incompatible(
    make_client: Callable[..., TestClient],
) -> None:
    """Review F-03: with evidence complete on one server and NO known gateway server, the router
    said "INCOMPATIBLE ... on an unknown server". Unknown stays unknown until the server is known."""
    client, version, _, base = ready_version(make_client)
    passing_backtest(client, version, base)
    with ctx(client).database.session() as db:
        for account in db.scalars(select(BrokerAccount)):
            account.is_active = False
    gateway = router.GatewayObservation(configured=False, instruments=("XAUUSD",))
    with ctx(client).database.session() as db:
        (row,) = router.status(db, ctx(client).settings, gateway)["strategies"]
        outcome = router.request_assignment(
            db, version, "demo_manual", None, "f03", gateway=gateway
        )
    compat = row["compatibility"]
    assert compat["gateway_server"] is None and compat["ready_servers"] == [SERVER]
    ev = _check_of(compat, "evidence_server")
    assert ev["state"] == "unknown" and "INCOMPATIBLE" not in ev["detail"]
    assert ev["detail_msg"] == {"code": "router.evidence_server_unknown",
                                "params": {"ready": SERVER}}  # fmt: skip
    assert _check_of(compat, "backtest_server")["state"] == "unknown"
    assert _check_of(compat, "gateway_account")["state"] == "unknown"
    assert compat["state"] == "unknown" and compat["compatible"] is False  # never a pass
    assert "broker_unknown" in row["blocked"]["demo_manual"]
    assert "broker_incompatible" not in row["blocked"]["demo_manual"]
    assert outcome.accepted is False and "broker_unknown" in [r["code"] for r in outcome.reasons]


def test_f03_a_known_other_server_is_still_incompatible(
    make_client: Callable[..., TestClient],
) -> None:
    client, _version, _, _ = ready_version(make_client)
    gateway = router.GatewayObservation(
        configured=True, connection="connected", account_server="Other-Demo",
        account_kind="demo", checked_at=datetime.now(UTC), instruments=("XAUUSD",),
    )  # fmt: skip
    with ctx(client).database.session() as db:
        for account in db.scalars(select(BrokerAccount)):
            account.is_active = False
    with ctx(client).database.session() as db:
        (row,) = router.status(db, ctx(client).settings, gateway)["strategies"]
    ev = _check_of(row["compatibility"], "evidence_server")
    assert ev["state"] == "fail" and ev["detail"].startswith("INCOMPATIBLE")
    assert ev["detail_msg"]["code"] == "router.evidence_incompatible"
    assert ev["detail_msg"]["params"] == {"ready": SERVER, "server": "Other-Demo"}


@pytest.mark.parametrize(
    ("connection", "age_seconds", "reason_code"),
    [
        ("disconnected", 1, "gateway.not_connected"),
        ("error", 1, "gateway.not_connected"),
        ("stale", 1, "gateway.not_connected"),
        ("connected", 600, "gateway.snapshot_stale"),
        ("connected", None, "gateway.snapshot_undated"),
    ],
)
def test_r1_a_disconnected_or_stale_snapshot_is_never_the_live_terminal_identity(
    make_client: Callable[..., TestClient],
    connection: str,
    age_seconds: int | None,
    reason_code: str,
) -> None:
    """Review R-1: a disconnected or stale gateway snapshot was used as the live terminal identity
    (account server labelled "terminal", symbol check passed). Its identity is now unknown."""
    client, version, _, base = ready_version(make_client)
    passing_backtest(client, version, base)
    fresh = compatible_gateway(client)
    checked = None if age_seconds is None else datetime.now(UTC) - timedelta(seconds=age_seconds)
    gateway = router.GatewayObservation(
        configured=True, connection=connection, account_server=SERVER, account_kind="demo",
        checked_at=checked, instruments=fresh.instruments, broker_symbols=fresh.broker_symbols,
        specs=fresh.specs,
    )  # fmt: skip
    with ctx(client).database.session() as db:
        status = router.status(db, ctx(client).settings, gateway)
    gw = status["gateway"]
    assert gw["terminal_live"] is False and gw["terminal_server"] is None
    assert gw["account_server_source"] == "broker_account"  # never "terminal"
    assert gw["last_terminal_server"] == SERVER
    assert gw["terminal_reason_msg"]["code"] == reason_code
    compat = status["strategies"][0]["compatibility"]
    account = _check_of(compat, "gateway_account")
    assert account["state"] == "unknown"
    assert account["detail_msg"]["code"] == "router.account_unconfirmed"
    assert account["detail_msg"]["params"]["reason"]["code"] == reason_code
    symbol = _check_of(compat, "symbol")
    assert symbol["state"] == "unknown"
    assert symbol["detail_msg"]["code"] == "router.symbol_unconfirmed"
    assert _check_of(compat, "contract")["state"] == "unknown"
    assert compat["state"] == "unknown" and compat["compatible"] is False


def test_r1_a_live_snapshot_is_the_terminal_identity(
    make_client: Callable[..., TestClient],
) -> None:
    client, version, _, base = ready_version(make_client)
    passing_backtest(client, version, base)
    with ctx(client).database.session() as db:
        status = router.status(db, ctx(client).settings, compatible_gateway(client))
    gw = status["gateway"]
    assert gw["terminal_live"] is True and gw["terminal_reason"] is None
    assert gw["account_server_source"] == "terminal" and gw["terminal_server"] == SERVER
    compat = status["strategies"][0]["compatibility"]
    assert {c["id"]: c["state"] for c in compat["checks"]}["gateway_account"] == "pass"
    assert _check_of(compat, "symbol")["state"] == "pass"


def test_r1_from_monitor_reads_the_state_and_age_of_the_snapshot() -> None:
    from types import SimpleNamespace

    def monitor(state: str, checked: datetime) -> Any:
        account = SimpleNamespace(server="Test-Demo", kind=SimpleNamespace(value="demo"))
        snap = SimpleNamespace(state=SimpleNamespace(value=state), account=account,
                               checked_at=checked, quotes={}, specs={"XAUUSD": {"digits": 2}})  # fmt: skip
        return SimpleNamespace(snapshot=snap, configured=True, instruments=("XAUUSD",),
                               settings=SimpleNamespace(stale_after_seconds=30))  # fmt: skip

    now = datetime.now(UTC)
    live = router.GatewayObservation.from_monitor(monitor("connected", now))
    assert live.max_age_seconds == 30 and live.not_live(now) is None
    old = router.GatewayObservation.from_monitor(monitor("connected", now - timedelta(seconds=31)))
    assert old.not_live(now) == {"code": "gateway.snapshot_stale",
                                 "params": {"age": 31, "max_age": 30}}  # fmt: skip
    down = router.GatewayObservation.from_monitor(monitor("disconnected", now))
    assert down.not_live(now) == {"code": "gateway.not_connected",
                                  "params": {"connection": "disconnected"}}  # fmt: skip
    assert down.specs == {}  # a disconnected snapshot's contract is never compared


# --------------------------------------------------------------------------- dashboard contract
ROUTER_FIXTURE = Path(__file__).resolve().parents[3] / "dashboard/src/test/fixtures/router.json"


def test_the_dashboard_router_fixture_matches_the_api(
    make_client: Callable[..., TestClient],
) -> None:
    """``dashboard/src/test/fixtures/router.json`` is captured from this API (today's situation:
    evidence on one server, the gateway account on another, one disabled assignment and one
    refusal). Regenerate with ``UPDATE_DASHBOARD_FIXTURES=1``; the shape (keys) must match."""
    import os

    from .test_api_contract import shape

    client, version, _, _ = ready_version(make_client)
    with ctx(client).database.session() as db:
        for account in db.scalars(select(BrokerAccount)):
            account.is_active = False
        db.flush()
        db.add(BrokerAccount(label="mq", server="MetaQuotes-Demo", login="2000002",
                             account_kind="demo", is_active=True, status="connected"))  # fmt: skip
    assert client.post(ASSIGN, json={"version_id": version, "mode": "disabled",
                                     "reason": "parked until qualified", **reauth(client)}).status_code == 201  # fmt: skip
    assert client.post(ASSIGN, json={"version_id": version, "mode": "demo_manual",
                                     "reason": "try the DEMO mode"}).status_code == 409  # fmt: skip
    body = client.get(STATUS).json()
    if os.environ.get("UPDATE_DASHBOARD_FIXTURES") == "1":
        ROUTER_FIXTURE.write_text(
            json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    committed = json.loads(ROUTER_FIXTURE.read_text(encoding="utf-8"))
    assert shape(body) == shape(committed)


@pytest.mark.skipif(not os.environ.get("MAQ_TEST_POSTGRES_URL"),
                    reason="set MAQ_TEST_POSTGRES_URL (database name *_test) for the concurrency test")  # fmt: skip
def test_two_concurrent_identical_requests_record_one_row_on_postgres(
    make_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review F-4 (v03.4.6): the "nothing new to record" reads ran before any lock, so two identical
    concurrent requests both saw no assignment and both wrote one. The chain lock is now taken before
    the reads. The reads are held at a barrier: without the lock both requests pass it together."""
    from .test_migrations_roundtrip import postgres_guard, reset_postgres

    url = postgres_guard(os.environ["MAQ_TEST_POSTGRES_URL"])
    reset_postgres(url)
    client = make_client(database_url=url)
    version = registered(client)
    barrier = threading.Barrier(2)
    original = router._latest

    def latest_after_barrier(session: Any, version_id: str) -> Any:
        with contextlib.suppress(threading.BrokenBarrierError):
            barrier.wait(timeout=2)
        return original(session, version_id)

    monkeypatch.setattr(router, "_latest", latest_after_barrier)
    errors: list[BaseException] = []

    def request() -> None:
        try:
            with ctx(client).database.session() as db:
                router.request_assignment(db, version, "disabled", None, "concurrent identical",
                                          gateway=router.GatewayObservation(configured=False))  # fmt: skip
        except BaseException as error:  # pragma: no cover - reported below
            errors.append(error)

    threads = [threading.Thread(target=request) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert not errors
    assert [a.mode for a in assignments(client)] == ["disabled"]
    assert [e.action for e in router_events(client)] == [router.ACTION_RECORDED]

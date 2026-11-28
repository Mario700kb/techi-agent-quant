"""The shared control state reads live controls and actual run metadata only."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.db.models import AnalysisRequest
from maq_api.market_provenance import AccountIdentity
from maq_api.scheduling import settings as modes
from maq_api.services import analysis_schedule
from maq_api.status import ConnectionState
from maq_core.domain import AccountKind, AccountState
from maq_core.ea_protocol import stamp
from maq_risk.kill_switch import KillSwitch

URL = "/api/v1/control-state"


def test_control_state_requires_a_full_session(make_client: Any) -> None:
    assert make_client(authenticated=False).get(URL).status_code == 401


def test_fixed_defaults_and_running_release(make_client: Any) -> None:
    commit = "ab" * 20
    client = make_client(build_commit=commit, build_release="v03.5.0")
    result = client.get(URL)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert result.json() == {
        "scheduler": {
            "mode": "FIXED_INTERVAL",
            "dry_run": False,
            "master_switch": False,
            "last_actual_run_at": None,
            "status": "off",
        },
        "paid_execution_enabled": False,
        "kill_switch_engaged": False,
        "ea_bridge_status": "inert",
        "mt5_login_masked": None,
        "release": "v03.5.0",
        "build": f"0.1.0+g{commit[:12]}",
        "commit": commit,
    }


def test_scheduler_gate_matches_next_actions(make_client: Any) -> None:
    client = make_client(paid_analysis_enabled=True, paid_switch=False)
    ctx = client.app.state.context
    with ctx.database.session() as db:
        analysis_schedule._put(db, analysis_schedule.CONFIG_KEY, {"enabled": True})
        modes._put(db, modes.SETTINGS_KEY, {"mode": "EVENT_DRIVEN", "dry_run": True})
    assert client.get(URL).json()["scheduler"]["status"] == "worker_off"
    ctx.settings = replace(ctx.settings, background_tasks=True)
    assert client.get(URL).json()["scheduler"]["status"] == "paid_off"
    assert client.get("/api/v1/scheduler").json()["next_actions"] == [
        {"code": "paid_off", "at": None}
    ]
    with ctx.database.session() as db:
        ctx.analysis.set_paid_switch(db, True, None)
    state = client.get(URL).json()
    assert state["paid_execution_enabled"] is True
    assert state["scheduler"] == {
        "mode": "EVENT_DRIVEN",
        "dry_run": True,
        "master_switch": True,
        "last_actual_run_at": None,
        "status": "dry_run",
    }
    KillSwitch().engage(reason="synthetic test")
    state = client.get(URL).json()
    assert state["kill_switch_engaged"] is True
    assert state["scheduler"]["status"] == "halted"
    assert client.get("/api/v1/scheduler").json()["next_actions"] == [
        {"code": "halted", "at": None}
    ]


def test_last_actual_run_uses_only_started_mt5_schedule_requests(make_client: Any) -> None:
    client = make_client(paid_analysis_enabled=True)
    ctx = client.app.state.context
    now = datetime.now(UTC)
    actual = now - timedelta(hours=1)
    ctx.settings = replace(ctx.settings, background_tasks=True)
    with ctx.database.session() as db:
        analysis_schedule._put(
            db, analysis_schedule.CONFIG_KEY, {"enabled": True, "interval_minutes": 15}
        )
        for key, trigger, started_at in [
            ("sched-actual", {"kind": "schedule"}, actual),
            ("sched-queued", {"kind": "schedule"}, None),
            ("sched-manual", None, now),
            ("schedc-crypto", {"kind": "schedule", "profile": "binance_spot"}, now),
        ]:
            db.add(
                AnalysisRequest(
                    instrument="EURUSD",
                    timeframe="M15",
                    mode="research",
                    agents={"ids": []},
                    state="running" if started_at else "queued",
                    idempotency_key=key,
                    provenance={"trigger": trigger},
                    started_at=started_at,
                )
            )
        modes.put_state(db, starts=[now.isoformat()], last_decision={"code": "dry_run"})
    state = client.get(URL).json()["scheduler"]
    assert datetime.fromisoformat(state["last_actual_run_at"]) == actual
    assert state["status"] == "overdue"


@pytest.mark.parametrize(
    ("identity", "expected"),
    [
        (AccountIdentity(None, "****234", account_kind="demo"), "*****234"),
        (AccountIdentity(None, "1234", account_kind="demo"), None),
        (AccountIdentity(None, "****234", account_kind=None), None),
    ],
)
def test_mt5_identity_is_masked_at_response_boundary(
    make_client: Any, identity: AccountIdentity, expected: str | None
) -> None:
    client = make_client()
    monitor = client.app.state.context.monitor
    snapshot = monitor.snapshot
    snapshot.identity = identity
    snapshot.state = ConnectionState.CONNECTED
    snapshot.account = AccountState(
        kind=AccountKind.DEMO, currency="USD", balance=1000, equity=1000, margin_free=1000
    )
    snapshot.account_at = datetime.now(UTC)
    assert client.get(URL).json()["mt5_login_masked"] == expected

    # The monitor keeps the former identity on disconnect and during account holds.
    snapshot.state = ConnectionState.DISCONNECTED
    assert client.get(URL).json()["mt5_login_masked"] is None
    snapshot.state = ConnectionState.CONNECTED
    monitor.transition_hold = lambda: "synthetic account transition"
    assert client.get(URL).json()["mt5_login_masked"] is None


def test_ea_bridge_needs_verified_signing_and_heartbeat(
    make_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = make_client()
    ctx = client.app.state.context
    ctx.settings = replace(ctx.settings, background_tasks=True)
    bridge = {"configured": True, "writable": True, "last_error": None, "bridge": None}
    monkeypatch.setattr(ctx.ea_importer, "view", lambda: bridge)

    def status() -> str:
        return client.get(URL).json()["ea_bridge_status"]

    assert status() == "unverified"
    bridge["bridge"] = {"writes": "refused", "refusal": "internal detail"}
    assert status() == "inert"
    bridge["bridge"] = {"writes": "available"}
    assert status() == "waiting"
    now = datetime.now(UTC)
    ctx.ea_importer.latest["fake"] = {"status": {"heartbeat_at": stamp(now - timedelta(minutes=2))}}
    assert status() == "stale"
    ctx.ea_importer.latest["fake"]["status"]["heartbeat_at"] = stamp(now)
    assert status() == "ready"
    bridge["last_error"] = "synthetic read error"
    assert status() == "unverified"

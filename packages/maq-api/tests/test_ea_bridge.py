"""v03.5.0 Trading Control Center: EA portfolios, assignments, control actions and the telemetry import.

End to end with the REAL gateway app (``maq_mt5_gateway.create_app`` + ``EaBridge``) behind the api's
``EaGateway``: the api compiles unsigned bodies, the gateway numbers/signs/writes them, the test reads
the files the EA would read and verifies them with the key. Synthetic accounts only.

* experimental PAPER runs any registered version (flagged ``not_qualification``); qualified PAPER needs
  lifecycle state ``qualified_paper_eligible`` (``unknown`` refuses); DEMO is refused while the locks
  hold; REAL does not exist; AI_FUSION never runs in the EA;
* the risk policy only tightens the version; start/resume and configuration need reauth,
  pause/stop/emergency_stop only a session (risk-reducing), and new entries vs closing positions
  are reported separately;
* the import is idempotent per (portfolio, trade_seq); GET handlers never call the gateway; EA
  PAPER never writes a Strategy Factory or AI Fusion PAPER table.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from maq_api.db.models import (
    ConfigAuditEvent,
    EaEvent,
    EaStatusSnapshot,
    EaTrade,
    FactoryTrial,
    SignalPaperTrade,
)
from maq_api.ea import lifecycle, service
from maq_api.ea.gateway import EaGateway
from maq_api.factory.registry import register
from maq_brokers.mt5 import Mt5Broker
from maq_core import ea_protocol as p
from maq_core.clock import ManualClock
from maq_mt5_gateway.app import create_app as create_gateway
from maq_mt5_gateway.ea import EaBridge
from tests.auth_support import PASSWORD, fresh_code
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

STRATEGY = "SF-XAU-M15-MOM-001.v0.4.yaml"
KEY_HEX = "5a" * 32
GW_TOKEN, GW_ADMIN = "t" * 32, "s" * 32
API = "/api/v1/ea"


class Env:
    def __init__(self, client: TestClient, files: Path, version_id: str, calls: list[str]) -> None:
        self.client, self.files, self.version_id, self.calls = client, files, version_id, calls

    @property
    def ctx(self) -> Any:
        return self.client.app.state.context  # type: ignore[attr-defined]

    def reauth(self) -> dict[str, str]:
        return {"password": PASSWORD, "code": fresh_code(self.client, self.client.operator.secret)}  # type: ignore[attr-defined]

    def post(self, path: str, body: dict[str, Any], *, reauth: bool = False) -> httpx.Response:
        return self.client.post(f"{API}{path}", json={**body, **(self.reauth() if reauth else {})})

    def portfolio(
        self, pid: str = "exp-c07-06", kind: str = "experimental_paper"
    ) -> httpx.Response:
        return self.post("/portfolios", {"portfolio_id": pid, "name": "C07-06 experimental", "kind": kind,
                                         "initial_capital": 10000, "currency": "USD",
                                         "reason": "overnight test"}, reauth=True)  # fmt: skip

    def assign(self, pid: str = "exp-c07-06", **extra: Any) -> httpx.Response:
        return self.post(f"/portfolios/{pid}/assignments", {"version_id": self.version_id,
                                                            "reason": "assign C07-06", **extra}, reauth=True)  # fmt: skip

    def control(
        self, action: str, pid: str = "exp-c07-06", *, reauth: bool = False
    ) -> httpx.Response:
        return self.post(f"/portfolios/{pid}/control", {"action": action, "reason": f"operator {action}"},
                         reauth=reauth)  # fmt: skip

    def expire_reauth(self) -> None:
        """Close the 5-minute reauth window (as if it passed)."""
        from maq_api.db.models import OperatorSession

        with self.ctx.database.session() as db:
            for row in db.scalars(select(OperatorSession)):
                if row.reauth_at is not None:
                    row.reauth_at = datetime.now(UTC) - timedelta(minutes=10)

    def read(self, folder: str, name: str) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((self.files / folder / name).read_text(encoding="utf-8"))
        return data

    def rows(self, model: Any) -> list[Any]:
        with self.ctx.database.session() as db:
            found = list(db.scalars(select(model).order_by(model.id)))
            db.expunge_all()
            return found


def _gateway_transport(tmp_path: Path, key: str | None) -> tuple[httpx.BaseTransport, Path]:
    sim = SimulatedTerminal(now=datetime.now(UTC).replace(microsecond=0))
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO}
    files = tmp_path / "terminal" / "MQL5" / "Files" / "techi"
    env = {}
    if key is not None:
        (tmp_path / "ea.key").write_text(key + "\n")
        env["MAQ_EA_HMAC_KEY_FILE"] = str(tmp_path / "ea.key")
    bridge = EaBridge.from_settings(str(files), str(tmp_path / "gw-state"), env)
    app = create_gateway(Mt5Broker(sim, clock=ManualClock(sim.now)), token=GW_TOKEN, admin_token=GW_ADMIN,
                         ea_bridge=bridge)  # fmt: skip
    return TestClient(app)._transport, files  # the real gateway app, in process


class Counting(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport, calls: list[str]) -> None:
        self.inner, self.calls = inner, calls

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(f"{request.method} {request.url.path}")
        response = self.inner.handle_request(request)
        return httpx.Response(
            response.status_code, headers=response.headers, content=response.read()
        )


@pytest.fixture
def make_env(
    make_client: Callable[..., TestClient], tmp_path: Path
) -> Iterator[Callable[..., Env]]:
    def make(key: str | None = KEY_HEX, poll: bool = True) -> Env:
        sim = SimulatedTerminal(now=datetime.now(UTC).replace(microsecond=0))
        sim.add_symbol("XAUUSD", bid=2650.10, ask=2650.45, digits=2, point=0.01, trade_tick_size=0.01,
                       trade_tick_value=1.0, trade_contract_size=100.0)  # fmt: skip
        sim.add_symbol("EURUSD", bid=1.085, ask=1.08512)
        sim.account = {**sim.account, "login": 52611361, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO,
                       "company": "Raw Trading Ltd"}  # fmt: skip
        client = make_client(broker_factory=lambda: Mt5Broker(sim, clock=ManualClock(sim.now)))
        ctx = client.app.state.context  # type: ignore[attr-defined]
        if poll:
            ctx.monitor._snapshot_written_at = None
            asyncio.run(ctx.monitor.poll_once(force=True))
        ctx.terminal_markets["ea-scalping"] = ctx.monitor  # this simulated terminal is the Gold Bot's own (OD-47)
        transport, files = _gateway_transport(tmp_path, key)
        calls: list[str] = []
        ctx.ea_gateway = EaGateway(url="http://gw", admin_token=GW_ADMIN, read_token=GW_TOKEN,
                                   transport=Counting(transport, calls))  # fmt: skip
        ctx.ea_importer.gateway = ctx.ea_gateway
        with ctx.database.session() as db:
            version, _ = register(db, Path(ctx.settings.config_dir), STRATEGY, "op")
            version_id = version.id
        return Env(client, files, version_id, calls)

    yield make
    lifecycle.set_provider(None)


# --------------------------------------------------------------------------- portfolios
def test_creating_a_portfolio_needs_reauth_and_valid_values(make_env: Callable[..., Env]) -> None:
    env = make_env()
    body = {"portfolio_id": "exp-a1", "name": "A", "kind": "experimental_paper", "initial_capital": 10000,
            "reason": "test"}  # fmt: skip
    refused = env.client.post(f"{API}/portfolios", json=body)
    assert refused.status_code == 403 and refused.json()["error"] == "reauth_required"
    assert env.portfolio("exp-a1").status_code == 201
    assert env.portfolio("exp-a1").status_code == 409  # ids are never reused
    for pid in ("../x", "AB", "Upper-Case", "a" * 49):
        assert env.portfolio(pid).status_code == 422
    real = env.post("/portfolios", {**body, "portfolio_id": "real-1", "kind": "real"}, reauth=True)
    assert real.status_code == 422  # REAL does not exist
    demo = env.portfolio("demo-1", kind="demo")
    assert demo.status_code == 423 and demo.json()["error"] == "demo_locked"
    actions = [e.action for e in env.rows(ConfigAuditEvent) if e.action.startswith("ea.")]
    assert actions == ["ea.portfolio_created", "ea.refused"]


def test_experimental_paper_runs_any_registered_version_but_not_as_qualification(
    make_env: Callable[..., Env],
) -> None:
    env = make_env()
    env.portfolio()
    response = env.assign()
    assert response.status_code == 201, response.text
    assignment = response.json()["assignment"]
    assert assignment["qualification"] == "not_qualification"
    assert assignment["counts_as_qualification"] is False
    assert (
        assignment["mode"] == "experimental_paper" and assignment["trading_mode"] == "STRATEGY_ONLY"
    )
    assert env.assign().status_code == 200  # the same assignment again: nothing new
    replaced = env.assign(trading_mode="HYBRID")
    assert replaced.status_code == 201 and replaced.json()["replaced"] == assignment["id"]
    unknown = env.post("/portfolios/exp-c07-06/assignments", {"version_id": "f" * 64, "reason": "x" * 5},
                       reauth=True)  # fmt: skip
    assert unknown.status_code == 404
    fusion = env.assign(trading_mode="AI_FUSION")
    assert fusion.status_code == 422  # AI Fusion never runs in the EA


def test_qualified_paper_needs_the_eligible_lifecycle_state(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.portfolio("qual-1", kind="qualified_paper")
    refused = env.assign("qual-1")
    assert refused.status_code == 409 and refused.json()["error"] == "not_qualified_paper_eligible"
    assert "lifecycle_state:registered" in refused.json()["reasons"]  # the integrated lifecycle
    lifecycle.set_provider(lambda _db, _v: "qualified_paper_eligible")
    accepted = env.assign("qual-1")
    assert (
        accepted.status_code == 201
        and accepted.json()["assignment"]["qualification"] == "qualified_paper_eligible"
    )
    lifecycle.set_provider(lambda _db, _v: "retired")  # the state changed after the assignment
    start = env.control("start", "qual-1", reauth=True)
    assert start.status_code == 409 and start.json()["error"] == "not_qualified_paper_eligible"
    assert not (env.files / "manifests").exists()


def test_lifecycle_state_comes_from_the_integrated_lifecycle_and_fails_closed(
    make_env: Callable[..., Env],
) -> None:
    env = make_env()
    with env.ctx.database.session() as db:
        assert lifecycle.lifecycle_state(db, env.version_id) == "registered"  # derived, not stored
        assert lifecycle.lifecycle_state(db, "0" * 64) == "unknown"  # unknown version: fail closed

        def broken(_db: object, _v: str) -> str:
            raise RuntimeError("lifecycle unreadable")

        lifecycle.set_provider(broken)
        try:
            assert lifecycle.lifecycle_state(db, env.version_id) == "unknown"
        finally:
            lifecycle.set_provider(None)


def test_experimental_paper_may_size_up_to_one_percent_and_records_it(
    make_env: Callable[..., Env],
) -> None:
    """Operator decisions 2026-11-26: experimental PAPER defaults to min(version, 0.25 %); a risk per trade above
    0.25 % (up to 1 %) needs the explicit confirm_risk_increase and is audited; never above 1 %; qualified PAPER
    stays tighten-only."""
    env = make_env()
    env.portfolio()
    default = env.assign()
    assert default.status_code == 201, default.text
    assert default.json()["assignment"]["risk"]["risk_per_trade"] == 0.0025
    assert default.json()["assignment"]["details"]["risk_increase_confirmed"] is None
    unconfirmed = env.assign(risk={"risk_per_trade": 0.01})
    assert (
        unconfirmed.status_code == 422
        and unconfirmed.json()["error"] == "risk_increase_unconfirmed"
    )
    assert "above the experimental default 0.0025" in unconfirmed.json()["reasons"][0]
    too_much = env.assign(risk={"risk_per_trade": 0.011}, confirm_risk_increase=True)
    assert too_much.status_code == 422 and too_much.json()["error"] == "risk_loosened"
    assert "experimental PAPER allows up to 0.01" in too_much.json()["reasons"][0]
    looser_other = env.assign(
        risk={"risk_per_trade": 0.01, "max_daily_loss": 0.5}, confirm_risk_increase=True
    )
    assert looser_other.status_code == 422  # only risk_per_trade may exceed the version
    one = env.assign(risk={"risk_per_trade": 0.01}, confirm_risk_increase=True)
    assert one.status_code == 201, one.text
    assignment = one.json()["assignment"]
    assert assignment["risk"]["risk_per_trade"] == 0.01
    loosened = assignment["details"]["risk_loosened_vs_version"]["risk_per_trade"]
    assert loosened["assigned"] == 0.01 and loosened["version"] < 0.01
    assert assignment["details"]["risk_increase_confirmed"] == {"default": 0.0025, "assigned": 0.01}
    assert assignment["counts_as_qualification"] is False
    env.portfolio("qual-2", kind="qualified_paper")
    lifecycle.set_provider(lambda _db, _v: "qualified_paper_eligible")
    try:
        qualified = env.assign("qual-2", risk={"risk_per_trade": 0.01}, confirm_risk_increase=True)
        assert qualified.status_code == 422 and qualified.json()["error"] == "risk_loosened"
    finally:
        lifecycle.set_provider(None)


def test_compile_experimental_default_and_confirmation() -> None:
    from maq_api.ea import compile as build

    low = {"risk": {"risk_per_trade": 0.001, "max_positions": 1}}
    high = {"risk": {"risk_per_trade": 0.005, "max_positions": 1}}
    assert (
        build.risk_policy(low, None, experimental=True)["risk_per_trade"] == 0.001
    )  # version below default
    assert (
        build.risk_policy(high, None, experimental=True)["risk_per_trade"] == 0.0025
    )  # default caps it
    assert build.risk_policy(high, None)["risk_per_trade"] == 0.005  # non-experimental: the version
    with pytest.raises(build.CompileError) as refused:
        build.risk_policy(
            high, {"risk_per_trade": 0.004}, experimental=True
        )  # below the version, above 0.25 %
    assert refused.value.code == "risk_increase_unconfirmed"
    ok = build.risk_policy(
        high, {"risk_per_trade": 0.004}, experimental=True, confirm_risk_increase=True
    )
    assert ok["risk_per_trade"] == 0.004 and build.risk_increase(ok) == {
        "default": 0.0025,
        "assigned": 0.004,
    }
    assert (
        build.risk_increase(build.risk_policy(high, {"risk_per_trade": 0.002}, experimental=True))
        is None
    )


def test_the_risk_policy_may_only_tighten_the_version(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.portfolio()
    loose = env.assign(risk={"risk_per_trade": 0.5, "max_positions": 5, "cooldown_bars": 0})
    assert loose.status_code == 422 and loose.json()["error"] == "risk_loosened"
    assert len(loose.json()["reasons"]) >= 2
    tight = env.assign(risk={"risk_per_trade": 0.001, "max_daily_loss": 0.01, "max_drawdown": 0.05},
                       sessions={"weekend_close_buffer_minutes": 120})  # fmt: skip
    assert tight.status_code == 201, tight.text
    risk = tight.json()["assignment"]["risk"]
    assert risk["risk_per_trade"] == 0.001 and risk["max_drawdown"] == 0.05
    assert risk["policy_version"] == "techi-risk/1"


# --------------------------------------------------------------------------- control
def test_start_delivers_a_signed_manifest_the_ea_can_verify(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.portfolio()
    env.assign()
    env.expire_reauth()
    without = env.control("start")
    assert without.status_code == 403 and without.json()["error"] == "reauth_required"
    started = env.control("start", reauth=True)
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["delivered"] is True and body["event"]["seq"] == 1
    assert body["effects"] == {"new_entries": "allowed", "positions": "managed"}
    manifest = env.read("manifests", "exp-c07-06.json")
    assert p.verify(manifest, bytes.fromhex(KEY_HEX))
    p.validate_signed(manifest, p.validate_manifest_body)
    assert manifest["mode"] == "experimental_paper" and manifest["trading_mode"] == "STRATEGY_ONLY"
    assert manifest["strategy"]["version_id"] == env.version_id
    assert p.strategy_digest(manifest["strategy"]["spec"]) == env.version_id
    assert manifest["account"] == {"server": "Sim-Demo", "login_masked": "*****361",
                                   "company": "Raw Trading Ltd", "kind": "demo"}  # fmt: skip
    assert manifest["symbol"]["name"] == "XAUUSD" and manifest["symbol"]["tick_value"] == 1.0
    assert manifest["portfolio"] == {"initial_capital": 10000.0, "currency": "USD"}
    assert manifest["authorization"] == {"new_entries": True, "manage_positions": True}
    assert manifest["digest"] == body["event"]["digest"]
    assert "52611361" not in json.dumps(manifest)  # never the raw login
    assert "hmac" not in started.text and KEY_HEX not in started.text


def test_pause_resume_stop_and_emergency_are_separate_effects(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.portfolio()
    env.assign()
    assert env.control("pause").json()["error"] == "not_started"
    env.control("start", reauth=True)
    paused = env.control("pause")  # risk-reducing: no reauth
    assert paused.status_code == 200 and paused.json()["effects"] == {
        "new_entries": "blocked",
        "positions": "managed",
    }
    command = env.read("commands", "exp-c07-06.json")
    assert (
        command["action"] == "pause"
        and command["seq"] == 2
        and p.verify(command, bytes.fromhex(KEY_HEX))
    )
    env.expire_reauth()
    assert env.control("pause").status_code == 200  # still no reauth for a risk-reducing action
    assert env.control("resume").status_code == 403  # resume allows entries again: reauth
    assert env.control("resume", reauth=True).json()["event"]["seq"] == 4
    stopped = env.control("stop")
    assert stopped.json()["effects"] == {
        "new_entries": "blocked",
        "positions": "managed_until_closed",
    }
    assert env.control("resume", reauth=True).json()["error"] == "not_paused"  # after a stop: start
    emergency = env.control("emergency_stop")
    assert emergency.status_code == 200
    assert emergency.json()["effects"] == {"new_entries": "blocked", "positions": "closed_now"}
    assert env.read("commands", "exp-c07-06.json")["action"] == "emergency_stop"
    detail = env.client.get(f"{API}/portfolios/exp-c07-06").json()
    assert detail["control"]["state"] == "emergency_stopped"
    assert [e["action"] for e in detail["events"]] == ["emergency_stop", "stop", "resume", "pause", "pause",
                                                        "start"]  # fmt: skip
    restart = env.control("start", reauth=True)
    assert restart.json()["event"]["seq"] == 7  # one monotonic stream per portfolio


def test_start_refuses_without_a_live_terminal(make_env: Callable[..., Env]) -> None:
    env = make_env(poll=False)
    env.portfolio()
    env.assign()
    refused = env.control("start", reauth=True)
    assert refused.status_code == 409 and refused.json()["error"] == "terminal_not_live"
    assert env.calls == [] and not (env.files / "manifests").exists()


def test_a_gateway_without_the_key_records_a_failed_delivery(make_env: Callable[..., Env]) -> None:
    env = make_env(key=None)
    env.portfolio()
    env.assign()
    response = env.control("start", reauth=True)
    assert response.status_code == 502 and response.json()["delivered"] is False
    assert response.json()["gateway"]["error"] == "ea_key_unavailable"
    (event,) = env.rows(EaEvent)
    assert event.outcome == "failed" and event.seq is None
    detail = env.client.get(f"{API}/portfolios/exp-c07-06").json()
    assert detail["control"]["state"] == "not_started"


def test_withdraw_revokes_and_archive_needs_a_withdrawn_portfolio(
    make_env: Callable[..., Env],
) -> None:
    env = make_env()
    env.portfolio()
    env.assign()
    env.control("start", reauth=True)
    assert (
        env.post("/portfolios/exp-c07-06/archive", {"reason": "done"}, reauth=True).json()["error"]
        == "active_assignment"
    )
    withdrawn = env.post(
        "/portfolios/exp-c07-06/assignments/withdraw", {"reason": "done"}, reauth=True
    )
    assert withdrawn.status_code == 200 and withdrawn.json()["revoke"]["delivered"] is True
    assert env.read("commands", "exp-c07-06.json")["action"] == "revoke"
    assert env.control("start", reauth=True).json()["error"] == "no_active_assignment"
    archived = env.post("/portfolios/exp-c07-06/archive", {"reason": "done"}, reauth=True)
    assert archived.status_code == 200
    assert env.assign().json()["error"] == "archived"
    assert env.client.get(f"{API}/portfolios/exp-c07-06").json()["archived_at"] is not None


# --------------------------------------------------------------------------- import
# --------------------------------------------------------------------------- D-DUR-1 restore (techi-ea-command/2)
PREV_SHA = "3f" * 32


def _restore(env: Env, pid: str = "exp-c07-06", *, auth: dict[str, str] | None = None,
             **changes: Any) -> httpx.Response:  # fmt: skip
    body = {
        "prev_sha256": PREV_SHA,
        "reason": "state file lost (all NUL); restore the .prev generation",
        **changes,
    }
    return env.client.post(
        f"{API}/portfolios/{pid}/restore-prev-state", json={**body, **(auth or {})}
    )


def test_restore_needs_a_fresh_reauth_and_delivers_a_v2_command_to_paused(
    make_env: Callable[..., Env],
) -> None:
    env = make_env()
    env.portfolio()
    env.assign()
    env.control("start", reauth=True)  # opens the 5-minute reauth window: it never covers a restore
    windowed = _restore(env)
    assert windowed.status_code == 403 and windowed.json()["error"] == "reauth_required"
    assert _restore(env, auth={"password": PASSWORD}).status_code == 403  # both, in the request
    wrong = _restore(env, auth={"password": "not-the-password", "code": "000000"})
    assert wrong.status_code in (401, 403)
    assert env.calls == ["POST /admin/ea/manifest"]  # nothing was delivered
    restored = _restore(env, auth=env.reauth())
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert (
        body["action"] == "restore_prev_state"
        and body["delivered"] is True
        and body["event"]["seq"] == 2
    )
    assert body["effects"] == {"new_entries": "blocked", "positions": "managed", "state": "paused"}
    assert body["event"]["details"]["format"] == "techi-ea-command/2"
    assert body["event"]["details"]["prev_sha256"] == PREV_SHA
    command = env.read("commands", "exp-c07-06.json")
    key = bytes.fromhex(KEY_HEX)
    assert command["format"] == "techi-ea-command/2" and command["prev_sha256"] == PREV_SHA
    assert command["reason"].endswith(f"prev_sha256={PREV_SHA}")
    assert p.check_restore_command(command, key, portfolio_id="exp-c07-06", last_seq=1,
                                   prev_sha256=PREV_SHA) == "paused"  # fmt: skip
    with pytest.raises(
        p.ProtocolError
    ) as wrong_prev:  # the EA refuses a digest that is not its .prev's
        p.check_restore_command(
            command, key, portfolio_id="exp-c07-06", last_seq=1, prev_sha256="4e" * 32
        )
    assert wrong_prev.value.code == "prev_sha256_mismatch"
    with pytest.raises(
        p.ProtocolError
    ) as replay:  # and a replayed file (seq not above the applied seq)
        p.check_restore_command(
            command, key, portfolio_id="exp-c07-06", last_seq=2, prev_sha256=PREV_SHA
        )
    assert replay.value.code == "replayed"
    detail = env.client.get(f"{API}/portfolios/exp-c07-06").json()
    assert detail["control"]["state"] == "paused"  # never running after a restore
    assert detail["control"]["effects"]["state"] == "paused"
    env.expire_reauth()
    assert (
        env.control("resume").status_code == 403
    )  # resuming is a separate, reauthenticated action
    resumed = env.control("resume", reauth=True)
    assert resumed.status_code == 200 and resumed.json()["event"]["seq"] == 3
    assert env.read("commands", "exp-c07-06.json")["format"] == p.COMMAND_FORMAT  # resume stays /1
    audit = [e.action for e in env.rows(ConfigAuditEvent) if e.action.startswith("ea.control")]
    assert audit == ["ea.control_delivered"] * 3
    assert KEY_HEX not in restored.text and "hmac" not in restored.text


def test_a_replayed_restore_request_is_refused(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.portfolio()
    env.assign()
    env.control("start", reauth=True)
    auth = env.reauth()
    assert _restore(env, auth=auth).status_code == 200
    replay = _restore(env, auth=auth)  # the same request again: the TOTP code is single-use
    assert replay.status_code in (401, 403)
    assert [e.action for e in env.rows(EaEvent)] == ["start", "restore_prev_state"]
    assert env.calls.count("POST /admin/ea/command") == 1
    again = _restore(env, auth=env.reauth())  # a NEW signed command gets a new id and a higher seq
    assert again.status_code == 200 and again.json()["event"]["seq"] == 3
    first, second = (e for e in env.rows(EaEvent) if e.action == "restore_prev_state")
    assert first.file_id != second.file_id


def test_restore_refusals_never_reach_the_gateway(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.portfolio()
    env.assign()
    not_started = _restore(env, auth=env.reauth())
    assert not_started.status_code == 409 and not_started.json()["error"] == "not_started"
    env.control("start", reauth=True)
    for bad in ("3F" * 32, "3f" * 31, "x" * 64, ""):  # a malformed prev_sha256
        assert _restore(env, auth=env.reauth(), prev_sha256=bad).status_code == 422
    assert _restore(env, auth=env.reauth(), extra=1).status_code == 422
    named = _restore(
        env, auth=env.reauth(), reason=f"prev_sha256={'4e' * 32}"
    )  # a second, other digest
    assert named.status_code == 422 and named.json()["error"] == "command_prev_sha256_reason"
    env.control("stop")
    stopped = _restore(env, auth=env.reauth())
    assert stopped.status_code == 409 and stopped.json()["error"] == "restore_not_allowed"
    assert env.calls == ["POST /admin/ea/manifest", "POST /admin/ea/command"]  # start and stop only
    refused = [e.details["action"] for e in env.rows(ConfigAuditEvent) if e.action == "ea.refused"]
    assert refused == ["restore_prev_state"] * 3
    unknown = _restore(env, "no-such-1", auth=env.reauth())
    assert unknown.status_code == 404


def test_restore_is_refused_for_a_demo_portfolio_while_the_locks_hold(
    make_env: Callable[..., Env],
) -> None:
    from maq_api.db.models import EaPortfolio
    from maq_core import safety

    assert safety.BROKER_WRITES_LOCKED is True
    env = make_env()
    with (
        env.ctx.database.session() as db
    ):  # a demo portfolio cannot be created while locked: seed one
        db.add(EaPortfolio(id="demo-1", name="demo", kind="demo", initial_capital=10000.0, currency="USD",
                           created_by="test"))  # fmt: skip
    refused = _restore(env, "demo-1", auth=env.reauth())
    assert refused.status_code == 423 and refused.json()["error"] == "demo_locked"
    assert env.calls == [] and not (env.files / "commands").exists()
    (event,) = [e for e in env.rows(ConfigAuditEvent) if e.action == "ea.refused"]
    assert event.details == {
        "action": "restore_prev_state",
        "code": "demo_locked",
        "reasons": ["phase_lock"],
    }


def test_restore_is_not_a_control_action(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.portfolio()
    env.assign()
    env.control("start", reauth=True)
    via_control = env.post("/portfolios/exp-c07-06/control", {"action": "restore_prev_state",
                                                              "reason": "operator restore"}, reauth=True)  # fmt: skip
    assert via_control.status_code == 422
    assert (
        "restore_prev_state" not in service.ACTIONS and "restore_prev_state" not in service.EFFECTS
    )
    with env.ctx.database.session() as db, pytest.raises(service.EaError) as error:
        service.control(db, "exp-c07-06", "restore_prev_state", gateway=env.ctx.ea_gateway,
                        live=service.LiveTerminal(None), environment="test", actor=None, ip=None, reason="x")  # fmt: skip
    assert error.value.code == "invalid_action"


def _status(pid: str, **extra: Any) -> dict[str, Any]:
    return {"format": p.STATUS_FORMAT, "portfolio_id": pid, "ea_version": "1.0.0", "ea_build": "host",
            "heartbeat_at": p.stamp(datetime.now(UTC)), "terminal_connected": True, "state": "running",
            "manifest": {"manifest_id": "m", "seq": 1, "digest": "d", "accepted_at": p.stamp(datetime.now(UTC)),
                         "refusal": None},
            "last_bar": {"timeframe": "M15", "open_time": "2026-11-26T02:00:00Z", "evaluated_at": "2026-11-26T02:15:01Z"},
            "last_signal": {"bar_open_time": "2026-11-26T02:00:00Z", "side": "none", "reasons": ["ema_cross_missing"]},
            "last_risk_decision": {"at": "2026-11-26T02:15:01Z", "decision": "rejected",
                                   "code": "volume_below_minimum", "volume": 0.0, "detail": "0.004 < 0.01"},
            "ledger": {"initial_capital": 10000.0, "balance": 10107.1, "equity": 10120.4, "realized_pnl": 107.1,
                       "unrealized_pnl": 13.3, "daily_pnl": 20.0, "max_drawdown": 0.004,
                       "open_positions": [{"ticket": "v-1-3", "side": "buy", "volume": 0.2, "entry_price": 2650.4,
                                           "sl": 2640.0, "tp": 2670.0, "opened_at": "2026-11-26T02:15:02Z",
                                           "bars_held": 1, "unrealized": 13.3}],
                       "closed_trades": 2, "last_trade_seq": 2},
            "errors": [], "seq_written": 9, **extra}  # fmt: skip


def _trade(seq: int, net: float, balance: float) -> dict[str, Any]:
    return {"trade_seq": seq, "ticket": f"v-1-{seq}", "side": "buy", "volume": 0.2, "entry_price": 2640.0,
            "entry_time": "2026-11-26T01:00:00Z", "exit_price": 2645.0, "exit_time": f"2026-11-26T01:{10 + seq}:00Z",
            "exit_reason": "tp", "gross": net, "commission": 0.0, "swap": 0.0, "slippage_cost": 0.0, "net": net,
            "balance_after": balance, "manifest_id": "m" * 32, "version_id": "a" * 64,
            "bar_open_time": "2026-11-26T00:45:00Z"}  # fmt: skip


def test_the_import_is_idempotent_and_fills_the_views(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.portfolio()
    (env.files / "status").mkdir(parents=True)
    (env.files / "ledger").mkdir(parents=True)
    (env.files / "status" / "exp-c07-06.json").write_text(json.dumps(_status("exp-c07-06")))
    (env.files / "status" / "exp-stranger.json").write_text(json.dumps(_status("exp-stranger")))
    ledger = env.files / "ledger" / "exp-c07-06.jsonl"
    ledger.write_text(
        json.dumps(_trade(1, 150.0, 10150.0)) + "\n" + json.dumps(_trade(2, -42.9, 10107.1)) + "\n"
    )
    with env.ctx.database.session() as db:
        trials_before = db.scalar(select(func.count()).select_from(FactoryTrial))
    first = env.ctx.ea_importer.run_once()
    assert first.ok and first.trades == 2 and first.unknown_portfolios == 1 and first.snapshots == 1
    again = env.ctx.ea_importer.run_once()
    assert (
        again.trades == 0 and again.snapshots == 0
    )  # idempotent; unchanged status not stored again
    with ledger.open("a") as handle:  # the EA appends one more trade, and is mid-write on the next
        handle.write(
            json.dumps(_trade(3, 10.0, 10117.1)) + "\n" + json.dumps(_trade(4, 1.0, 1.0))[:30]
        )
    third = env.ctx.ea_importer.run_once()
    assert third.trades == 1
    assert [t.trade_seq for t in env.rows(EaTrade)] == [1, 2, 3]
    with env.ctx.database.session() as db:
        assert (
            db.scalar(select(func.count()).select_from(FactoryTrial)) == trials_before
        )  # never a trial
        assert (
            db.scalar(select(func.count()).select_from(SignalPaperTrade)) == 0
        )  # never AI Fusion PAPER
    calls = len(env.calls)
    overview = env.client.get(API).json()
    detail = env.client.get(f"{API}/portfolios/exp-c07-06").json()
    trades = env.client.get(f"{API}/portfolios/exp-c07-06/ledger").json()
    equity = env.client.get(f"{API}/portfolios/exp-c07-06/equity").json()
    assert len(env.calls) == calls  # GET handlers never call the gateway
    row = overview["portfolios"][0]
    assert row["ea"]["health"] == "ok" and row["ea"]["status"]["state"] == "running"
    assert row["ea"]["status"]["last_risk_decision"]["code"] == "volume_below_minimum"
    assert row["ledger"] == {"closed_trades": 3, "realized_pnl": 117.1}
    assert (
        overview["locks"]["broker_writes_locked"] is True
        and overview["locks"]["demo_available"] is False
    )
    assert overview["locks"]["real_available"] is False
    assert overview["gateway"]["account"]["broker_company"] == "Raw Trading Ltd"
    assert detail["ea"]["status"]["ledger"]["open_positions"][0]["sl"] == 2640.0
    assert [t["trade_seq"] for t in trades["trades"]] == [3, 2, 1] and trades["virtual"] is True
    assert [pt["balance"] for pt in equity["points"]] == [10000.0, 10150.0, 10107.1, 10117.1]
    assert equity["max_drawdown"] == pytest.approx((10150.0 - 10107.1) / 10150.0, abs=1e-6)
    assert equity["live"]["equity"] == 10120.4
    with pytest.raises(Exception, match="append-only"), env.ctx.database.session() as db:
        db.execute(text("UPDATE ea_trades SET net = 0"))


def test_a_changed_status_is_stored_and_a_bad_one_is_reported(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.portfolio()
    status_file = env.files / "status" / "exp-c07-06.json"
    status_file.parent.mkdir(parents=True)
    status_file.write_text(json.dumps(_status("exp-c07-06")))
    env.ctx.ea_importer.run_once()
    status_file.write_text(json.dumps(_status("exp-c07-06", state="paused")))
    env.ctx.ea_importer.run_once()
    assert [s.state for s in env.rows(EaStatusSnapshot)] == ["running", "paused"]
    status_file.write_text('{"format": "techi-ea-status/1", "portf')
    env.ctx.ea_importer.run_once()
    row = env.client.get(API).json()["portfolios"][0]
    assert row["ea"]["health"] == "unreadable" and row["ea"]["status_error"] == "invalid_json"
    old = _status("exp-c07-06", heartbeat_at=p.stamp(datetime.now(UTC) - timedelta(minutes=5)))
    status_file.write_text(json.dumps(old))
    env.ctx.ea_importer.run_once()
    assert env.client.get(API).json()["portfolios"][0]["ea"]["health"] == "stale"


def test_ai_context_transport_validates_and_signs_per_symbol(make_env: Callable[..., Env]) -> None:
    env = make_env()
    now = datetime.now(UTC)
    body = {"format": p.CONTEXT_FORMAT, "context_id": "ctx-1", "symbol": "XAUUSD", "analysis_id": "run-1",
            "regime": "ranging", "trend": "flat", "momentum": "flat", "volatility": "low",
            "preferred_direction": "none", "allowed_directions": [], "state": "WATCH", "confidence": 0.4,
            "market_data_at": p.stamp(now - timedelta(minutes=1)), "analysed_at": p.stamp(now),
            "expires_at": p.stamp(now + timedelta(hours=1)),
            "invalidation": {"price_above": None, "price_below": None}}  # fmt: skip
    answer = service.deliver_context(env.ctx.ea_gateway, body)
    assert answer.status == 201 and answer.body["seq"] == 1
    assert p.verify(env.read("context", "XAUUSD.json"), bytes.fromhex(KEY_HEX))
    with pytest.raises(service.EaError):
        service.deliver_context(env.ctx.ea_gateway, {**body, "state": "BUY_NOW"})


def test_the_overview_lists_versions_and_the_separation_labels(
    make_env: Callable[..., Env],
) -> None:
    env = make_env()
    body = env.client.get(API).json()
    (version,) = body["versions"]
    assert version["version_id"] == env.version_id and version["lifecycle_state"] == "registered"
    assert version["allowed"] == {
        "experimental_paper": True,
        "qualified_paper": False,
        "demo": False,
    }
    assert body["kinds"] == ["experimental_paper", "qualified_paper", "demo"]
    assert body["reauth_actions"] == ["resume", "start"]
    assert body["gateway"]["ea_bridge"]["writable"] is True
    assert set(body["effects"]["emergency_stop"]) == {"new_entries", "positions"}


EA_FIXTURE = Path(__file__).resolve().parents[3] / "dashboard/src/test/fixtures/ea.json"


def test_the_dashboard_ea_fixture_matches_the_api(make_env: Callable[..., Env]) -> None:
    """``dashboard/src/test/fixtures/ea.json`` is captured from this API: one running experimental
    portfolio with telemetry, an open virtual position and three closed virtual trades, and one
    empty qualified portfolio. Regenerate with ``UPDATE_DASHBOARD_FIXTURES=1``; the shape must match."""
    import os

    from .test_api_contract import shape

    env = make_env()
    env.portfolio()
    env.portfolio("qual-1", kind="qualified_paper")
    env.assign()
    env.control("start", reauth=True)
    (env.files / "status").mkdir(parents=True, exist_ok=True)
    (env.files / "ledger").mkdir(parents=True, exist_ok=True)
    (env.files / "status" / "exp-c07-06.json").write_text(json.dumps(_status("exp-c07-06")))
    (env.files / "ledger" / "exp-c07-06.jsonl").write_text("".join(
        json.dumps(t) + "\n" for t in (_trade(1, 150.0, 10150.0), _trade(2, -42.9, 10107.1), _trade(3, 10.0, 10117.1))))  # fmt: skip
    env.ctx.ea_importer.run_once()
    base = f"{API}/portfolios/exp-c07-06"
    body = {"ea": env.client.get(API).json(), "ea/portfolios/exp-c07-06": env.client.get(base).json(),
            "ea/portfolios/exp-c07-06/ledger": env.client.get(f"{base}/ledger").json(),
            "ea/portfolios/exp-c07-06/equity": env.client.get(f"{base}/equity").json(),
            "ea/portfolios/qual-1": env.client.get(f"{API}/portfolios/qual-1").json(),
            "ea/portfolios/qual-1/ledger": env.client.get(f"{API}/portfolios/qual-1/ledger").json(),
            "ea/portfolios/qual-1/equity": env.client.get(f"{API}/portfolios/qual-1/equity").json()}  # fmt: skip
    body["ea"]["reauth_expires_at"] = None  # the dashboard tests start outside a reauth window
    if os.environ.get("UPDATE_DASHBOARD_FIXTURES") == "1":
        EA_FIXTURE.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    committed = json.loads(EA_FIXTURE.read_text(encoding="utf-8"))
    assert shape(body) == shape(committed)
    assert KEY_HEX not in json.dumps(body) and GW_ADMIN not in json.dumps(body)


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_ea_tables_are_append_only_and_trades_unique(backend: str, tmp_path: Path) -> None:
    """0014: triggers refuse UPDATE/DELETE on the append-only EA tables; (portfolio, trade_seq) is
    unique. On PostgreSQL everything runs in one transaction that is rolled back (no rows remain)."""
    import os

    from sqlalchemy.exc import DatabaseError

    from maq_api.db.session import Database

    url = (
        os.environ.get("MAQ_TEST_POSTGRES_URL")
        if backend == "postgresql"
        else f"sqlite:///{tmp_path / 'ea.db'}"
    )
    if not url:
        pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test)")
    db = Database(url)
    db.upgrade()
    insert_portfolio = text("INSERT INTO ea_portfolios (id, name, kind, initial_capital, currency, created_at, "
                            "details) VALUES ('exp-x1', 'x', 'experimental_paper', 1000, 'USD', CURRENT_TIMESTAMP, '{}')")  # fmt: skip
    trade = text("INSERT INTO ea_trades (portfolio_id, trade_seq, ticket, side, volume, entry_price, entry_time, "
                 "exit_price, exit_time, exit_reason, gross, commission, swap, slippage_cost, net, balance_after, "
                 "manifest_id, version_id, bar_open_time, imported_at, raw) VALUES ('exp-x1', 1, 't', 'buy', 0.1, 1, "
                 "CURRENT_TIMESTAMP, 1, CURRENT_TIMESTAMP, 'tp', 0, 0, 0, 0, 0, 1000, 'm', 'v', CURRENT_TIMESTAMP, "
                 "CURRENT_TIMESTAMP, '{}')")  # fmt: skip
    try:
        for statement, match in (("UPDATE ea_portfolios SET name = 'y'", "append-only"),
                                 ("DELETE FROM ea_portfolios", "append-only"),
                                 ("UPDATE ea_trades SET net = 5", "append-only"),
                                 (None, None)):  # fmt: skip
            connection = db.engine.connect()
            transaction = connection.begin()
            try:
                connection.execute(insert_portfolio)
                connection.execute(trade)
                if statement is None:  # the duplicate trade_seq
                    with pytest.raises(DatabaseError):
                        connection.execute(trade)
                else:
                    with pytest.raises(DatabaseError, match=match):
                        connection.execute(text(statement))
            finally:
                transaction.rollback()
                connection.close()
        with db.engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM ea_portfolios")).scalar_one() == 0
    finally:
        db.dispose()


# --------------------------------------------------------------------------- integration hooks
def test_the_lifecycle_module_interface_is_used_and_fails_closed(
    make_env: Callable[..., Env], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Branch techi/v0350-lifecycle: ``maq_api.factory.lifecycle.lifecycle_state(version_id,
    session=None)``; an error (``UnknownVersionError``) is ``unknown``."""
    from maq_api.factory import lifecycle as factory_lifecycle

    env = make_env()
    seen: list[tuple[str, object]] = []

    def state(version_id: str, session: object = None) -> str:
        seen.append((version_id, session))
        return "qualified_paper_eligible"

    monkeypatch.setattr(factory_lifecycle, "lifecycle_state", state, raising=False)
    with env.ctx.database.session() as db:
        assert lifecycle.lifecycle_state(db, env.version_id) == "qualified_paper_eligible"
        assert seen and seen[0][0] == env.version_id and seen[0][1] is db

    def broken(version_id: str, session: object = None) -> str:
        raise LookupError("UnknownVersionError")

    monkeypatch.setattr(factory_lifecycle, "lifecycle_state", broken, raising=False)
    with env.ctx.database.session() as db:
        assert lifecycle.lifecycle_state(db, env.version_id) == "unknown"


def test_paper_active_may_start_an_assignment_but_not_create_one(
    make_env: Callable[..., Env], monkeypatch: pytest.MonkeyPatch
) -> None:
    from .native_acceptance_support import accept_natively

    env = make_env()
    with env.ctx.database.session() as db:
        # F2: a qualified start needs native acceptance (synthetic, test only)
        accept_natively(db, env.version_id, monkeypatch)
    env.portfolio("qual-1", kind="qualified_paper")
    lifecycle.set_provider(lambda _db, _v: "paper_active")
    assert env.assign("qual-1").json()["error"] == "not_qualified_paper_eligible"
    lifecycle.set_provider(lambda _db, _v: "qualified_paper_eligible")
    assert env.assign("qual-1").status_code == 201
    lifecycle.set_provider(lambda _db, _v: "paper_active")  # the lifecycle moved on at the start
    assert env.control("start", "qual-1", reauth=True).status_code == 200


def test_only_qualified_strategy_only_trades_count(
    make_env: Callable[..., Env], monkeypatch: pytest.MonkeyPatch
) -> None:
    from .native_acceptance_support import accept_natively

    env = make_env()
    with env.ctx.database.session() as db:
        # F2: a qualified start needs native acceptance (synthetic, test only)
        accept_natively(db, env.version_id, monkeypatch)
    lifecycle.set_provider(lambda _db, _v: "qualified_paper_eligible")
    env.portfolio("qual-1", kind="qualified_paper")
    env.portfolio()
    env.assign("qual-1")
    env.assign("exp-c07-06")
    manifest_q = env.control("start", "qual-1", reauth=True).json()["event"]["file_id"]
    manifest_e = env.control("start", reauth=True).json()["event"]["file_id"]
    from maq_api.ea.importer import _trade_row

    with env.ctx.database.session() as db:
        for pid, manifest, seq in (("qual-1", manifest_q, 1), ("qual-1", manifest_q, 2),
                                   ("exp-c07-06", manifest_e, 1), ("qual-1", "other", 3)):  # fmt: skip
            db.add(_trade_row(pid, {**_trade(seq, 1.0, 10001.0), "manifest_id": manifest,
                                    "version_id": env.version_id}))  # fmt: skip
    with env.ctx.database.session() as db:
        assert service.qualified_trade_count(db, env.version_id) == 2
    # v03.5.0 integration: the app registers this count (and the EA assignments) with the lifecycle
    from maq_api.factory import lifecycle as factory_lifecycle

    assert service.lifecycle_trade_count in factory_lifecycle._TRADE_COUNTERS
    assert service.lifecycle_assignments in factory_lifecycle._ASSIGNMENT_PROVIDERS


def test_the_context_sender_needs_an_active_hybrid_assignment(make_env: Callable[..., Env]) -> None:
    env = make_env()
    now = datetime.now(UTC)
    body = {"format": p.CONTEXT_FORMAT, "context_id": "ctx-2", "symbol": "XAUUSD", "analysis_id": "run-2",
            "regime": "trending_up", "trend": "up", "momentum": "up", "volatility": "normal",
            "preferred_direction": "buy", "allowed_directions": ["buy"], "state": "ACTIONABLE",
            "confidence": 0.7, "market_data_at": p.stamp(now - timedelta(minutes=1)),
            "analysed_at": p.stamp(now), "expires_at": p.stamp(now + timedelta(hours=1)),
            "invalidation": {"price_above": None, "price_below": 2600.0}}  # fmt: skip
    sender = env.ctx.ea_context_sender
    sender.gateway = env.ctx.ea_gateway
    assert sender.configured is True
    refused = asyncio.run(sender.send_context(body))
    assert refused.sent is False and "HYBRID" in refused.detail
    env.portfolio()
    env.assign(trading_mode="HYBRID")
    delivered = asyncio.run(sender.send_context(body))
    assert delivered.sent is True and delivered.seq == 1 and delivered.digest
    assert p.verify(env.read("context", "XAUUSD.json"), bytes.fromhex(KEY_HEX))
    invalid = asyncio.run(sender.send_context({**body, "state": "GO"}))
    assert invalid.sent is False and "context_bad_choice" in invalid.detail


def test_the_bridge_never_uses_primary(make_env: Callable[..., Env], make_client: Callable[..., TestClient]) -> None:
    """OD-47: without its own terminal the Gold Bot cannot start, although primary is connected and has every price."""
    env = make_env()
    env.portfolio()
    env.assign()
    del env.ctx.terminal_markets["ea-scalping"]
    refused = env.control("start", reauth=True)
    assert refused.status_code == 409 and "ea-scalping" in refused.json()["detail"] and env.calls == []
    view = env.client.get(API).json()["gateway"]
    assert view["terminal_id"] == "ea-scalping" and view["terminal_live"] is False and view["account"] is None
    fresh = make_client(gateway_url="http://127.0.0.1:1", gateway_token="x" * 32, gateway_admin_token="y" * 32)
    bridge = fresh.app.state.context.ea_gateway  # type: ignore[attr-defined]
    assert not bridge.writable and not bridge.readable  # primary's gateway and tokens are not the bridge's

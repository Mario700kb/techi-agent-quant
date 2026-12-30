"""F1 (wave-4 fusion plan §3): the Quant / Gold Bot fusion boundary as failing tests.

Fusion moves records, ownership and UI; it never moves an execution safety control out of the EA. These checks turn
the fusion rules into tests that fail before any increment can weaken them:

1. no compose file, Dockerfile or image helper script mounts, copies or names a DEMO authorization path
   (``techi_demo``, ``demo-auth`` / ``demo_auth``, ``techi-demo-auth``): the DEMO key and DEMO authorizations never
   enter a Quant container or image (rule 1);
2. ``maq_core.ea_protocol.ACTIONS`` holds only risk-reducing actions plus ``resume``; ``restore_prev_state`` (G3,
   D-DUR-1) is allowed ONLY under ``techi-ea-command/2`` and its effect is PAUSED, never running (rule 2 and 3):
   Quant never gains an action that grants execution, and a new command format fails here until it is reviewed;
3. the gateway's ``/admin/ea/*`` routes accept no ``demo`` body while ``BROKER_WRITES_LOCKED`` holds (S1 / S5);
4. the ``maq_core.safety`` locks are ``Final`` code constants with the expected values (S5);
5. ``lifecycle_policy.NEVER_AUTOMATIC`` still lists promotion, PAPER / DEMO start and the locks.

Each detector is a pure function, and ``test_the_detectors_catch_a_mutation`` proves that it fails on a mutated
compose mount, Dockerfile copy and an added grant action. Read only: no file is changed, nothing is deployed.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from maq_api.research import lifecycle_policy
from maq_core import ea_protocol, safety
from tools.ci.check_ci_policy import load_compose

ROOT = Path(__file__).resolve().parents[3]
FORBIDDEN = re.compile(
    r"techi[_-]demo|demo[_-]auth", re.IGNORECASE
)  # techi_demo/, techi-demo-auth/1, demo-auth
#: the command actions that reduce risk, plus resume (re-allows entries of a manifest the operator started)
RISK_REDUCING_OR_RESUME = frozenset({"pause", "resume", "stop", "emergency_stop", "revoke"})
V1_COMMAND_FORMAT = "techi-ea-command/1"
V2_COMMAND_FORMAT = "techi-ea-command/2"
#: allowed only under exactly this command protocol version (D-DUR-1 / G3): restores to PAUSED, never RUNNING
VERSIONED = {V2_COMMAND_FORMAT: frozenset({"restore_prev_state"})}
EXPECTED_LOCKS = {
    "BROKER_WRITES_LOCKED": True,
    "MANUAL_DEMO_WRITES_ENABLED": False,
    "AUTO_DEMO_WRITES_ENABLED": False,
}
SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "work",
    ".claude",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
}


# ---------------------------------------------------------------------------- detectors (pure)
def _strings(node: Any) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield from _strings(key)
            yield from _strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _strings(item)


def compose_violations(data: Any, name: str) -> list[str]:
    """Every string of a parsed compose file (volumes, secrets, configs, build, env...) naming a DEMO auth path."""
    return [f"{name}: {s}" for s in _strings(data) if FORBIDDEN.search(s)]


def script_violations(text: str, name: str) -> list[str]:
    """Non-comment lines of a Dockerfile or image helper script naming a DEMO auth path."""
    return [f"{name}:{n}: {line.strip()}" for n, line in enumerate(text.splitlines(), start=1)
            if not line.lstrip().startswith("#") and FORBIDDEN.search(line)]  # fmt: skip


def grant_actions(actions: tuple[str, ...] | list[str], command_format: str) -> list[str]:
    """Command actions outside the risk-reducing / resume set (``restore_prev_state`` only under /2)."""
    allowed = RISK_REDUCING_OR_RESUME | VERSIONED.get(command_format, frozenset())
    return sorted(set(actions) - allowed)


def _walk(pattern: str) -> list[Path]:
    return sorted(p for p in ROOT.rglob(pattern) if not SKIP_DIRS & set(p.relative_to(ROOT).parts))


def compose_files() -> list[Path]:
    return _walk("compose*.y*ml")


def image_files() -> list[Path]:
    """Dockerfiles and every helper file copied into an image from ``docker/``; not what Python compiled there while another test ran."""
    return sorted({*_walk("Dockerfile*"), *(p for p in (ROOT / "docker").rglob("*") if p.is_file() and p.suffix not in {".asc", ".txt"}
                                              and "__pycache__" not in p.parts)})  # fmt: skip


# ---------------------------------------------------------------------------- 1. no DEMO authorization path
def test_the_scan_covers_the_stack() -> None:
    names = {p.relative_to(ROOT).as_posix() for p in compose_files()}
    assert {"compose.yaml", "compose.onprem.yaml", "compose.onprem.mt5.yaml", "compose.onprem.mt5-ea.yaml",
            "compose.onprem.mt5-ea-terminal.yaml", "compose.research-worker.yaml", "dev/compose.yaml"} <= names  # fmt: skip
    images = {p.relative_to(ROOT).as_posix() for p in image_files()}
    assert {
        "docker/api/Dockerfile",
        "docker/mt5/Dockerfile",
        "docker/mt5/techi-mt5-supervisor",
    } <= images


@pytest.mark.parametrize("path", compose_files(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_compose_file_mounts_a_demo_authorization_path(path: Path) -> None:
    assert compose_violations(load_compose(path), path.name) == []


@pytest.mark.parametrize("path", image_files(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_no_image_copies_or_generates_a_demo_authorization_path(path: Path) -> None:
    assert script_violations(path.read_text(encoding="utf-8", errors="replace"), path.name) == []


# ---------------------------------------------------------------------------- 2. no granting command action
def test_ea_protocol_actions_only_reduce_risk_or_resume() -> None:
    assert grant_actions(ea_protocol.ACTIONS, ea_protocol.COMMAND_FORMAT) == []
    # every command format is reviewed here: a new one (or a new action in one) fails until this guard knows it
    assert dict(ea_protocol.COMMAND_ACTIONS) == {V1_COMMAND_FORMAT: ea_protocol.ACTIONS,
                                                 V2_COMMAND_FORMAT: ("restore_prev_state",)}  # fmt: skip
    for command_format, actions in ea_protocol.COMMAND_ACTIONS.items():
        assert grant_actions(actions, command_format) == [], command_format
    assert ea_protocol.RESTORE_EFFECT == "paused"  # a restore never resumes entries
    prev = "ab" * 32
    for action in ("start", "grant", "enable_demo", "demo", "order", "authorize"):
        with pytest.raises(ea_protocol.ProtocolError):  # the gateway's own validation refuses it
            ea_protocol.validate_command_body({"format": ea_protocol.COMMAND_FORMAT, "command_id": "c" * 32,
                                               "portfolio_id": "exp-c07-06", "action": action, "reason": "x"})  # fmt: skip
    for action in (
        "start",
        "grant",
        "enable_demo",
        "demo",
        "order",
        "authorize",
        "resume",
        "running",
    ):
        with pytest.raises(
            ea_protocol.ProtocolError
        ):  # /2 carries restore_prev_state and nothing else
            ea_protocol.validate_command_body({"format": V2_COMMAND_FORMAT, "command_id": "c" * 32,
                                               "portfolio_id": "exp-c07-06", "action": action,
                                               "prev_sha256": prev, "reason": f"x prev_sha256={prev}"})  # fmt: skip
    with pytest.raises(ea_protocol.ProtocolError):  # /1 never carries restore_prev_state
        ea_protocol.validate_command_body({"format": V1_COMMAND_FORMAT, "command_id": "c" * 32,
                                           "portfolio_id": "exp-c07-06", "action": "restore_prev_state",
                                           "reason": "x"})  # fmt: skip


# ---------------------------------------------------------------------------- 3. the gateway refuses demo
def _demo_manifest() -> dict[str, Any]:
    spec = {"format": "techi-strategy/1", "strategy_id": "SF-TEST-001", "version": "0.1", "timeframe": "M15",
            "risk": {"risk_per_trade": 0.01, "max_positions": 1}}  # fmt: skip
    now = datetime.now(UTC).replace(microsecond=0)
    p = ea_protocol
    return {
        "format": p.MANIFEST_FORMAT, "manifest_id": "0" * 31 + "1", "portfolio_id": "exp-c07-06",
        "assignment_id": "17", "environment": "test", "mode": "demo", "trading_mode": "STRATEGY_ONLY",
        "authorization": {"new_entries": True, "manage_positions": True},
        "account": {"server": "ICMarketsSC-Demo", "login_masked": "*****361", "company": "Raw Trading Ltd",
                    "kind": "demo"},
        "symbol": {"name": "XAUUSD", "contract_size": 100.0, "tick_size": 0.01, "tick_value": 1.0,
                   "volume_min": 0.01, "volume_step": 0.01, "volume_max": 100.0, "digits": 2},
        "strategy": {"version_id": p.strategy_digest(spec), "strategy_id": "SF-TEST-001",
                     "grammar": p.STRATEGY_GRAMMAR, "spec": spec},
        "risk": {"policy_version": p.RISK_POLICY_VERSION, "risk_per_trade": 0.01, "max_positions": 1,
                 "max_trades_per_day": 10, "max_daily_loss": 0.02, "max_drawdown": 0.10, "cooldown_bars": 1,
                 "max_margin_usage": 0.5, "leverage_cap": 200},
        "portfolio": {"initial_capital": 10000.0, "currency": "USD"},
        "costs": {"profile_id": None, "commission_per_lot_round_turn": 0.0, "slippage_points": 10,
                  "spread_gate": {"rule": "max_points", "max_points": 60}},
        "sessions": {"rule": "server_session_window", "before_break_minutes": 30, "after_open_minutes": 15,
                     "weekend_close_buffer_minutes": 30},
        "config_version": 3, "valid_from": p.stamp(now - timedelta(minutes=1)),
        "valid_until": p.stamp(now + timedelta(days=1)),
    }  # fmt: skip


async def test_no_admin_ea_route_accepts_demo_while_the_locks_hold(tmp_path: Path) -> None:
    from maq_brokers.mt5 import Mt5Broker
    from maq_core.clock import ManualClock
    from maq_mt5_gateway.app import create_app
    from maq_mt5_gateway.ea import EaBridge
    from tests.fakes import mt5 as c
    from tests.fakes.mt5_server import SimulatedTerminal

    assert safety.BROKER_WRITES_LOCKED is True
    t0 = datetime(2026, 11, 26, 2, tzinfo=UTC)
    sim = SimulatedTerminal(now=t0)
    sim.add_symbol("XAUUSD", bid=2400.0, ask=2400.2)
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 52611361,
                   "server": "ICMarketsSC-Demo", "company": "Raw Trading Ltd"}  # fmt: skip
    broker = Mt5Broker(sim, clock=ManualClock(t0))
    await broker.connect()
    (tmp_path / "ea.key").write_text("5a" * 32 + "\n")  # synthetic test key
    files = tmp_path / "Files" / "techi"
    bridge = EaBridge.from_settings(str(files), str(tmp_path / "state"),
                                    {"MAQ_EA_HMAC_KEY_FILE": str(tmp_path / "ea.key")})  # fmt: skip
    admin = "a" * 32
    app = create_app(broker, token="r" * 32, admin_token=admin, ea_bridge=bridge,
                     demo_servers=frozenset({"ICMarketsSC-Demo"}))  # fmt: skip
    routes = sorted((m, r.path) for r in app.routes if hasattr(r, "methods") and r.path.startswith("/admin/ea")
                    for m in r.methods)  # fmt: skip
    assert routes == [
        ("POST", "/admin/ea/command"),
        ("POST", "/admin/ea/context"),
        ("POST", "/admin/ea/manifest"),
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://gw"
    ) as client:
        for _, path in routes:
            answer = await client.post(
                path, json=_demo_manifest(), headers={"Authorization": f"Bearer {admin}"}
            )
            assert answer.status_code in (422, 423), (path, answer.status_code)
        manifest = await client.post("/admin/ea/manifest", json=_demo_manifest(),
                                     headers={"Authorization": f"Bearer {admin}"})  # fmt: skip
    assert manifest.status_code == 423 and manifest.json()["code"] == "demo_locked"
    assert not files.exists()  # nothing was written for the EA


# ---------------------------------------------------------------------------- 4. the locks are Final constants
def test_the_safety_locks_are_final_code_constants_with_the_expected_values() -> None:
    tree = ast.parse(Path(safety.__file__).read_text(encoding="utf-8"))
    found: dict[str, tuple[str, Any]] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id in EXPECTED_LOCKS
        ):
            annotation = (
                node.annotation.value
                if isinstance(node.annotation, ast.Subscript)
                else node.annotation
            )
            assert isinstance(node.value, ast.Constant)
            found[node.target.id] = (ast.unparse(annotation), node.value.value)
        elif isinstance(node, ast.Assign):  # never re-assigned without the annotation
            assert not {t.id for t in node.targets if isinstance(t, ast.Name)} & set(EXPECTED_LOCKS)
    assert found == {name: ("Final", value) for name, value in EXPECTED_LOCKS.items()}
    assert {name: getattr(safety, name) for name in EXPECTED_LOCKS} == EXPECTED_LOCKS


# ---------------------------------------------------------------------------- 5. never automatic
def test_the_lifecycle_policy_never_automates_promotion_trading_or_the_locks() -> None:
    never = set(lifecycle_policy.NEVER_AUTOMATIC)
    assert {"mark_paper_eligible", "mark_demo_eligible", "PAPER / DEMO start or enrolment",
            "any maq_core.safety lock"} <= never  # fmt: skip
    gate = {s["id"]: (s["automation"], s["gate"]) for s in lifecycle_policy.STEPS}
    assert gate["paper"] == gate["demo"] == ("gate", "promotion_approval")
    assert gate["native_acceptance"] == ("gate", "native_evidence")
    assert {"promotion_approval", "trading_activation", "native_evidence"} <= set(
        lifecycle_policy.GATES
    )


# ---------------------------------------------------------------------------- the detectors fail on a mutation
def test_the_detectors_catch_a_mutation(tmp_path: Path) -> None:
    compose = tmp_path / "compose.mutated.yaml"
    compose.write_text(
        "services:\n  api:\n    volumes:\n      - /srv/terminal/MQL5/Files/techi_demo:/run/demo:ro\n"
        "  mt5:\n    secrets: [demo_key]\nsecrets:\n  demo_key:\n    file: /etc/techi/techi-demo-auth.json\n",
        encoding="utf-8",
    )
    mutated = load_compose(compose)
    assert len(compose_violations(mutated, "compose.mutated.yaml")) == 2
    assert script_violations("FROM x\n# techi_demo is never copied\nCOPY demo-auth/ /opt/\n", "Dockerfile") == [
        "Dockerfile:3: COPY demo-auth/ /opt/"]  # fmt: skip
    assert grant_actions((*ea_protocol.ACTIONS, "grant_demo"), ea_protocol.COMMAND_FORMAT) == [
        "grant_demo"
    ]
    assert grant_actions((*ea_protocol.ACTIONS, "restore_prev_state"), V1_COMMAND_FORMAT) == [
        "restore_prev_state"
    ]
    assert grant_actions((*ea_protocol.ACTIONS, "restore_prev_state"), V2_COMMAND_FORMAT) == []
    assert grant_actions(("restore_prev_state", "grant_demo"), V2_COMMAND_FORMAT) == ["grant_demo"]
    assert grant_actions(("restore_prev_state", "start"), V2_COMMAND_FORMAT) == ["start"]
    assert grant_actions(("restore_prev_state",), "techi-ea-command/3") == ["restore_prev_state"]

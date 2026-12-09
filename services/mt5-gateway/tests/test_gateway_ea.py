"""v03.5.0: the TECHI EA file bridge (TECHI_EA_PROTOCOL_V1 §1, §7, §8) and the clock re-detection.

* writes need the ADMIN token, validate the body, number it (manifests and commands share one
  per-portfolio stream, contexts one per symbol), sign it and write it atomically;
* without a valid key nothing is written (503); the key is never in a response or a log line;
* names cannot leave the files dir; demo manifests are refused while BROKER_WRITES_LOCKED;
* reads (read token) refuse oversized, partial or malformed EA files instead of half-using them;
* the trade-server offset is re-detected after every successful admin login.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from maq_api.services.freshness import Freshness, classify
from maq_brokers.mt5 import Mt5Broker
from maq_core import ea_protocol as p
from maq_core.clock import ManualClock
from maq_mt5_gateway import cli
from maq_mt5_gateway.app import create_app
from maq_mt5_gateway.clock import ServerClock, expected_offset_hours, rule_offset_hours
from maq_mt5_gateway.ea import EaBridge
from tests.fakes import mt5 as c
from tests.fakes.mt5_server import SimulatedTerminal

T0 = datetime(2026, 11, 26, 2, tzinfo=UTC)
TOKEN = "r" * 32
ADMIN = "a" * 32
KEY_HEX = "00112233445566778899aabbccddeeff" * 2 + "0f1e2d3c4b5a6978"
KEY = bytes.fromhex(KEY_HEX)
READ = {"Authorization": f"Bearer {TOKEN}"}
ADMIN_H = {"Authorization": f"Bearer {ADMIN}"}
SPEC = {"format": "techi-strategy/1", "strategy_id": "SF-TEST-001", "version": "0.1",
        "timeframe": "M15", "risk": {"risk_per_trade": 0.01, "max_positions": 1}}  # fmt: skip
NOW = datetime.now(UTC).replace(microsecond=0)


def manifest(portfolio: str = "exp-c07-06", **changes: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "format": p.MANIFEST_FORMAT, "manifest_id": "0" * 31 + "1", "portfolio_id": portfolio,
        "assignment_id": "17", "environment": "test", "mode": "experimental_paper",
        "trading_mode": "STRATEGY_ONLY",
        "authorization": {"new_entries": True, "manage_positions": True},
        "account": {"server": "ICMarketsSC-Demo", "login_masked": "*****361",
                    "company": "Raw Trading Ltd", "kind": "demo"},
        "symbol": {"name": "XAUUSD", "contract_size": 100.0, "tick_size": 0.01, "tick_value": 1.0,
                   "volume_min": 0.01, "volume_step": 0.01, "volume_max": 100.0, "digits": 2},
        "strategy": {"version_id": p.strategy_digest(SPEC), "strategy_id": "SF-TEST-001",
                     "grammar": p.STRATEGY_GRAMMAR, "spec": SPEC},
        "risk": {"policy_version": p.RISK_POLICY_VERSION, "risk_per_trade": 0.01, "max_positions": 1,
                 "max_trades_per_day": 10, "max_daily_loss": 0.02, "max_drawdown": 0.10,
                 "cooldown_bars": 1, "max_margin_usage": 0.5, "leverage_cap": 200},
        "portfolio": {"initial_capital": 10000.0, "currency": "USD"},
        "costs": {"profile_id": None, "commission_per_lot_round_turn": 0.0, "slippage_points": 10,
                  "spread_gate": {"rule": "max_points", "max_points": 60}},
        "sessions": {"rule": "server_session_window", "before_break_minutes": 30,
                     "after_open_minutes": 15, "weekend_close_buffer_minutes": 30},
        "config_version": 3,
        "valid_from": p.stamp(NOW - timedelta(minutes=1)),
        "valid_until": p.stamp(NOW + timedelta(days=1)),
    }  # fmt: skip
    body.update(changes)
    return body


def command(portfolio: str = "exp-c07-06", action: str = "pause") -> dict[str, Any]:
    return {"format": p.COMMAND_FORMAT, "command_id": "c" * 32, "portfolio_id": portfolio,
            "action": action, "reason": "operator pause"}  # fmt: skip


def context(symbol: str = "XAUUSD") -> dict[str, Any]:
    return {"format": p.CONTEXT_FORMAT, "context_id": "ctx-1", "symbol": symbol, "analysis_id": "run-9",
            "regime": "trending_up", "trend": "up", "momentum": "up", "volatility": "normal",
            "preferred_direction": "buy", "allowed_directions": ["buy"], "state": "ACTIONABLE",
            "confidence": 0.7, "market_data_at": p.stamp(NOW - timedelta(minutes=2)),
            "analysed_at": p.stamp(NOW - timedelta(minutes=1)),
            "expires_at": p.stamp(NOW + timedelta(hours=1)),
            "invalidation": {"price_above": None, "price_below": 2300.5}}  # fmt: skip


def bridge(tmp_path: Path, key: str | None = KEY_HEX) -> EaBridge:
    env: dict[str, str] = {}
    if key is not None:
        (tmp_path / "ea.key").write_text(key + "\n")
        env["MAQ_EA_HMAC_KEY_FILE"] = str(tmp_path / "ea.key")
    return EaBridge.from_settings(str(tmp_path / "Files" / "techi"), str(tmp_path / "state"), env)


async def make(tmp_path: Path, ea: EaBridge | None = None, **kwargs: Any) -> httpx.AsyncClient:
    sim = SimulatedTerminal(now=T0)
    sim.add_symbol("XAUUSD", bid=2400.0, ask=2400.2)
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 52611361,
                   "server": "ICMarketsSC-Demo", "company": "Raw Trading Ltd"}  # fmt: skip
    broker = Mt5Broker(sim, clock=ManualClock(T0))
    await broker.connect()
    kwargs.setdefault("admin_token", ADMIN)
    app = create_app(broker, token=TOKEN, ea_bridge=ea if ea is not None else bridge(tmp_path),
                     demo_servers=frozenset({"ICMarketsSC-Demo"}), **kwargs)  # fmt: skip
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw")


def files(tmp_path: Path) -> Path:
    return tmp_path / "Files" / "techi"


# --------------------------------------------------------------------------- writes
async def test_manifest_is_validated_numbered_signed_and_written_atomically(tmp_path: Path) -> None:
    client = await make(tmp_path)
    response = await client.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["seq"] == 1 and body["manifest_id"] == "0" * 31 + "1"
    assert body["path"] == "manifests/exp-c07-06.json"
    raw = (files(tmp_path) / "manifests" / "exp-c07-06.json").read_bytes()
    written = json.loads(raw)
    assert raw == p.canonical_bytes(written)  # the file holds the canonical bytes
    assert p.verify(written, KEY) and written["digest"] == body["digest"]
    assert written["seq"] == 1 and p.STAMP.match(written["issued_at"])
    p.validate_signed(written, p.validate_manifest_body)
    assert [x.name for x in (files(tmp_path) / "manifests").iterdir()] == ["exp-c07-06.json"]
    tampered = {**written, "mode": "qualified_paper"}
    assert not p.verify(tampered, KEY)


async def test_manifests_and_commands_share_one_stream_contexts_have_their_own(
    tmp_path: Path,
) -> None:
    client = await make(tmp_path)
    seqs = []
    for path, payload in (("/admin/ea/manifest", manifest()), ("/admin/ea/command", command()),
                          ("/admin/ea/manifest", manifest()), ("/admin/ea/command", command(action="resume"))):  # fmt: skip
        response = await client.post(path, json=payload, headers=ADMIN_H)
        assert response.status_code == 201, response.text
        seqs.append(response.json()["seq"])
    assert seqs == [1, 2, 3, 4]
    other = await client.post("/admin/ea/manifest", json=manifest("exp-other"), headers=ADMIN_H)
    assert other.json()["seq"] == 1  # per portfolio
    ctx = await client.post("/admin/ea/context", json=context(), headers=ADMIN_H)
    assert (
        ctx.status_code == 201
        and ctx.json()["seq"] == 1
        and ctx.json()["path"] == "context/XAUUSD.json"
    )
    signed = json.loads((files(tmp_path) / "context" / "XAUUSD.json").read_text())
    assert p.verify(signed, KEY)
    p.validate_signed(signed, p.validate_context_body)


async def test_the_sequence_survives_a_restart_and_a_lost_state_file(tmp_path: Path) -> None:
    client = await make(tmp_path)
    for _ in range(3):
        await client.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)
    restarted = await make(tmp_path)  # a new process: the seq comes from the state dir
    assert (await restarted.post("/admin/ea/command", json=command(), headers=ADMIN_H)).json()[
        "seq"
    ] == 4
    (tmp_path / "state" / "ea_seq.json").unlink()  # lost state: the files on disk still count
    again = await make(tmp_path)
    assert (await again.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)).json()[
        "seq"
    ] == 5


async def test_an_unreadable_sequence_state_refuses_instead_of_restarting_at_one(
    tmp_path: Path,
) -> None:
    client = await make(tmp_path)
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "ea_seq.json").write_text("{not json")
    response = await client.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)
    assert response.status_code == 503 and response.json()["error"] == "ea_state_unreadable"
    assert not (files(tmp_path) / "manifests").exists()


async def test_writes_need_the_admin_token(tmp_path: Path) -> None:
    client = await make(tmp_path)
    for headers in ({}, READ, {"Authorization": "Bearer wrong"}):
        response = await client.post("/admin/ea/manifest", json=manifest(), headers=headers)
        assert response.status_code == 401
    without_admin = await make(tmp_path, admin_token=None)
    response = await without_admin.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)
    assert response.status_code == 401
    assert not files(tmp_path).exists()


@pytest.mark.parametrize("key", [None, "abc", "zz" * 40, "00" * 16])
async def test_without_a_valid_key_nothing_is_written(tmp_path: Path, key: str | None) -> None:
    ea = bridge(tmp_path, key)
    assert ea.key_state == ("missing" if key is None else "invalid")
    client = await make(tmp_path, ea)
    for path, payload in (("/admin/ea/manifest", manifest()), ("/admin/ea/command", command()),
                          ("/admin/ea/context", context())):  # fmt: skip
        response = await client.post(path, json=payload, headers=ADMIN_H)
        assert response.status_code == 503 and response.json()["error"] == "ea_key_unavailable"
    assert not files(tmp_path).exists() and not (tmp_path / "state").exists()
    status = (await client.get("/status", headers=READ)).json()
    assert status["ea"]["key"] == ea.key_state and status["ea"]["writes"] == "refused"


async def test_the_key_never_reaches_a_response_or_a_log_line(tmp_path: Path,
                                                               caplog: pytest.LogCaptureFixture) -> None:  # fmt: skip
    caplog.set_level(logging.DEBUG)
    client = await make(tmp_path)
    texts = [repr(bridge(tmp_path))]
    for path, payload in (("/admin/ea/manifest", manifest()), ("/admin/ea/command", command()),
                          ("/admin/ea/context", context()), ("/admin/ea/manifest", manifest(mode="demo"))):  # fmt: skip
        texts.append((await client.post(path, json=payload, headers=ADMIN_H)).text)
    for path in ("/status", "/ea/status", "/ea/ledger/exp-c07-06", "/health"):
        texts.append((await client.get(path, headers=READ)).text)
    texts += [r.getMessage() for r in caplog.records]
    joined = "\n".join(texts).lower()
    assert KEY_HEX.lower() not in joined and KEY_HEX[:16].lower() not in joined
    assert any("ea: wrote manifest" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    "portfolio", ["../evil", "a/b", "AB-C", "ab", "-abc", "x" * 49, "ab..c/", "..", "abc\\..\\x"]
)
async def test_names_cannot_leave_the_files_dir(tmp_path: Path, portfolio: str) -> None:
    client = await make(tmp_path)
    for path, payload in (("/admin/ea/manifest", manifest(portfolio)),
                          ("/admin/ea/command", command(portfolio))):  # fmt: skip
        response = await client.post(path, json=payload, headers=ADMIN_H)
        assert response.status_code == 422, response.text
        assert response.json()["code"] in ("bad_format", "bad_string")
    ledger = await client.get(f"/ea/ledger/{portfolio}", headers=READ)
    assert ledger.status_code in (307, 404, 422) and "trades" not in ledger.text
    assert not any(tmp_path.rglob("*.json"))


async def test_an_expired_ai_context_is_refused(tmp_path: Path) -> None:
    client = await make(tmp_path)
    body = {**context(), "market_data_at": p.stamp(NOW - timedelta(hours=3)),
            "analysed_at": p.stamp(NOW - timedelta(hours=2)), "expires_at": p.stamp(NOW - timedelta(hours=1))}  # fmt: skip
    response = await client.post("/admin/ea/context", json=body, headers=ADMIN_H)
    assert response.status_code == 422 and response.json()["code"] == "expired"
    assert not (files(tmp_path) / "context").exists()


@pytest.mark.parametrize("symbol", ["../XAU", ".XAU", "XAU/USD", "X", "XAU\\USD"])
async def test_context_symbols_cannot_leave_the_files_dir(tmp_path: Path, symbol: str) -> None:
    client = await make(tmp_path)
    response = await client.post("/admin/ea/context", json=context(symbol), headers=ADMIN_H)
    assert response.status_code == 422
    assert not (files(tmp_path) / "context").exists()


@pytest.mark.parametrize(("change", "code"), [
    ({"seq": 9}, "gateway_field"),
    ({"hmac": "0" * 64}, "gateway_field"),
    ({"extra": 1}, "unknown_key"),
    ({"mode": "real"}, "bad_choice"),
    ({"trading_mode": "AI_FUSION"}, "bad_choice"),
    ({"environment": "prod"}, "bad_choice"),
    ({"valid_until": p.stamp(NOW + timedelta(days=8))}, "bad_validity"),
    ({"valid_from": p.stamp(NOW - timedelta(days=2)), "valid_until": p.stamp(NOW - timedelta(days=1))}, "expired"),
    ({"valid_until": "2026-11-27T02:00:00+00:00"}, "bad_time"),
])  # fmt: skip
async def test_invalid_manifests_are_refused(
    tmp_path: Path, change: dict[str, Any], code: str
) -> None:
    client = await make(tmp_path)
    response = await client.post("/admin/ea/manifest", json=manifest(**change), headers=ADMIN_H)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == code
    assert not files(tmp_path).exists()


async def test_strategy_digest_risk_and_account_are_checked(tmp_path: Path) -> None:
    client = await make(tmp_path)
    body = manifest()
    body["strategy"] = {**body["strategy"], "spec": {**SPEC, "version": "0.2"}}
    assert (await client.post("/admin/ea/manifest", json=body, headers=ADMIN_H)).json()[
        "code"
    ] == "strategy_digest"
    body = manifest()
    body["risk"] = {**body["risk"], "risk_per_trade": 0.05}  # above the hard limit 0.02
    assert (await client.post("/admin/ea/manifest", json=body, headers=ADMIN_H)).json()[
        "code"
    ] == "out_of_range"
    body = manifest()
    body["account"] = {**body["account"], "kind": "real"}
    assert (await client.post("/admin/ea/manifest", json=body, headers=ADMIN_H)).json()[
        "code"
    ] == "bad_choice"


async def test_demo_is_refused_while_broker_writes_are_locked(tmp_path: Path) -> None:
    client = await make(tmp_path)
    response = await client.post("/admin/ea/manifest", json=manifest(mode="demo"), headers=ADMIN_H)
    assert response.status_code == 423 and response.json()["code"] == "demo_locked"
    assert not files(tmp_path).exists()


# --------------------------------------------------------------------------- D-DUR-1: techi-ea-command/2 restore
PREV_SHA = "ab" * 32


def restore(
    portfolio: str = "exp-c07-06", command_id: str = "d" * 32, **changes: Any
) -> dict[str, Any]:
    body = {"format": p.COMMAND_FORMAT_V2, "command_id": command_id, "portfolio_id": portfolio,
            "action": "restore_prev_state", "prev_sha256": PREV_SHA,
            "reason": f"operator restore to PAUSED prev_sha256={PREV_SHA}"}  # fmt: skip
    body.update(changes)
    return body


async def test_restore_is_signed_as_v2_on_the_portfolio_stream_and_persisted_first(
    tmp_path: Path,
) -> None:
    client = await make(tmp_path)
    assert (await client.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)).json()[
        "seq"
    ] == 1
    response = await client.post("/admin/ea/command", json=restore(), headers=ADMIN_H)
    assert response.status_code == 201, response.text
    body = response.json()
    assert (
        body["seq"] == 2 and body["action"] == "restore_prev_state" and body["effect"] == "paused"
    )
    assert body["format"] == "techi-ea-command/2" and body["prev_sha256"] == PREV_SHA
    raw = (files(tmp_path) / "commands" / "exp-c07-06.json").read_bytes()
    written = json.loads(raw)
    assert raw == p.canonical_bytes(written) and p.verify(written, KEY)
    p.validate_signed(written, p.validate_command_body)
    assert p.check_restore_command(written, KEY, portfolio_id="exp-c07-06", last_seq=1,
                                   prev_sha256=PREV_SHA) == "paused"  # fmt: skip
    assert json.loads((tmp_path / "state" / "ea_restores.json").read_text()) == ["d" * 32]
    status = (await client.get("/ea/status", headers=READ)).json()
    (row,) = status["portfolios"]
    assert (
        row["command"]["action"] == "restore_prev_state"
        and row["command"]["prev_sha256"] == PREV_SHA
    )
    # a v1 command afterwards stays v1 and keeps the same stream (a pause, then the separate resume)
    pause = await client.post("/admin/ea/command", json=command(), headers=ADMIN_H)
    assert (
        pause.json()["seq"] == 3 and "format" not in pause.json() and "effect" not in pause.json()
    )
    assert (
        json.loads((files(tmp_path) / "commands" / "exp-c07-06.json").read_text())["format"]
        == p.COMMAND_FORMAT
    )


async def test_a_replayed_restore_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    client = await make(tmp_path)
    await client.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)
    assert (
        await client.post("/admin/ea/command", json=restore(), headers=ADMIN_H)
    ).status_code == 201
    before = (files(tmp_path) / "commands" / "exp-c07-06.json").read_bytes()
    replay = await client.post("/admin/ea/command", json=restore(), headers=ADMIN_H)
    assert replay.status_code == 409 and replay.json()["code"] == "replayed"
    restarted = await make(tmp_path)  # the used ids survive a restart (state dir)
    again = await restarted.post("/admin/ea/command", json=restore(), headers=ADMIN_H)
    assert again.status_code == 409 and again.json()["code"] == "replayed"
    assert (files(tmp_path) / "commands" / "exp-c07-06.json").read_bytes() == before
    fresh = await restarted.post(
        "/admin/ea/command", json=restore(command_id="e" * 32), headers=ADMIN_H
    )
    assert fresh.status_code == 201 and fresh.json()["seq"] == 3  # a new command, a higher seq


async def test_an_unreadable_restore_state_refuses(tmp_path: Path) -> None:
    client = await make(tmp_path)
    await client.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)
    (tmp_path / "state" / "ea_restores.json").write_text("{not json")
    response = await client.post("/admin/ea/command", json=restore(), headers=ADMIN_H)
    assert response.status_code == 503 and response.json()["error"] == "ea_state_unreadable"
    assert not (files(tmp_path) / "commands").exists()


@pytest.mark.parametrize(("body", "code"), [
    (restore(format=p.COMMAND_FORMAT), "unknown_key"),  # /1 never carries prev_sha256
    ({k: v for k, v in restore(format=p.COMMAND_FORMAT).items() if k != "prev_sha256"}, "bad_choice"),
    ({k: v for k, v in restore().items() if k != "prev_sha256"}, "missing_key"),
    (restore(prev_sha256="AB" * 32, reason="r prev_sha256=" + "AB" * 32), "bad_format"),
    (restore(prev_sha256="ab" * 31, reason="r prev_sha256=" + "ab" * 31), "bad_string"),
    (restore(reason="operator restore"), "prev_sha256_reason"),
    (restore(reason="r prev_sha256=" + "cd" * 32), "prev_sha256_reason"),
    (restore(action="resume"), "bad_choice"),  # every /1 action stays /1
    (restore(seq=5), "gateway_field"),
])  # fmt: skip
async def test_restore_needs_v2_and_a_well_formed_prev_sha256(tmp_path: Path, body: dict[str, Any],
                                                              code: str) -> None:  # fmt: skip
    client = await make(tmp_path)
    await client.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)
    response = await client.post("/admin/ea/command", json=body, headers=ADMIN_H)
    assert response.status_code == 422 and response.json()["code"] == code, response.text
    assert (
        not (files(tmp_path) / "commands").exists()
        and not (tmp_path / "state" / "ea_restores.json").exists()
    )


async def test_restore_is_refused_for_a_demo_portfolio_while_locked_and_without_a_manifest(
    tmp_path: Path,
) -> None:
    from maq_core import safety

    assert safety.BROKER_WRITES_LOCKED is True
    client = await make(tmp_path)
    missing = await client.post("/admin/ea/command", json=restore(), headers=ADMIN_H)
    assert missing.status_code == 422 and missing.json()["code"] == "restore_no_manifest"
    # a demo manifest the gateway itself would refuse today (written by hand: a pre-lock / foreign file)
    folder = files(tmp_path) / "manifests"
    folder.mkdir(parents=True)
    demo = p.sign({**manifest(mode="demo"), "seq": 1, "issued_at": p.stamp(NOW)}, KEY)
    (folder / "exp-c07-06.json").write_bytes(p.canonical_bytes(demo))
    refused = await client.post("/admin/ea/command", json=restore(), headers=ADMIN_H)
    assert refused.status_code == 423 and refused.json()["code"] == "demo_locked"
    (folder / "exp-c07-06.json").write_text("{broken")
    broken = await client.post("/admin/ea/command", json=restore(), headers=ADMIN_H)
    assert broken.status_code == 422 and broken.json()["code"] == "restore_no_manifest"
    assert not (files(tmp_path) / "commands").exists() and not (tmp_path / "state").exists()
    # the risk-reducing /1 commands are never blocked by this guard
    assert (
        await client.post("/admin/ea/command", json=command(), headers=ADMIN_H)
    ).status_code == 201


async def test_restore_without_the_key_writes_nothing_and_never_logs_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    ea = bridge(tmp_path, None)
    client = await make(tmp_path, ea)
    response = await client.post("/admin/ea/command", json=restore(), headers=ADMIN_H)
    assert response.status_code == 503 and response.json()["error"] == "ea_key_unavailable"
    assert not files(tmp_path).exists() and not (tmp_path / "state").exists()
    (tmp_path / "k").mkdir()
    keyed = await make(tmp_path / "k")
    await keyed.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)
    text = (await keyed.post("/admin/ea/command", json=restore(), headers=ADMIN_H)).text
    joined = "\n".join([text, *(r.getMessage() for r in caplog.records)]).lower()
    assert (
        KEY_HEX.lower() not in joined and KEY_HEX[:16].lower() not in joined and "hmac" not in text
    )


async def test_bodies_are_parsed_strictly(tmp_path: Path) -> None:
    client = await make(tmp_path)
    raw = json.dumps(command()).replace('"action": "pause"', '"action": "pause", "action": "stop"')
    response = await client.post(
        "/admin/ea/command", content=raw, headers={**ADMIN_H, "content-type": "application/json"}
    )
    assert response.status_code == 422 and response.json()["code"] == "duplicate_key"
    raw = json.dumps(context()).replace("0.7", "NaN")
    response = await client.post(
        "/admin/ea/context", content=raw, headers={**ADMIN_H, "content-type": "application/json"}
    )
    assert response.status_code == 422 and response.json()["code"] == "not_finite"
    big = b'{"x":"' + b"a" * (300 * 1024) + b'"}'
    response = await client.post(
        "/admin/ea/command", content=big, headers={**ADMIN_H, "content-type": "application/json"}
    )
    assert response.status_code == 413


def test_a_failed_rename_leaves_no_temp_file_and_the_old_file(tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    from maq_mt5_gateway import ea as ea_module

    target = tmp_path / "manifests" / "x.json"
    ea_module._atomic_write(target, b"old")

    def boom(*_: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(ea_module.os, "replace", boom)
    with pytest.raises(OSError):
        ea_module._atomic_write(target, b"new")
    assert target.read_bytes() == b"old" and sorted(x.name for x in target.parent.iterdir()) == [
        "x.json"
    ]


# --------------------------------------------------------------------------- reads
def status_body(portfolio: str = "exp-c07-06", **changes: Any) -> dict[str, Any]:
    return {"format": p.STATUS_FORMAT, "portfolio_id": portfolio, "ea_version": "1.0.0", "ea_build": "host",
            "heartbeat_at": p.stamp(NOW), "terminal_connected": True, "state": "running",
            "ledger": {"initial_capital": 10000.0, "balance": 10010.0, "equity": 10012.5,
                       "open_positions": []}, **changes}  # fmt: skip


async def test_status_lists_portfolios_and_refuses_bad_files(tmp_path: Path) -> None:
    client = await make(tmp_path)
    await client.post("/admin/ea/manifest", json=manifest(), headers=ADMIN_H)
    status = files(tmp_path) / "status"
    status.mkdir(parents=True)
    (status / "exp-c07-06.json").write_text(json.dumps(status_body()))
    (status / "exp-broken.json").write_text('{"format": "techi-ea-status/1", "portf')  # mid-write
    (status / "exp-big.json").write_bytes(b" " * (p.MAX_STATUS_BYTES + 1))
    (status / "exp-wrong.json").write_text(json.dumps(status_body("exp-other")))
    (status / "exp-c07-06.json.tmp.abc123").write_text("garbage")
    (status / "NOT_A_PORTFOLIO.json").write_text(json.dumps(status_body()))
    body = (await client.get("/ea/status", headers=READ)).json()
    rows = {r["portfolio_id"]: r for r in body["portfolios"]}
    assert sorted(rows) == ["exp-big", "exp-broken", "exp-c07-06", "exp-wrong"]
    assert (
        rows["exp-c07-06"]["status"]["state"] == "running"
        and rows["exp-c07-06"]["status_error"] is None
    )
    assert (
        rows["exp-c07-06"]["manifest"]["seq"] == 1 and "hmac" not in rows["exp-c07-06"]["manifest"]
    )
    assert (
        rows["exp-broken"]["status"] is None
        and rows["exp-broken"]["status_error"] == "invalid_json"
    )
    assert rows["exp-big"]["status_error"] == "too_large"
    assert rows["exp-wrong"]["status_error"] == "portfolio_mismatch"
    assert body["bridge"]["key"] == "configured"
    assert (await client.get("/ea/status")).status_code == 401
    assert (await client.get("/ea/status", headers=ADMIN_H)).status_code == 401  # read token only


def trade(seq: int, **changes: Any) -> dict[str, Any]:
    return {"trade_seq": seq, "ticket": f"v-1-{seq}", "side": "buy", "volume": 0.21, "entry_price": 2400.1,
            "entry_time": "2026-11-26T02:15:00Z", "exit_price": 2405.3, "exit_time": "2026-11-26T03:00:00Z",
            "exit_reason": "tp", "gross": 109.2, "commission": 0.0, "swap": 0.0, "slippage_cost": 2.1,
            "net": 107.1, "balance_after": 10107.1, "manifest_id": "0" * 31 + "1",
            "version_id": "a" * 64, "bar_open_time": "2026-11-26T02:00:00Z", **changes}  # fmt: skip


async def test_ledger_reads_complete_lines_after_a_seq(tmp_path: Path) -> None:
    client = await make(tmp_path)
    ledger = files(tmp_path) / "ledger"
    ledger.mkdir(parents=True)
    lines = [json.dumps(trade(1)), json.dumps(trade(2)), "{bad json", json.dumps(trade(2)),
             json.dumps(trade(3, side="long")), json.dumps(trade(4))]  # fmt: skip
    (ledger / "exp-c07-06.jsonl").write_text("\n".join(lines) + "\n" + json.dumps(trade(5))[:40])
    body = (await client.get("/ea/ledger/exp-c07-06", params={"after_seq": 1}, headers=READ)).json()
    assert [t["trade_seq"] for t in body["trades"]] == [2, 4]
    assert body["last_trade_seq"] == 4 and body["partial_tail"] is True
    assert [i["error"] for i in body["invalid_lines"]] == [
        "invalid_json",
        "seq_not_increasing",
        "bad_choice",
    ]
    missing = (await client.get("/ea/ledger/exp-none", headers=READ)).json()
    assert missing["exists"] is False and missing["trades"] == []
    assert (await client.get("/ea/ledger/exp-c07-06", headers=ADMIN_H)).status_code == 401


async def test_status_reports_the_account_company_and_the_terminal_company(tmp_path: Path) -> None:
    client = await make(tmp_path)
    status = (await client.get("/status", headers=READ)).json()
    assert status["account_company"] == "Raw Trading Ltd"
    assert status["terminal"]["company"] == "MetaQuotes Ltd."  # the terminal's own company


def test_the_gateway_has_no_ea_order_route(tmp_path: Path) -> None:
    sim = SimulatedTerminal(now=T0)
    app = create_app(Mt5Broker(sim, clock=ManualClock(T0)), token=TOKEN, admin_token=ADMIN,
                     ea_bridge=bridge(tmp_path))  # fmt: skip
    ea_routes = sorted((sorted(r.methods)[0], r.path) for r in app.routes
                       if hasattr(r, "methods") and "ea" in r.path.split("/"))  # fmt: skip
    assert ea_routes == [("GET", "/ea/ledger/{portfolio_id}"), ("GET", "/ea/status"),
                         ("POST", "/admin/ea/command"), ("POST", "/admin/ea/context"),
                         ("POST", "/admin/ea/manifest")]  # fmt: skip


# --------------------------------------------------------------------------- clock (6b)
def test_the_us_eu_dst_gap_of_march_2027() -> None:
    """IC (US dates) is on GMT+3 from 2027-03-14, MetaQuotes (EU dates) only from 2027-03-28."""
    for day, us, eu in ((13, 2, 2), (14, 3, 2), (20, 3, 2), (27, 3, 2), (28, 3, 3), (29, 3, 3)):
        at = datetime(2027, 3, day, 12, tzinfo=UTC)
        assert rule_offset_hours("gmt2_gmt3_us_dst", at) == us, day
        assert rule_offset_hours("gmt2_gmt3_eu_dst", at) == eu, day
        assert expected_offset_hours("ICMarketsSC-Demo", at) == us
        assert expected_offset_hours("MetaQuotes-Demo", at) == eu
    assert expected_offset_hours("Unknown-Demo", datetime(2027, 3, 20, tzinfo=UTC)) is None
    # the autumn gap: EU back to GMT+2 on 2027-10-31, US only on 2027-11-07
    assert rule_offset_hours("gmt2_gmt3_eu_dst", datetime(2027, 11, 3, tzinfo=UTC)) == 2
    assert rule_offset_hours("gmt2_gmt3_us_dst", datetime(2027, 11, 3, tzinfo=UTC)) == 3


def test_calibration_uses_ticks_consistent_with_the_verified_server_rule() -> None:
    gap = datetime(2027, 3, 20, 12, tzinfo=UTC)
    clock = ServerClock()
    assert (
        clock.calibrate(
            3.0, "from 2 symbols", trigger="startup", server="ICMarketsSC-Demo", now=gap
        )
        == 3.0
    )
    assert clock.source == "auto" and clock.view(gap)["rule_mismatch"] is False
    # the market is closed after a switch to MetaQuotes: its EU rule gives +2, flagged
    assert (
        clock.calibrate(
            None, "no recent ticks", trigger="admin_login", server="MetaQuotes-Demo", now=gap
        )
        == 2.0
    )
    view = clock.view(gap)
    assert view["offset_source"] == "server_rule" and view["detection_trigger"] == "admin_login"
    assert view["server_rule"] == "gmt2_gmt3_eu_dst" and view["detections"] == 2
    # an unknown server without ticks keeps the offset, unverified
    assert (
        clock.calibrate(None, "quiet", trigger="admin_login", server="Other-Demo", now=gap) is None
    )
    assert clock.source == "auto_unverified" and clock.configured_offset_hours == 2.0
    # A cluster of stale ticks can imply a different offset.
    clock.calibrate(2.0, "ticks", trigger="admin_login", server="ICMarketsSC-Demo", now=gap)
    view = clock.view(gap)
    assert view["configured_offset_hours"] == 3.0 and view["offset_source"] == "server_rule"
    assert view["rule_mismatch"] is False and "UTC+2 disagrees" in view["detail"]


@pytest.mark.parametrize("cached", [False, True])
async def test_the_offset_is_re_detected_after_verified_admin_login(
    cached: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gap = datetime(2027, 3, 15, 12, tzinfo=UTC)  # Monday after the US switch
    sim = SimulatedTerminal(now=gap + timedelta(hours=2))  # MetaQuotes-Demo server clock: UTC+2
    for name in ("EURUSD", "XAUUSD"):
        sim.add_symbol(name, bid=1.1, ask=1.1001)
    sim.account = {**sim.account, "trade_mode": c.ACCOUNT_TRADE_MODE_DEMO, "login": 11111111,
                   "server": "MetaQuotes-Demo"}  # fmt: skip
    sim.add_account(22222222, "synthetic-pass", "ICMarketsSC-Demo", company="Raw Trading Ltd")
    login = sim.login
    quote_age = timedelta(hours=1 if cached else 0)

    def switch_server(*args: Any, **kwargs: Any) -> bool:
        authenticated = login(*args, **kwargs)
        if authenticated:
            sim.now = gap + timedelta(hours=3) - quote_age
        return authenticated

    monkeypatch.setattr(sim, "login", switch_server)
    utc_clock = ManualClock(gap)
    broker = Mt5Broker(sim, clock=utc_clock)
    await broker.connect()
    clock = ServerClock(utc_clock=utc_clock)

    async def recalibrate(trigger: str, server: str | None) -> None:
        await cli.calibrate_clock(broker, clock, trigger=trigger, auto=True, server=server)

    await recalibrate("startup", (await broker.account()).server)
    assert clock.configured_offset_hours == 2.0 and clock.server == "MetaQuotes-Demo"
    app = create_app(broker, token=TOKEN, admin_token=ADMIN, server_clock=clock, recalibrate=recalibrate,
                     demo_servers=frozenset({"MetaQuotes-Demo", "ICMarketsSC-Demo"}))  # fmt: skip
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://gw"
        ) as client:
            response = await client.post(
                "/admin/session",
                headers=ADMIN_H,
                json={
                    "login": 22222222,
                    "password": "synthetic-pass",
                    "server": "ICMarketsSC-Demo",
                },
            )
            assert response.status_code == 200, response.text
            status = (await client.get("/status", headers=READ)).json()
            server_time = status["server_time"]
            assert server_time["configured_offset_hours"] == 3.0
            assert server_time["offset_source"] == ("server_rule" if cached else "auto")
            assert (
                server_time["detection_trigger"] == "admin_login" and server_time["detections"] == 2
            )
            assert server_time["server"] == "ICMarketsSC-Demo"
            assert server_time["server_rule"] == "gmt2_gmt3_us_dst"
            assert status["login_masked"] == "*****222"
            assert status["account_company"] == "Raw Trading Ltd"
            tick = (await client.get("/ticks/XAUUSD", headers=READ)).json()
            when = datetime.fromisoformat(tick["time"])
            assert when == gap - quote_age
            verdict = classify("XAUUSD", when, now=gap, threshold_seconds=120)
            assert verdict.state == (Freshness.STALE if cached else Freshness.FRESH)
    finally:
        await broker.close()


def test_env_key_variable_is_ignored(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    ea = EaBridge.from_settings(str(tmp_path), str(tmp_path), {"MAQ_EA_HMAC_KEY": KEY_HEX})
    assert ea.key_state == "missing"
    assert KEY_HEX not in caplog.text
    assert os.environ.get("MAQ_EA_HMAC_KEY") is None

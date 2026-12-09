"""TECHI EA protocol v1 §2: canonical JSON, digest and HMAC, and the published test vectors.

``tests/fixtures/ea_protocol_vectors.json`` is shared with the MQL5 EA: both sides must reproduce
every canonical string, digest and HMAC in it byte for byte. Regenerate it (only on purpose: a change
is a new protocol version) with ``UPDATE_EA_VECTORS=1 uv run pytest packages/maq-api/tests/test_ea_protocol.py``.

``tests/fixtures/ea_protocol_vectors_v2.json`` (wave-4 G3, D-DUR-1) publishes ``techi-ea-command/2``
(``restore_prev_state``, bound to ``prev_sha256``, effect always PAUSED) in its own file, so the v1 file keeps its
bytes (pinned by sha256 below): signed vectors, signature negatives, the EA's restore acceptance cases (replay,
wrong ``prev_sha256``, another portfolio, a /1 command) and the bodies a validator must refuse.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import timezone
from maq_api.factory.registry import read_file
from maq_core import ea_protocol as p
from maq_mt5_gateway.clock import rule_offset_hours

ROOT = Path(__file__).resolve().parents[3]
VECTORS = ROOT / "tests" / "fixtures" / "ea_protocol_vectors.json"
VECTORS_V2 = ROOT / "tests" / "fixtures" / "ea_protocol_vectors_v2.json"
#: the v1 vectors are frozen: techi-ea-command/2 never changes their bytes (Gold Bot imports them by sha256)
V1_VECTORS_SHA256 = "ec6e1054473feec234ed6bc9d0d988bf7a692177fbd5c5ccd6d06bba089cc53a"
#: a synthetic digest line of exp-c07-06.state.prev (the EA's own framing digest; never a real state file)
PREV_SHA = hashlib.sha256(b"synthetic exp-c07-06.state.prev generation (test vector)\n").hexdigest()
OTHER_SHA = hashlib.sha256(b"another .prev generation (test vector)\n").hexdigest()
KEY_HEX = "7e3a1c9b5d2f8e4a6c0b1d3f5e7a9c2b4d6f8e0a1c3b5d7f9e2a4c6b8d0f1e3a"
STRATEGY_FILE = "SF-XAU-M15-MOM-001.v0.4.yaml"

CANONICAL_CASES: list[tuple[str, str]] = [
    ("key_order_by_code_point", '{"b": 1, "a": 2, "B": 3, "_": 4, "aa": 5, "\\u00e9": 6, "Z": 7}'),
    ("nested_objects_and_arrays", '{"z": [3, {"y": true, "x": null}], "a": {"d": [], "c": {}}}'),
    ("integers_stay_integers", '{"zero": 0, "neg": -17, "big": 9007199254740993, "seq": 17}'),
    ("floats_python_repr", '{"a": 1.0, "b": 0.1, "c": 0.01, "d": 100.0, "e": 2400.25, "f": -0.5,'
                           ' "g": 1e-5, "h": 2.5e-7, "i": 1e16, "j": 123456789.123, "k": 0.30000000000000004,'
                           ' "l": 1e22, "m": 5e-324, "n": 1.7976931348623157e308, "o": 12345678901234567890.0}'),
    ("strings_escapes", '{"s": "quote \\" backslash \\\\ slash / tab \\t newline \\n cr \\r bs \\b ff \\f",'
                        ' "c": "\\u0001\\u001f\\u007f", "u": "\\u00eb \\u00e7 \\u2028 \\u20ac \\ud83d\\ude00"}'),
    ("booleans_and_null", '{"t": true, "f": false, "n": null}'),
    ("unicode_keys", '{"\\u00e7el\\u00ebsi": "vlera", "key": "K\\u00ebrkesa"}'),
    ("empty_object", "{}"),
]  # fmt: skip


def _strategy_spec() -> dict[str, Any]:
    spec = read_file(ROOT / "config", STRATEGY_FILE)
    return spec.model_dump(mode="json", exclude_none=True)


def _manifest(spec: dict[str, Any]) -> dict[str, Any]:
    return {
        "format": p.MANIFEST_FORMAT, "manifest_id": "5f1d7c2a9b3e4d6f8a0c1e2b3d4f5a6b",
        "portfolio_id": "exp-c07-06", "assignment_id": "17", "environment": "test",
        "mode": "experimental_paper", "trading_mode": "STRATEGY_ONLY",
        "authorization": {"new_entries": True, "manage_positions": True},
        "account": {"server": "ICMarketsSC-Demo", "login_masked": "*****361", "company": "Raw Trading Ltd",
                    "kind": "demo"},
        "symbol": {"name": "XAUUSD", "contract_size": 100.0, "tick_size": 0.01, "tick_value": 1.0,
                   "volume_min": 0.01, "volume_step": 0.01, "volume_max": 100.0, "digits": 2},
        "strategy": {"version_id": p.strategy_digest(spec), "strategy_id": spec["strategy_id"],
                     "grammar": p.STRATEGY_GRAMMAR, "spec": spec},
        "risk": {"policy_version": p.RISK_POLICY_VERSION, "risk_per_trade": 0.01, "max_positions": 1,
                 "max_trades_per_day": 10, "max_daily_loss": 0.02, "max_drawdown": 0.1, "cooldown_bars": 1,
                 "max_margin_usage": 0.5, "leverage_cap": 200},
        "portfolio": {"initial_capital": 10000.0, "currency": "USD"},
        "costs": {"profile_id": None, "commission_per_lot_round_turn": 0.0, "slippage_points": 10,
                  "spread_gate": {"rule": "max_points", "max_points": 60}},
        "sessions": {"rule": "server_session_window", "before_break_minutes": 30, "after_open_minutes": 15,
                     "weekend_close_buffer_minutes": 30},
        "config_version": 3, "valid_from": "2026-11-26T02:00:00Z", "valid_until": "2026-11-27T02:00:00Z",
        "seq": 17, "issued_at": "2026-11-26T02:00:05Z",
    }  # fmt: skip


def _command() -> dict[str, Any]:
    return {"format": p.COMMAND_FORMAT, "command_id": "9a8b7c6d5e4f40312a1b2c3d4e5f6071",
            "portfolio_id": "exp-c07-06", "action": "emergency_stop",
            "reason": "operator: close all virtual positions now (ë)", "seq": 18,
            "issued_at": "2026-11-26T03:10:00Z"}  # fmt: skip


def _context() -> dict[str, Any]:
    return {"format": p.CONTEXT_FORMAT, "context_id": "ctx-20261126-0215", "symbol": "XAUUSD",
            "analysis_id": "run-4711", "regime": "trending_up", "trend": "up", "momentum": "up",
            "volatility": "normal", "preferred_direction": "buy", "allowed_directions": ["buy"],
            "state": "ACTIONABLE", "confidence": 0.72, "market_data_at": "2026-11-26T02:14:30Z",
            "analysed_at": "2026-11-26T02:15:10Z", "expires_at": "2026-11-26T03:15:10Z",
            "invalidation": {"price_above": None, "price_below": 2381.5},
            "seq": 5, "issued_at": "2026-11-26T02:15:12Z"}  # fmt: skip


def _signed_vector(name: str, kind: str, obj: dict[str, Any], key: bytes) -> dict[str, Any]:
    digest_bytes = p.canonical_bytes(p.unsigned(obj, "digest", "hmac"))
    digest = hashlib.sha256(digest_bytes).hexdigest()
    with_digest = {**obj, "digest": digest}
    hmac_bytes = p.canonical_bytes(with_digest)
    mac = hmac.new(key, hmac_bytes, hashlib.sha256).hexdigest()
    signed = {**with_digest, "hmac": mac}
    return {"name": name, "kind": kind, "unsigned": obj, "canonical_for_digest": digest_bytes.decode("utf-8"),
            "digest": digest, "canonical_for_hmac": hmac_bytes.decode("utf-8"), "hmac": mac,
            "signed_canonical": p.canonical_bytes(signed).decode("utf-8")}  # fmt: skip


def build_vectors() -> dict[str, Any]:
    key = p.parse_key(KEY_HEX)
    spec = _strategy_spec()
    canonical = []
    for name, text in CANONICAL_CASES:
        data = p.canonical_bytes(json.loads(text))
        canonical.append({"name": name, "input_json": text, "canonical": data.decode("utf-8"),
                          "canonical_utf8_hex": data.hex(), "sha256": hashlib.sha256(data).hexdigest()})  # fmt: skip
    signed = [_signed_vector("manifest", "techi-ea-manifest/1", _manifest(spec), key),
              _signed_vector("command", "techi-ea-command/1", _command(), key),
              _signed_vector("context", "techi-ai-context/1", _context(), key)]  # fmt: skip
    manifest = p.sign(_manifest(spec), key)
    tampered_field = {**manifest, "mode": "qualified_paper"}
    tampered_hmac = {
        **manifest,
        "hmac": manifest["hmac"][:-1] + ("0" if manifest["hmac"][-1] != "0" else "1"),
    }
    wrong_key = p.sign(_manifest(spec), bytes.fromhex("11" * 32))
    negative = [
        {"name": "field_changed_after_signing", "object": tampered_field, "valid": False,
         "reason": "digest and hmac no longer match"},
        {"name": "hmac_last_digit_changed", "object": tampered_hmac, "valid": False, "reason": "hmac mismatch"},
        {"name": "signed_with_another_key", "object": wrong_key, "valid": False, "reason": "hmac mismatch"},
    ]  # fmt: skip
    return {
        "format": "techi-ea-protocol-vectors/1",
        "spec": "work/specs/TECHI_EA_PROTOCOL_V1.md section 2",
        "canonical_rule": "UTF-8; keys sorted by code point; separators ',' ':' without whitespace; numbers "
                          "as Python json.dumps(sort_keys=True, separators=(',', ':'), ensure_ascii=False); "
                          "floats finite; integers stay integers",
        "digest_rule": "lowercase hex sha256(canonical(object without 'hmac' and 'digest'))",
        "hmac_rule": "lowercase hex HMAC-SHA256(key, canonical(object without 'hmac', with 'digest'))",
        "key_encoding": "the key file (ea.key) holds the key as one line of hex text; the HMAC key is the "
                        "DECODED bytes (bytes.fromhex(key_hex)), at least 32 bytes",
        "key_hex": KEY_HEX,
        "canonical": canonical,
        "strategy_digest": {"file": f"config/strategies/{STRATEGY_FILE}", "spec": spec,
                            "canonical": p.canonical_bytes(spec).decode("utf-8"),
                            "version_id": p.strategy_digest(spec)},
        "signed": signed,
        "negative": negative,
    }  # fmt: skip


def test_the_published_vectors_are_current() -> None:
    vectors = build_vectors()
    text = json.dumps(vectors, indent=1, ensure_ascii=False, sort_keys=False) + "\n"
    if os.environ.get("UPDATE_EA_VECTORS") == "1":
        VECTORS.parent.mkdir(parents=True, exist_ok=True)
        VECTORS.write_text(text, encoding="utf-8")
    assert VECTORS.read_text(encoding="utf-8") == text, (
        "regenerate with UPDATE_EA_VECTORS=1 (a new version!)"
    )


def _restore(**changes: Any) -> dict[str, Any]:
    body = {"format": p.COMMAND_FORMAT_V2, "command_id": "3c2b1a09f8e7465d9c8b7a6f5e4d3c2b",
            "portfolio_id": "exp-c07-06", "action": "restore_prev_state", "prev_sha256": PREV_SHA,
            "reason": f"operator: restore the .prev generation to PAUSED (ë) prev_sha256={PREV_SHA}"}  # fmt: skip
    body.update(changes)
    return body


def build_vectors_v2() -> dict[str, Any]:
    key = p.parse_key(KEY_HEX)
    restore = {**_restore(), "seq": 19, "issued_at": "2026-11-26T03:20:00Z"}
    signed_restore = p.sign(restore, key)
    resume_v1 = p.sign(
        {**_command(), "action": "resume", "reason": "operator resume", "seq": 20}, key
    )
    flip = signed_restore["hmac"][:-1] + ("0" if signed_restore["hmac"][-1] != "0" else "1")
    state = {"portfolio_id": "exp-c07-06", "last_seq": 18, "prev_sha256": PREV_SHA}

    def check(name: str, obj: dict[str, Any], **ea: Any) -> dict[str, Any]:
        ea_state = {**state, **ea}
        try:
            effect, refusal = p.check_restore_command(obj, key, **ea_state), None
        except p.ProtocolError as error:
            effect, refusal = None, error.code
        return {"name": name, "object": obj, "ea_state": ea_state, "accepted": refusal is None,
                "effect": effect, "refusal": refusal}  # fmt: skip

    def invalid(name: str, body: dict[str, Any]) -> dict[str, Any]:
        with pytest.raises(p.ProtocolError) as error:
            p.validate_command_body(body)
        return {"name": name, "body": body, "code": error.value.code}

    return {
        "format": "techi-ea-protocol-vectors/2",
        "spec": "work/specs/TECHI_EA_PROTOCOL_V1.md section 2 + techi-ea-command/2 (D-DUR-1, wave-4 G3)",
        "v1_vectors": {"file": "tests/fixtures/ea_protocol_vectors.json", "sha256": V1_VECTORS_SHA256,
                       "note": "unchanged: every techi-ea-command/1 action and byte stays as published"},
        "canonical_rule": "as v1 (tests/fixtures/ea_protocol_vectors.json)",
        "digest_rule": "lowercase hex sha256(canonical(object without 'hmac' and 'digest'))",
        "hmac_rule": "lowercase hex HMAC-SHA256(key, canonical(object without 'hmac', with 'digest'))",
        "key_hex": KEY_HEX,
        "command_formats": {fmt: list(actions) for fmt, actions in p.COMMAND_ACTIONS.items()},
        "command_v2_body_keys": list(p.COMMAND_V2_BODY_KEYS),
        "prev_sha256_rule": "lowercase hex; the digest line of <portfolio_id>.state.prev (its last 64 hex "
                            "characters); the signed reason names it exactly once as 'prev_sha256=<hex>'",
        "restore_effect": p.RESTORE_EFFECT,
        "restore_rules": ["accepted only for a frozen portfolio with a valid .prev (EA state)",
                          "seq > last_seq of the .prev generation and an unseen command_id (replay)",
                          "prev_sha256 equals the digest line of the .prev on disk",
                          "the result is always paused: never running; entries need a separate signed resume (/1)",
                          "every techi-ea-command/1 action stays /1"],
        "signed": [_signed_vector("restore_prev_state", p.COMMAND_FORMAT_V2, restore, key)],
        "negative": [
            {"name": "prev_sha256_changed_after_signing", "object": {**signed_restore, "prev_sha256": OTHER_SHA},
             "valid": False, "reason": "digest and hmac no longer match"},
            {"name": "action_changed_after_signing", "object": {**signed_restore, "action": "resume"},
             "valid": False, "reason": "digest and hmac no longer match"},
            {"name": "hmac_last_digit_changed", "object": {**signed_restore, "hmac": flip}, "valid": False,
             "reason": "hmac mismatch"},
            {"name": "signed_with_another_key", "object": p.sign(restore, bytes.fromhex("11" * 32)),
             "valid": False, "reason": "hmac mismatch"},
        ],
        "restore_checks": [
            check("accepted_paused", signed_restore),
            check("replayed_same_seq", signed_restore, last_seq=19),
            check("replayed_older_seq", signed_restore, last_seq=25),
            check("wrong_prev_sha256", signed_restore, prev_sha256=OTHER_SHA),
            check("another_portfolio", signed_restore, portfolio_id="exp-c07-07"),
            check("v1_command_is_not_a_restore", resume_v1),
            check("tampered_signature", {**signed_restore, "hmac": flip}),
        ],
        "invalid_bodies": [
            invalid("v2_with_a_v1_action", _restore(action="resume")),
            invalid("v1_format_with_prev_sha256", _restore(format=p.COMMAND_FORMAT)),
            invalid("v1_keys_with_restore_prev_state",
                    {k: v for k, v in _restore(format=p.COMMAND_FORMAT).items() if k != "prev_sha256"}),
            invalid("v2_without_prev_sha256", {k: v for k, v in _restore().items() if k != "prev_sha256"}),
            invalid("v2_uppercase_prev_sha256", _restore(prev_sha256=PREV_SHA.upper(),
                                                         reason=f"x prev_sha256={PREV_SHA.upper()}")),
            invalid("v2_reason_without_prev_sha256", _restore(reason="operator restore")),
            invalid("v2_reason_names_another_digest", _restore(reason=f"x prev_sha256={OTHER_SHA}")),
            invalid("v2_reason_names_two_digests", _restore(reason=f"prev_sha256={OTHER_SHA} prev_sha256={PREV_SHA}")),
            invalid("v2_with_a_gateway_field", {**_restore(), "seq": 19}),
            invalid("v2_with_an_unknown_key", {**_restore(), "resume": True}),
        ],
    }  # fmt: skip


def test_the_published_v2_vectors_are_current_and_v1_is_unchanged() -> None:
    assert hashlib.sha256(VECTORS.read_bytes()).hexdigest() == V1_VECTORS_SHA256
    text = json.dumps(build_vectors_v2(), indent=1, ensure_ascii=False, sort_keys=False) + "\n"
    if os.environ.get("UPDATE_EA_VECTORS") == "1":
        VECTORS_V2.write_text(text, encoding="utf-8")
    assert VECTORS_V2.read_text(encoding="utf-8") == text, (
        "regenerate with UPDATE_EA_VECTORS=1 (a new version!)"
    )


def test_the_v2_vectors_verify_and_hold_the_restore_rules() -> None:
    vectors = json.loads(VECTORS_V2.read_text(encoding="utf-8"))
    key = bytes.fromhex(vectors["key_hex"])
    assert vectors["command_formats"] == {"techi-ea-command/1": ["pause", "resume", "stop", "emergency_stop",
                                                                 "revoke"],
                                          "techi-ea-command/2": ["restore_prev_state"]}  # fmt: skip
    assert vectors["restore_effect"] == "paused"
    (case,) = vectors["signed"]
    signed = json.loads(case["signed_canonical"])
    assert (
        p.verify(signed, key)
        and signed["digest"] == case["digest"]
        and signed["hmac"] == case["hmac"]
    )
    assert p.canonical_bytes(signed).decode("utf-8") == case["signed_canonical"]
    p.validate_signed(signed, p.validate_command_body)
    assert (
        signed["format"] == "techi-ea-command/2"
        and f"prev_sha256={signed['prev_sha256']}" in signed["reason"]
    )
    for negative in vectors["negative"]:
        assert p.verify(negative["object"], key) is negative["valid"]
    outcomes = {
        c["name"]: (c["accepted"], c["effect"], c["refusal"]) for c in vectors["restore_checks"]
    }
    assert outcomes == {
        "accepted_paused": (True, "paused", None),
        "replayed_same_seq": (False, None, "replayed"),
        "replayed_older_seq": (False, None, "replayed"),
        "wrong_prev_sha256": (False, None, "prev_sha256_mismatch"),
        "another_portfolio": (False, None, "portfolio_mismatch"),
        "v1_command_is_not_a_restore": (False, None, "not_restore"),
        "tampered_signature": (False, None, "signature"),
    }
    for check in vectors["restore_checks"]:  # the published cases are reproduced by the reference
        state = check["ea_state"]
        if check["accepted"]:
            assert p.check_restore_command(check["object"], key, **state) == p.RESTORE_EFFECT
        else:
            with pytest.raises(p.ProtocolError) as error:
                p.check_restore_command(check["object"], key, **state)
            assert error.value.code == check["refusal"]
    for body in vectors["invalid_bodies"]:
        with pytest.raises(p.ProtocolError) as error:
            p.validate_command_body(body["body"])
        assert error.value.code == body["code"], body["name"]


def test_v1_commands_are_unchanged_and_never_restore() -> None:
    """Every /1 action still validates exactly as before; restore_prev_state exists only in /2 and only alone."""
    assert p.COMMAND_FORMAT == "techi-ea-command/1" and p.COMMAND_FORMAT_V2 == "techi-ea-command/2"
    assert p.COMMAND_BODY_KEYS == ("format", "command_id", "portfolio_id", "action", "reason")
    for action in p.ACTIONS:
        body = {**_command(), "action": action}
        body.pop("seq"), body.pop("issued_at")
        assert p.validate_command_body(body) == body
        with pytest.raises(p.ProtocolError):  # a v1 action never travels as /2
            p.validate_command_body(_restore(action=action))
    assert set(p.ACTIONS).isdisjoint(p.ACTIONS_V2) and p.ACTIONS_V2 == ("restore_prev_state",)
    assert p.validate_command_body(_restore()) == _restore()
    with pytest.raises(p.ProtocolError) as error:
        p.check_restore_command("not an object", p.parse_key(KEY_HEX), portfolio_id="exp-c07-06", last_seq=0,
                                prev_sha256=PREV_SHA)  # fmt: skip
    assert error.value.code == "signature"


def test_the_vectors_verify_and_the_negatives_do_not() -> None:
    vectors = json.loads(VECTORS.read_text(encoding="utf-8"))
    key = bytes.fromhex(vectors["key_hex"])
    for case in vectors["canonical"]:
        data = p.canonical_bytes(json.loads(case["input_json"]))
        assert (
            data.decode("utf-8") == case["canonical"] and data.hex() == case["canonical_utf8_hex"]
        )
    for case in vectors["signed"]:
        signed = json.loads(case["signed_canonical"])
        assert (
            p.verify(signed, key)
            and signed["digest"] == case["digest"]
            and signed["hmac"] == case["hmac"]
        )
        assert p.canonical_bytes(signed).decode("utf-8") == case["signed_canonical"]
        checks = {"techi-ea-manifest/1": p.validate_manifest_body, "techi-ea-command/1": p.validate_command_body,
                  "techi-ai-context/1": p.validate_context_body}  # fmt: skip
        p.validate_signed(signed, checks[case["kind"]])
    for case in vectors["negative"]:
        assert p.verify(case["object"], key) is case["valid"]


def test_the_strategy_digest_is_the_factory_version_id() -> None:
    spec = read_file(ROOT / "config", STRATEGY_FILE)
    assert p.strategy_digest(spec.model_dump(mode="json", exclude_none=True)) == spec.version_id()
    assert (
        p.canonical_bytes(spec.model_dump(mode="json", exclude_none=True)).decode()
        == spec.canonical()
    )


def test_canonical_rules() -> None:
    assert p.canonical_bytes({"b": 1, "a": [1.0, 2]}) == b'{"a":[1.0,2],"b":1}'
    for bad in (float("nan"), float("inf"), {"a": float("-inf")}, (1, 2), {1: "x"}, b"x"):
        with pytest.raises(p.ProtocolError):
            p.canonical_bytes(bad)
    with pytest.raises(p.ProtocolError, match="duplicate"):
        p.strict_loads('{"a": 1, "a": 2}')
    with pytest.raises(p.ProtocolError):
        p.strict_loads('{"a": NaN}')
    with pytest.raises(p.ProtocolError):
        p.strict_loads('{"a": Infinity}')


def test_keys_are_hex_and_long_enough() -> None:
    assert p.parse_key("ab" * 32) == bytes.fromhex("ab" * 32)
    for bad in ("", "xyz", "ab" * 31, "abc", "ab" * 32 + "\nab"):
        with pytest.raises(p.ProtocolError) as error:
            p.parse_key(bad)
        assert "ab" * 8 not in str(error.value)  # the message never echoes the key text
    with pytest.raises(p.ProtocolError):
        p.hmac_of({"a": 1}, b"short")


def test_verification_is_constant_time_and_complete() -> None:
    key = p.parse_key(KEY_HEX)
    signed = p.sign({"format": "x", "seq": 1}, key)
    assert p.verify(signed, key)
    assert not p.verify({k: v for k, v in signed.items() if k != "digest"}, key)
    assert not p.verify({**signed, "digest": signed["digest"].upper()}, key)
    assert not p.verify({**signed, "seq": 2}, key)


@pytest.mark.parametrize("year", [2026, 2027, 2028, 2029, 2030])
def test_the_gateway_dst_rules_equal_the_factory_rules(year: int) -> None:
    """The gateway's copy of the D-SF-9 DST rules (it cannot import maq_api) never drifts."""
    day = date(year, 1, 1)
    while day.year == year:
        at = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
        for rule in ("gmt2_gmt3_us_dst", "gmt2_gmt3_eu_dst"):
            assert (
                rule_offset_hours(rule, at) == timezone.offset(rule, at).total_seconds() / 3600
            ), (rule, day)
        day += timedelta(days=1)

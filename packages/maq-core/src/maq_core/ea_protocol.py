"""TECHI EA protocol v1 (work/specs/TECHI_EA_PROTOCOL_V1.md): canonical JSON, digest, HMAC, shapes.

Shared by the Agent Quant api (it compiles manifest, command and AI-context **bodies**) and the MT5
gateway (it validates a body, adds ``seq``/``issued_at``, signs it with the EA key and writes the
file the TECHI Strategy EA reads). Nothing here touches a broker, a file or the network.

Canonical bytes (spec §2): UTF-8; object keys sorted by code point; separators ``,`` and ``:`` with
no whitespace; numbers exactly as Python ``json.dumps(..., sort_keys=True, separators=(",", ":"),
ensure_ascii=False)`` writes them (``1.0``, ``0.01``, ``1e-05``, ``1e+16``); floats must be finite,
integers stay integers. ``digest`` = hex sha256 of the canonical bytes without ``hmac`` and
``digest``; ``hmac`` = hex HMAC-SHA256(key, canonical bytes without ``hmac``, with ``digest``).

The key file holds the key as **hex text** (at least 32 bytes = 64 hex digits, one line); the HMAC
key is the decoded bytes (``bytes.fromhex``), never the ASCII of the hex text. Published test vectors:
``tests/fixtures/ea_protocol_vectors.json`` (v1, unchanged) and ``tests/fixtures/ea_protocol_vectors_v2.json``
(``techi-ea-command/2``).

Command versions. ``techi-ea-command/1`` carries every risk-reducing action plus ``resume`` and is unchanged byte
for byte. ``techi-ea-command/2`` (D-DUR-1, wave-4 G3) carries exactly ONE action, ``restore_prev_state``: the
operator-signed restore of an EA PAPER state file from its ``.prev`` generation. It is bound to that generation by
``prev_sha256`` (also named in the signed reason as ``prev_sha256=<hex>``), numbered on the portfolio's one ``seq``
stream like every other command (replay: the EA refuses ``seq <= last_seq``), and its effect is ALWAYS
``paused``: the EA never resumes from a restore; entries need a separate signed ``resume`` (/1). Every /1 action
stays /1, so an EA without /2 support still obeys a pause or an emergency stop.

Every validator raises :class:`ProtocolError` with a stable ``code``; unknown keys are an error.
"""

from __future__ import annotations

import hashlib
import hmac as _hmac
import json
import math
import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Any, Final

from maq_core.config.limits import HARD_LIMITS

MANIFEST_FORMAT: Final = "techi-ea-manifest/1"
COMMAND_FORMAT: Final = "techi-ea-command/1"
#: D-DUR-1: restore_prev_state only (see the module docstring)
COMMAND_FORMAT_V2: Final = "techi-ea-command/2"
CONTEXT_FORMAT: Final = "techi-ai-context/1"
STATUS_FORMAT: Final = "techi-ea-status/1"
STRATEGY_GRAMMAR: Final = "techi-strategy/1"
RISK_POLICY_VERSION: Final = "techi-risk/1"

PORTFOLIO_ID: Final = re.compile(r"^[a-z0-9][a-z0-9-]{2,47}$")
#: Broker symbol names (``XAUUSD``, ``XAUUSD.a``, ``XAUUSD_i``): no path separator, no leading dot.
SYMBOL_NAME: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,31}$")
HEX64: Final = re.compile(r"^[0-9a-f]{64}$")
UUID_ID: Final = re.compile(
    r"^[0-9a-f]{32}$|^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
STAMP: Final = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

MAX_CONTROL_BYTES: Final = 256 * 1024  # manifest / command / context files
MAX_STATUS_BYTES: Final = 1024 * 1024  # EA status files
MAX_LEDGER_LINE_BYTES: Final = 16 * 1024
MAX_VALIDITY: Final = timedelta(days=7)
MIN_KEY_BYTES: Final = 32

ENVIRONMENTS: Final = ("production", "lab", "test")
MODES: Final = ("off", "experimental_paper", "qualified_paper", "demo")
TRADING_MODES: Final = ("STRATEGY_ONLY", "HYBRID")
ACTIONS: Final = ("pause", "resume", "stop", "emergency_stop", "revoke")
#: techi-ea-command/2: the one versioned action; the EA's result is always RESTORE_EFFECT (never running)
ACTIONS_V2: Final = ("restore_prev_state",)
RESTORE_EFFECT: Final = "paused"
#: command format -> its actions (the F1 fusion guard checks every entry)
COMMAND_ACTIONS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {COMMAND_FORMAT: ACTIONS, COMMAND_FORMAT_V2: ACTIONS_V2}
)
EA_STATES: Final = ("idle", "running", "paused", "stopped", "emergency_stopped", "refused", "expired",
                    "no_manifest")  # fmt: skip
EXIT_REASONS: Final = ("sl", "tp", "time", "stop", "emergency", "weekend")
SIGNATURE_KEYS: Final = ("digest", "hmac")
GATEWAY_KEYS: Final = (
    "seq",
    "issued_at",
    "digest",
    "hmac",
)  # the gateway adds these, never the api


class ProtocolError(ValueError):
    """A body or file that does not follow the protocol (``code`` is stable)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------- canonical form
def _check(value: Any, where: str = "$") -> None:
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ProtocolError("not_finite", f"{where}: numbers must be finite")
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            _check(item, f"{where}[{i}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ProtocolError("bad_key", f"{where}: object keys must be strings")
            _check(item, f"{where}.{key}")
        return
    raise ProtocolError("bad_type", f"{where}: {type(value).__name__} is not a JSON value")


def canonical_bytes(value: Any) -> bytes:
    """The canonical UTF-8 bytes of a JSON value (spec §2)."""
    _check(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")  # fmt: skip


def unsigned(obj: Mapping[str, Any], *drop: str) -> dict[str, Any]:
    return {k: v for k, v in obj.items() if k not in drop}


def digest_of(obj: Mapping[str, Any]) -> str:
    """Hex sha256 of the canonical bytes of ``obj`` without ``hmac`` and ``digest``."""
    return hashlib.sha256(canonical_bytes(unsigned(obj, *SIGNATURE_KEYS))).hexdigest()


def hmac_of(obj: Mapping[str, Any], key: bytes) -> str:
    """Hex HMAC-SHA256 over the canonical bytes of ``obj`` without ``hmac`` (``digest`` kept)."""
    if len(key) < MIN_KEY_BYTES:
        raise ProtocolError("key_invalid", f"the EA key must be at least {MIN_KEY_BYTES} bytes")
    return _hmac.new(key, canonical_bytes(unsigned(obj, "hmac")), hashlib.sha256).hexdigest()


def sign(obj: Mapping[str, Any], key: bytes) -> dict[str, Any]:
    """A copy of ``obj`` with a fresh ``digest`` and ``hmac``."""
    out = unsigned(obj, *SIGNATURE_KEYS)
    out["digest"] = digest_of(out)
    out["hmac"] = hmac_of(out, key)
    return out


def constant_time_equal(a: str, b: str) -> bool:
    return _hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def verify(obj: Mapping[str, Any], key: bytes) -> bool:
    """True when ``digest`` and ``hmac`` both verify (constant-time comparisons)."""
    given_digest, given_hmac = obj.get("digest"), obj.get("hmac")
    if not isinstance(given_digest, str) or not isinstance(given_hmac, str):
        return False
    digest_ok = constant_time_equal(given_digest, digest_of(obj))
    hmac_ok = constant_time_equal(given_hmac, hmac_of(obj, key))
    return digest_ok and hmac_ok


def parse_key(text: str) -> bytes:
    """The HMAC key from the key file's hex text (one line, >= 32 bytes). Never echoes the text."""
    value = text.strip()
    if not re.fullmatch(r"(?:[0-9a-fA-F]{2})+", value or "x"):
        raise ProtocolError("key_invalid", "the EA key file must hold hex text")
    key = bytes.fromhex(value)
    if len(key) < MIN_KEY_BYTES:
        raise ProtocolError("key_invalid", f"the EA key must be at least {MIN_KEY_BYTES} bytes")
    return key


def strict_loads(data: bytes | str) -> Any:
    """``json.loads`` that refuses NaN/Infinity and duplicate object keys."""

    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in items:
            if key in out:
                raise ProtocolError("duplicate_key", f"duplicate key {key[:40]!r}")
            out[key] = value
        return out

    def constant(name: str) -> Any:
        raise ProtocolError("not_finite", f"{name} is not allowed")

    try:
        return json.loads(data, object_pairs_hook=pairs, parse_constant=constant)
    except ProtocolError:
        raise
    except (ValueError, UnicodeDecodeError) as error:
        raise ProtocolError("invalid_json", f"not valid JSON ({type(error).__name__})") from None


# --------------------------------------------------------------------------- time stamps
def stamp(moment: datetime) -> str:
    """``YYYY-MM-DDTHH:MM:SSZ`` (UTC, whole seconds)."""
    if moment.tzinfo is None:
        raise ProtocolError("naive_time", "times must be timezone-aware")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stamp(value: Any, field: str = "time") -> datetime:
    if not isinstance(value, str) or not STAMP.match(value):
        raise ProtocolError("bad_time", f"{field} must be YYYY-MM-DDTHH:MM:SSZ")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ProtocolError("bad_time", f"{field} is not a valid time") from None


# --------------------------------------------------------------------------- field checks
def _obj(
    value: Any, field: str, keys: tuple[str, ...], optional: tuple[str, ...] = ()
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ProtocolError("bad_shape", f"{field} must be an object")
    missing = [k for k in keys if k not in value]
    unknown = sorted(set(value) - set(keys) - set(optional))
    if missing:
        raise ProtocolError("missing_key", f"{field}: missing {', '.join(missing)}")
    if unknown:
        raise ProtocolError("unknown_key", f"{field}: unknown key(s) {', '.join(unknown)[:200]}")
    return value


def _num(value: Any, field: str, *, low: float | None = None, high: float | None = None,
         low_open: bool = False) -> float:  # fmt: skip
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ProtocolError("bad_number", f"{field} must be a finite number")
    if low is not None and (value < low or (low_open and value == low)):
        raise ProtocolError("out_of_range", f"{field} must be {'>' if low_open else '>='} {low:g}")
    if high is not None and value > high:
        raise ProtocolError("out_of_range", f"{field} must be <= {high:g}")
    return float(value)


def _int(value: Any, field: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ProtocolError("bad_integer", f"{field} must be an integer in {low}..{high}")
    return value


def _str(value: Any, field: str, *, pattern: re.Pattern[str] | None = None, choices: tuple[str, ...] = (),
         max_len: int = 128, nullable: bool = False, min_len: int = 1) -> str | None:  # fmt: skip
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not min_len <= len(value) <= max_len:
        raise ProtocolError(
            "bad_string", f"{field} must be a string of {min_len}..{max_len} characters"
        )
    if choices and value not in choices:
        raise ProtocolError("bad_choice", f"{field} must be one of {', '.join(choices)}")
    if pattern is not None and not pattern.match(value):
        raise ProtocolError("bad_format", f"{field} has an invalid format")
    return value


def _bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ProtocolError("bad_boolean", f"{field} must be true or false")
    return value


def check_portfolio_id(value: Any) -> str:
    text = _str(value, "portfolio_id", pattern=PORTFOLIO_ID, max_len=48, min_len=3)
    assert text is not None
    return text


def check_symbol(value: Any, field: str = "symbol") -> str:
    text = _str(value, field, pattern=SYMBOL_NAME, max_len=32, min_len=2)
    assert text is not None
    return text


def strategy_digest(spec: Mapping[str, Any]) -> str:
    """The Strategy Factory version id of a ``techi-strategy/1`` object (sha256 of its canonical JSON)."""
    return hashlib.sha256(canonical_bytes(dict(spec))).hexdigest()


MANIFEST_BODY_KEYS: Final = ("format", "manifest_id", "portfolio_id", "assignment_id", "environment", "mode",
                             "trading_mode", "authorization", "account", "symbol", "strategy", "risk",
                             "portfolio", "costs", "sessions", "config_version", "valid_from",
                             "valid_until")  # fmt: skip
COMMAND_BODY_KEYS: Final = ("format", "command_id", "portfolio_id", "action", "reason")
COMMAND_V2_BODY_KEYS: Final = (*COMMAND_BODY_KEYS, "prev_sha256")
PREV_SHA256_TAG: Final = "prev_sha256="
CONTEXT_BODY_KEYS: Final = ("format", "context_id", "symbol", "analysis_id", "regime", "trend", "momentum",
                            "volatility", "preferred_direction", "allowed_directions", "state", "confidence",
                            "market_data_at", "analysed_at", "expires_at", "invalidation")  # fmt: skip


def _no_gateway_keys(body: Mapping[str, Any]) -> None:
    present = [k for k in GATEWAY_KEYS if k in body]
    if present:
        raise ProtocolError(
            "gateway_field", f"{', '.join(present)} are assigned by the gateway, not sent"
        )


def validate_manifest_body(body: Any, *, now: datetime | None = None) -> dict[str, Any]:
    """A manifest body as the api sends it (no seq/issued_at/digest/hmac). Returns it unchanged."""
    if isinstance(body, dict):
        _no_gateway_keys(body)
    m = _obj(body, "manifest", MANIFEST_BODY_KEYS)
    _str(m["format"], "format", choices=(MANIFEST_FORMAT,))
    _str(m["manifest_id"], "manifest_id", pattern=UUID_ID, max_len=36)
    check_portfolio_id(m["portfolio_id"])
    _str(m["assignment_id"], "assignment_id", max_len=64)
    _str(m["environment"], "environment", choices=ENVIRONMENTS)
    _str(m["mode"], "mode", choices=MODES)
    _str(m["trading_mode"], "trading_mode", choices=TRADING_MODES)
    auth = _obj(m["authorization"], "authorization", ("new_entries", "manage_positions"))
    _bool(auth["new_entries"], "authorization.new_entries")
    _bool(auth["manage_positions"], "authorization.manage_positions")
    account = _obj(m["account"], "account", ("server", "login_masked", "company", "kind"))
    _str(account["server"], "account.server", max_len=128)
    _str(
        account["login_masked"],
        "account.login_masked",
        pattern=re.compile(r"^\*+\d{1,4}$"),
        max_len=32,
    )
    _str(account["company"], "account.company", max_len=128, nullable=True)
    _str(account["kind"], "account.kind", choices=("demo",))
    symbol = _obj(m["symbol"], "symbol", ("name", "contract_size", "tick_size", "tick_value", "volume_min",
                                          "volume_step", "volume_max", "digits"))  # fmt: skip
    check_symbol(symbol["name"], "symbol.name")
    for key in (
        "contract_size",
        "tick_size",
        "tick_value",
        "volume_min",
        "volume_step",
        "volume_max",
    ):
        _num(symbol[key], f"symbol.{key}", low=0, low_open=True)
    if symbol["volume_min"] > symbol["volume_max"]:
        raise ProtocolError("out_of_range", "symbol.volume_min must not exceed symbol.volume_max")
    _int(symbol["digits"], "symbol.digits", 0, 10)
    strategy = _obj(m["strategy"], "strategy", ("version_id", "strategy_id", "grammar", "spec"))
    _str(strategy["version_id"], "strategy.version_id", pattern=HEX64, max_len=64)
    _str(strategy["strategy_id"], "strategy.strategy_id", max_len=48)
    _str(strategy["grammar"], "strategy.grammar", choices=(STRATEGY_GRAMMAR,))
    spec = strategy["spec"]
    if not isinstance(spec, dict) or spec.get("format") != STRATEGY_GRAMMAR:
        raise ProtocolError("bad_strategy", f"strategy.spec must be a {STRATEGY_GRAMMAR} object")
    if spec.get("strategy_id") != strategy["strategy_id"]:
        raise ProtocolError(
            "bad_strategy", "strategy.strategy_id differs from strategy.spec.strategy_id"
        )
    if not constant_time_equal(strategy_digest(spec), strategy["version_id"]):
        raise ProtocolError(
            "strategy_digest", "sha256(canonical(strategy.spec)) differs from version_id"
        )
    validate_risk(m["risk"])
    portfolio = _obj(m["portfolio"], "portfolio", ("initial_capital", "currency"))
    _num(portfolio["initial_capital"], "portfolio.initial_capital", low=0, low_open=True, high=1e12)
    _str(portfolio["currency"], "portfolio.currency", pattern=re.compile(r"^[A-Z]{3}$"), max_len=3)
    costs = _obj(m["costs"], "costs", ("profile_id", "commission_per_lot_round_turn", "slippage_points",
                                       "spread_gate"))  # fmt: skip
    _str(costs["profile_id"], "costs.profile_id", max_len=64, nullable=True)
    _num(
        costs["commission_per_lot_round_turn"],
        "costs.commission_per_lot_round_turn",
        low=0,
        high=1000,
    )
    _int(costs["slippage_points"], "costs.slippage_points", 0, 100_000)
    gate = costs["spread_gate"]
    if isinstance(gate, dict) and gate.get("rule") == "none":
        _obj(gate, "costs.spread_gate", ("rule",))
    else:
        gate = _obj(gate, "costs.spread_gate", ("rule", "max_points"))
        _str(gate["rule"], "costs.spread_gate.rule", choices=("max_points",))
        _int(gate["max_points"], "costs.spread_gate.max_points", 1, 100_000)
    sessions = _obj(m["sessions"], "sessions", ("rule", "before_break_minutes", "after_open_minutes",
                                                "weekend_close_buffer_minutes"))  # fmt: skip
    _str(sessions["rule"], "sessions.rule", choices=("server_session_window", "none"))
    for key in ("before_break_minutes", "after_open_minutes", "weekend_close_buffer_minutes"):
        _int(sessions[key], f"sessions.{key}", 0, 1440)
    _int(m["config_version"], "config_version", 1, 2**31 - 1)
    valid_from = parse_stamp(m["valid_from"], "valid_from")
    valid_until = parse_stamp(m["valid_until"], "valid_until")
    if valid_until <= valid_from:
        raise ProtocolError("bad_validity", "valid_until must be after valid_from")
    if valid_until - valid_from > MAX_VALIDITY:
        raise ProtocolError("bad_validity", "the validity window must not exceed 7 days")
    if now is not None and valid_until <= now:
        raise ProtocolError("expired", "valid_until is already in the past")
    if len(canonical_bytes(m)) > MAX_CONTROL_BYTES - 1024:
        raise ProtocolError("too_large", "the manifest exceeds the 256 KiB file limit")
    return m


def validate_risk(value: Any) -> dict[str, Any]:
    risk = _obj(value, "risk", ("policy_version", "risk_per_trade", "max_positions", "max_trades_per_day",
                                "max_daily_loss", "max_drawdown", "cooldown_bars", "max_margin_usage",
                                "leverage_cap"))  # fmt: skip
    _str(risk["policy_version"], "risk.policy_version", choices=(RISK_POLICY_VERSION,))
    _num(
        risk["risk_per_trade"],
        "risk.risk_per_trade",
        low=0,
        low_open=True,
        high=HARD_LIMITS.max_per_trade_risk,
    )
    _int(risk["max_positions"], "risk.max_positions", 1, 10)
    _int(risk["max_trades_per_day"], "risk.max_trades_per_day", 1, 500)
    _num(
        risk["max_daily_loss"],
        "risk.max_daily_loss",
        low=0,
        low_open=True,
        high=HARD_LIMITS.max_daily_loss_limit,
    )
    _num(
        risk["max_drawdown"],
        "risk.max_drawdown",
        low=0,
        low_open=True,
        high=HARD_LIMITS.max_account_drawdown,
    )
    _int(risk["cooldown_bars"], "risk.cooldown_bars", 0, 10_000)
    _num(risk["max_margin_usage"], "risk.max_margin_usage", low=0, low_open=True, high=1.0)
    _int(risk["leverage_cap"], "risk.leverage_cap", 1, 500)
    return risk


def validate_command_body(body: Any) -> dict[str, Any]:
    """A command body (no seq/issued_at/digest/hmac): ``techi-ea-command/1``, or ``/2`` for restore_prev_state."""
    if isinstance(body, dict):
        _no_gateway_keys(body)
        if body.get("format") == COMMAND_FORMAT_V2:
            return _validate_command_v2(body)
    c = _obj(body, "command", COMMAND_BODY_KEYS)
    _str(c["format"], "format", choices=(COMMAND_FORMAT,))
    _str(c["command_id"], "command_id", pattern=UUID_ID, max_len=36)
    check_portfolio_id(c["portfolio_id"])
    _str(c["action"], "action", choices=ACTIONS)
    _str(c["reason"], "reason", max_len=200)
    return c


def _validate_command_v2(body: dict[str, Any]) -> dict[str, Any]:
    """``techi-ea-command/2``: restore_prev_state bound to the lowercase hex sha256 of the ``.prev`` generation;
    the signed reason names the same digest exactly once (``prev_sha256=<hex>``)."""
    c = _obj(body, "command", COMMAND_V2_BODY_KEYS)
    _str(c["format"], "format", choices=(COMMAND_FORMAT_V2,))
    _str(c["command_id"], "command_id", pattern=UUID_ID, max_len=36)
    check_portfolio_id(c["portfolio_id"])
    _str(c["action"], "action", choices=ACTIONS_V2)
    _str(c["prev_sha256"], "prev_sha256", pattern=HEX64, max_len=64, min_len=64)
    reason = _str(c["reason"], "reason", max_len=200)
    assert reason is not None
    if reason.count(PREV_SHA256_TAG) != 1 or PREV_SHA256_TAG + c["prev_sha256"] not in reason:
        raise ProtocolError(
            "prev_sha256_reason", "the reason must name prev_sha256=<prev_sha256> exactly once"
        )
    return c


def check_restore_command(obj: Any, key: bytes, *, portfolio_id: str, last_seq: int,
                          prev_sha256: str) -> str:  # fmt: skip
    """Reference of what the EA accepts as a restore (D-DUR-1): returns :data:`RESTORE_EFFECT` or raises.

    ``last_seq`` is the highest seq the EA applied (the ``.prev`` generation's ``last_seq``); ``prev_sha256`` is the
    digest line of the ``.prev`` file on disk. The EA additionally needs a frozen portfolio with a valid ``.prev`` and
    an unseen ``command_id``: state this function cannot see. Pure: no file, no clock, no network.
    """
    if not isinstance(obj, dict) or not verify(obj, key):
        raise ProtocolError("signature", "digest or hmac does not verify")
    validate_signed(obj, validate_command_body)
    if obj["format"] != COMMAND_FORMAT_V2 or obj["action"] not in ACTIONS_V2:
        raise ProtocolError(
            "not_restore", f"a restore needs {COMMAND_FORMAT_V2} restore_prev_state"
        )
    if obj["portfolio_id"] != portfolio_id:
        raise ProtocolError("portfolio_mismatch", "the command names another portfolio")
    if obj["seq"] <= last_seq:
        raise ProtocolError("replayed", "seq is not above the last applied seq")
    if not constant_time_equal(obj["prev_sha256"], prev_sha256):
        raise ProtocolError(
            "prev_sha256_mismatch", "prev_sha256 does not name the .prev generation on disk"
        )
    return RESTORE_EFFECT


def validate_context_body(body: Any) -> dict[str, Any]:
    if isinstance(body, dict):
        _no_gateway_keys(body)
    c = _obj(body, "context", CONTEXT_BODY_KEYS)
    _str(c["format"], "format", choices=(CONTEXT_FORMAT,))
    _str(c["context_id"], "context_id", max_len=64)
    check_symbol(c["symbol"])
    _str(c["analysis_id"], "analysis_id", max_len=64)
    _str(c["regime"], "regime", choices=("trending_up", "trending_down", "ranging", "volatile"))
    for key in ("trend", "momentum"):
        _str(c[key], key, choices=("up", "down", "flat"))
    _str(c["volatility"], "volatility", choices=("low", "normal", "high"))
    _str(c["preferred_direction"], "preferred_direction", choices=("buy", "sell", "none"))
    allowed = c["allowed_directions"]
    if (not isinstance(allowed, list) or len(set(map(str, allowed))) != len(allowed)
            or any(d not in ("buy", "sell") for d in allowed)):  # fmt: skip
        raise ProtocolError("bad_choice", "allowed_directions must be distinct values of buy, sell")
    if c["preferred_direction"] != "none" and c["preferred_direction"] not in allowed:
        raise ProtocolError("inconsistent", "preferred_direction must be one of allowed_directions")
    _str(c["state"], "state", choices=("ACTIONABLE", "WATCH", "HOLD"))
    _num(c["confidence"], "confidence", low=0, high=1)
    market_at = parse_stamp(c["market_data_at"], "market_data_at")
    analysed = parse_stamp(c["analysed_at"], "analysed_at")
    expires = parse_stamp(c["expires_at"], "expires_at")
    if not market_at <= analysed < expires:
        raise ProtocolError(
            "bad_validity", "market_data_at <= analysed_at < expires_at is required"
        )
    if expires - analysed > MAX_VALIDITY:
        raise ProtocolError("bad_validity", "a context must not be valid for more than 7 days")
    inv = _obj(c["invalidation"], "invalidation", ("price_above", "price_below"))
    for key in ("price_above", "price_below"):
        if inv[key] is not None:
            _num(inv[key], f"invalidation.{key}", low=0, low_open=True)
    return c


def validate_signed(obj: Any, body_check: Callable[[Any], dict[str, Any]]) -> dict[str, Any]:
    """A signed file as the EA reads it: the body rules plus seq, issued_at, digest and hmac."""
    if not isinstance(obj, dict):
        raise ProtocolError("bad_shape", "the file must hold an object")
    _int(obj.get("seq"), "seq", 1, 2**53)
    parse_stamp(obj.get("issued_at"), "issued_at")
    for key in SIGNATURE_KEYS:
        _str(obj.get(key), key, pattern=HEX64, max_len=64)
    body_check(unsigned(obj, *GATEWAY_KEYS))
    return obj


LEDGER_KEYS: Final = ("trade_seq", "ticket", "side", "volume", "entry_price", "entry_time", "exit_price",
                      "exit_time", "exit_reason", "gross", "commission", "swap", "slippage_cost", "net",
                      "balance_after", "manifest_id", "version_id", "bar_open_time")  # fmt: skip
LEDGER_NUMBERS: Final = ("volume", "entry_price", "exit_price", "gross", "commission", "swap", "slippage_cost",
                         "net", "balance_after")  # fmt: skip


def validate_ledger_line(obj: Any) -> dict[str, Any]:
    """One closed virtual trade of ``ledger/<portfolio>.jsonl`` (spec §5)."""
    t = _obj(obj, "trade", LEDGER_KEYS)
    _int(t["trade_seq"], "trade_seq", 1, 2**53)
    _str(t["ticket"], "ticket", max_len=64)
    _str(t["side"], "side", choices=("buy", "sell"))
    for key in LEDGER_NUMBERS:
        _num(t[key], key)
    if t["volume"] <= 0:
        raise ProtocolError("out_of_range", "volume must be > 0")
    for key in ("entry_time", "exit_time", "bar_open_time"):
        parse_stamp(t[key], key)
    _str(t["exit_reason"], "exit_reason", choices=EXIT_REASONS)
    _str(t["manifest_id"], "manifest_id", max_len=64)
    _str(t["version_id"], "version_id", pattern=HEX64, max_len=64)
    return t


def validate_status(obj: Any, portfolio_id: str) -> dict[str, Any]:
    """The minimum the gateway and api need from an EA status file (the rest is passed through)."""
    if not isinstance(obj, dict):
        raise ProtocolError("bad_shape", "the status file must hold an object")
    _str(obj.get("format"), "format", choices=(STATUS_FORMAT,))
    if obj.get("portfolio_id") != portfolio_id:
        raise ProtocolError("portfolio_mismatch", "the status names another portfolio")
    _str(obj.get("state"), "state", choices=EA_STATES)
    parse_stamp(obj.get("heartbeat_at"), "heartbeat_at")
    return obj

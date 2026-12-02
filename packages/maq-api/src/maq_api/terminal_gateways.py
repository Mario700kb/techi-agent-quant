"""MT-5: one gateway configuration per terminal, and the terminal-level permissions over the global locks.

* ``primary`` (the AI Quant terminal) keeps its existing configuration: ``MAQ_GATEWAY_URL`` / ``MAQ_GATEWAY_TOKEN_FILE``
  / ``MAQ_GATEWAY_CA_BUNDLE``. Nothing about it changes.
* Further terminals come only from the JSON file ``MAQ_TERMINAL_GATEWAYS_FILE`` (development until a reviewed overlay
  ships it). Each entry names its own URL, its own token FILE and CA, its heartbeat limit, its kill-switch file and its
  restrictions. Unset = primary only.
* The file is strict, and a bad entry refuses the start (fail closed). It refuses:
  - unknown keys;
  - a second ``primary``;
  - a URL or token shared with another terminal (no isolation);
  - a URL the endpoint policy refuses;
  - an inline token;
  - a restriction that is not in the tightening vocabulary.
* **Permissions:** the global code locks (``maq_core.safety``) always decide first. A terminal can only take
  permissions away: by its restrictions, by its kill-switch file, or by having no kill-switch file configured. No
  terminal setting can grant anything.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from maq_api.secret_files import SettingsError, read_secret_file
from maq_api.services.endpoint import check_gateway_url
from maq_api.settings import ApiSettings

PRIMARY: Final = "primary"
TERMINAL_ID: Final = re.compile(r"^[a-z0-9][a-z0-9-]{1,31}$")
#: Restrictions only ever TIGHTEN; there is no key that loosens.
RESTRICTIONS: Final = frozenset({"halt_new", "read_only", "no_ea", "no_strategy_router"})
ENTRY_KEYS: Final = frozenset({"terminal_id", "url", "token_file", "ca_bundle", "timeout_seconds",
                               "heartbeat_max_age_seconds", "kill_switch_file", "restrictions",
                               "admin_token_file"})  # fmt: skip


@dataclass(frozen=True)
class TerminalGatewayConfig:
    terminal_id: str
    url: str
    token: str = field(repr=False)
    ca_bundle: str | None = None
    timeout_seconds: float = 5.0
    heartbeat_max_age_seconds: int = 60
    kill_switch_file: str | None = None
    restrictions: frozenset[str] = frozenset()
    source: str = "file"  # "settings" for primary
    #: The gateway ADMIN token (account login from the dashboard). None: no account management for this terminal.
    admin_token: str | None = field(default=None, repr=False)

    @property
    def verify(self) -> bool | str:
        return self.ca_bundle or True

    def view(self) -> dict[str, Any]:
        """For the API: never the token, never the CA path."""
        return {"terminal_id": self.terminal_id, "source": self.source, "url_transport": check_gateway_url(self.url).transport,
                "heartbeat_max_age_seconds": self.heartbeat_max_age_seconds,
                "kill_switch_configured": self.kill_switch_file is not None,
                "account_management": self.admin_token is not None,
                "restrictions": sorted(self.restrictions)}  # fmt: skip


def _heartbeat_default(settings: ApiSettings) -> int:
    return max(60, 3 * settings.market_poll_seconds)


def load(settings: ApiSettings) -> dict[str, TerminalGatewayConfig]:
    """Every configured terminal gateway; ``SettingsError`` on any problem in the file."""
    out: dict[str, TerminalGatewayConfig] = {}
    if settings.gateway_url and settings.gateway_token:
        out[PRIMARY] = TerminalGatewayConfig(PRIMARY, settings.gateway_url, settings.gateway_token,
                                             settings.gateway_ca_bundle, float(settings.gateway_timeout_seconds),
                                             _heartbeat_default(settings), None, frozenset(), "settings",
                                             settings.gateway_admin_token)  # fmt: skip
    if not settings.terminal_gateways_file:
        return out
    name = "MAQ_TERMINAL_GATEWAYS_FILE"
    try:
        data = json.loads(Path(settings.terminal_gateways_file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SettingsError(f"{name}: cannot be read as JSON ({type(error).__name__})") from None
    if (
        not isinstance(data, dict)
        or set(data) != {"terminals"}
        or not isinstance(data["terminals"], list)
    ):
        raise SettingsError(f'{name}: expected {{"terminals": [...]}}')
    forbidden = {v for v in (settings.gateway_token, settings.gateway_admin_token) if v}
    urls = {settings.gateway_url.rstrip("/")} if settings.gateway_url else set()
    for entry in data["terminals"]:
        config = _entry(entry, settings, name)
        if config.terminal_id in out:
            raise SettingsError(
                f"{name}: terminal {config.terminal_id!r} is defined twice (or redefines primary)"
            )
        if config.url.rstrip("/") in urls:
            raise SettingsError(
                f"{name}: {config.terminal_id}: its URL is used by another terminal"
            )
        if config.token in forbidden or (
            config.admin_token is not None and config.admin_token in forbidden
        ):
            raise SettingsError(
                f"{name}: {config.terminal_id}: its token is used by another terminal or route"
            )
        urls.add(config.url.rstrip("/"))
        forbidden.update(t for t in (config.token, config.admin_token) if t)
        out[config.terminal_id] = config
    return out


def _entry(entry: Any, settings: ApiSettings, name: str) -> TerminalGatewayConfig:
    if not isinstance(entry, dict):
        raise SettingsError(f"{name}: every terminal is an object")
    unknown = set(entry) - ENTRY_KEYS
    if unknown:
        raise SettingsError(
            f"{name}: unknown key(s) {sorted(unknown)} (no key can grant a permission)"
        )
    terminal_id = entry.get("terminal_id")
    if not isinstance(terminal_id, str) or not TERMINAL_ID.match(terminal_id):
        raise SettingsError(f"{name}: terminal_id must match {TERMINAL_ID.pattern}")
    if terminal_id == PRIMARY:
        raise SettingsError(f"{name}: primary is configured by MAQ_GATEWAY_URL, never by this file")
    url = entry.get("url")
    check = check_gateway_url(url if isinstance(url, str) else None)
    if not check.ok:
        raise SettingsError(f"{name}: {terminal_id}: gateway URL refused ({check.detail})")
    token_file = entry.get("token_file")
    if not isinstance(token_file, str):
        raise SettingsError(
            f"{name}: {terminal_id}: token_file is required (tokens come from files only)"
        )
    token = read_secret_file(token_file, f"{name}:{terminal_id}")
    if len(token) < 16:
        raise SettingsError(f"{name}: {terminal_id}: the token must have >= 16 characters")
    restrictions = entry.get("restrictions", [])
    if not isinstance(restrictions, list) or not set(restrictions) <= RESTRICTIONS:
        raise SettingsError(
            f"{name}: {terminal_id}: restrictions must be a subset of {sorted(RESTRICTIONS)}"
        )
    heartbeat = entry.get("heartbeat_max_age_seconds", _heartbeat_default(settings))
    timeout = entry.get("timeout_seconds", settings.gateway_timeout_seconds)
    if not isinstance(heartbeat, int) or not 10 <= heartbeat <= 600:
        raise SettingsError(f"{name}: {terminal_id}: heartbeat_max_age_seconds must be 10..600")
    if not isinstance(timeout, (int, float)) or not 1 <= timeout <= 60:
        raise SettingsError(f"{name}: {terminal_id}: timeout_seconds must be 1..60")
    for key in ("ca_bundle", "kill_switch_file"):
        if entry.get(key) is not None and not isinstance(entry[key], str):
            raise SettingsError(f"{name}: {terminal_id}: {key} must be a path")
    admin_token = None
    if entry.get("admin_token_file") is not None:
        if not isinstance(entry["admin_token_file"], str):
            raise SettingsError(f"{name}: {terminal_id}: admin_token_file must be a path")
        admin_token = read_secret_file(entry["admin_token_file"], f"{name}:{terminal_id}:admin")
        if len(admin_token) < 16 or admin_token == token:
            raise SettingsError(
                f"{name}: {terminal_id}: the admin token needs >= 16 characters, not the read token"
            )
    return TerminalGatewayConfig(terminal_id, str(url), token, entry.get("ca_bundle"), float(timeout), heartbeat,
                                 entry.get("kill_switch_file"), frozenset(restrictions), "file", admin_token)  # fmt: skip


# ---------------------------------------------------------------------------- permissions
def global_locks() -> dict[str, bool]:
    from maq_core import safety

    return {"broker_writes_locked": bool(safety.BROKER_WRITES_LOCKED),
            "manual_demo_writes_enabled": bool(safety.MANUAL_DEMO_WRITES_ENABLED),
            "auto_demo_writes_enabled": bool(safety.AUTO_DEMO_WRITES_ENABLED),
            "real_trading": False}  # fmt: skip


def kill_switch_state(config: TerminalGatewayConfig | None) -> tuple[bool, str]:
    """(halted, why). Fail closed: no file configured, the file present, or its state unreadable = halted."""
    if config is None or config.kill_switch_file is None:
        return True, "no terminal kill-switch file configured"
    path = Path(config.kill_switch_file)
    try:
        present = path.exists()
    except OSError:
        return True, "the terminal kill-switch state cannot be read"
    return (
        (True, "terminal kill switch engaged")
        if present
        else (False, "terminal kill switch released")
    )


def permissions(config: TerminalGatewayConfig | None, *, locks: dict[str, bool] | None = None,
                halted: tuple[bool, str] | None = None) -> dict[str, Any]:  # fmt: skip
    """Effective = global AND terminal. Every effective flag is False whenever the global lock refuses."""
    locks = global_locks() if locks is None else locks
    halt, why = kill_switch_state(config) if halted is None else halted
    restr = config.restrictions if config is not None else frozenset()
    writes = not locks["broker_writes_locked"] and (
        locks["manual_demo_writes_enabled"] or locks["auto_demo_writes_enabled"]
    )
    reduce = writes and "read_only" not in restr
    new = reduce and not halt and "halt_new" not in restr
    return {
        "global": locks,
        "terminal": {"kill_switch_halted": halt, "kill_switch": why, "restrictions": sorted(restr)},
        "effective": {"new_orders": new, "risk_reducing": reduce, "ea": new and "no_ea" not in restr,
                      "strategy_router": new and "no_strategy_router" not in restr, "real": False},
        "rule": "global locks decide first; a terminal can only tighten them",
    }  # fmt: skip

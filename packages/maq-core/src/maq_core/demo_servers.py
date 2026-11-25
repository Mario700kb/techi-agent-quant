"""The authorized MT5 DEMO trade servers (v03.4.8, F-04 credential boundary).

An MT5 password is decrypted and handed to the terminal only for an account whose trade server is
on this allowlist. The api checks it before it reads the credential, the gateway checks it again
before ``mt5.login``. The list is explicit configuration: exact server names, never a pattern or a
suffix rule ("-Demo" would also match a live server a broker happens to name that way).

* Default: :data:`DEFAULT_DEMO_SERVERS` (the two DEMO servers in use).
* Override: ``MAQ_MT5_DEMO_SERVERS`` (api and gateway), a comma-separated list of exact names, or
  the gateway's ``--demo-servers``. An empty or malformed value is refused (fail closed), never
  treated as "allow everything".

The allowlist decides which credentials may reach the terminal at all. It does not replace the
post-login check: the account the terminal reports must still be DEMO (``trade_mode``), or it is
undone, and an active account must be DEMO in the database (``ck_broker_accounts_active_is_demo``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final

ENV: Final = "MAQ_MT5_DEMO_SERVERS"
#: The DEMO servers the operator uses (MetaQuotes demo, IC Markets demo). Exact names.
DEFAULT_DEMO_SERVERS: Final[frozenset[str]] = frozenset({"MetaQuotes-Demo", "ICMarketsSC-Demo"})
#: The same characters the account forms accept for a server name.
SERVER_NAME: Final = re.compile(r"^[A-Za-z0-9._()\-]([A-Za-z0-9 ._()\-]{0,126}[A-Za-z0-9._()\-])?$")


class DemoServerError(ValueError):
    """The allowlist configuration is unusable (empty, or a name that is not a server name)."""


def parse_demo_servers(value: str | Iterable[str] | None) -> frozenset[str]:
    """The allowlist from a comma-separated string (or names); ``None`` means the default.

    Raises :class:`DemoServerError` for an empty list or a malformed name: an unusable setting
    never widens what is allowed.
    """
    if value is None:
        return DEFAULT_DEMO_SERVERS
    items = value.split(",") if isinstance(value, str) else list(value)
    names = [item.strip() for item in items if item.strip()]
    if not names:
        raise DemoServerError(f"{ENV}: the DEMO server allowlist is empty")
    for name in names:
        if not SERVER_NAME.match(name) or "*" in name:
            raise DemoServerError(f"{ENV}: {name[:40]!r} is not an exact trade server name")
    return frozenset(names)


def demo_servers_from_env(env: Mapping[str, str]) -> frozenset[str]:
    """``MAQ_MT5_DEMO_SERVERS`` if it is set (an empty value is refused), else the default."""
    return parse_demo_servers(env.get(ENV))


def is_allowed(server: str | None, allowed: frozenset[str]) -> bool:
    """Exact, case-sensitive membership; ``None``/blank is never allowed."""
    return bool(server) and server in allowed

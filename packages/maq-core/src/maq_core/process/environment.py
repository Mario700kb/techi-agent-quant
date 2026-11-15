"""The child environment: an explicit allowlist (SECURITY_AND_RISK §5.2, ADR-0015 §11).

Only OS/runtime variables are copied. Never passed, even if a caller asks: ``NODE_*`` (code
injection into Node through ``--require``/``--import``), ``MAQ_*`` (gateway token, database URL,
paid switch), provider API keys (some CLIs switch to API billing when one is present), Binance
keys and session or CSRF secrets.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Mapping

POSIX_ALLOWED = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR",
                 "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")  # fmt: skip
WINDOWS_ALLOWED = (
    "PATH", "PATHEXT", "SystemRoot", "windir", "ComSpec", "SystemDrive", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "HOME", "APPDATA", "LOCALAPPDATA", "ProgramData", "ProgramFiles",
    "ProgramFiles(x86)", "ProgramW6432", "TEMP", "TMP", "USERNAME", "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE", "OS", "LANG", "LC_ALL",
)  # fmt: skip
# Only if set and named in the configuration.
NETWORK_OPTIONAL = ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS")
FIXED = {"TERM": "dumb", "NO_COLOR": "1"}

_NEVER = re.compile(
    r"^(NODE_(?!EXTRA_CA_CERTS$).*|MAQ_.*|NVIDIA_API_KEY|OPENAI_API_KEY|CODEX_API_KEY|"
    r"ANTHROPIC_API_KEY|ANTHROPIC_AUTH_TOKEN|CLAUDE_CODE_OAUTH_TOKEN|GEMINI_API_KEY|"
    r"GOOGLE_API_KEY|GOOGLE_APPLICATION_CREDENTIALS|BINANCE_.*|.*_SESSION_.*|.*CSRF.*|"
    r".*_KEK.*|PYTHONPATH|PYTHONSTARTUP|LD_PRELOAD|LD_LIBRARY_PATH|DYLD_.*)$",
    re.IGNORECASE,
)


def is_forbidden(name: str) -> bool:
    return bool(_NEVER.match(name))


def child_environment(
    environ: Mapping[str, str],
    *,
    network: Iterable[str] = (),
    windows: bool | None = None,
) -> dict[str, str]:
    """Build the child environment from ``environ`` using the allowlist only."""
    windows = sys.platform == "win32" if windows is None else windows
    allowed = WINDOWS_ALLOWED if windows else POSIX_ALLOWED
    extra = [name for name in network if name in NETWORK_OPTIONAL]
    # Windows variable names are case-insensitive: match them that way.
    lookup = {k.upper(): (k, v) for k, v in environ.items()} if windows else None
    out: dict[str, str] = {}
    for name in (*allowed, *extra):
        if lookup is not None:
            found = lookup.get(name.upper())
            if found is not None:
                out[name] = found[1]
        elif name in environ:
            out[name] = environ[name]
    out.update(FIXED)
    leaked = [k for k in out if is_forbidden(k)]
    if leaked:  # defence in depth: an allowlist edit must not reintroduce a secret
        raise ValueError(f"forbidden variable(s) in the child environment: {sorted(leaked)}")
    return out

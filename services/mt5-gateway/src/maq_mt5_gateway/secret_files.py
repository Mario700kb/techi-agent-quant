"""Gateway secrets from files (H2-F09; the same rules as ``maq_api.secret_files``, D-32).

``NAME_FILE`` names a file whose content is the secret (one trailing newline is stripped). It
fails closed: a missing, unreadable, empty, oversized or multi-line file is a ``SecretError``.
There is never a fallback to ``NAME`` when ``NAME_FILE`` is set, and setting both is refused as
ambiguous. With ``require_files`` (``--require-secret-files``, used by the on-prem container) a
secret that comes only from the environment is refused as well.

Error messages name the variable and the problem, never the secret value.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from pathlib import Path

MAX_SECRET_BYTES = 64 * 1024


class SecretError(ValueError):
    """A secret setting that must stop the gateway from starting (exit 2)."""


def read_secret_file(path: str, name: str) -> str:
    target = Path(path)
    try:
        info = target.stat()
    except OSError as error:
        raise SecretError(f"{name}_FILE: the file cannot be read ({error.strerror})") from None
    if not stat.S_ISREG(info.st_mode):
        raise SecretError(f"{name}_FILE: not a regular file")
    if info.st_size > MAX_SECRET_BYTES:
        raise SecretError(f"{name}_FILE: larger than {MAX_SECRET_BYTES} bytes")
    try:
        text = target.read_bytes().decode("utf-8")
    except OSError as error:
        raise SecretError(f"{name}_FILE: the file cannot be read ({error.strerror})") from None
    except UnicodeDecodeError:
        raise SecretError(f"{name}_FILE: not UTF-8 text") from None
    text = text.removesuffix("\n").removesuffix("\r")
    if not text.strip():
        raise SecretError(f"{name}_FILE: the file is empty")
    if "\n" in text or "\r" in text or "\0" in text:
        raise SecretError(f"{name}_FILE: the file must contain a single line")
    return text


def secret_setting(name: str, *, require_files: bool = False,
                   env: Mapping[str, str] | None = None) -> str | None:  # fmt: skip
    """The secret ``name`` from ``NAME_FILE`` or (unless ``require_files``) ``NAME``."""
    env = os.environ if env is None else env
    path = env.get(f"{name}_FILE", "")
    direct = env.get(name, "")
    if path and direct:
        raise SecretError(f"set {name} or {name}_FILE, not both")
    if path:
        return read_secret_file(path, name)
    if direct and require_files:
        raise SecretError(f"{name} from the environment is refused (--require-secret-files); "
                          f"use {name}_FILE")  # fmt: skip
    return direct or None

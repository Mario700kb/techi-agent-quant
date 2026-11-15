"""Secrets from files (``*_FILE`` settings; D-32, ADR-0015 B5, T-SEC-C03).

``NAME_FILE`` names a file whose content is the secret (one trailing newline is stripped). It
fails closed: a missing, unreadable, empty or oversized file is a ``SettingsError``. There is
never a fallback to ``NAME`` when ``NAME_FILE`` is set, and setting both is refused as
ambiguous. ``NAME`` alone (an environment variable) still works for local loopback use; the
``--behind-proxy`` mode refuses secrets that came from the environment (D-32).
"""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

MAX_SECRET_BYTES = 64 * 1024


class SettingsError(ValueError):
    """A configuration error that must stop the API from starting."""


@dataclass(frozen=True)
class SecretValue:
    value: str | None
    source: str  # "file" | "env" | "unset"

    @property
    def from_env(self) -> bool:
        return self.source == "env"


def read_secret_file(path: str | Path, name: str) -> str:
    target = Path(path)
    try:
        info = target.stat()
    except OSError as error:
        raise SettingsError(f"{name}_FILE: {target} cannot be read ({error.strerror})") from error
    if not stat.S_ISREG(info.st_mode):
        raise SettingsError(f"{name}_FILE: {target} is not a regular file")
    if info.st_size > MAX_SECRET_BYTES:
        raise SettingsError(f"{name}_FILE: {target} is larger than {MAX_SECRET_BYTES} bytes")
    try:
        raw = target.read_bytes()
    except OSError as error:
        raise SettingsError(f"{name}_FILE: {target} cannot be read ({error.strerror})") from error
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise SettingsError(f"{name}_FILE: {target} is not UTF-8 text") from error
    text = text.removesuffix("\n").removesuffix("\r")
    if not text.strip():
        raise SettingsError(f"{name}_FILE: {target} is empty")
    if "\n" in text or "\r" in text or "\0" in text:
        raise SettingsError(f"{name}_FILE: {target} must contain a single line")
    return text


def secret_setting(env: Mapping[str, str], name: str) -> SecretValue:
    """The secret ``name`` from ``NAME_FILE`` (preferred) or ``NAME``; never both."""
    file_value = env.get(f"{name}_FILE")
    env_value = env.get(name)
    if file_value is not None and env_value:
        raise SettingsError(f"both {name} and {name}_FILE are set; use only {name}_FILE")
    if file_value is not None:
        if not file_value.strip():
            raise SettingsError(f"{name}_FILE is set but empty")
        return SecretValue(read_secret_file(os.path.expanduser(file_value), name), "file")
    if env_value:
        return SecretValue(env_value, "env")
    return SecretValue(None, "unset")

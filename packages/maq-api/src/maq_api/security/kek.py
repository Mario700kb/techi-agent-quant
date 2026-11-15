"""Master key (KEK) provider: the file provider of OD-5 / D-31 (ADR-0015 §10).

* ``MAQ_API_KEK_FILE`` names the **current** KEK file. Its name ends in ``_v<N>`` (``kek_v1``,
  ``techi_kek_v2``): ``N`` is the key version the DB records per credential. Sibling files with
  the same prefix and a lower version are loaded too, so rows not yet rotated still decrypt
  until that version is retired (``secrets retire-kek``).
* Every file must be a regular file of exactly 32 bytes. On POSIX it must not be readable or
  writable by group or others; otherwise the store is ``unavailable``. On Windows (local
  development only) the mode check cannot be performed: a warning is logged, and
  ``serve --behind-proxy`` refuses to start.
* No fallback of any kind: no env var, no generated key, no keyring (D-45).
* Key material is held in ``bytearray`` and zeroed best-effort on ``close()``; Python cannot
  guarantee that memory is wiped (documented limitation).
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

log = logging.getLogger(__name__)

KEK_BYTES = 32
PROVIDER = "file"
_VERSIONED = re.compile(r"^(?P<prefix>.*?)_?v(?P<version>[1-9][0-9]{0,5})$")


class KekUnavailable(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def parse_version(path: Path) -> tuple[str, int]:
    match = _VERSIONED.match(path.name)
    if not match:
        raise KekUnavailable(f"bad_name: {path.name!r} must end in _v<N> (e.g. kek_v1)")
    return match.group("prefix"), int(match.group("version"))


def _check_file(path: Path, *, windows: bool) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError as error:
        raise KekUnavailable("missing") from error
    except OSError as error:
        raise KekUnavailable(f"unreadable: {error.strerror}") from error
    if stat.S_ISLNK(info.st_mode):
        # Docker/Compose secrets are bind mounts, not symlinks; a link could be redirected.
        raise KekUnavailable("symlink: the KEK must be a regular file")
    if not stat.S_ISREG(info.st_mode):
        raise KekUnavailable("not_regular_file")
    if info.st_size != KEK_BYTES:
        raise KekUnavailable(f"wrong_size: {info.st_size} bytes (expected {KEK_BYTES})")
    if not windows and info.st_mode & 0o077:
        raise KekUnavailable(
            f"permissions: mode {stat.S_IMODE(info.st_mode):04o} allows group/other"
        )


def _read(path: Path, *, windows: bool) -> bytearray:
    _check_file(path, windows=windows)
    try:
        with open(path, "rb") as handle:
            data = bytearray(handle.read(KEK_BYTES + 1))
    except OSError as error:
        raise KekUnavailable(f"unreadable: {error.strerror}") from error
    if len(data) != KEK_BYTES:
        raise KekUnavailable(f"wrong_size: {len(data)} bytes (expected {KEK_BYTES})")
    return data


def derive(key: bytes | bytearray, label: str) -> bytes:
    """HKDF-SHA256 sub-key (e.g. ``fingerprint``) so the KEK itself is used only for AES-GCM."""
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=f"techi/v1/{label}".encode()).derive(bytes(key))  # fmt: skip


@dataclass
class KeyRing:
    """The loaded KEK versions. ``current`` encrypts; any loaded version decrypts."""

    current_version: int
    path: Path
    keys: dict[int, bytearray] = field(repr=False)
    warnings: tuple[str, ...] = ()
    provider: str = PROVIDER

    def key(self, version: int) -> bytearray | None:
        return self.keys.get(version)

    @property
    def current(self) -> bytearray:
        return self.keys[self.current_version]

    def key_id(self, version: int) -> str:
        """Non-secret identity of a key version (for status output and recovery files)."""
        key = self.keys[version]
        return hashlib.sha256(derive(key, "key-id")).hexdigest()[:16]

    @property
    def versions(self) -> tuple[int, ...]:
        return tuple(sorted(self.keys))

    def close(self) -> None:
        for key in self.keys.values():
            for i in range(len(key)):
                key[i] = 0
        self.keys.clear()


def load_keyring(path: Path | None, *, windows: bool | None = None) -> KeyRing:
    """Load the current KEK and its older siblings. Raises ``KekUnavailable`` (fail closed)."""
    windows = sys.platform == "win32" if windows is None else windows
    if path is None:
        raise KekUnavailable("not_configured: MAQ_API_KEK_FILE is not set")
    prefix, version = parse_version(path)
    keys = {version: _read(path, windows=windows)}
    warnings: list[str] = []
    if windows:
        warnings.append("Windows: the KEK file mode cannot be checked (local development only)")
    try:
        siblings = sorted(path.parent.iterdir())
    except OSError:
        siblings = []
    for sibling in siblings:
        if sibling == path:
            continue
        try:
            sibling_prefix, sibling_version = parse_version(sibling)
        except KekUnavailable:
            continue
        if sibling_prefix != prefix or sibling_version >= version:
            continue  # only older versions of the same key series
        try:
            keys[sibling_version] = _read(sibling, windows=windows)
        except KekUnavailable as error:
            warnings.append(f"older KEK v{sibling_version} ignored: {error.reason}")
    for warning in warnings:
        log.warning("credential store: %s", warning)
    return KeyRing(current_version=version, path=path, keys=keys, warnings=tuple(warnings))


@dataclass(frozen=True)
class KekStatus:
    available: bool
    reason: str | None
    current_version: int | None = None
    versions: tuple[int, ...] = ()
    key_ids: dict[int, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def kek_status(settings: object) -> KekStatus:
    """Load and immediately release the keyring; report availability without any key value."""
    path = getattr(settings, "kek_file", None)
    try:
        ring = load_keyring(path)
    except KekUnavailable as error:
        return KekStatus(False, error.reason)
    try:
        ids = {v: ring.key_id(v) for v in ring.versions}
        return KekStatus(True, None, ring.current_version, ring.versions, ids, ring.warnings)
    finally:
        ring.close()


def write_new_key(path: Path) -> None:
    """Write 32 random bytes to a **new** file (0400). Refuses if the path exists."""
    import secrets

    parse_version(path)  # the name must carry the version
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags, 0o400)
    except FileExistsError as error:
        raise KekUnavailable(
            f"exists: {path} already exists; a KEK is never overwritten"
        ) from error
    try:
        os.write(fd, secrets.token_bytes(KEK_BYTES))
    finally:
        os.close(fd)


def write_key_bytes(path: Path, key: bytes | bytearray) -> None:
    """Write recovered key material to a **new** file (0400). Refuses if the path exists."""
    if len(key) != KEK_BYTES:
        raise KekUnavailable("wrong_size")
    parse_version(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags, 0o400)
    except FileExistsError as error:
        raise KekUnavailable(
            f"exists: {path} already exists; a KEK is never overwritten"
        ) from error
    try:
        os.write(fd, bytes(key))
    finally:
        os.close(fd)

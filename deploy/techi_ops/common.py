"""Shared helpers for the host-side operations tools (R5-B5..B7). Python standard library only:
the VM runs them with the system ``python3``, outside every container, with no extra package."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # Windows: development and tests only
    fcntl = None  # type: ignore[assignment]

EXIT_OK, EXIT_FAIL, EXIT_REFUSED, EXIT_BLOCKED = 0, 1, 2, 3


class OpsError(RuntimeError):
    """A refused or failed operation (exit 1/2)."""

    exit_code = EXIT_FAIL


class Refused(OpsError):
    exit_code = EXIT_REFUSED


class Blocked(OpsError):
    """Needs something not yet approved or provisioned (an operator decision); exit 3."""

    exit_code = EXIT_BLOCKED


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_sha256_file(path: Path) -> dict[str, str]:
    """``sha256sum`` lines -> {file name: hex digest}. Malformed lines are refused."""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 2 or len(parts[0]) != 64 or "/" in parts[1]:
            raise Refused(f"{path.name}: malformed checksum line")
        out[parts[1].lstrip("*")] = parts[0].lower()
    return out


def require_private_dir(path: Path, what: str) -> None:
    if not path.is_dir():
        raise Refused(f"{what} {path} does not exist")
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise Refused(f"{what} {path} must not be accessible to group/other (chmod 0700)")


def require_not_writable_by_others(path: Path, what: str) -> None:
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o022:
        raise Refused(f"{what} {path} must not be writable by group/other")


def on_tmpfs(path: Path, mounts: Path = Path("/proc/mounts")) -> bool | None:
    """True/False from the mount table (the longest mount point containing ``path``); None if
    the table is unreadable or no mount point contains it (callers treat None as "not
    verified" and refuse). Mount points are compared by path component (R5-F F3), so the same
    logic holds for any separator; on the Linux VM the result is unchanged."""
    try:
        lines = mounts.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    target = path.resolve()
    best: Path | None = None
    result: bool | None = None
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        point = Path(parts[1])
        if target == point or target.is_relative_to(point):
            if best is None or len(point.parts) >= len(best.parts):
                best, result = point, parts[2] == "tmpfs"
    return result


def require_tmpfs(path: Path, what: str, mounts: Path, allow_disk: bool) -> None:
    """Plaintext may only be written to tmpfs, unless the operator explicitly accepts disk."""
    if allow_disk:
        return
    state = on_tmpfs(path, mounts)
    if state is not True:
        detail = "is not on tmpfs" if state is False else "cannot be verified to be on tmpfs"
        raise Refused(f"{what} {path} {detail}: plaintext would reach persistent storage "
                      "(use a tmpfs directory, or --plaintext-on-disk-ok on an encrypted "
                      "workstation disk)")  # fmt: skip


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not re.match(r"^[A-Z_][A-Z0-9_]*$", key.strip()):
            raise OpsError(f"{path.name}:{number}: not KEY=VALUE")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def write_exclusive(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Create ``path``; an existing file is never replaced."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def lock_file(fd: int, seconds: float = 10.0) -> None:
    """Exclusive lock with a time limit: a suspended holder must not hang a health check without end."""
    if fcntl is None:
        return
    deadline = time.monotonic() + seconds
    while True:
        try:
            return fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
        time.sleep(0.05)


def append_line(path: Path, line: str) -> None:
    """Append one complete line (0600, fsync). A line torn by an earlier interrupted write is ended first, so it
    never takes this one with it. A short write raises: the caller must not record the line as written."""
    data = line.encode() + b"\n"
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    try:
        lock_file(fd)  # another writer in the middle of its line is not a torn line
        if os.fstat(fd).st_size:
            os.lseek(fd, -1, os.SEEK_END)
            if os.read(fd, 1) != b"\n":
                data = b"\n" + data
        if os.write(fd, data) != len(data):
            raise OSError(f"short write to {path}")
        os.fsync(fd)
    finally:
        os.close(fd)


def dump_json(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True)


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str
    stderr: str


Runner = Callable[[Sequence[str]], Result]


def run_command(args: Sequence[str], errors: str = "strict", pass_fds: Sequence[int] = ()) -> Result:
    # argv list, shell=False; the program is a fixed tool name (docker, age) or an explicit path
    # stdin is closed: the output is captured, so a question of the tool would wait unseen
    completed = subprocess.run(list(args), capture_output=True, text=True, check=False,  # noqa: S603
                               stdin=subprocess.DEVNULL, errors=errors, pass_fds=pass_fds)  # fmt: skip
    return Result(completed.returncode, completed.stdout, completed.stderr)

"""Explicit executable resolution for provider CLIs (ADR-0015 §11-12, B7).

A CLI is resolved **once** (at configuration or probe time) to absolute paths plus their
SHA-256. The runner never searches ``PATH`` at call time; it re-hashes the pinned files before
every call and refuses with ``executable_changed`` when they differ.

Launch modes:

=================  ===========================================================================
``native``         POSIX executable, or a Windows ``.exe`` (Claude Code), spawned directly.
``node_script``    Windows npm shim bypassed (mode A, preferred): absolute ``node.exe`` +
                   absolute ``…\\node_modules\\@openai\\codex\\bin\\codex.js``.
``vendor_binary``  Windows npm shim bypassed (mode B): the package's native ``codex.exe``.
``cmd_fallback``   The ``.cmd`` shim itself, only when neither A nor B exists. Every argument
                   and the shim path must match a strict allowlist (no spaces, no cmd
                   metacharacters). Reported as **degraded**.
=================  ===========================================================================

``.ps1`` scripts are always refused. Only absolute ``PATH`` entries are searched, so the
current directory is never part of the lookup (cmd's current-directory-first rule, and the
``node.js``/``PATHEXT`` hazard of the pre-June-2026 npm shim, cannot apply).
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

# Fallback-mode allowlist (ADR-0015 §12): letters, digits and . _ : / \ = - only.
FALLBACK_SAFE = re.compile(r"^[A-Za-z0-9._:/\\=-]+$")
_WINDOWS_VENDOR_TRIPLES = ("x86_64-pc-windows-msvc", "aarch64-pc-windows-msvc")
_WINDOWS_VENDOR_PACKAGES = ("codex-win32-x64", "codex-win32-arm64")
_CHUNK = 1024 * 1024


class ResolutionError(RuntimeError):
    """The CLI cannot be resolved to an executable that may be launched."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ResolvedExecutable:
    """Pinned launch target. ``argv_prefix`` is what precedes the template's arguments."""

    command: str  # as configured (for messages only; never re-resolved)
    mode: str  # native | node_script | vendor_binary | cmd_fallback
    program: str  # absolute path that is spawned
    program_sha256: str
    script: str | None = None  # absolute codex.js for node_script
    script_sha256: str | None = None
    version: str | None = None  # filled in by a probe (`--version`), informational only
    notes: tuple[str, ...] = field(default=())

    @property
    def degraded(self) -> bool:
        return self.mode == "cmd_fallback"

    @property
    def argv_prefix(self) -> list[str]:
        return [self.program] if self.script is None else [self.program, self.script]

    @property
    def fingerprint(self) -> str:
        """Short identity for logs: the program hash (and script hash)."""
        parts = [self.program_sha256[:16]]
        if self.script_sha256:
            parts.append(self.script_sha256[:16])
        return "+".join(parts)

    def verify_unchanged(self) -> None:
        """Re-hash the pinned files; raise ``executable_changed`` if anything differs."""
        if sha256_file(self.program) != self.program_sha256:
            raise ResolutionError(
                "executable_changed", f"{self.command}: the executable changed since it was probed"
            )
        if self.script is not None and sha256_file(self.script) != self.script_sha256:
            raise ResolutionError(
                "executable_changed",
                f"{self.command}: the entry script changed since it was probed",
            )


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while chunk := handle.read(_CHUNK):
                digest.update(chunk)
    except OSError as error:
        raise ResolutionError("not_installed", f"{path}: unreadable ({error.strerror})") from error
    return digest.hexdigest()


def find_on_path(
    name: str, environ: Mapping[str, str], *, windows: bool | None = None
) -> str | None:
    """Like ``shutil.which`` but only absolute ``PATH`` entries; never the current directory."""
    windows = sys.platform == "win32" if windows is None else windows
    path_value = environ.get("PATH") or environ.get("Path") or ""
    separator = ";" if windows else ":"
    if windows:
        exts = [
            e.lower() for e in (environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";") if e
        ]
        # A bare name gets PATHEXT candidates; .ps1/.js/.vbs are never launch targets.
        has_ext = PureWindowsPath(name).suffix.lower() in exts
        names = [name] if has_ext else [name + ext for ext in exts]
        names = [
            n
            for n in names
            if PureWindowsPath(n).suffix.lower() in {".exe", ".cmd", ".bat", ".com"}
        ]
    else:
        names = [name]
    for directory in path_value.split(separator):
        directory = directory.strip().strip('"')
        if not directory or not _is_absolute(directory, windows):
            continue
        for candidate in names:
            full = os.path.join(directory, candidate)
            if os.path.isfile(full) and (windows or os.access(full, os.X_OK)):
                return full
    return None


def _is_absolute(path: str, windows: bool) -> bool:
    if windows:
        pure = PureWindowsPath(path)
        return bool(pure.drive) and pure.is_absolute()
    return os.path.isabs(path)


def resolve_executable(
    command: str,
    *,
    environ: Mapping[str, str] | None = None,
    windows: bool | None = None,
) -> ResolvedExecutable:
    """Resolve a configured CLI command (one program token or an absolute path)."""
    env = os.environ if environ is None else environ
    windows = sys.platform == "win32" if windows is None else windows
    command = command.strip()
    if not command:
        raise ResolutionError("invalid_command", "no CLI command configured")
    if any(c in command for c in "\r\n\0"):
        raise ResolutionError("invalid_command", "the CLI command contains control characters")
    if _is_absolute(command, windows):
        located: str | None = command if os.path.isfile(command) else None
    elif any(sep in command for sep in ("/", "\\")):
        raise ResolutionError(
            "invalid_command", f"{command!r}: use a bare name or an absolute path"
        )
    elif " " in command or "\t" in command:
        raise ResolutionError(
            "invalid_command", f"{command!r}: one program only; arguments come from the template"
        )
    else:
        located = find_on_path(command, env, windows=windows)
    if located is None:
        raise ResolutionError("not_installed", f"CLI `{command}` not found on PATH")
    real = os.path.realpath(located)
    suffix = PureWindowsPath(real).suffix.lower() if windows else Path(real).suffix.lower()
    if suffix == ".ps1":
        raise ResolutionError("refused", f"{command}: PowerShell scripts are never launched")
    if not windows:
        if not os.access(real, os.X_OK):
            raise ResolutionError("not_installed", f"{real} is not executable")
        return ResolvedExecutable(command, "native", real, sha256_file(real))
    if suffix in (".exe", ".com"):
        return ResolvedExecutable(command, "native", real, sha256_file(real))
    if suffix in (".cmd", ".bat"):
        return _resolve_windows_shim(command, real, env)
    raise ResolutionError(
        "refused", f"{command}: {suffix or 'extensionless'} files are not launched"
    )


def _resolve_windows_shim(command: str, shim: str, env: Mapping[str, str]) -> ResolvedExecutable:
    base = os.path.dirname(shim)
    package = os.path.join(base, "node_modules", "@openai", "codex")
    script = os.path.join(package, "bin", "codex.js")
    if os.path.isfile(script):
        # Mode A: the shim prefers an adjacent node.exe, else `node` from PATH (resolved here,
        # once, from absolute PATH entries only).
        adjacent = os.path.join(base, "node.exe")
        node = adjacent if os.path.isfile(adjacent) else find_on_path("node.exe", env, windows=True)
        if node is not None and node.lower().endswith(".exe"):
            node = os.path.realpath(node)
            return ResolvedExecutable(
                command, "node_script", node, sha256_file(node), script, sha256_file(script),
                notes=("npm shim bypassed: node.exe + codex.js (mode A)",),
            )  # fmt: skip
        for vendor in _vendor_candidates(package, base):
            if os.path.isfile(vendor):
                return ResolvedExecutable(
                    command, "vendor_binary", vendor, sha256_file(vendor),
                    notes=("npm shim bypassed: native codex.exe (mode B)",),
                )  # fmt: skip
    if not FALLBACK_SAFE.match(shim):
        raise ResolutionError(
            "refused",
            f"{command}: the shim path {shim!r} is outside the fallback allowlist "
            "(spaces and shell metacharacters are refused)",
        )
    return ResolvedExecutable(
        command, "cmd_fallback", shim, sha256_file(shim),
        notes=("DEGRADED: the .cmd shim is launched; strict argument allowlist enforced",),
    )  # fmt: skip


def _vendor_candidates(package: str, base: str) -> list[str]:
    roots = [
        os.path.join(package, "node_modules", "@openai", name) for name in _WINDOWS_VENDOR_PACKAGES
    ] + [os.path.join(base, "node_modules", "@openai", name) for name in _WINDOWS_VENDOR_PACKAGES]
    roots.append(package)
    return [
        os.path.join(root, "vendor", triple, "bin", "codex.exe")
        for root in roots
        for triple in _WINDOWS_VENDOR_TRIPLES
    ]


def check_fallback_arguments(arguments: Sequence[str]) -> None:
    """In ``cmd_fallback`` mode cmd.exe parses the command line: allow only inert characters."""
    for argument in arguments:
        if not FALLBACK_SAFE.match(argument):
            raise ResolutionError(
                "refused", "an argument is outside the fallback allowlist (cmd metacharacters)"
            )

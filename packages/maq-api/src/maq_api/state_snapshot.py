"""A consistent, read-only snapshot of the api state directory (R5-B5).

The ``api_state`` volume (``/var/lib/techi/state``) holds what PostgreSQL does not: the kill
switch file, the engine event log ``logs/events.db`` (SQLite, hash-chained) and other files
under ``logs/``. ``pg_dump`` never sees them, so the backup takes this snapshot as well.

Rules:

* The source data is **never written**: SQLite files are opened ``mode=ro`` (the main file and
  its ``-wal`` stay byte-identical; like every SQLite reader, the connection only updates the
  read marks in the ``-shm`` shared-memory index, which holds no data) and copied with SQLite's
  online backup API (a consistent copy even while a writer is active, including pages still in
  the ``-wal``), then ``PRAGMA integrity_check`` runs on the copy. ``-wal``/``-shm``/``-journal``
  companions are not copied: their content is inside the backup copy.
* Symbolic links and special files are skipped and listed, never followed.
* The output directory must exist, be private (no group/other access on POSIX) and lie outside
  the state directory. The archive is created exclusively (an existing file is never replaced).
* Output: ``techi-state-<stamp>.tar``, its ``.sha256`` (``sha256sum -c`` format) and a JSON
  manifest with the SHA-256 of every member. Encryption happens in the backup controller
  (``deploy/bin/techi-backupctl``), never here; this module holds no key.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import stat
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SQLITE_SUFFIXES = (".db", ".sqlite", ".sqlite3")
COMPANION_SUFFIXES = ("-wal", "-shm", "-journal")
MAX_FILE_BYTES = 2 * 1024**3


class SnapshotError(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _private_dir(path: Path) -> None:
    if not path.is_dir():
        raise SnapshotError(f"output directory {path} does not exist")
    if os.name == "posix" and stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise SnapshotError(f"output directory {path} must not be accessible to group/other")


def _sqlite_copy(source: Path, target: Path) -> None:
    uri = f"{source.resolve().as_uri()}?mode=ro"
    src = sqlite3.connect(uri, uri=True)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
            result = dst.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise SnapshotError(f"integrity_check failed on the copy of {source.name}")
            dst.execute("PRAGMA journal_mode=DELETE")  # a self-contained single file
        finally:
            dst.close()
    finally:
        src.close()


def snapshot(state_dir: Path, out_dir: Path, *, now: datetime | None = None) -> dict[str, Any]:
    state_dir, out_dir = state_dir.resolve(), out_dir.resolve()
    if not state_dir.is_dir():
        raise SnapshotError(f"state directory {state_dir} does not exist")
    _private_dir(out_dir)
    if out_dir == state_dir or state_dir in out_dir.parents:
        raise SnapshotError("the output directory must be outside the state directory")
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    archive = out_dir / f"techi-state-{stamp}.tar"
    members: list[dict[str, Any]] = []
    skipped: list[str] = []
    if archive.exists():
        raise SnapshotError(f"{archive.name} already exists")
    try:
        _write_archive(state_dir, out_dir, archive, stamp, members, skipped)
    except BaseException:
        archive.unlink(missing_ok=True)  # only the partial file this call created
        raise
    os.chmod(archive, 0o600)
    digest = _sha256(archive)
    sums = out_dir / f"{archive.name}.sha256"
    with open(sums, "x", encoding="utf-8") as handle:
        handle.write(f"{digest}  {archive.name}\n")
    os.chmod(sums, 0o600)
    return {"archive": archive.name, "sha256": digest, "files": len(members),
            "databases": sum(1 for m in members if m["kind"] == "sqlite"),
            "skipped": skipped}  # fmt: skip


def _write_archive(state_dir: Path, out_dir: Path, archive: Path, stamp: str,
                   members: list[dict[str, Any]], skipped: list[str]) -> None:  # fmt: skip
    with (
        tempfile.TemporaryDirectory(dir=out_dir, prefix=".snapshot-") as work,
        open(archive, "xb") as raw,
        tarfile.open(fileobj=raw, mode="w") as tar,
    ):
        for path in sorted(state_dir.rglob("*")):
            relative = path.relative_to(state_dir).as_posix()
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                continue
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                skipped.append(f"{relative} (not a regular file)")
                continue
            if path.name.endswith(COMPANION_SUFFIXES):
                continue  # inside the SQLite backup copy
            if info.st_size > MAX_FILE_BYTES:
                raise SnapshotError(f"{relative} is larger than {MAX_FILE_BYTES} bytes")
            source = path
            kind = "file"
            if path.suffix in SQLITE_SUFFIXES:
                source = Path(work) / f"{len(members)}.sqlite"
                try:
                    _sqlite_copy(path, source)
                except sqlite3.Error as error:
                    raise SnapshotError(f"{relative}: SQLite copy failed "
                                        f"({type(error).__name__})") from error  # fmt: skip
                kind = "sqlite"
            member = tarfile.TarInfo(relative)
            member.size = source.stat().st_size
            member.mtime = int(info.st_mtime)
            member.mode = 0o600
            with open(source, "rb") as handle:
                tar.addfile(member, handle)
            members.append({"path": relative, "kind": kind, "bytes": member.size,
                            "sha256": _sha256(source)})  # fmt: skip
        manifest = {"format": "techi-state/1", "created_at": stamp, "members": members,
                    "skipped": skipped}  # fmt: skip
        data = json.dumps(manifest, indent=2, sort_keys=True).encode()
        entry = tarfile.TarInfo("MANIFEST.json")
        entry.size, entry.mode, entry.mtime = (
            len(data),
            0o600,
            int(datetime.now(UTC).timestamp()),
        )
        tar.addfile(entry, io.BytesIO(data))

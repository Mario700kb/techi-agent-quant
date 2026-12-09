"""P2-10: the evidence consistency check (READ ONLY).

The database is the index (``research_evidence``: evidence_id, bundle_sha256, bundle_bytes, storage_ref) and the
content-addressed files under the evidence store are the bytes. This module compares the two and reports:

* ``missing``         a row names a file that is not in the store;
* ``orphans``         a file in the store that no row names;
* ``size_mismatch``   the file size differs from the row's byte count;
* ``sha_mismatch``    the file's sha256 differs from the row's sha256 (or from the digest in its own name);
* ``ref_mismatch``    the row's ``storage_ref`` is not the path its sha256 implies;
* ``unsafe``          a symlink or a non-regular file where a stored file belongs.

It never writes, repairs, renames or deletes anything (no ``put``, no ``unlink``, files are opened read only without
following links) and it never extracts an archive. Temporary leftovers of an interrupted write (``.<sha>.<pid>.<hex>.tmp``)
are listed separately and are not orphans.

Scope: ``bundles`` always (``research_evidence``); ``legacy`` (``research_legacy_evidence``) and ``packages``
(``research_package_issues``, size not indexed) with ``kinds``. The importer's ``verify-store`` answers a narrower
question (every named reference readable and intact); this check adds orphans and the row/file size comparison.

Exit codes of the command: 0 consistent, 1 findings, 2 the check could not run (unusable store root, no database)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import ResearchEvidence, ResearchLegacyEvidence, ResearchPackageIssue

KINDS: Final = ("bundles", "legacy", "packages")
FORMAT: Final = "techi-evidence-check/1"
CATEGORIES: Final = (
    "missing",
    "orphans",
    "size_mismatch",
    "sha_mismatch",
    "ref_mismatch",
    "unsafe",
)
_FILE = re.compile(r"[0-9a-f]{64}\.zip")
_FAN = re.compile(r"[0-9a-f]{2}")
_TMP = re.compile(r"\.[0-9a-f]{64}\.\d+\.[0-9a-f]+\.tmp")
_CHUNK: Final = 1024 * 1024
_NOFOLLOW: Final = getattr(os, "O_NOFOLLOW", 0)


class CheckError(RuntimeError):
    """The check could not run (not an inconsistency)."""


def _ref(kind: str, digest: str) -> str:
    return f"{kind}/{digest[:2]}/{digest}.zip"


def _index(session: Session, kinds: Sequence[str]) -> dict[str, dict[str, dict[str, Any]]]:
    """kind -> digest -> {key, ref, bytes (or None when the table does not index the size)}."""
    out: dict[str, dict[str, dict[str, Any]]] = {kind: {} for kind in kinds}
    if "bundles" in kinds:
        for e in session.scalars(select(ResearchEvidence)):
            out["bundles"][e.bundle_sha256] = {
                "key": e.evidence_id,
                "ref": e.storage_ref,
                "bytes": e.bundle_bytes,
            }
    if "legacy" in kinds:
        for g in session.scalars(select(ResearchLegacyEvidence)):
            out["legacy"][g.id] = {"key": g.id, "ref": g.storage_ref, "bytes": g.archive_bytes}
    if "packages" in kinds:
        for p in session.scalars(select(ResearchPackageIssue)):
            out["packages"][p.package_sha256] = {"key": p.package_id, "ref": None, "bytes": None}
    return out


def _walk(root: Path, kind: str) -> tuple[dict[str, str], list[str], list[str]]:
    """The files of one kind: digest-in-name -> relative ref, the temporary leftovers, and the unsafe entries.

    Nothing is followed: a symlink or a non-regular entry is reported, never opened."""
    found: dict[str, str] = {}
    temporary: list[str] = []
    unsafe: list[str] = []
    base = root / kind
    try:
        base_info = base.lstat()
    except FileNotFoundError:
        return found, temporary, unsafe
    if stat.S_ISLNK(base_info.st_mode) or not stat.S_ISDIR(base_info.st_mode):
        return found, temporary, [kind]
    for fan in sorted(os.listdir(base)):
        fan_path = base / fan
        info = fan_path.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or not _FAN.fullmatch(fan):
            unsafe.append(f"{kind}/{fan}")
            continue
        for name in sorted(os.listdir(fan_path)):
            ref = f"{kind}/{fan}/{name}"
            if _TMP.fullmatch(name):
                temporary.append(ref)
                continue
            info = (fan_path / name).lstat()
            if not stat.S_ISREG(info.st_mode) or not _FILE.fullmatch(name) or name[:2] != fan:
                unsafe.append(ref)
                continue
            found[name.removesuffix(".zip")] = ref
    return found, temporary, unsafe


def _hash(path: Path) -> tuple[str, int]:
    """sha256 and size of a stored file, read only, streaming, links refused."""
    fd = os.open(path, os.O_RDONLY | _NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a regular file")
        digest = hashlib.sha256()
        size = 0
        while chunk := os.read(fd, _CHUNK):
            digest.update(chunk)
            size += len(chunk)
        return digest.hexdigest(), size
    finally:
        os.close(fd)


def check(session: Session, root: Path, *, kinds: Iterable[str] = ("bundles",)) -> dict[str, Any]:
    """Compare the evidence index with the store. Read only; the report is JSON-serialisable and deterministic."""
    selected = tuple(k for k in KINDS if k in set(kinds))
    if not selected:
        raise CheckError("no kind selected")
    if not root.is_absolute():
        raise CheckError("the evidence store must be an absolute path")
    try:
        info = root.lstat()
    except OSError as error:
        raise CheckError("the evidence store is not readable") from error
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise CheckError("the evidence store is not a real directory")
    indexed = _index(session, selected)
    findings: dict[str, list[dict[str, Any]]] = {c: [] for c in CATEGORIES}
    temporary: list[str] = []
    counts: dict[str, dict[str, int]] = {}
    for kind in selected:
        files, tmp, unsafe = _walk(root, kind)
        temporary += tmp
        findings["unsafe"] += [{"kind": kind, "ref": ref} for ref in unsafe]
        rows = indexed[kind]
        counts[kind] = {"rows": len(rows), "files": len(files)}
        for digest, row in sorted(rows.items()):
            expected = _ref(kind, digest)
            if row["ref"] is not None and row["ref"] != expected:
                findings["ref_mismatch"].append(
                    {"kind": kind, "key": row["key"], "ref": row["ref"], "expected": expected}
                )
            ref = files.get(digest)
            if ref is None:
                findings["missing"].append({"kind": kind, "key": row["key"], "ref": expected})
                continue
            try:
                actual_sha, actual_size = _hash(root / ref)
            except OSError:
                findings["unsafe"].append({"kind": kind, "ref": ref})
                continue
            if row["bytes"] is not None and actual_size != row["bytes"]:
                findings["size_mismatch"].append(
                    {
                        "kind": kind,
                        "key": row["key"],
                        "ref": ref,
                        "row_bytes": row["bytes"],
                        "file_bytes": actual_size,
                    }
                )
            if actual_sha != digest:
                findings["sha_mismatch"].append(
                    {
                        "kind": kind,
                        "key": row["key"],
                        "ref": ref,
                        "row_sha256": digest,
                        "file_sha256": actual_sha,
                    }
                )
        for digest, ref in sorted(files.items()):
            if digest not in rows:
                findings["orphans"].append({"kind": kind, "ref": ref})
    summary = {c: len(findings[c]) for c in CATEGORIES}
    return {
        "format": FORMAT,
        "checked_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "kinds": list(selected),
        "counts": counts,
        "summary": summary,
        "temporary_leftovers": sorted(temporary),
        **findings,
        "ok": not any(summary.values()),
    }


def exit_code(report: dict[str, Any]) -> int:
    return 0 if report["ok"] else 1


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--kind", action="append", choices=KINDS, dest="kinds",
        help="store kind to check (repeatable; default: bundles = research_evidence)",
    )  # fmt: skip


def run(database_url: str, store: Path, kinds: Sequence[str] | None) -> int:
    """Open the database (read only use), check, print the JSON report. 0 consistent, 1 findings, 2 cannot run."""
    from maq_api.db.session import Database

    database = Database(database_url)
    try:
        with database.session() as session:
            report = check(session, store, kinds=tuple(kinds or ("bundles",)))
    except CheckError as error:
        print(json.dumps({"format": FORMAT, "ok": False, "error": str(error)}), file=sys.stderr)
        return 2
    finally:
        database.dispose()
    print(json.dumps(report, indent=1, sort_keys=True))
    return exit_code(report)


def main(argv: list[str] | None = None) -> int:
    """``python -m maq_api.research.evidence_check --store DIR`` (host command; the daily timer runs this)."""
    parser = argparse.ArgumentParser(prog="maq_api.research.evidence_check")
    parser.add_argument("--database-url", default=os.environ.get("MAQ_IMPORTER_DATABASE_URL", ""))
    parser.add_argument(
        "--store", type=Path, required=True, help="content-addressed evidence directory"
    )
    add_arguments(parser)
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("--database-url or MAQ_IMPORTER_DATABASE_URL is required")
    return run(args.database_url, args.store, args.kinds)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

"""``maq-api db copy``: SQLite → PostgreSQL copy with validation (Phase 3.2a / M7; D-37, T-MIG-05).

Safety rules:

* **The source is never opened in place.** Its bytes (and a ``-wal`` companion if present) are
  copied to a private temporary directory, the SHA-256 of the original is recorded before and
  re-checked after, and only the working copy is opened. A non-empty WAL companion is refused
  (checkpoint it on a copy first; never on the Windows original), and so is a non-empty
  ``-journal`` (a hot rollback journal from an interrupted write).
* The working copy must pass ``PRAGMA integrity_check`` and ``PRAGMA foreign_key_check``.
* **The target must be empty** (no table other than ``alembic_version``) and different from the
  source. It is migrated to the **source's** revision (D-37), the rows are copied in FK order
  with their original primary keys, sequences are reset, and only then (optionally) upgraded
  to head. Nothing is ever deleted from or overwritten in a non-empty target.
* Validation: per-table row counts and a SHA-256 over every row (canonical, type-normalised)
  must match between the working copy and the target; the ``config_audit_events`` hash chain
  is verified on the target when present. Any mismatch fails the run (exit 1).
* ``--dry-run`` only inspects the working copy and reports what would be copied.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from alembic import command
from sqlalchemy import MetaData, Table, func, inspect, select, text
from sqlalchemy.engine import Connection, make_url

from maq_api.db.models import Base
from maq_api.db.session import Database, alembic_config

BATCH = 500


class CopyError(RuntimeError):
    pass


@dataclass
class CopyReport:
    source_sha256: str
    source_revision: str | None
    target_backend: str
    dry_run: bool
    tables: dict[str, dict[str, Any]] = field(default_factory=dict)
    checks: dict[str, Any] = field(default_factory=dict)
    ok: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "dry_run": self.dry_run, "source_sha256": self.source_sha256,
                "source_revision": self.source_revision, "target_backend": self.target_backend,
                "tables": self.tables, "checks": self.checks}  # fmt: skip


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _norm(value: Any) -> Any:
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).hex()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, dict):
        return {str(k): _norm(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_norm(v) for v in value]
    return value


def insert_table(table: Table, columns: list[str]) -> Table:
    """The model table restricted to ``columns``: model types (UtcDateTime, JSONB) without any
    Python-side default or onupdate, so nothing is invented for a column the source lacks."""
    copies = []
    for name in columns:
        column = table.c[name]._copy()
        column.default = column.onupdate = None
        copies.append(column)
    return Table(table.name, MetaData(), *copies)


def _rows(connection: Connection, table: Table, columns: list[str]) -> Iterator[dict[str, Any]]:
    cols = [table.c[name] for name in columns]
    order = list(table.primary_key.columns) or cols
    result = connection.execution_options(stream_results=True).execute(
        select(*cols).order_by(*order)
    )
    for row in result.mappings():
        yield dict(row)


def table_digest(connection: Connection, table: Table, columns: list[str]) -> tuple[int, str]:
    digest = hashlib.sha256()
    count = 0
    for row in _rows(connection, table, columns):
        count += 1
        digest.update(
            json.dumps(_norm(row), sort_keys=True, separators=(",", ":"), default=str).encode()
        )
        digest.update(b"\n")
    return count, digest.hexdigest()


class WorkingCopy:
    """A private copy of a SQLite file; the original is only ever read."""

    def __init__(self, source: Path) -> None:
        if not source.is_file():
            raise CopyError(f"source {source} is not a file")
        wal = source.with_name(source.name + "-wal")
        if wal.exists() and wal.stat().st_size > 0:
            raise CopyError(
                f"{wal.name} is not empty: checkpoint the database on a COPY first "
                "(never on the Windows original); refusing to copy a partial database"
            )
        journal = source.with_name(source.name + "-journal")
        if journal.exists() and journal.stat().st_size > 0:
            # A hot rollback journal means an interrupted write: the main file alone may be
            # inconsistent and only SQLite's recovery (a write) could repair it (review R3-5).
            raise CopyError(
                f"{journal.name} is not empty (interrupted transaction): make a consistent "
                "backup with the SQLite backup API first; refusing to copy"
            )
        self.source = source
        self.before = sha256_file(source)
        self.directory = Path(tempfile.mkdtemp(prefix="techi-db-copy-"))
        self.path = self.directory / "source.db"
        shutil.copyfile(source, self.path)
        os.chmod(self.path, 0o600)
        if sha256_file(self.path) != self.before:
            raise CopyError(
                "the working copy differs from the source (the source changed while copying)"
            )

    def integrity(self) -> dict[str, Any]:
        connection = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        try:
            integrity = [r[0] for r in connection.execute("PRAGMA integrity_check")]
            fk = connection.execute("PRAGMA foreign_key_check").fetchall()
            journal = connection.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            connection.close()
        return {
            "integrity_check": integrity,
            "foreign_key_violations": len(fk),
            "journal_mode": journal,
        }

    def verify_source_unchanged(self) -> bool:
        return sha256_file(self.source) == self.before

    def close(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)


def _source_path(url: str) -> Path:
    parsed = make_url(url)
    if (
        parsed.get_backend_name() != "sqlite"
        or not parsed.database
        or parsed.database == ":memory:"
    ):
        raise CopyError("the source must be a SQLite file URL (sqlite:///path/to/file.db)")
    return Path(parsed.database)


def _copy_tables(connection: Connection) -> list[str]:
    names = set(inspect(connection).get_table_names()) - {"alembic_version"}
    unknown = names - set(Base.metadata.tables)
    if unknown:
        raise CopyError(f"the source has tables this build does not know: {sorted(unknown)}")
    return [t.name for t in Base.metadata.sorted_tables if t.name in names]


def copy_database(source_url: str, target_url: str, *, dry_run: bool = False,
                  upgrade_target: bool = False) -> CopyReport:  # fmt: skip
    source_path = _source_path(source_url)
    if make_url(target_url).get_backend_name() == "sqlite":
        target_db = make_url(target_url).database
        if target_db and Path(target_db).resolve() == source_path.resolve():
            raise CopyError("source and target are the same database")
    work = WorkingCopy(source_path)
    try:
        source = Database(f"sqlite:///{work.path.as_posix()}")
        try:
            checks: dict[str, Any] = {"source": work.integrity()}
            if (
                checks["source"]["integrity_check"] != ["ok"]
                or checks["source"]["foreign_key_violations"]
            ):
                raise CopyError(f"the source copy fails integrity checks: {checks['source']}")
            revision = source.current_revision()
            if revision is None:
                raise CopyError("the source has no alembic revision")
            with source.engine.connect() as src:
                tables = _copy_tables(src)
                inspector = inspect(src)
                columns = {
                    name: [c["name"] for c in inspector.get_columns(name)] for name in tables
                }
                source_digests = {name: table_digest(src, Base.metadata.tables[name], columns[name])
                                  for name in tables}  # fmt: skip
            report = CopyReport(work.before, revision, make_url(target_url).get_backend_name(), dry_run,
                                checks=checks)  # fmt: skip
            for name in tables:
                count, digest = source_digests[name]
                report.tables[name] = {"source_rows": count, "source_sha256": digest}
            if dry_run:
                report.ok = work.verify_source_unchanged()
                report.checks["source_unchanged"] = report.ok
                return report
            _copy_into(source, target_url, revision, tables, columns, report)
            target = Database(target_url)
            try:
                with target.engine.connect() as dst:
                    for name in tables:
                        count, digest = table_digest(dst, Base.metadata.tables[name], columns[name])
                        entry = report.tables[name]
                        entry.update(target_rows=count, target_sha256=digest,
                                     match=(count, digest) == source_digests[name])  # fmt: skip
                report.checks["audit_chain"] = _verify_audit(target, tables)
                if upgrade_target:
                    target.upgrade()
                    report.checks["target_revision_after_upgrade"] = target.current_revision()
            finally:
                target.dispose()
        finally:
            source.dispose()
        report.checks["source_unchanged"] = work.verify_source_unchanged()
        report.ok = (
            all(t.get("match") for t in report.tables.values())
            and report.checks["source_unchanged"]
            and report.checks["audit_chain"] in ("absent", "empty", "ok")
        )
        return report
    finally:
        work.close()


#: Tables a migration seeds (0021: the ``primary`` terminal). The copy keeps the target's seed when it is exactly the
#: source's row (nothing is deleted or overwritten) and refuses when they differ.
SEEDED_TABLES = frozenset({"trading_terminals"})


def _seeded_rows(
    connection: Connection, table: Table, cols: list[str]
) -> dict[tuple[Any, ...], dict[str, Any]]:
    # a plain read: ``_rows`` switches the connection to streaming, which would break the batched inserts after it
    result = connection.execute(select(*[table.c[name] for name in cols]))
    return {
        tuple(row[c.name] for c in table.primary_key.columns): dict(row)
        for row in result.mappings()
    }


def _copy_into(source: Database, target_url: str, revision: str, tables: Iterable[str],
               columns: dict[str, list[str]], report: CopyReport) -> None:  # fmt: skip
    target = Database(target_url)
    try:
        existing = set(inspect(target.engine).get_table_names()) - {"alembic_version"}
        if existing:
            raise CopyError(
                f"the target is not empty ({len(existing)} tables); refusing to overwrite"
            )
        if target.current_revision() not in (None,):
            raise CopyError("the target already has a revision; use an empty database")
        command.upgrade(alembic_config(target.url), revision)  # the SOURCE revision (D-37)
        with source.engine.connect() as src, target.engine.begin() as dst:
            for name in tables:
                table = Base.metadata.tables[name]
                cols = columns[name]
                writer = insert_table(table, cols)
                seeded = _seeded_rows(dst, table, cols) if name in SEEDED_TABLES else {}
                batch: list[dict[str, Any]] = []
                for row in _rows(src, table, cols):
                    if seeded:
                        key = tuple(row[c.name] for c in table.primary_key.columns)
                        if key in seeded:
                            if (
                                seeded[key] != row
                            ):  # the migration's seed must be the source's row, exactly
                                raise CopyError(
                                    f"{name}: the migration seed {key} differs from the source row"
                                )
                            continue
                    batch.append(row)
                    if len(batch) >= BATCH:
                        dst.execute(writer.insert(), batch)
                        batch = []
                if batch:
                    dst.execute(writer.insert(), batch)
            if dst.dialect.name == "postgresql":
                for name in tables:
                    table = Base.metadata.tables[name]
                    for column in table.primary_key.columns:
                        if column.type.python_type is not int:
                            continue
                        highest = dst.execute(select(func.max(column))).scalar() or 0
                        # Bound parameters only; a non-serial column yields NULL (no-op).
                        dst.execute(
                            text("SELECT setval(pg_get_serial_sequence(:t, :c), :v, false)"),
                            {"t": name, "c": column.name, "v": int(highest) + 1},
                        )
        report.checks["target_revision"] = revision
    finally:
        target.dispose()


def _verify_audit(target: Database, tables: list[str]) -> str:
    if "config_audit_events" not in tables:
        return "absent"
    from maq_api.security.audit import verify_chain

    with target.session() as session:
        result = verify_chain(session)
    if result.events == 0:
        return "empty"
    return "ok" if result.ok else f"broken at id {result.first_bad_id}: {result.reason}"

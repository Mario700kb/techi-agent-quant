"""``maq-api db copy`` (Phase 3.2a / M7; D-37, T-MIG-05 tooling). Synthetic data only.

PostgreSQL targets run when ``MAQ_TEST_POSTGRES_URL`` (database name ``*_test``) is set.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import inspect, select, text

from maq_api import cli
from maq_api.db.copy import CopyError, copy_database, sha256_file
from maq_api.db.models import ConfigAuditEvent, Credential, SystemEvent
from maq_api.db.session import Database, alembic_config
from maq_api.security import audit
from maq_api.security.auth import AuthService
from maq_api.security.envelope import SecretStore
from maq_api.security.kek import load_keyring
from tests.auth_support import make_kek

POSTGRES_URL = os.environ.get("MAQ_TEST_POSTGRES_URL", "")


def reset_postgres(url: str) -> None:
    from sqlalchemy.engine import make_url

    assert (make_url(url).database or "").endswith("_test"), "refusing a non-test database"
    db = Database(url)
    with db.engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    db.dispose()


@pytest.fixture(params=["sqlite", "postgresql"])
def target_url(request: pytest.FixtureRequest, tmp_path: Path) -> Any:
    if request.param == "sqlite":
        yield f"sqlite:///{tmp_path / 'target.db'}"
        return
    if not POSTGRES_URL:
        pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test)")
    reset_postgres(POSTGRES_URL)
    yield POSTGRES_URL
    reset_postgres(POSTGRES_URL)


def build_source(path: Path, settings: Any, tmp_path: Path, *, revision: str = "head") -> str:
    """A synthetic dashboard database, written through the real services."""
    url = f"sqlite:///{path}"
    # Seed through today's ORM at head; an older source revision is then reached by downgrade
    # (the ORM writes every current column, so it cannot seed an old schema directly).
    command.upgrade(alembic_config(url), "head")
    db = Database(url)
    from maq_api import fixtures
    from maq_api.services.events import EventRecorder
    from maq_api.status import EventCategory, Severity

    recorder = EventRecorder(1000)
    with db.session() as session:
        fixtures.seed(session, recorder)
        recorder.record(session, EventCategory.SYSTEM, Severity.INFO, "synthetic",
                        "unicode ✓ €, quotes ' \" and a null byte-free text",
                        details={"nested": {"a": [1, 2.5, None, True]}, "emoji": "🧪"})  # fmt: skip
    if revision == "head":
        kek = make_kek(tmp_path / "kek")
        service = AuthService(kek_file=kek, session_key=b"k" * 32)
        with db.session() as session:
            operator = service.create_admin(session, "synthetic-op", "synthetic-password-0001")
            store = SecretStore(load_keyring(kek))
            sealed = store.seal(b"JBSWY3DPEHPK3PXP", kind="totp_secret", owner_type="operator",
                                owner_id=operator.id)  # fmt: skip
            session.add(Credential(**sealed.__dict__, created_by=operator.id))
            for i in range(3):
                audit.append(session, action="synthetic.event", target_type="test",
                             summary=f"event {i}", details={"i": i})  # fmt: skip
        service.close()
    db.dispose()
    if revision != "head":
        command.downgrade(alembic_config(url), revision)
    return url


def checkpoint(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    connection.execute("PRAGMA journal_mode=DELETE")
    connection.close()


class TestCopy:
    def test_copy_is_exact_and_the_source_is_untouched(self, settings: Any, tmp_path: Path,
                                                       target_url: str) -> None:  # fmt: skip
        source = tmp_path / "source.db"
        url = build_source(source, settings, tmp_path)
        checkpoint(source)
        before, mtime = sha256_file(source), source.stat().st_mtime_ns
        report = copy_database(url, target_url)
        assert report.ok, json.dumps(report.as_dict(), indent=1)
        assert all(t["match"] for t in report.tables.values())
        assert report.tables["config_audit_events"]["target_rows"] >= 4
        assert report.checks["audit_chain"] == "ok"
        assert report.checks["source_unchanged"] is True
        assert sha256_file(source) == before and source.stat().st_mtime_ns == mtime
        assert not source.with_name("source.db-wal").exists()  # never opened in place
        target = Database(target_url)
        try:
            assert target.current_revision() == "0027_account_type_ea_magic"
            with target.session() as session:  # sequences continue after the copied ids
                session.add(SystemEvent(category="system", severity="info", code="after_copy",
                                        message="new row", source="test", details={}))  # fmt: skip
                session.flush()
                row = session.scalars(select(Credential)).one()
                ring = load_keyring(next((tmp_path / "kek").iterdir()))
                with SecretStore(ring).use(rotation_sealed(row)) as value:
                    assert bytes(value) == b"JBSWY3DPEHPK3PXP"  # ciphertext survives verbatim
            with target.session() as session:
                assert audit.verify_chain(session).ok
                audit.append(session, action="synthetic.after", target_type="test", summary="x")
                assert audit.verify_chain(session).ok  # the chain continues on the target
        finally:
            target.dispose()

    def test_copy_at_the_source_revision_then_upgrade(self, settings: Any, tmp_path: Path,
                                                      target_url: str) -> None:  # fmt: skip
        source = tmp_path / "old.db"
        url = build_source(source, settings, tmp_path, revision="0003")
        checkpoint(source)
        report = copy_database(url, target_url, upgrade_target=True)
        assert report.ok and report.source_revision == "0003"
        assert report.checks["target_revision"] == "0003"
        assert report.checks["target_revision_after_upgrade"] == "0027_account_type_ea_magic"
        assert "operators" not in report.tables  # created empty by the upgrade, not copied
        target = Database(target_url)
        assert {"operators", "credentials"} <= set(inspect(target.engine).get_table_names())
        target.dispose()

    def test_dry_run_touches_no_target(self, settings: Any, tmp_path: Path) -> None:
        source = tmp_path / "source.db"
        url = build_source(source, settings, tmp_path)
        checkpoint(source)
        target = tmp_path / "never.db"
        report = copy_database(url, f"sqlite:///{target}", dry_run=True)
        assert report.ok and report.dry_run and not target.exists()
        assert report.tables["analysis_runs"]["source_rows"] > 0


def rotation_sealed(row: Credential) -> Any:
    from maq_api.security.rotation import sealed_of

    return sealed_of(row)


class TestRefusals:
    def source(self, settings: Any, tmp_path: Path) -> tuple[Path, str]:
        path = tmp_path / "source.db"
        url = build_source(path, settings, tmp_path)
        checkpoint(path)
        return path, url

    def test_non_empty_target_is_refused(self, settings: Any, tmp_path: Path) -> None:
        _, url = self.source(settings, tmp_path)
        target = f"sqlite:///{tmp_path / 'full.db'}"
        Database(target).upgrade()
        with pytest.raises(CopyError, match="not empty"):
            copy_database(url, target)

    def test_same_database_is_refused(self, settings: Any, tmp_path: Path) -> None:
        _, url = self.source(settings, tmp_path)
        with pytest.raises(CopyError, match="same database"):
            copy_database(url, url)

    def test_non_empty_wal_is_refused(self, settings: Any, tmp_path: Path) -> None:
        path, url = self.source(settings, tmp_path)
        before = sha256_file(path)
        path.with_name("source.db-wal").write_bytes(b"pending pages")
        with pytest.raises(CopyError, match="checkpoint"):
            copy_database(url, f"sqlite:///{tmp_path / 't.db'}")
        assert sha256_file(path) == before

    def test_hot_rollback_journal_is_refused(self, settings: Any, tmp_path: Path) -> None:
        """R3-5: a non-empty -journal is an interrupted write; never copy the main file alone."""
        path, url = self.source(settings, tmp_path)
        before = sha256_file(path)
        journal = path.with_name("source.db-journal")
        journal.write_bytes(b"rollback pages")
        with pytest.raises(CopyError, match="interrupted transaction"):
            copy_database(url, f"sqlite:///{tmp_path / 't.db'}", dry_run=True)
        assert sha256_file(path) == before and journal.read_bytes() == b"rollback pages"
        journal.write_bytes(b"")  # an empty journal is harmless
        assert copy_database(url, f"sqlite:///{tmp_path / 't.db'}", dry_run=True).ok

    def test_integrity_failures_are_refused(self, settings: Any, tmp_path: Path) -> None:
        path, url = self.source(settings, tmp_path)
        connection = sqlite3.connect(path)
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("INSERT INTO operator_sessions (id, operator_id, token_hash, stage, "
                           "totp_attempts, created_at, last_seen_at, expires_at, absolute_expires_at) "
                           "VALUES ('s', 'missing', 'h', 'full', 0, '2026-01-01', '2026-01-01', "
                           "'2026-01-01', '2026-01-01')")  # fmt: skip
        connection.commit()
        connection.close()
        with pytest.raises(CopyError, match="integrity"):
            copy_database(url, f"sqlite:///{tmp_path / 't.db'}")

    def test_a_tampered_audit_chain_fails_the_copy(self, settings: Any, tmp_path: Path) -> None:
        path, url = self.source(settings, tmp_path)
        connection = sqlite3.connect(path)
        connection.execute("DROP TRIGGER config_audit_events_no_update")  # owner-level tamper
        connection.execute("UPDATE config_audit_events SET summary = 'edited' WHERE id = 2")
        connection.commit()
        connection.close()
        report = copy_database(url, f"sqlite:///{tmp_path / 't.db'}")
        assert not report.ok and report.checks["audit_chain"].startswith("broken at id 2")

    def test_non_sqlite_source_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(CopyError, match="SQLite"):
            copy_database("postgresql+psycopg://u@h/db", f"sqlite:///{tmp_path / 't.db'}")


def test_cli(settings: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "source.db"
    url = build_source(source, settings, tmp_path)
    checkpoint(source)
    report = tmp_path / "report.json"
    target = f"sqlite:///{tmp_path / 'cli-target.db'}"
    assert (
        cli.main(["db", "copy", "--source", url, "--target", target, "--report", str(report)]) == 0
    )
    assert json.loads(report.read_text())["ok"] is True
    capsys.readouterr()
    assert cli.main(["db", "copy", "--source", url, "--target", target]) == 2  # not empty now
    assert "refused" in capsys.readouterr().err
    assert cli.main(["db", "copy", "--source", url]) == 2


def test_timestamps_keep_utc(settings: Any, tmp_path: Path) -> None:
    source = tmp_path / "source.db"
    url = build_source(source, settings, tmp_path)
    checkpoint(source)
    target = f"sqlite:///{tmp_path / 't.db'}"
    assert copy_database(url, target).ok
    db = Database(target)
    with db.session() as session:
        ts = session.scalars(select(ConfigAuditEvent.ts)).first()
    assert (
        ts is not None and ts.tzinfo is not None and ts.utcoffset() == datetime.now(UTC).utcoffset()
    )
    db.dispose()


class TestRehearsalFailureModes:
    """R5 T-MIG-05 preparation: how the copy fails, and what it leaves behind. Synthetic data on
    disposable databases only; the real Windows database is never opened by any test."""

    def source(self, settings: Any, tmp_path: Path) -> tuple[Path, str]:
        path = tmp_path / "source.db"
        url = build_source(path, settings, tmp_path)
        checkpoint(path)
        return path, url

    def test_a_failure_mid_copy_rolls_back_every_row(self, settings: Any, tmp_path: Path,
                                                     target_url: str,
                                                     monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
        from maq_api.db import copy as module

        path, url = self.source(settings, tmp_path)
        before = sha256_file(path)
        real = module.insert_table
        calls = {"n": 0}

        def failing(table: Any, columns: list[str]) -> Any:
            calls["n"] += 1
            if calls["n"] == 3:  # a few tables in: simulate a crash / constraint error
                raise RuntimeError("simulated failure during the copy")
            return real(table, columns)

        monkeypatch.setattr(module, "insert_table", failing)
        with pytest.raises(RuntimeError, match="simulated"):
            copy_database(url, target_url)
        target = Database(target_url)
        try:
            with target.engine.connect() as connection:
                tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
                rows = {t: connection.execute(text(f'SELECT count(*) FROM "{t}"')).scalar()  # noqa: S608
                        for t in tables}  # fmt: skip
        finally:
            target.dispose()
        from maq_api.db.copy import SEEDED_TABLES

        seeded = {name: rows.pop(name) for name in SEEDED_TABLES if name in rows}
        assert tables and set(rows.values()) == {0}, rows  # schema created, no row committed
        assert seeded == {"trading_terminals": 1}  # only the migration's own seed (0021 'primary')
        assert sha256_file(path) == before
        monkeypatch.setattr(module, "insert_table", real)
        # fail closed on retry: the half-prepared target is refused, never merged into
        with pytest.raises(CopyError, match="not empty"):
            copy_database(url, target_url)

    def test_a_source_that_changes_during_the_copy_fails_the_report(
        self, settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from maq_api.db import copy as module

        path, url = self.source(settings, tmp_path)
        real = module.table_digest
        touched = {"done": False}

        def digest_and_touch(*args: Any) -> Any:
            if not touched["done"]:
                with open(path, "ab") as handle:  # the "Windows writer" appends meanwhile
                    handle.write(b"\0" * 16)
                touched["done"] = True
            return real(*args)

        monkeypatch.setattr(module, "table_digest", digest_and_touch)
        report = copy_database(url, f"sqlite:///{tmp_path / 't.db'}")
        assert report.ok is False and report.checks["source_unchanged"] is False

    def test_unknown_tables_and_missing_revision_are_refused(self, settings: Any,
                                                             tmp_path: Path) -> None:  # fmt: skip
        path, url = self.source(settings, tmp_path)
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE stray_table (id INTEGER PRIMARY KEY)")
        connection.commit()
        connection.close()
        with pytest.raises(CopyError, match="does not know"):
            copy_database(url, f"sqlite:///{tmp_path / 'a.db'}", dry_run=True)
        bare = tmp_path / "bare.db"
        sqlite3.connect(bare).close()
        with pytest.raises(CopyError, match="no alembic revision"):
            copy_database(f"sqlite:///{bare}", f"sqlite:///{tmp_path / 'b.db'}", dry_run=True)

    def test_empty_wal_companion_is_accepted_and_kept(self, settings: Any, tmp_path: Path) -> None:
        path, url = self.source(settings, tmp_path)
        wal = path.with_name("source.db-wal")
        wal.write_bytes(b"")
        before = sha256_file(path)
        assert copy_database(url, f"sqlite:///{tmp_path / 't.db'}").ok
        assert sha256_file(path) == before and wal.exists() and wal.stat().st_size == 0

    def test_target_with_a_revision_but_no_tables_is_refused(self, settings: Any,
                                                             tmp_path: Path) -> None:  # fmt: skip
        _, url = self.source(settings, tmp_path)
        target = tmp_path / "stamped.db"
        connection = sqlite3.connect(target)
        connection.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)")
        connection.execute("INSERT INTO alembic_version VALUES ('0003')")
        connection.commit()
        connection.close()
        with pytest.raises(CopyError, match="already has a revision"):
            copy_database(url, f"sqlite:///{target}")

    def test_an_existing_report_is_refused_before_anything_is_copied(
        self, settings: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _, url = self.source(settings, tmp_path)
        report = tmp_path / "report.json"
        report.write_text("earlier evidence")
        target = tmp_path / "t.db"
        code = cli.main(["db", "copy", "--source", url, "--target", f"sqlite:///{target}",
                         "--report", str(report)])  # fmt: skip
        assert code == 2 and "never overwritten" in capsys.readouterr().err
        assert report.read_text() == "earlier evidence" and not target.exists()

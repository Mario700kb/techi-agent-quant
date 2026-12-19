"""Migrations, schema drift, persistence across restarts, retention, UTC handling."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from maq_api.db.models import Base, SystemEvent, UtcDateTime
from maq_api.db.session import Database, alembic_config
from maq_api.services.events import EventRecorder
from maq_api.status import EventCategory, Severity

EXPECTED_TABLES = {
    "agents", "analysis_runs", "agent_outputs", "fusion_decisions", "signals",
    "risk_evaluations", "paper_orders", "paper_fills", "paper_equity_points",
    "system_events", "broker_status", "market_snapshots", "dashboard_settings",
    "analysis_requests", "operators", "operator_sessions", "operator_recovery_codes",
    "credentials", "config_audit_events",
}  # fmt: skip
HEAD = "0027_account_type_ea_magic"


def sqlite_url(tmp_path: Path) -> str:
    return f"sqlite:///{tmp_path / 'test.db'}"


class TestMigrations:
    def test_upgrade_creates_every_table_at_head(self, tmp_path: Path) -> None:
        db = Database(sqlite_url(tmp_path))
        db.upgrade()
        assert db.current_revision() == db.head_revision() == HEAD
        assert set(inspect(db.engine).get_table_names()) >= EXPECTED_TABLES
        db.dispose()

    def test_upgrade_is_idempotent(self, tmp_path: Path) -> None:
        db = Database(sqlite_url(tmp_path))
        db.upgrade()
        db.upgrade()
        assert db.current_revision() == HEAD
        db.dispose()

    def test_models_and_migrations_do_not_drift(self, tmp_path: Path) -> None:
        db = Database(sqlite_url(tmp_path))
        db.upgrade()
        with db.engine.connect() as connection:
            diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
        assert diff == [], "models changed without a migration: run alembic revision"
        db.dispose()

    def test_downgrade_to_base_and_back(self, tmp_path: Path) -> None:
        url = sqlite_url(tmp_path)
        db = Database(url)
        db.upgrade()
        command.downgrade(alembic_config(url), "base")
        assert set(inspect(db.engine).get_table_names()) <= {"alembic_version"}
        db.upgrade()
        assert set(inspect(db.engine).get_table_names()) >= EXPECTED_TABLES
        db.dispose()

    def test_0001_data_survives_the_upgrade_to_head(self, tmp_path: Path) -> None:
        from sqlalchemy import text

        url = sqlite_url(tmp_path)
        command.upgrade(alembic_config(url), "0001")
        db = Database(url)
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO analysis_runs (id, source_key, source, data_origin, instrument, started_at,"
                " status, agents_ok, agents_failed, created_at) VALUES ('r1', 'cycle:a.json', "
                "'cycle_file', 'demo', 'EURUSD', '2026-11-14 09:00:00', 'completed', 3, 0, '2026-11-14 09:00:00')"
            ))  # fmt: skip
        db.upgrade()
        with db.engine.connect() as connection:
            row = connection.execute(
                text("SELECT instrument, mode, request_id FROM analysis_runs")
            ).one()
        assert tuple(row) == ("EURUSD", None, None)
        assert db.current_revision() == HEAD
        db.dispose()

    @pytest.mark.skipif(not os.environ.get("MAQ_TEST_POSTGRES_URL"),
                        reason="set MAQ_TEST_POSTGRES_URL to test migrations on PostgreSQL")  # fmt: skip
    def test_postgres_upgrade_and_drift(self) -> None:
        db = Database(os.environ["MAQ_TEST_POSTGRES_URL"])
        command.downgrade(alembic_config(db.url), "base")
        db.upgrade()
        with db.engine.connect() as connection:
            assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
        assert set(inspect(db.engine).get_table_names()) >= EXPECTED_TABLES
        db.dispose()


class TestUtc:
    def test_naive_datetimes_are_refused(self) -> None:
        with pytest.raises(ValueError, match="naive"):
            UtcDateTime().process_bind_param(datetime(2026, 1, 1), None)  # type: ignore[arg-type]

    def test_other_zones_are_stored_as_utc(self, tmp_path: Path) -> None:
        db = Database(sqlite_url(tmp_path))
        db.upgrade()
        plus_two = datetime(2026, 11, 14, 12, tzinfo=timezone(timedelta(hours=2)))
        recorder = EventRecorder(1000)
        with db.session() as session:
            recorder.record(session, EventCategory.SYSTEM, Severity.INFO, "x", "y", ts=plus_two)
        with db.session() as session:
            event = session.scalars(select(SystemEvent)).one()
        assert event.ts == datetime(2026, 11, 14, 10, tzinfo=UTC)
        assert event.ts.tzinfo is UTC
        db.dispose()


class TestRetention:
    def test_events_are_pruned_to_the_limit(self, tmp_path: Path) -> None:
        db = Database(sqlite_url(tmp_path))
        db.upgrade()
        recorder = EventRecorder(retention=150)
        with db.session() as session:
            for index in range(450):
                recorder.record(session, EventCategory.SYSTEM, Severity.INFO, "e", f"event {index}")
            session.flush()
            recorder.prune(session)
        with db.session() as session:
            rows = list(session.scalars(select(SystemEvent).order_by(SystemEvent.id)))
        assert len(rows) == 150
        assert rows[-1].message == "event 449"  # the newest are kept
        db.dispose()


def test_data_survives_a_restart(make_client: Callable[..., TestClient], samples: Any) -> None:
    samples.write_cycle("20261114T090000Z_EURUSD.json", samples.run_loop_cycle())
    first = make_client()
    assert first.post("/api/v1/ingest").json()["cycles_ingested"] == 1
    first.put("/api/v1/settings/preferences", json={"theme": "light"})
    first.__exit__(None, None, None)

    second = make_client()
    assert second.get("/api/v1/signals").json()["total"] == 1
    assert second.get("/api/v1/settings").json()["preferences"]["theme"] == "light"
    assert second.post("/api/v1/ingest").json()["cycles_ingested"] == 0  # idempotent


def test_api_refuses_an_old_schema_without_auto_migrate(settings: Any, tmp_path: Path) -> None:
    """T-CMP-04: with MAQ_API_AUTO_MIGRATE=0 the api neither upgrades nor runs on an old schema."""
    from dataclasses import replace

    from maq_api.app import create_app

    url = sqlite_url(tmp_path)
    command.upgrade(alembic_config(url), "0003")
    app = create_app(replace(settings, database_url=url, auto_migrate=False))
    with pytest.raises(RuntimeError, match="needs 0027_account_type_ea_magic"), TestClient(app):
        pass
    untouched = Database(url)
    assert untouched.current_revision() == "0003"  # untouched
    untouched.dispose()
    command.upgrade(alembic_config(url), "head")
    with TestClient(create_app(replace(settings, database_url=url, auto_migrate=False))) as client:
        assert client.get("/api/v1/livez").json() == {"status": "ok"}  # starts once at head

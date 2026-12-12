"""Every migration round-trips on SQLite and PostgreSQL (T-DB-C01/C02, ADR-0015 §14).

For each revision, in order: upgrade to it, downgrade one step, upgrade again. At head the
models must match the migrations (the ``alembic check`` equivalent), and the FK graph must be
acyclic so that ``db copy`` has a topological insert order.

PostgreSQL runs only when ``MAQ_TEST_POSTGRES_URL`` is set. Because the test drops every table,
the URL's database name must end in ``_test`` (a guard against pointing it at real data).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url

from maq_api.db.models import Base
from maq_api.db.session import Database, alembic_config

POSTGRES_URL = os.environ.get("MAQ_TEST_POSTGRES_URL", "")


def postgres_guard(url: str) -> str:
    database = make_url(url).database or ""
    if not database.endswith("_test"):
        pytest.fail(f"refusing to reset database {database!r}: its name must end in _test")
    return url


@pytest.fixture(params=["sqlite", "postgresql"])
def db_url(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[str]:
    if request.param == "sqlite":
        yield f"sqlite:///{tmp_path / 'roundtrip.db'}"
        return
    if not POSTGRES_URL:
        pytest.skip("set MAQ_TEST_POSTGRES_URL (database name *_test) to run on PostgreSQL")
    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    yield url
    reset_postgres(url)


def reset_postgres(url: str) -> None:
    db = Database(url)
    try:
        with db.engine.begin() as connection:
            connection.execute(text("DROP SCHEMA public CASCADE"))
            connection.execute(text("CREATE SCHEMA public"))
    finally:
        db.dispose()


def revisions_in_order(url: str) -> list[str]:
    script = ScriptDirectory.from_config(alembic_config(url))
    return [rev.revision for rev in reversed(list(script.walk_revisions("base", "heads")))]


def test_single_head_and_linear_history(tmp_path: Path) -> None:
    script = ScriptDirectory.from_config(alembic_config(f"sqlite:///{tmp_path / 'x.db'}"))
    assert len(script.get_heads()) == 1
    for rev in script.walk_revisions():
        assert not rev.is_merge_point, f"{rev.revision} is a merge revision"


def test_every_revision_round_trips(db_url: str) -> None:
    config = alembic_config(db_url)
    previous = "base"
    for revision in revisions_in_order(db_url):
        command.upgrade(config, revision)
        command.downgrade(config, previous)
        command.upgrade(config, revision)
        previous = revision
    db = Database(db_url)
    try:
        assert db.current_revision() == db.head_revision()
        with db.engine.connect() as connection:
            diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
        assert diff == [], f"models and migrations drift: {diff}"
    finally:
        db.dispose()


def test_downgrade_to_base_leaves_no_table(db_url: str) -> None:
    config = alembic_config(db_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    db = Database(db_url)
    try:
        assert set(inspect(db.engine).get_table_names()) <= {"alembic_version"}
    finally:
        db.dispose()


def test_foreign_key_graph_is_acyclic() -> None:
    """``db copy`` inserts in dependency order; a cycle would need deferred constraints."""
    graph = {
        table.name: {fk.column.table.name for fk in table.foreign_keys} - {table.name}
        for table in Base.metadata.sorted_tables
    }
    seen: set[str] = set()
    for table in Base.metadata.sorted_tables:  # sorted_tables warns on cycles; check explicitly
        assert graph[table.name] <= seen, f"{table.name} references a later table"
        seen.add(table.name)


def test_audit_table_is_append_only_in_the_database(db_url: str) -> None:
    """0004a (A-1): raw UPDATE/DELETE (and TRUNCATE on PostgreSQL) are refused by triggers;
    downgrading 0004a removes exactly those triggers."""
    from sqlalchemy.exc import DatabaseError

    config = alembic_config(db_url)
    command.upgrade(config, "head")
    db = Database(db_url)
    insert = text(
        "INSERT INTO config_audit_events (ts, action, severity, target_type, summary, details,"
        " prev_hash, hash) VALUES (CURRENT_TIMESTAMP, 'a', 'info', 'host', 's', '{}',"
        " :prev, :hash)"
    )
    try:
        with db.engine.begin() as connection:
            connection.execute(insert, {"prev": "0" * 64, "hash": "1" * 64})
        refused = [
            "UPDATE config_audit_events SET summary = 'x'",
            "DELETE FROM config_audit_events",
        ]
        if db.engine.dialect.name == "postgresql":
            refused.append("TRUNCATE config_audit_events")
        for statement in refused:
            with pytest.raises(DatabaseError, match="append-only"), db.engine.begin() as connection:
                connection.execute(text(statement))
        with db.engine.begin() as connection:  # inserts stay allowed
            connection.execute(insert, {"prev": "1" * 64, "hash": "2" * 64})
        command.downgrade(config, "0004")
        with db.engine.begin() as connection:
            connection.execute(text("DELETE FROM config_audit_events"))
    finally:
        db.dispose()


def test_strategy_factory_tables_are_append_only_in_the_database(db_url: str) -> None:
    """0010 (SF-1): raw UPDATE/DELETE (and TRUNCATE on PostgreSQL) on the five research tables
    are refused by triggers; downgrading 0010 removes the tables and the triggers."""
    from sqlalchemy.exc import DatabaseError

    config = alembic_config(db_url)
    command.upgrade(config, "head")
    db = Database(db_url)
    try:
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO factory_strategy_versions (id, strategy_id, version_label, status,"
                " engine, instrument, timeframe, spec, registered_at) VALUES (:id, 'SF-T', '0.1',"
                " 'RESEARCH', 'agent_quant_mt5', 'XAUUSD', 'M5', '{}', CURRENT_TIMESTAMP)"),
                {"id": "a" * 64})  # fmt: skip
            connection.execute(text(
                "INSERT INTO factory_trials (strategy_version_id, kind, settings, verdict,"
                " created_at, row_hash) VALUES (:id, 'k', '{}', 'FAIL', CURRENT_TIMESTAMP, :h)"),
                {"id": "a" * 64, "h": "b" * 64})  # fmt: skip
            connection.execute(text(
                "INSERT INTO factory_cost_profiles (id, instrument, source, window_start, window_end,"
                " samples, profile, created_at) VALUES (:id, 'XAUUSD', 'mt5-gateway',"
                " CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 1, '{}', CURRENT_TIMESTAMP)"), {"id": "c" * 64})  # fmt: skip
        refused = ["UPDATE factory_strategy_versions SET status = 'APPROVED_PAPER'",
                   "DELETE FROM factory_strategy_versions", "UPDATE factory_trials SET verdict = 'PASS'",
                   "DELETE FROM factory_trials", "DELETE FROM factory_cost_profiles"]  # fmt: skip
        if db.engine.dialect.name == "postgresql":
            refused.append("TRUNCATE factory_trials")
        for statement in refused:
            with pytest.raises(DatabaseError, match="append-only"), db.engine.begin() as connection:
                connection.execute(text(statement))
    finally:
        db.engine.dispose()
    command.downgrade(config, "0009")
    db = Database(db_url)
    try:
        from sqlalchemy import inspect

        assert not {t for t in inspect(db.engine).get_table_names() if t.startswith("factory_")}
    finally:
        db.engine.dispose()


def _schema(db: Database, skip_prefix: str = "factory_") -> dict[str, Any]:
    """Columns, indexes, unique and foreign keys, check constraints of every table but the new ones."""
    from sqlalchemy import inspect

    insp = inspect(db.engine)
    out: dict[str, Any] = {}
    for table in sorted(t for t in insp.get_table_names() if not t.startswith(skip_prefix)):
        out[table] = {
            "columns": [(c["name"], str(c["type"]), c["nullable"]) for c in insp.get_columns(table)],
            "indexes": sorted((i["name"], tuple(i["column_names"])) for i in insp.get_indexes(table)),
            "unique": sorted((u["name"], tuple(u["column_names"])) for u in insp.get_unique_constraints(table)),
            "fks": sorted((f["name"] or "", f["referred_table"], tuple(f["constrained_columns"]))
                          for f in insp.get_foreign_keys(table)),
            "checks": sorted((c["name"] or "", c["sqltext"]) for c in insp.get_check_constraints(table)),
            "pk": tuple(insp.get_pk_constraint(table)["constrained_columns"]),
        }  # fmt: skip
    return out


def _triggers(db: Database) -> list[str]:
    with db.engine.connect() as connection:
        if db.engine.dialect.name == "postgresql":
            rows = connection.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"))
        else:
            rows = connection.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))
        return sorted(r[0] for r in rows if not r[0].startswith("factory_"))


def test_0010_changes_no_existing_table_and_its_rollback_keeps_existing_data(db_url: str) -> None:
    """SF-1 deploy gate (2026-11-23): 0009 -> 0010 adds five tables and changes nothing else;
    0010 -> 0009 drops exactly those tables (their records are lost, as documented) and keeps
    every existing table, trigger and row."""
    config = alembic_config(db_url)
    command.upgrade(config, "0009")
    db = Database(db_url)
    try:
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO dashboard_settings (key, value, updated_at) VALUES ('sf1-probe', '{}', CURRENT_TIMESTAMP)"))  # fmt: skip
        before, triggers_before = _schema(db), _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0010")
    db = Database(db_url)
    try:
        assert _schema(db) == before and _triggers(db) == triggers_before
        from sqlalchemy import inspect

        assert sorted(t for t in inspect(db.engine).get_table_names() if t.startswith("factory_")) == [
            "factory_approvals", "factory_cost_profiles", "factory_datasets",
            "factory_strategy_versions", "factory_trials"]  # fmt: skip
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO factory_strategy_versions (id, strategy_id, version_label, status, engine,"
                " instrument, timeframe, spec, registered_at) VALUES (:id, 'SF-T', '0.1', 'RESEARCH',"
                " 'agent_quant_mt5', 'XAUUSD', 'M5', '{}', CURRENT_TIMESTAMP)"), {"id": "d" * 64})  # fmt: skip
    finally:
        db.engine.dispose()
    command.downgrade(config, "0009")
    db = Database(db_url)
    try:
        from sqlalchemy import inspect

        assert not [t for t in inspect(db.engine).get_table_names() if t.startswith("factory_")]
        assert _schema(db) == before and _triggers(db) == triggers_before
        with db.engine.connect() as connection:
            kept = connection.execute(
                text("SELECT count(*) FROM dashboard_settings WHERE key = 'sf1-probe'")
            ).scalar()
        assert kept == 1  # existing data survives the rollback
    finally:
        db.engine.dispose()


def test_0011_adds_four_append_only_campaign_tables_and_changes_nothing_else(db_url: str) -> None:
    """0011 (Phase B): the campaign tables are append-only (UPDATE/DELETE, and TRUNCATE on
    PostgreSQL, refused); no existing table or trigger changes; the rollback drops only them and
    keeps the 0010 research records."""
    from sqlalchemy import inspect
    from sqlalchemy.exc import DatabaseError

    config = alembic_config(db_url)
    command.upgrade(config, "0010")
    db = Database(db_url)
    try:
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO factory_strategy_versions (id, strategy_id, version_label, status,"
                " engine, instrument, timeframe, spec, registered_at) VALUES (:id, 'SF-T', '0.1',"
                " 'RESEARCH', 'agent_quant_mt5', 'XAUUSD', 'M5', '{}', CURRENT_TIMESTAMP)"), {"id": "d" * 64})  # fmt: skip
            connection.execute(text(
                "INSERT INTO factory_datasets (id, instrument, timeframe, source, first_bar, last_bar,"
                " rows, registered_at) VALUES (:id, 'XAUUSD', 'M5', 'test', CURRENT_TIMESTAMP,"
                " CURRENT_TIMESTAMP, 1, CURRENT_TIMESTAMP)"), {"id": "e" * 64})  # fmt: skip
        before = _schema(db, skip_prefix="factory_c")
        triggers_before = _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0011")
    db = Database(db_url)
    tables = ("factory_campaigns", "factory_generation_runs", "factory_candidates",
              "factory_candidate_events")  # fmt: skip
    try:
        names = set(inspect(db.engine).get_table_names())
        assert set(tables) <= names
        after = _schema(db, skip_prefix="factory_c")
        assert {k: v for k, v in after.items() if k != "factory_generation_runs"} == before
        assert set(triggers_before) <= set(_triggers(db))
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO factory_campaigns (name, program, template_version_id, dataset_id,"
                " server, preregistration, preregistration_sha256, created_at) VALUES ('c1', 'P',"
                " :v, :d, 'Test-Demo', '{}', :s, CURRENT_TIMESTAMP)"), {"v": "d" * 64, "d": "e" * 64, "s": "f" * 64})  # fmt: skip
            connection.execute(text(
                "INSERT INTO factory_candidate_events (campaign_id, event, details, created_at)"
                " VALUES (1, 'frozen', '{}', CURRENT_TIMESTAMP)"))  # fmt: skip
        refused = ["UPDATE factory_campaigns SET name = 'x'", "DELETE FROM factory_campaigns",
                   "UPDATE factory_candidate_events SET event = 'x'",
                   "DELETE FROM factory_candidate_events"]  # fmt: skip
        if db.engine.dialect.name == "postgresql":
            refused += [f"TRUNCATE {t} CASCADE" for t in tables]
        for statement in refused:
            with pytest.raises(DatabaseError, match="append-only"), db.engine.begin() as connection:
                connection.execute(text(statement))
    finally:
        db.engine.dispose()
    command.downgrade(config, "0010")
    db = Database(db_url)
    try:
        names = set(inspect(db.engine).get_table_names())
        assert not set(tables) & names
        with db.engine.connect() as connection:
            kept = connection.execute(
                text("SELECT count(*) FROM factory_strategy_versions")
            ).scalar()
        assert kept == 1  # the 0010 research records survive the rollback
        assert _triggers(db) == triggers_before
    finally:
        db.engine.dispose()


def test_0012_adds_the_append_only_router_table_and_changes_nothing_else(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0012 (P4 Strategy Router): ``strategy_assignments`` is append-only (UPDATE/DELETE, and
    TRUNCATE on PostgreSQL, refused); no existing table or trigger changes; the rollback drops only
    it and keeps the factory records."""
    from sqlalchemy.exc import DatabaseError, IntegrityError

    config = alembic_config(db_url)
    command.upgrade(config, "0011")
    db = Database(db_url)
    try:
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO factory_strategy_versions (id, strategy_id, version_label, status,"
                " engine, instrument, timeframe, spec, registered_at) VALUES (:id, 'SF-T', '0.1',"
                " 'RESEARCH', 'agent_quant_mt5', 'XAUUSD', 'M5', '{}', CURRENT_TIMESTAMP)"), {"id": "d" * 64})  # fmt: skip
        before = _schema(db, skip_prefix="strategy_")
        triggers_before = _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0012")
    db = Database(db_url)
    try:
        assert "strategy_assignments" in set(inspect(db.engine).get_table_names())
        assert _schema(db, skip_prefix="strategy_") == before
        assert set(triggers_before) <= set(_triggers(db))
        insert = text(
            "INSERT INTO strategy_assignments (strategy_version_id, mode, reason, created_at,"
            " details) VALUES (:v, :m, 'test', CURRENT_TIMESTAMP, '{}')"
        )
        with db.engine.begin() as connection:
            connection.execute(insert, {"v": "d" * 64, "m": "disabled"})
            gateway = connection.execute(
                text("SELECT gateway_id FROM strategy_assignments")
            ).scalar()
        assert gateway == "primary"  # the server default
        with pytest.raises(IntegrityError), db.engine.begin() as connection:
            connection.execute(insert, {"v": "d" * 64, "m": "live"})  # not a router mode
        refused = ["UPDATE strategy_assignments SET mode = 'demo_auto'",
                   "DELETE FROM strategy_assignments"]  # fmt: skip
        if db.engine.dialect.name == "postgresql":
            refused.append("TRUNCATE strategy_assignments")
        for statement in refused:
            with pytest.raises(DatabaseError, match="append-only"), db.engine.begin() as connection:
                connection.execute(text(statement))
    finally:
        db.engine.dispose()
    # D-1 (v03.4.6): a rollback never drops assignment records silently
    monkeypatch.delenv("MAQ_ALLOW_DROP_STRATEGY_ASSIGNMENTS", raising=False)
    with pytest.raises(ValueError, match="holds 1 record"):
        command.downgrade(config, "0011")
    monkeypatch.setenv("MAQ_ALLOW_DROP_STRATEGY_ASSIGNMENTS", "2")  # the wrong count
    with pytest.raises(ValueError, match="holds 1 record"):
        command.downgrade(config, "0011")
    db = Database(db_url)
    try:
        assert "strategy_assignments" in set(inspect(db.engine).get_table_names())
        with db.engine.connect() as connection:
            assert (
                connection.execute(text("SELECT count(*) FROM strategy_assignments")).scalar() == 1
            )
        assert db.current_revision() == "0012"
    finally:
        db.engine.dispose()
    monkeypatch.setenv("MAQ_ALLOW_DROP_STRATEGY_ASSIGNMENTS", "1")  # exported, confirmed
    command.downgrade(config, "0011")
    db = Database(db_url)
    try:
        assert "strategy_assignments" not in set(inspect(db.engine).get_table_names())
        with db.engine.connect() as connection:
            kept = connection.execute(
                text("SELECT count(*) FROM factory_strategy_versions")
            ).scalar()
        assert kept == 1  # the factory records survive the rollback
        assert _schema(db, skip_prefix="strategy_") == before
        assert _triggers(db) == triggers_before
    finally:
        db.engine.dispose()


def test_0013_adds_nullable_provenance_to_market_snapshots_and_changes_nothing_else(
    db_url: str,
) -> None:
    """0013 (v03.4.8, F-02): four NULLable provenance columns and one index on
    ``market_snapshots``; every other table, index and trigger is unchanged; legacy rows stay NULL
    (never back-filled); the factory and audit tables stay append-only; a v03.4.7-style INSERT
    (old columns only) still works on the 0013 schema (rollback compatibility); the downgrade
    removes only the new columns and index and keeps every row."""
    from sqlalchemy.exc import DatabaseError

    config = alembic_config(db_url)
    command.upgrade(config, "0012")
    legacy_insert = text(
        "INSERT INTO market_snapshots (instrument, bid, ask, quote_time, observed_at, source,"
        " data_origin) VALUES ('XAUUSD', 2000.0, 2000.3, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,"
        " 'mt5-gateway', 'demo')"
    )
    db = Database(db_url)
    try:
        with db.engine.begin() as connection:
            connection.execute(legacy_insert)  # a quote recorded before 0013
            connection.execute(text(
                "INSERT INTO factory_strategy_versions (id, strategy_id, version_label, status,"
                " engine, instrument, timeframe, spec, registered_at) VALUES (:id, 'SF-T', '0.1',"
                " 'RESEARCH', 'agent_quant_mt5', 'XAUUSD', 'M5', '{}', CURRENT_TIMESTAMP)"), {"id": "d" * 64})  # fmt: skip
        before = _schema(db, skip_prefix="market_snapshots")
        snapshots_before = _schema(db, skip_prefix="~")["market_snapshots"]
        triggers_before = _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0013")
    db = Database(db_url)
    try:
        assert _schema(db, skip_prefix="market_snapshots") == before  # no other table changed
        assert _triggers(db) == triggers_before
        after = _schema(db, skip_prefix="~")["market_snapshots"]
        added = [c for c in after["columns"] if c not in snapshots_before["columns"]]
        assert [(name, nullable) for name, _, nullable in added] == [
            ("broker_server", True), ("broker_company", True), ("account_kind", True),
            ("account_login_masked", True)]  # fmt: skip
        assert set(after["indexes"]) - set(snapshots_before["indexes"]) == {
            (
                "ix_snapshots_instrument_server_observed",
                ("instrument", "broker_server", "observed_at"),
            )
        }
        with db.engine.begin() as connection:
            legacy = connection.execute(text(
                "SELECT broker_server, broker_company, account_kind, account_login_masked"
                " FROM market_snapshots")).all()  # fmt: skip
            assert legacy == [(None, None, None, None)]  # unknown, never back-filled
            connection.execute(legacy_insert)  # the v03.4.7 code's INSERT still works
            connection.execute(text(
                "INSERT INTO market_snapshots (instrument, bid, ask, quote_time, observed_at,"
                " source, data_origin, broker_server, broker_company, account_kind,"
                " account_login_masked) VALUES ('XAUUSD', 2000.0, 2000.3, CURRENT_TIMESTAMP,"
                " CURRENT_TIMESTAMP, 'mt5-gateway', 'demo', 'Test-Demo', 'Test Ltd', 'demo',"
                " '****001')"))  # fmt: skip
            old_select = connection.execute(text(
                "SELECT instrument, bid, ask, source, data_origin FROM market_snapshots")).all()  # fmt: skip
            assert len(old_select) == 3  # the v03.4.7 columns read as before
        # (the audit chain's and every factory table's triggers at head: the tests above)
        refused = ["UPDATE factory_strategy_versions SET status = 'x'",
                   "DELETE FROM factory_strategy_versions"]  # fmt: skip
        for statement in refused:
            with pytest.raises(DatabaseError, match="append-only"), db.engine.begin() as connection:
                connection.execute(text(statement))
        assert db.current_revision() == "0013"
    finally:
        db.engine.dispose()
    command.downgrade(config, "0012")
    db = Database(db_url)
    try:
        assert _schema(db, skip_prefix="~")["market_snapshots"] == snapshots_before
        assert _schema(db, skip_prefix="market_snapshots") == before
        assert _triggers(db) == triggers_before
        with db.engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM market_snapshots")).scalar() == 3
            assert (
                connection.execute(text("SELECT count(*) FROM factory_strategy_versions")).scalar()
                == 1
            )
    finally:
        db.engine.dispose()


def test_0015_adds_append_only_lifecycle_tables_and_changes_nothing_else(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0015 (v03.5.0 strategy lifecycle): ``strategy_lifecycle_events`` and
    ``strategy_holdout_evaluations`` are append-only (UPDATE/DELETE, and TRUNCATE on PostgreSQL,
    refused); the hold-out guard is UNIQUE per version + kind; ``strategy_drafts`` rows may be deleted;
    no existing table or trigger changes; the rollback refuses while records exist unless confirmed."""
    from sqlalchemy.exc import DatabaseError, IntegrityError

    config = alembic_config(db_url)
    command.upgrade(config, "0014_ea_portfolios")  # v03.5.0 chain: 0013 -> 0014 -> 0015
    db = Database(db_url)
    try:
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO factory_strategy_versions (id, strategy_id, version_label, status,"
                " engine, instrument, timeframe, spec, registered_at) VALUES (:id, 'SF-T', '0.1',"
                " 'RESEARCH', 'agent_quant_mt5', 'XAUUSD', 'M5', '{}', CURRENT_TIMESTAMP)"), {"id": "d" * 64})  # fmt: skip
        before = _schema(db, skip_prefix="strategy_")
        triggers_before = _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0015_strategy_lifecycle")
    db = Database(db_url)
    try:
        tables = set(inspect(db.engine).get_table_names())
        assert {
            "strategy_lifecycle_events",
            "strategy_holdout_evaluations",
            "strategy_drafts",
        } <= tables
        assert _schema(db, skip_prefix="strategy_") == before
        assert set(triggers_before) <= set(_triggers(db))
        event = text(
            "INSERT INTO strategy_lifecycle_events (strategy_version_id, action, from_state, to_state,"
            " reason, details, created_at, prev_hash, row_hash) VALUES (:v, 'archive', 'registered', :to,"
            " 'test', '{}', CURRENT_TIMESTAMP, NULL, :h)"
        )
        claim = text(
            "INSERT INTO strategy_holdout_evaluations (strategy_version_id, kind, synthetic, details,"
            " created_at) VALUES (:v, 'claimed', :s, '{}', CURRENT_TIMESTAMP)"
        )
        with db.engine.begin() as connection:
            connection.execute(event, {"v": "d" * 64, "to": "archived", "h": "a" * 64})
            connection.execute(claim, {"v": "d" * 64, "s": True})
            connection.execute(text(
                "INSERT INTO strategy_drafts (id, strategy_id, version_label, spec, spec_sha256, note,"
                " created_at) VALUES ('f0f0', 'SF-T', '0.2', '{}', :sha, '', CURRENT_TIMESTAMP)"), {"sha": "c" * 64})  # fmt: skip
        with pytest.raises(IntegrityError), db.engine.begin() as connection:
            connection.execute(event, {"v": "d" * 64, "to": "live", "h": "b" * 64})  # not a state
        with pytest.raises(IntegrityError), db.engine.begin() as connection:
            connection.execute(claim, {"v": "d" * 64, "s": False})  # the once-only guard
        refused = [f"{verb} {t}" for t in ("strategy_lifecycle_events", "strategy_holdout_evaluations")
                   for verb in ("DELETE FROM",)]  # fmt: skip
        refused += ["UPDATE strategy_lifecycle_events SET reason = 'rewritten'",
                    "UPDATE strategy_holdout_evaluations SET outcome = 'validated'"]  # fmt: skip
        if db.engine.dialect.name == "postgresql":
            refused += [
                "TRUNCATE strategy_lifecycle_events",
                "TRUNCATE strategy_holdout_evaluations",
            ]
        for statement in refused:
            with pytest.raises(DatabaseError, match="append-only"), db.engine.begin() as connection:
                connection.execute(text(statement))
        with db.engine.begin() as connection:  # a draft is not a registered record: deletable
            connection.execute(text("DELETE FROM strategy_drafts WHERE id = 'f0f0'"))
    finally:
        db.engine.dispose()
    monkeypatch.delenv("MAQ_ALLOW_DROP_STRATEGY_LIFECYCLE", raising=False)
    with pytest.raises(ValueError, match="holds 1 and"):
        command.downgrade(config, "0014_ea_portfolios")
    monkeypatch.setenv("MAQ_ALLOW_DROP_STRATEGY_LIFECYCLE", "1+1")
    command.downgrade(config, "0014_ea_portfolios")
    db = Database(db_url)
    try:
        assert not {"strategy_lifecycle_events", "strategy_drafts"} & set(
            inspect(db.engine).get_table_names()
        )
        assert _schema(db, skip_prefix="strategy_") == before
        assert _triggers(db) == triggers_before
        with db.engine.connect() as connection:
            assert (
                connection.execute(text("SELECT count(*) FROM factory_strategy_versions")).scalar()
                == 1
            )
    finally:
        db.engine.dispose()


def test_0017_adds_the_scheduler_tables_and_changes_nothing_else(db_url: str) -> None:
    """0017_scheduler_context (v03.5.0): two new tables on top of 0016 (v03.5.0 chain); every
    existing table, index and trigger unchanged; the downgrade drops exactly the two tables and keeps every row."""
    config = alembic_config(db_url)
    command.upgrade(config, "0016_ai_model_registry")  # v03.5.0 chain
    db = Database(db_url)
    new = {"ai_market_contexts", "scheduler_scan_events"}
    try:
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO dashboard_settings (key, value, updated_at) VALUES ('sc-probe', '{}',"
                " CURRENT_TIMESTAMP)"))  # fmt: skip
        before, triggers_before = _schema(db, skip_prefix="~"), _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0017_scheduler_context")
    db = Database(db_url)
    try:
        after = _schema(db, skip_prefix="~")
        assert set(after) - set(before) == new
        assert {k: v for k, v in after.items() if k not in new} == before
        assert _triggers(db) == triggers_before
        assert ("ix_ai_contexts_symbol_created", ("symbol", "created_at")) in after[
            "ai_market_contexts"
        ]["indexes"]
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO scheduler_scan_events (dedup_key, symbol, kind, at, mode, created_at)"
                " VALUES ('k1', 'XAUUSD', 'candle_closed', CURRENT_TIMESTAMP, 'EVENT_DRIVEN',"
                " CURRENT_TIMESTAMP)"))  # fmt: skip
        with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - unique key
            connection.execute(text(
                "INSERT INTO scheduler_scan_events (dedup_key, symbol, kind, at, mode, created_at)"
                " VALUES ('k1', 'XAUUSD', 'candle_closed', CURRENT_TIMESTAMP, 'EVENT_DRIVEN',"
                " CURRENT_TIMESTAMP)"))  # fmt: skip
        with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - state check
            connection.execute(text(
                "INSERT INTO ai_market_contexts (id, symbol, request_id, state, body, analysed_at,"
                " expires_at, created_at) VALUES ('c1', 'XAUUSD', 'r1', 'MAYBE', '{}',"
                " CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"))  # fmt: skip
    finally:
        db.engine.dispose()
    command.downgrade(config, "0016_ai_model_registry")
    db = Database(db_url)
    try:
        assert _schema(db, skip_prefix="~") == before
        with db.engine.connect() as connection:
            assert connection.execute(text(
                "SELECT count(*) FROM dashboard_settings WHERE key = 'sc-probe'")).scalar_one() == 1  # fmt: skip
    finally:
        db.engine.dispose()


def test_0017a_adds_the_passkey_table_with_its_guard_and_changes_nothing_else(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0017a_operator_passkeys (OD-36 A): one new table on the production head 0017; nothing else
    changes; the guard refuses DELETE, a change of identity/key columns and un-revoking, and allows the
    mutable columns; the downgrade refuses while passkeys exist unless the count is confirmed."""
    config = alembic_config(db_url)
    command.upgrade(config, "0017_scheduler_context")
    db = Database(db_url)
    try:
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO operators (id, username, password_hash, role, failed_logins, lockouts,"
                " password_changed_at, created_at, updated_at) VALUES ('op1', 'op', 'x', 'admin', 0, 0,"
                " CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"))  # fmt: skip
        before, triggers_before = _schema(db, skip_prefix="~"), _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0017a_operator_passkeys")
    db = Database(db_url)
    insert = text(
        "INSERT INTO operator_passkeys (id, operator_id, credential_id, public_key, alg, sign_count,"
        " backup_eligible, backed_up, label, created_at) VALUES (:id, 'op1', :cid, :pk, -7, 0, true,"
        " true, 'Phone', CURRENT_TIMESTAMP)"
    )
    try:
        after = _schema(db, skip_prefix="~")
        assert set(after) - set(before) == {"operator_passkeys"}
        assert {k: v for k, v in after.items() if k != "operator_passkeys"} == before
        assert set(triggers_before) <= set(_triggers(db))
        with db.engine.begin() as connection:
            connection.execute(insert, {"id": "p1", "cid": b"cred-1", "pk": b"key-1"})
            connection.execute(text(
                "UPDATE operator_passkeys SET label = 'Laptop', sign_count = 3, backed_up = false,"
                " last_used_at = CURRENT_TIMESTAMP WHERE id = 'p1'"))  # fmt: skip
        with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - unique id
            connection.execute(insert, {"id": "p2", "cid": b"cred-1", "pk": b"key-2"})
        with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - algorithm
            connection.execute(text(
                "INSERT INTO operator_passkeys (id, operator_id, credential_id, public_key, alg,"
                " sign_count, backup_eligible, backed_up, label, created_at) VALUES ('p3', 'op1', :c,"
                " :k, -65535, 0, false, false, 'x', CURRENT_TIMESTAMP)"), {"c": b"c3", "k": b"k3"})  # fmt: skip
        for statement in (
            "UPDATE operator_passkeys SET public_key = :b WHERE id = 'p1'",
            "UPDATE operator_passkeys SET credential_id = :b WHERE id = 'p1'",
            "UPDATE operator_passkeys SET operator_id = 'op2' WHERE id = 'p1' AND :b IS NOT NULL",
            "DELETE FROM operator_passkeys WHERE id = 'p1' AND :b IS NOT NULL",
        ):
            with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - guard
                connection.execute(text(statement), {"b": b"other"})
        with db.engine.begin() as connection:
            connection.execute(text(
                "UPDATE operator_passkeys SET revoked_at = CURRENT_TIMESTAMP WHERE id = 'p1'"))  # fmt: skip
        with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - final
            connection.execute(
                text("UPDATE operator_passkeys SET revoked_at = NULL WHERE id = 'p1'")
            )
    finally:
        db.engine.dispose()
    with pytest.raises(ValueError, match="MAQ_ALLOW_DROP_OPERATOR_PASSKEYS=1"):
        command.downgrade(config, "0017_scheduler_context")
    monkeypatch.setenv("MAQ_ALLOW_DROP_OPERATOR_PASSKEYS", "1")
    command.downgrade(config, "0017_scheduler_context")
    db = Database(db_url)
    try:
        assert _schema(db, skip_prefix="~") == before
        assert _triggers(db) == triggers_before
    finally:
        db.engine.dispose()


def test_0018_adds_append_only_promotion_tables_and_changes_nothing_else(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0018_strategy_promotion (v03.5.1): the sealed hold-out descriptors and the two-step approvals are
    append-only (UPDATE/DELETE, and TRUNCATE on PostgreSQL, refused); one decision per request (UNIQUE);
    only the two promotion transitions and approved/rejected exist; no existing table or trigger changes;
    the rollback refuses while records exist unless the exact counts are confirmed."""
    from sqlalchemy.exc import DatabaseError, IntegrityError

    config = alembic_config(db_url)
    command.upgrade(config, "0017a_operator_passkeys")  # 0018 is chained after 0017a
    db = Database(db_url)
    new = {"strategy_holdout_datasets", "strategy_approval_requests", "strategy_approval_decisions"}
    try:
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO factory_strategy_versions (id, strategy_id, version_label, status,"
                " engine, instrument, timeframe, spec, registered_at) VALUES (:id, 'SF-T', '0.1',"
                " 'RESEARCH', 'agent_quant_mt5', 'XAUUSD', 'M5', '{}', CURRENT_TIMESTAMP)"), {"id": "d" * 64})  # fmt: skip
        before, triggers_before = _schema(db, skip_prefix="~"), _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0018_strategy_promotion")
    db = Database(db_url)
    request = text(
        "INSERT INTO strategy_approval_requests (strategy_version_id, action, from_state, to_state, evidence,"
        " evidence_sha256, reason, policy, created_at) VALUES (:v, :a, 'holdout_validated',"
        " 'qualified_paper_eligible', '{}', :s, 'test', '{}', CURRENT_TIMESTAMP)"
    )
    decision = text(
        "INSERT INTO strategy_approval_decisions (request_id, strategy_version_id, decision, evidence_sha256,"
        " reason, self_approval, policy, created_at) VALUES (:r, :v, :d, :s, 'test', :own, '{}', CURRENT_TIMESTAMP)"
    )
    dataset = text(
        "INSERT INTO strategy_holdout_datasets (id, format, instrument, timeframe, server, window_start,"
        " window_end, data_sha256, data_bytes, rows, synthetic, descriptor, created_at) VALUES (:id,"
        " 'techi-holdout-dataset/1', 'XAUUSD', 'M5', 'Test-Demo', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, :sha,"
        " 10, 1, :syn, '{}', CURRENT_TIMESTAMP)"
    )
    try:
        after = _schema(db, skip_prefix="~")
        assert set(after) - set(before) == new
        assert {k: v for k, v in after.items() if k not in new} == before
        assert set(triggers_before) <= set(_triggers(db))
        with db.engine.begin() as connection:
            connection.execute(request, {"v": "d" * 64, "a": "mark_paper_eligible", "s": "a" * 64})
            rid = connection.execute(
                text("SELECT max(id) FROM strategy_approval_requests")
            ).scalar_one()
            connection.execute(
                decision, {"r": rid, "v": "d" * 64, "d": "approved", "s": "a" * 64, "own": True}
            )
            connection.execute(dataset, {"id": "e" * 64, "sha": "f" * 64, "syn": True})
        with (
            pytest.raises(IntegrityError),
            db.engine.begin() as connection,
        ):  # one decision per request
            connection.execute(
                decision, {"r": rid, "v": "d" * 64, "d": "rejected", "s": "a" * 64, "own": False}
            )
        with (
            pytest.raises(IntegrityError),
            db.engine.begin() as connection,
        ):  # never a live/real transition
            connection.execute(request, {"v": "d" * 64, "a": "mark_live_eligible", "s": "b" * 64})
        with (
            pytest.raises(IntegrityError),
            db.engine.begin() as connection,
        ):  # one descriptor per sealed file
            connection.execute(dataset, {"id": "c" * 64, "sha": "f" * 64, "syn": True})
        refused = [f"DELETE FROM {t}" for t in sorted(new)]  # noqa: S608 (constants)
        refused += ["UPDATE strategy_approval_requests SET reason = 'rewritten'",
                    "UPDATE strategy_approval_decisions SET decision = 'rejected'",
                    "UPDATE strategy_holdout_datasets SET synthetic = false"]  # fmt: skip
        if db.engine.dialect.name == "postgresql":
            # (requests is referenced by decisions: a plain TRUNCATE stops at the FK; CASCADE reaches the triggers)
            refused += [
                f"TRUNCATE {t}{' CASCADE' if t.endswith('requests') else ''}" for t in sorted(new)
            ]
        for statement in refused:
            with pytest.raises(DatabaseError, match="append-only"), db.engine.begin() as connection:
                connection.execute(text(statement))
    finally:
        db.engine.dispose()
    monkeypatch.delenv("MAQ_ALLOW_DROP_STRATEGY_PROMOTION", raising=False)
    with pytest.raises(ValueError, match="holds 1, strategy_approval_requests 1"):
        command.downgrade(config, "0017a_operator_passkeys")
    monkeypatch.setenv("MAQ_ALLOW_DROP_STRATEGY_PROMOTION", "1+1+0")
    with pytest.raises(
        ValueError, match="confirm with MAQ_ALLOW_DROP_STRATEGY_PROMOTION=1\\+1\\+1"
    ):
        command.downgrade(config, "0017a_operator_passkeys")
    monkeypatch.setenv("MAQ_ALLOW_DROP_STRATEGY_PROMOTION", "1+1+1")
    command.downgrade(config, "0017a_operator_passkeys")
    db = Database(db_url)
    try:
        assert _schema(db, skip_prefix="~") == before
        assert _triggers(db) == triggers_before
        with db.engine.connect() as connection:
            assert (
                connection.execute(text("SELECT count(*) FROM factory_strategy_versions")).scalar()
                == 1
            )
    finally:
        db.engine.dispose()


def test_0019_adds_the_research_job_queue_and_changes_nothing_else(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0019_research_jobs (IRE-2): one new table on 0018; DELETE and spec changes refused; the downgrade refuses
    while jobs exist unless the count is confirmed."""
    config = alembic_config(db_url)
    command.upgrade(config, "0018_strategy_promotion")
    db = Database(db_url)
    try:
        before, triggers_before = _schema(db, skip_prefix="~"), _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0019_research_jobs")
    db = Database(db_url)
    try:
        after = _schema(db, skip_prefix="~")
        assert set(after) - set(before) == {"research_jobs"}
        assert {k: v for k, v in after.items() if k != "research_jobs"} == before
        assert set(triggers_before) <= set(_triggers(db))
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO research_jobs (id, kind, spec, spec_sha256, state, attempts, created_at) VALUES"
                " ('j1', 'backtest', '{}', :sha, 'queued', 0, CURRENT_TIMESTAMP)"), {"sha": "a" * 64})  # fmt: skip
            connection.execute(
                text("UPDATE research_jobs SET state = 'leased', attempts = 1 WHERE id = 'j1'")
            )
        for statement in (
            "DELETE FROM research_jobs",
            "UPDATE research_jobs SET kind = 'ea_build'",
        ):
            with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - guard
                connection.execute(text(statement))
        with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - unknown state
            connection.execute(text("UPDATE research_jobs SET state = 'running' WHERE id = 'j1'"))
    finally:
        db.engine.dispose()
    with pytest.raises(ValueError, match="MAQ_ALLOW_DROP_RESEARCH_JOBS=1"):
        command.downgrade(config, "0018_strategy_promotion")
    monkeypatch.setenv("MAQ_ALLOW_DROP_RESEARCH_JOBS", "1")
    command.downgrade(config, "0018_strategy_promotion")
    db = Database(db_url)
    try:
        assert _schema(db, skip_prefix="~") == before
    finally:
        db.engine.dispose()


def test_0022_adds_the_append_only_campaign_job_links_and_changes_nothing_else(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0022_campaign_jobs (P1-10): one new append-only table on 0021 (UPDATE / DELETE refused for every writer, TRUNCATE
    on PostgreSQL; a duplicate link refused by the unique constraint); nothing else changes; the downgrade refuses
    while links exist unless the count is confirmed, then restores the 0021 schema exactly."""
    config = alembic_config(db_url)
    command.upgrade(config, "0021_trading_terminals")
    db = Database(db_url)
    try:
        before, triggers_before = _schema(db, skip_prefix="~"), _triggers(db)
    finally:
        db.engine.dispose()
    command.upgrade(config, "0022_campaign_jobs")
    db = Database(db_url)
    try:
        after = _schema(db, skip_prefix="~")
        assert set(after) - set(before) == {"campaign_jobs"}
        assert {k: v for k, v in after.items() if k != "campaign_jobs"} == before
        triggers = set(_triggers(db))
        assert set(triggers_before) <= triggers
        # techi-dbroles detects append-only tables by the trigger name
        if db.engine.dialect.name == "postgresql":
            assert {"campaign_jobs_append_only", "campaign_jobs_no_truncate"} <= triggers
        assert ("ix_campaign_jobs_job", ("job_id",)) in after["campaign_jobs"]["indexes"]
        assert ("ix_campaign_jobs_campaign", ("campaign_key",)) in after["campaign_jobs"]["indexes"]
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO research_jobs (id, kind, spec, spec_sha256, state, attempts, created_at) VALUES"
                " ('j1', 'backtest', '{}', :sha, 'queued', 0, CURRENT_TIMESTAMP)"), {"sha": "a" * 64})  # fmt: skip
            for campaign in ("rc-0001", "rc-0002"):  # one job shared by two campaigns: one row each
                connection.execute(text(
                    "INSERT INTO campaign_jobs (campaign_key, job_id, role, recorded_by, created_at) VALUES"
                    " (:c, 'j1', 'development', 'backfill', CURRENT_TIMESTAMP)"), {"c": campaign})  # fmt: skip
        refused = [
            "UPDATE campaign_jobs SET role = 'robustness'",
            "DELETE FROM campaign_jobs",
            "INSERT INTO campaign_jobs (campaign_key, job_id, role, recorded_by, created_at) VALUES"
            " ('rc-0001', 'j1', 'development', 'campaign_tick', CURRENT_TIMESTAMP)",  # the same link again
            "INSERT INTO campaign_jobs (campaign_key, job_id, role, recorded_by, created_at) VALUES"
            " ('rc-0003', 'j1', 'gating', 'backfill', CURRENT_TIMESTAMP)",  # unknown role
            "INSERT INTO campaign_jobs (campaign_key, job_id, role, recorded_by, created_at) VALUES"
            " ('rc-0003', 'nope', 'development', 'backfill', CURRENT_TIMESTAMP)",  # no such job
        ]
        if db.engine.dialect.name == "postgresql":
            refused.append("TRUNCATE campaign_jobs")
        for statement in refused:
            with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - guard / constraint
                if db.engine.dialect.name != "postgresql":
                    connection.execute(text("PRAGMA foreign_keys = ON"))
                connection.execute(text(statement))
        with db.engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM campaign_jobs")).scalar_one() == 2
    finally:
        db.engine.dispose()
    monkeypatch.delenv("MAQ_ALLOW_DROP_CAMPAIGN_JOBS", raising=False)
    with pytest.raises(ValueError, match="MAQ_ALLOW_DROP_CAMPAIGN_JOBS=2"):
        command.downgrade(config, "0021_trading_terminals")
    monkeypatch.setenv("MAQ_ALLOW_DROP_CAMPAIGN_JOBS", "1")  # the wrong count
    with pytest.raises(ValueError, match="MAQ_ALLOW_DROP_CAMPAIGN_JOBS=2"):
        command.downgrade(config, "0021_trading_terminals")
    monkeypatch.setenv("MAQ_ALLOW_DROP_CAMPAIGN_JOBS", "2")  # exported, confirmed
    command.downgrade(config, "0021_trading_terminals")
    db = Database(db_url)
    try:
        assert _schema(db, skip_prefix="~") == before
        assert _triggers(db) == triggers_before
    finally:
        db.engine.dispose()


def test_0023_adds_the_screen_job_kind_and_the_append_only_evolution_store(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0023_evolution (SF2): research_jobs accepts kind 'screen' (its 0019 guards intact), two new append-only tables;
    the downgrade refuses with rows unless confirmed, refuses for ever once a screen job exists, then restores 0022."""
    config = alembic_config(db_url)
    command.upgrade(config, "0022_campaign_jobs")
    db = Database(db_url)
    try:
        before, triggers_before = _schema(db, skip_prefix="~"), set(_triggers(db))
    finally:
        db.engine.dispose()
    command.upgrade(config, "0023_evolution")
    db = Database(db_url)
    try:
        after = _schema(db, skip_prefix="~")
        assert set(after) - set(before) == {"evolution_members", "evolution_generations"}
        assert triggers_before <= set(_triggers(db))  # the research_jobs guards survive the SQLite rebuild
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO research_jobs (id, kind, spec, spec_sha256, state, attempts, created_at) VALUES"
                " ('j1', 'backtest', '{}', :sha, 'queued', 0, CURRENT_TIMESTAMP)"), {"sha": "a" * 64})  # fmt: skip
            connection.execute(text(
                "INSERT INTO evolution_members (campaign_key, member_key, version_id, generation, origin, niche, parents,"
                " spec, status, created_at) VALUES ('rc-0001', :k, :v, 0, 'random', 'n', '[]', '{}', 'screened',"
                " CURRENT_TIMESTAMP)"), {"k": "b" * 64, "v": "c" * 64})  # fmt: skip
            connection.execute(text(
                "INSERT INTO evolution_generations (campaign_key, generation, kind, seed, population, ledger, stats,"
                " created_at) VALUES ('rc-0001', 0, 'generation', 's', '[]', '{}', '{}', CURRENT_TIMESTAMP)"))  # fmt: skip
        refused = [
            "UPDATE evolution_members SET status = 'error'",
            "DELETE FROM evolution_members",
            "UPDATE evolution_generations SET seed = 'x'",
            "DELETE FROM evolution_generations",
            "UPDATE research_jobs SET kind = 'screen'",  # 0019 guard: the identity never changes
            "DELETE FROM research_jobs",
            "INSERT INTO research_jobs (id, kind, spec, spec_sha256, state, attempts, created_at) VALUES"
            " ('j9', 'mystery', '{}', 'd', 'queued', 0, CURRENT_TIMESTAMP)",  # unknown kind
            "INSERT INTO evolution_members (campaign_key, member_key, version_id, generation, origin, niche, parents,"
            " spec, status, created_at) VALUES ('rc-0001', '" + "b" * 64 + "', 'v', 1, 'mutation', 'n', '[]', '{}',"
            " 'screened', CURRENT_TIMESTAMP)",  # the same hypothesis twice in one campaign
            "INSERT INTO evolution_members (campaign_key, member_key, version_id, generation, origin, niche, parents,"
            " spec, status, created_at) VALUES ('rc-0002', 'e', 'v', 0, 'gp', 'n', '[]', '{}', 'screened',"
            " CURRENT_TIMESTAMP)",  # unknown origin
        ]
        for statement in refused:
            with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - guard / constraint
                connection.execute(text(statement))
    finally:
        db.engine.dispose()
    monkeypatch.delenv("MAQ_ALLOW_DROP_EVOLUTION", raising=False)
    with pytest.raises(ValueError, match="MAQ_ALLOW_DROP_EVOLUTION=1\\+1\\+0"):
        command.downgrade(config, "0022_campaign_jobs")
    monkeypatch.setenv("MAQ_ALLOW_DROP_EVOLUTION", "1+1+0")
    command.downgrade(config, "0022_campaign_jobs")
    db = Database(db_url)
    try:
        assert _schema(db, skip_prefix="~") == before
        assert triggers_before == set(_triggers(db))
        with pytest.raises(Exception), db.engine.begin() as connection:  # noqa: B017 - the 0022 kind constraint
            connection.execute(text(
                "INSERT INTO research_jobs (id, kind, spec, spec_sha256, state, attempts, created_at) VALUES"
                " ('j2', 'screen', '{}', :sha, 'queued', 0, CURRENT_TIMESTAMP)"), {"sha": "f" * 64})  # fmt: skip
    finally:
        db.engine.dispose()
    command.upgrade(config, "0023_evolution")
    db = Database(db_url)
    try:
        with db.engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO research_jobs (id, kind, spec, spec_sha256, state, attempts, created_at) VALUES"
                " ('j3', 'screen', '{}', :sha, 'queued', 0, CURRENT_TIMESTAMP)"), {"sha": "9" * 64})  # fmt: skip
    finally:
        db.engine.dispose()
    monkeypatch.setenv("MAQ_ALLOW_DROP_EVOLUTION", "0+0+1")
    with pytest.raises(ValueError, match="never deleted"):
        command.downgrade(config, "0022_campaign_jobs")

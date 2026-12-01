"""A4-1 on PostgreSQL (MAQ_TEST_POSTGRES_URL, database name *_test): the 0018 -> 0020 chain inserts no row and
activates nothing, the evidence tables refuse UPDATE / DELETE / TRUNCATE for every writer, concurrent imports of one
bundle record it once. The 0020 no-activation check also runs on SQLite. SYNTHETIC data."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import DatabaseError

from maq_api.db.models import ResearchEvidence
from maq_api.db.session import Database, alembic_config
from maq_api.research import importer
from maq_api.research.importer import EvidenceStore, ImportRefused

from .test_factory_postgres import race
from .test_migrations_roundtrip import POSTGRES_URL, db_url, postgres_guard, reset_postgres  # noqa: F401
from .test_research_windows_package import ALLOW, collection, package, seal

NEW_TABLES = {"research_package_issues", "research_evidence", "research_evidence_trades",
              "research_legacy_evidence"}  # fmt: skip


def _rows(db: Database) -> dict[str, int]:
    names = inspect(db.engine).get_table_names()
    with db.engine.connect() as connection:
        return {
            n: connection.execute(text(f'SELECT count(*) FROM "{n}"')).scalar_one()  # noqa: S608
            for n in names  # names come from the database inspector
        }


def test_0018_to_0020_insert_no_row_and_activate_nothing(db_url: str) -> None:  # noqa: F811
    """From the production head 0017a through 0018 (Part B schema), 0019 and 0020: only new, empty tables."""
    config = alembic_config(db_url)
    command.upgrade(config, "0017a_operator_passkeys")
    db = Database(db_url)
    try:
        before = _rows(db)
    finally:
        db.dispose()
    command.upgrade(config, "0020_research_evidence")
    db = Database(db_url)
    try:
        after = _rows(db)
        assert db.current_revision() == "0020_research_evidence"
    finally:
        db.dispose()
    added = set(after) - set(before)
    assert added == NEW_TABLES | {"strategy_holdout_datasets", "strategy_approval_requests",
                                  "strategy_approval_decisions", "research_jobs"}  # fmt: skip
    assert all(
        after[t] == 0 for t in added
    )  # no promotion request, decision, dataset, job or evidence
    assert {
        t: n for t, n in after.items() if t in before
    } == before  # no existing row added or removed


pytestmark_pg = pytest.mark.skipif(
    not POSTGRES_URL, reason="set MAQ_TEST_POSTGRES_URL to run on PostgreSQL"
)


@pytest.fixture
def pg() -> Iterator[Database]:
    url = postgres_guard(POSTGRES_URL)
    reset_postgres(url)
    db = Database(url)
    db.upgrade()
    yield db
    db.dispose()
    reset_postgres(url)


@pytestmark_pg
def test_evidence_tables_refuse_changes_for_every_writer(pg: Database, tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path)
    pkg = package()
    bundle, _ = seal(collection(pkg), pkg)
    with pg.session() as s:
        importer.register_package(s, pkg, ex5_allowlist=ALLOW)
        importer.import_bundle(s, bundle, store=store, ex5_allowlist=ALLOW)
    for statement in (
        "UPDATE research_evidence SET net = 0",
        "DELETE FROM research_evidence_trades",
        "UPDATE research_package_issues SET revision = 9",
        "TRUNCATE research_evidence_trades, research_evidence",
        "TRUNCATE research_legacy_evidence",
        "UPDATE research_evidence SET promotion_eligible = true",
    ):
        with pytest.raises(DatabaseError), pg.engine.begin() as connection:
            connection.execute(text(statement))
    triggers = {r[0] for r in pg.engine.connect().execute(text(
        "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname LIKE 'research_%'"))}  # fmt: skip
    assert {f"{t}_append_only" for t in NEW_TABLES} | {
        f"{t}_no_truncate" for t in NEW_TABLES
    } <= triggers


@pytestmark_pg
def test_concurrent_imports_of_one_bundle_record_it_once(pg: Database, tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path)
    pkg = package()
    bundle, _ = seal(collection(pkg), pkg)
    with pg.session() as s:
        importer.register_package(s, pkg, ex5_allowlist=ALLOW)

    def work(_: int) -> Any:
        with pg.session() as s:
            return importer.import_bundle(s, bundle, store=store, ex5_allowlist=ALLOW).status

    out = race(4, work)
    imported = [o for o in out if o == "imported"]
    others = [o for o in out if o != "imported"]
    assert len(imported) == 1
    assert all(o == "unchanged" or (isinstance(o, ImportRefused) and o.code in {"duplicate", "reused_nonce"})
               for o in others), out  # fmt: skip
    with pg.session() as s:
        assert s.scalar(select(func.count()).select_from(ResearchEvidence)) == 1

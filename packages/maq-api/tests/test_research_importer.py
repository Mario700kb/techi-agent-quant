"""A4-1: research evidence importer, legacy archives and the read-only API (SQLite here; PostgreSQL in
test_research_importer_postgres.py). Synthetic fixtures only."""

from __future__ import annotations

import csv
import dataclasses
import io
import json
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DatabaseError, IntegrityError

from maq_api.db.models import (
    ResearchEvidence,
    ResearchEvidenceTrade,
    ResearchLegacyEvidence,
    ResearchPackageIssue,
)
from maq_api.db.session import Database
from maq_api.research import evidence, importer, spans
from maq_api.research.importer import EvidenceStore, ImportRefused

from .test_research_evidence import docker_bundle
from .test_research_windows_package import ALLOW, collection, package, seal

TABLES = (ResearchPackageIssue, ResearchEvidence, ResearchEvidenceTrade, ResearchLegacyEvidence)


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{tmp_path / 'a4.db'}")
    database.upgrade()
    yield database
    database.dispose()


@pytest.fixture
def store(tmp_path: Path) -> EvidenceStore:
    return EvidenceStore(tmp_path / "store")


def counts(db: Database) -> tuple[int, ...]:
    with db.session() as s:
        return tuple(s.scalar(select(func.count()).select_from(t)) or 0 for t in TABLES)


def native(db: Database, store: EvidenceStore) -> tuple[bytes, importer.Outcome]:
    pkg = package()
    bundle, _ = seal(collection(pkg), pkg)
    with db.session() as s:
        assert (
            importer.register_package(s, pkg, ex5_allowlist=ALLOW, actor="op").status
            == "registered"
        )
    with db.session() as s:
        outcome = importer.import_bundle(s, bundle, store=store, ex5_allowlist=ALLOW, actor="op")
    return bundle, outcome


def refused(code: str, error: pytest.ExceptionInfo[ImportRefused]) -> None:
    assert error.value.code == code, str(error.value)


# ---------------------------------------------------------------------------- native and docker evidence
def test_a_native_bundle_imports_byte_faithfully_with_separate_verdicts(
    db: Database, store: EvidenceStore
) -> None:
    bundle, outcome = native(db, store)
    assert outcome.status == "imported"
    d = outcome.details
    assert d["source"] == "mt5_native_tester" and d["engineering_verdict"] == "PASS"
    assert d["eligibility_status"] == "native_reference" and d["financial_verdict"] == "positive"
    assert d["promotion_eligible"] is False and d["learning_eligible"] is False  # synthetic data
    assert store.get(d["storage_ref"]) == bundle
    files = evidence._read_zip(bundle)
    expected = list(csv.DictReader(io.StringIO(files[evidence.TRADES].decode())))
    with db.session() as s:
        row = s.get(ResearchEvidence, outcome.key)
        assert row is not None and row.bundle_sha256 == evidence.sha256(bundle)
        assert row.package_id == "ire4-synthetic-001" and row.manifest == json.loads(
            files[evidence.MANIFEST]
        )
        trades = s.scalars(select(ResearchEvidenceTrade).order_by(ResearchEvidenceTrade.seq)).all()
        assert [{c: getattr(t, c) for c in evidence.TRADE_COLUMNS} for t in trades] == expected


def test_re_import_is_a_no_op(db: Database, store: EvidenceStore) -> None:
    bundle, first = native(db, store)
    before = counts(db)
    with db.session() as s:
        again = importer.import_bundle(s, bundle, store=store, ex5_allowlist=ALLOW)
        assert importer.register_package(s, package(), ex5_allowlist=ALLOW).status == "unchanged"
    assert again.status == "unchanged" and again.key == first.key and counts(db) == before


def test_a_repackaged_duplicate_is_refused(db: Database, store: EvidenceStore) -> None:
    bundle, _ = native(db, store)
    files = evidence._read_zip(bundle)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as archive:  # same content, other bytes
        for name in sorted(files, reverse=True):
            archive.writestr(name, files[name])
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.import_bundle(s, out.getvalue(), store=store, ex5_allowlist=ALLOW)
    assert error.value.code in {"duplicate", "reused_nonce"}


def test_native_evidence_needs_its_registered_package(db: Database, store: EvidenceStore) -> None:
    pkg = package()
    bundle, _ = seal(collection(pkg), pkg)
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.import_bundle(s, bundle, store=store, ex5_allowlist=ALLOW)
    refused("unknown_nonce", error)
    assert counts(db) == (0, 0, 0, 0)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"trades.csv": b"trade_id\n1\n"}, "tampered"),
        ({"evidence.json": b"{}"}, "invalid_manifest"),
    ],
)
def test_tampered_or_malformed_bundles_are_refused(
    db: Database, store: EvidenceStore, change: dict[str, bytes], code: str
) -> None:
    pkg = package()
    bundle, _ = seal(collection(pkg), pkg)
    with db.session() as s:
        importer.register_package(s, pkg, ex5_allowlist=ALLOW)
    files = {**evidence._read_zip(bundle), **change}
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.import_bundle(s, evidence._zip(files), store=store, ex5_allowlist=ALLOW)
    refused(code, error)


def test_an_unauthorized_ex5_is_refused(db: Database, store: EvidenceStore) -> None:
    pkg = package()
    bundle, _ = seal(collection(pkg), pkg)
    with db.session() as s:
        importer.register_package(s, pkg, ex5_allowlist=ALLOW)
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.import_bundle(s, bundle, store=store, ex5_allowlist=frozenset())
    refused("unknown_ex5", error)


def test_a_package_that_fails_its_check_is_never_registered(db: Database) -> None:
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.register_package(s, package(), ex5_allowlist=frozenset())
    refused("unknown_ex5", error)


def test_the_native_run_window_is_checked_again(db: Database) -> None:
    pkg = package()
    files = evidence._read_zip(seal(collection(pkg), pkg)[0])
    run = json.loads(files["run.json"])
    run["data"]["last_tick_utc"] = "2026-08-10T00:00:00Z"
    files["run.json"] = json.dumps(run).encode()
    with pytest.raises(ImportRefused) as error:
        importer._native_holdout(files, evidence.read_trades(files[evidence.TRADES]))
    refused("holdout_refused", error)


def test_a_docker_bundle_imports_as_a_research_trial(db: Database, store: EvidenceStore) -> None:
    bundle = docker_bundle()
    with db.session() as s:
        outcome = importer.import_bundle(s, bundle, store=store, ex5_allowlist=frozenset())
    assert outcome.details["source"] == "docker_engine"
    assert outcome.details["eligibility_status"] in {"research_trial", "not_eligible"}
    assert outcome.details["learning_eligible"] is False  # synthetic
    with db.session() as s:
        row = s.get(ResearchEvidence, outcome.key)
        assert row is not None and row.job_spec_sha256 and row.engine_image and row.nonce is None


def test_evidence_windows_in_validation_or_unclassified_time_are_refused(
    db: Database, store: EvidenceStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """H1-D1 G8: the importer refuses V and H windows and, now, windows touching unclassified (U) time (the span
    covering this synthetic bundle's window is re-classified in memory; no protected bar exists anywhere)."""
    bundle = docker_bundle()
    window = evidence.validate(bundle, issued_nonces=frozenset(), used_nonces=frozenset(),
                               ex5_allowlist=frozenset(), known_duplicates=frozenset()).dataset  # fmt: skip
    covering = spans.classify(window.window_start, window.window_end)["spans"]
    original = spans.SPANS
    for change, code in (("U", "unclassified_refused"), ("V", "v_span_refused")):
        patched = tuple(s for s in original if s.id not in covering) if change == "U" else tuple(
            dataclasses.replace(s, span_class="V") if s.id in covering else s for s in original)  # fmt: skip
        monkeypatch.setattr(spans, "SPANS", patched)
        with db.session() as s, pytest.raises(ImportRefused) as error:
            importer.import_bundle(s, bundle, store=store, ex5_allowlist=frozenset())
        refused(code, error)
    monkeypatch.undo()
    with db.session() as s:
        assert (
            importer.import_bundle(s, bundle, store=store, ex5_allowlist=frozenset()).details[
                "source"
            ]
            == "docker_engine"
        )


def test_rows_are_append_only_and_never_promotion_eligible(
    db: Database, store: EvidenceStore
) -> None:
    _, outcome = native(db, store)
    for statement in ("UPDATE research_evidence SET net = 0", "DELETE FROM research_evidence_trades",
                      "DELETE FROM research_package_issues"):  # fmt: skip
        with pytest.raises(DatabaseError), db.engine.begin() as connection:
            connection.execute(text(statement))
    with db.session() as s:
        row = s.get(ResearchEvidence, outcome.key)
        assert row is not None
        clone = {c.name: getattr(row, c.name) for c in ResearchEvidence.__table__.columns}
    clone.update(evidence_id="f" * 64, duplicate_key="f" * 64, nonce=None, bundle_sha256="f" * 64,
                 promotion_eligible=True, package_id=None, source="docker_engine",
                 job_spec_sha256="a" * 64, engine_image="sha256:" + "1" * 64, engine_sha256="b" * 64)  # fmt: skip
    with pytest.raises(IntegrityError), db.session() as s:
        s.add(ResearchEvidence(**clone))


# ---------------------------------------------------------------------------- legacy archives
def legacy_zip(**extra: bytes) -> bytes:
    trades = (b"trade,dir,entry_utc,exit_utc,native_net\n1,BUY,2026-07-01T10:00:00Z,2026-07-01T11:00:00Z,12.5\n"
              b"2,SELL,2026-07-02T10:00:00Z,2026-07-02T11:00:00Z,-20.0\n")  # fmt: skip
    files = {"S01_run\\trades.csv": trades, "S01_run\\run.json": b'{"data": {"last_tick_utc": "2026-07-31T20:00:00Z"}}',
             "S01_run\\report\\report.html": b"<html>report</html>", **extra}  # fmt: skip
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


def register(
    db: Database, store: EvidenceStore, data: bytes, label: str = "W8-S01"
) -> importer.Outcome:
    with db.session() as s:
        return importer.register_legacy(s, data, label=label, original_name="TECHI-S01.zip", note="W8 S01 July",
                                        store=store, strategy_id="TX-XAU-M1-S01-MOM")  # fmt: skip


def test_a_legacy_archive_is_kept_unchanged_and_never_eligible(
    db: Database, store: EvidenceStore
) -> None:
    data = legacy_zip()
    outcome = register(db, store, data)
    assert (
        outcome.status == "registered" and outcome.details["classification"] == "LEGACY_UNVERIFIED"
    )
    assert store.get(outcome.details["storage_ref"]) == data
    with db.session() as s:
        row = s.get(ResearchLegacyEvidence, evidence.sha256(data))
        assert row is not None and not row.learning_eligible and not row.promotion_eligible
        assert {e["name"] for e in row.entries} >= {"S01_run\\trades.csv", "S01_run\\run.json"}
        assert row.summary["trades_rows"] == 2 and row.summary["native_net_sum"] == -7.5
        assert (
            s.scalar(select(func.count()).select_from(ResearchEvidence)) == 0
        )  # apart from accepted evidence
    assert register(db, store, data).status == "unchanged"


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        ({"x\\evidence.json": b"{}"}, "use_import"),
        ({"x\\deals.csv": b"ticket,time_utc\n1,2026-08-10T00:00:00Z\n"}, "holdout_refused"),
        ({"x\\run2\\run.json": b'{"holdout_boundary_reached": true}'}, "holdout_refused"),
        ({"x\\notes.txt": b"techi_demo key"}, "forbidden_content"),
        ({"x\\ea.key": b"k"}, "forbidden_file"),
    ],
)
def test_legacy_archives_still_respect_the_holdout_and_credentials(
    db: Database, store: EvidenceStore, extra: dict[str, bytes], code: str
) -> None:
    with pytest.raises(ImportRefused) as error:
        register(db, store, legacy_zip(**extra))
    refused(code, error)


def test_a_legacy_row_cannot_be_made_eligible(db: Database) -> None:
    with pytest.raises(IntegrityError), db.session() as s:
        s.add(ResearchLegacyEvidence(id="a" * 64, label="L", original_name="x.zip", archive_bytes=1,
                                     storage_ref="legacy/aa/" + "a" * 64 + ".zip", entries=[], summary={},
                                     classification="LEGACY_UNVERIFIED", learning_eligible=True,
                                     promotion_eligible=False, note="n"))  # fmt: skip


# ---------------------------------------------------------------------------- read-only API
def test_the_read_only_api(make_client: Any, store: EvidenceStore) -> None:
    client = make_client()
    database = client.app.state.context.database
    bundle, outcome = native(database, store)
    register(database, store, legacy_zip())
    listing = client.get("/api/v1/research/evidence").json()
    assert (
        "never a promotion" in listing["notice"]
        and listing["evidence"][0]["evidence_id"] == outcome.key
    )
    detail = client.get(f"/api/v1/research/evidence/{outcome.key}").json()
    assert (
        detail["raw"]["bundle_sha256"] == evidence.sha256(bundle)
        and detail["promotion_eligible"] is False
    )
    trades = client.get(f"/api/v1/research/evidence/{outcome.key}/trades").json()
    assert len(trades["trades"]) == outcome.details["trades"]
    legacy = client.get("/api/v1/research/legacy").json()
    assert legacy["legacy"][0]["classification"] == "LEGACY_UNVERIFIED"
    results = client.get("/api/v1/research/results").json()
    assert results["strategies"][0]["native_references"][0]["evidence_id"] == outcome.key
    assert results["legacy_by_strategy"] == {"TX-XAU-M1-S01-MOM": 1}
    assert client.get("/api/v1/research/evidence/" + "0" * 64).status_code == 404
    assert client.get("/api/v1/research/evidence/not-a-sha").status_code == 404
    assert make_client(authenticated=False).get("/api/v1/research/evidence").status_code == 401
    assert client.post("/api/v1/research/evidence", json={}).status_code in {403, 405}

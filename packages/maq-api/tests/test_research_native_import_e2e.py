"""G6 (wave-4 fusion plan): the ONE path of Windows evidence into Quant, end to end. SYNTHETIC fixtures only.

    windows_package (build) -> [Windows: collector output, here synthetic] -> seal_collection -> importer
    (register_package + seal_and_import, the same functions the dashboard routes and the host command call)
    -> ``research_evidence`` (techi-research-evidence/1, source mt5_native_tester) -> research.native.compare /
    research.native.accepted.

The accepted executor is TEST ONLY (``native_acceptance_support`` style): the real interpreter EX5 is pending, so with
the shipped registry every version stays ``unavailable`` (asserted below). No protected data is read or built: every
window lies in the development span or is refused.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from maq_api.db.models import ResearchEvidence, ResearchEvidenceTrade, ResearchPackageIssue
from maq_api.db.session import Database
from maq_api.research import evidence, importer, native
from maq_api.research.importer import EvidenceStore, ImportRefused

from .native_acceptance_support import evidence_row, write_allowlist
from .test_research_windows_package import (
    ALLOW,
    DEALS,
    EA_TRADES,
    EX5,
    NONCE,
    collection,
    package,
    rezip,
    run_json,
    spec,
    unzip,
)

EX5_SHA = evidence.sha256(EX5)
VERSION = "a" * 64  # SPEC["strategy_version"]
PACKAGE_ID = "ire4-synthetic-001"
EXECUTOR = "synthetic_e2e_executor"
HOLDOUT = "2026-08-10T00:00:00Z"
IMPORTED = datetime(2026, 12, 2, tzinfo=UTC)


# ---------------------------------------------------------------------------- fixtures and helpers
@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{tmp_path / 'g6.db'}")
    database.upgrade()
    yield database
    database.dispose()


@pytest.fixture
def store(tmp_path: Path) -> EvidenceStore:
    return EvidenceStore(tmp_path / "store")


def count(db: Database, table: Any) -> int:
    with db.session() as s:
        return s.scalar(select(func.count()).select_from(table)) or 0


def register(db: Database, store: EvidenceStore | None, pkg: bytes) -> importer.Outcome:
    with db.session() as s:
        return importer.register_package(s, pkg, ex5_allowlist=ALLOW, actor="operator", store=store)


def seal_import(db: Database, store: EvidenceStore, coll: bytes, *, allow: frozenset[str] = ALLOW,
                package_id: str = PACKAGE_ID) -> tuple[importer.Outcome, dict[str, Any]]:  # fmt: skip
    with db.session() as s:
        return importer.seal_and_import(
            s, package_id, coll, store=store, ex5_allowlist=allow, actor="operator"
        )


def seal_refused(db: Database, store: EvidenceStore, coll: bytes, code: str, **kw: Any) -> None:
    with pytest.raises(ImportRefused) as error:
        seal_import(db, store, coll, **kw)
    assert error.value.code == code, str(error.value)


def rebuilt(bundle: bytes, *, change: dict[str, bytes] | None = None,
            window: tuple[datetime, datetime] | None = None) -> bytes:  # fmt: skip
    """A well-formed, re-sealed native bundle with entries and/or the dataset window changed: what an attacker (or a
    buggy tool) could hand to the importer WITHOUT going through ``seal_collection``. Manifest and duplicate key are
    recomputed, so only the importer's own checks can refuse it."""
    files = evidence._read_zip(bundle)
    manifest = json.loads(files.pop(evidence.MANIFEST))
    files.update(change or {})
    dataset = evidence.Dataset.model_validate(manifest["dataset"])
    if window is not None:
        dataset = dataset.model_copy(update={"window_start": window[0], "window_end": window[1]})
    return evidence.build_bundle("mt5_native_tester", files, evidence.Identity.model_validate(manifest["identity"]),
                                 evidence.Engine.model_validate(manifest["engine"]), dataset)  # fmt: skip


def trades_with(**columns: str) -> bytes:
    """trades.csv of the synthetic run with columns of the first trade replaced."""
    rows = evidence.read_trades(evidence.trades_csv(_sealed_rows()))
    rows[0].update(columns)
    return evidence.trades_csv(rows)


def _sealed_rows() -> list[dict[str, Any]]:
    pkg = package()
    from .test_research_windows_package import seal

    files = evidence._read_zip(seal(collection(pkg), pkg)[0])
    return evidence.read_trades(files[evidence.TRADES])


def python_row(session: Any, *, net: float = 17.0, eid: str = "d" * 62 + "py") -> None:
    """The ``docker_engine`` counterpart of the synthetic native run: same version, window, instrument, timeframe.

    A Docker bundle of exactly this version / window cannot be built from the synthetic engine inputs, so the row is
    the synthetic record of ``native_acceptance_support`` (the Docker import path itself is covered in
    test_research_importer.py); only the native side is imported through the importer here."""
    row = evidence_row(eid, VERSION, "docker_engine", net=net, trades=2, drawdown=21.0, ex5=None,
                       imported_at=IMPORTED, session=session, window=datetime(2025, 1, 2, tzinfo=UTC))  # fmt: skip
    row.window_end, row.timeframe = datetime(2025, 8, 1, tzinfo=UTC), "M1"
    session.add(row)


@pytest.fixture
def accepted_executor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """TEST ONLY: the synthetic research EX5 is an ACCEPTED executor listed as ``research_executor`` in a reviewed-style
    allow-list file bound by ``native.configure_allowlist`` (monkeypatched, restored after the test)."""
    path = write_allowlist(tmp_path / "ex5_allowlist.json", ex5=EX5_SHA)
    accepted = dataclasses.replace(
        native.SPEC_INTERPRETER, name=EXECUTOR, ex5_sha256=EX5_SHA, state=native.ACCEPTED
    )
    monkeypatch.setitem(native.NATIVE_EXECUTORS, EXECUTOR, accepted)
    monkeypatch.setitem(native._ALLOWLIST, "path", path)
    return path


def imported_native(db: Database, store: EvidenceStore) -> tuple[bytes, importer.Outcome]:
    pkg = package()
    assert register(db, store, pkg).status == "registered"
    outcome, _ = seal_import(db, store, collection(pkg))
    return pkg, outcome


# ---------------------------------------------------------------------------- the full path to the verdict
def test_windows_zip_to_native_acceptance_end_to_end(
    db: Database, store: EvidenceStore, accepted_executor: Path
) -> None:
    pkg = package()
    registered = register(db, store, pkg)
    assert registered.status == "registered" and registered.details["nonce"] == NONCE
    with db.session() as s:  # nothing yet: the executor is accepted but there is no native evidence
        assert native.accepted(s, VERSION)["reason"] == "no_native_evidence"

    outcome, seal = seal_import(db, store, collection(pkg))
    assert (
        outcome.status == "imported"
        and seal["terminal_build"] == 4755
        and seal["history_files"] == 2
    )
    with (
        db.session() as s
    ):  # the package and the bundle are both in the content-addressed store, intact
        assert importer.verify_store(s, store) == {"checked": 2, "ok": 2, "problems": []}
    d = outcome.details
    assert d["source"] == "mt5_native_tester" and d["engineering_verdict"] == "PASS"
    assert d["eligibility_status"] == "native_reference" and d["financial_verdict"] == "positive"
    assert d["promotion_eligible"] is False and d["learning_eligible"] is False and d["trades"] == 2
    assert pytest.approx(d["net"]) == 16.9
    with db.session() as s:
        row = s.get(ResearchEvidence, outcome.key)
        assert row is not None and row.format == "techi-research-evidence/1"
        assert (row.package_id, row.nonce, row.ex5_sha256, row.strategy_version) == (
            PACKAGE_ID,
            NONCE,
            EX5_SHA,
            VERSION,
        )
        # python counterpart missing: acceptance stays unavailable, never inferred
        no_python = native.accepted(s, VERSION)
        assert (
            no_python["accepted"] is False
            and no_python["reason"] == "no_comparable_python_evidence"
        )
        assert no_python["native_evidence"] == [outcome.key]
        python_row(s)
    with db.session() as s:
        py, nat = s.get(ResearchEvidence, "d" * 62 + "py"), s.get(ResearchEvidence, outcome.key)
        assert py is not None and nat is not None
        report = native.compare(native._as_manifest(py), native._as_manifest(nat))
        assert report["verdict"] == "within_tolerance" and report["gate_effect"] == "none"
        found = native.accepted(s, VERSION)
        assert (
            found["accepted"] is True
            and found["status"] == native.ACCEPTED
            and found["reason"] is None
        )
        assert (
            found["executors"] == [EXECUTOR]
            and found["lifts_lock"] is False
            and found["derived"] is True
        )
        assert found["comparisons"] == [{"native_evidence_id": outcome.key, "python_evidence_id": py.evidence_id,
                                         "executor": EXECUTOR, "verdict": "within_tolerance",
                                         "report_sha256": report["report_sha256"]}]  # fmt: skip
        # the compared columns are the sealed manifest's own values
        assert (
            nat.manifest["metrics"]["trades"] == nat.trades
            and nat.manifest["identity"]["strategy_version"] == VERSION
        )
        # evidence is a record: it never became promotion-eligible and acceptance wrote nothing
        assert nat.promotion_eligible is False


def test_a_native_run_far_from_python_is_outside_tolerance_and_never_accepted(
    db: Database, store: EvidenceStore, accepted_executor: Path
) -> None:
    _, outcome = imported_native(db, store)
    with db.session() as s:
        python_row(s, net=500.0)  # |16.9 - 500| > max(1, 10 %)
    with db.session() as s:
        found = native.accepted(s, VERSION)
        assert found["accepted"] is False and found["status"] == native.OUTSIDE_TOLERANCE
        assert found["comparisons"][0]["verdict"] == "outside_tolerance"
        assert found["comparisons"][0]["native_evidence_id"] == outcome.key


def test_acceptance_is_unavailable_without_a_reviewed_executor_and_allow_list(
    db: Database, store: EvidenceStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    imported_native(db, store)
    with db.session() as s:
        python_row(s)
    with db.session() as s:
        # the shipped registry: the interpreter EX5 is pending, so even imported native evidence accepts nothing
        assert native.accepted(s, VERSION)["reason"] == "executor_not_accepted"
        accepted = dataclasses.replace(
            native.SPEC_INTERPRETER, name=EXECUTOR, ex5_sha256=EX5_SHA, state=native.ACCEPTED
        )
        monkeypatch.setitem(native.NATIVE_EXECUTORS, EXECUTOR, accepted)
        monkeypatch.setitem(
            native._ALLOWLIST, "path", None
        )  # allow-list not configured: fail closed
        assert native.accepted(s, VERSION)["reason"] == "allowlist_unavailable"
        # the EX5 is a plain `research` entry (it may enter a package) but not a `research_executor`
        research_only = write_allowlist(
            tmp_path / "research_only.json", ex5=EX5_SHA, role="research"
        )
        monkeypatch.setitem(native._ALLOWLIST, "path", research_only)
        assert native.accepted(s, VERSION)["reason"] == "executor_not_allow_listed"
        # another EX5 listed as the executor: the imported evidence ran a different EX5, so it never counts
        other = write_allowlist(tmp_path / "other.json", ex5="9" * 64)
        monkeypatch.setitem(native._ALLOWLIST, "path", other)
        assert native.accepted(s, VERSION)["reason"] == "executor_not_allow_listed"
        other_exec = dataclasses.replace(accepted, ex5_sha256="9" * 64)
        monkeypatch.setitem(native.NATIVE_EXECUTORS, EXECUTOR, other_exec)
        assert native.accepted(s, VERSION)["reason"] == "no_native_evidence"


def test_the_importer_is_the_only_writer_of_research_evidence() -> None:
    """Static proof: only research/importer.py constructs ``ResearchEvidence`` / ``ResearchEvidenceTrade`` rows, and only
    windows_package.seal_collection builds a ``mt5_native_tester`` bundle."""
    src = Path(__file__).resolve().parents[1] / "src" / "maq_api"
    writers: dict[str, set[str]] = {"row": set(), "trade": set(), "bundle": set()}
    for path in src.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        rel = str(path.relative_to(src))
        if re.search(r"\bResearchEvidence\(", text) and rel != "db/models.py":
            writers["row"].add(rel)
        if re.search(r"\bResearchEvidenceTrade\(", text) and rel != "db/models.py":
            writers["trade"].add(rel)
        if re.search(r"build_bundle\(\s*\"mt5_native_tester\"", text):
            writers["bundle"].add(rel)
    assert writers == {"row": {"research/importer.py"}, "trade": {"research/importer.py"},
                       "bundle": {"research/windows_package.py"}}  # fmt: skip


# ---------------------------------------------------------------------------- refusals
def test_an_ex5_outside_the_allow_list_is_refused_at_every_step(
    db: Database, store: EvidenceStore
) -> None:
    pkg = package()
    for allow in (frozenset(), frozenset({"f" * 64})):
        with pytest.raises(ImportRefused) as error, db.session() as s:
            importer.register_package(s, pkg, ex5_allowlist=allow, store=store)
        assert error.value.code == "unknown_ex5"
    assert count(db, ResearchPackageIssue) == 0
    register(db, store, pkg)
    # the allow-list changed after registration (an EX5 removed by review): sealing and importing both refuse
    seal_refused(db, store, collection(pkg), "unknown_ex5", allow=frozenset({"f" * 64}))
    from .test_research_windows_package import seal

    bundle, _ = seal(collection(pkg), pkg)
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.import_bundle(s, bundle, store=store, ex5_allowlist=frozenset())
    assert error.value.code == "unknown_ex5"
    assert count(db, ResearchEvidence) == 0 and count(db, ResearchEvidenceTrade) == 0


def test_a_collection_for_an_unregistered_or_unstored_package_is_refused(
    db: Database, store: EvidenceStore
) -> None:
    pkg = package()
    seal_refused(db, store, collection(pkg), "unknown_package")
    register(db, None, pkg)  # registered without a store: the package itself was not kept
    seal_refused(
        db, store, collection(pkg), "store_missing"
    )  # refused either way; nothing is recorded
    assert count(db, ResearchEvidence) == 0


@pytest.mark.xfail(
    strict=True,
    reason="DEFECT G6-1: seal_and_import catches FileNotFoundError, but EvidenceStore.get "
    "raises ImportRefused('store_missing'), so the documented code 'package_not_stored' is unreachable "
    "(the refusal itself is correct, only its code is not the documented one)",
)
def test_a_package_registered_without_a_store_answers_package_not_stored(
    db: Database, store: EvidenceStore
) -> None:
    pkg = package()
    register(db, None, pkg)
    seal_refused(db, store, collection(pkg), "package_not_stored")


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(
            lambda f: f.update({"deals.csv": f["deals.csv"] + b"\n"}), id="item_changed_after_sums"
        ),
        pytest.param(
            lambda f: f.update({"ea_trades.csv": f["ea_trades.csv"].replace(b"38.10", b"98.10")}),
            id="trade_edited",
        ),
    ],
)
def test_a_tampered_collection_is_refused_before_anything_is_recorded(
    db: Database, store: EvidenceStore, mutate: Callable[[dict[str, bytes]], None]
) -> None:
    pkg = package()
    register(db, store, pkg)
    files = unzip(collection(pkg))
    mutate(files)
    seal_refused(
        db, store, rezip(files, sums=False), "tampered"
    )  # SHA256SUMS / collection.json no longer match
    assert count(db, ResearchEvidence) == 0


def test_a_tampered_bundle_is_refused_by_the_importer(db: Database, store: EvidenceStore) -> None:
    pkg = package()
    register(db, store, pkg)
    bundle = rezip_bundle(pkg)
    files = evidence._read_zip(bundle)
    for change, code in (
        (
            {"trades.csv": files["trades.csv"].replace(b"38.10", b"98.10")},
            "tampered",
        ),  # sha mismatch
        ({"package_manifest.json": files["package_manifest.json"] + b" "}, "tampered"),
        ({"evidence.json": b"{}"}, "invalid_manifest"),
    ):
        with pytest.raises(ImportRefused) as error, db.session() as s:
            importer.import_bundle(
                s, evidence._zip({**files, **change}), store=store, ex5_allowlist=ALLOW
            )
        assert error.value.code == code, (change.keys(), str(error.value))
    assert count(db, ResearchEvidence) == 0


def rezip_bundle(pkg: bytes) -> bytes:
    from .test_research_windows_package import seal

    return seal(collection(pkg), pkg)[0]


def test_a_manifest_naming_another_ex5_or_package_manifest_is_refused(
    db: Database, store: EvidenceStore
) -> None:
    """Re-sealed (so internally consistent) bundles whose package manifest differs from the issued one."""
    pkg = package()
    register(db, store, pkg)
    bundle = rezip_bundle(pkg)
    files = evidence._read_zip(bundle)
    changed = files["package_manifest.json"].replace(b"ire4-synthetic-001", b"ire4-synthetic-002")
    forged = rebuilt(bundle, change={"package_manifest.json": changed})
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.import_bundle(s, forged, store=store, ex5_allowlist=ALLOW)
    assert error.value.code == "tampered" and count(db, ResearchEvidence) == 0


HOLDOUT_CASES = [
    pytest.param(
        {"run.json": run_json(last_tick_utc=HOLDOUT)}, "holdout_refused", id="run_last_tick"
    ),
    pytest.param(
        {"run.json": run_json(first_tick_utc=HOLDOUT)}, "holdout_refused", id="run_first_tick"
    ),
    pytest.param(
        {
            "run.json": run_json().replace(
                b'"holdout_boundary_reached": false', b'"holdout_boundary_reached": true'
            )
        },
        "holdout_refused",
        id="run_reached_boundary",
    ),
    pytest.param(
        {"deals.csv": DEALS.replace(b"2025-03-03T10:40:00Z", HOLDOUT.encode())},
        "holdout_refused",
        id="deal",
    ),
    pytest.param({"trades.csv": "TRADE_EXIT_IN_HOLDOUT"}, "holdout_refused", id="trade_exit"),
]


@pytest.mark.parametrize(("change", "code"), HOLDOUT_CASES)
def test_the_holdout_is_refused_by_the_importer_even_for_a_resealed_bundle(
    db: Database, store: EvidenceStore, change: dict[str, bytes | str], code: str
) -> None:
    """``importer._native_holdout`` / ``evidence.validate`` re-check the run, every deal and every trade."""
    pkg = package()
    register(db, store, pkg)
    bundle = rezip_bundle(pkg)
    resolved = {
        k: (trades_with(exit_time=HOLDOUT) if v == "TRADE_EXIT_IN_HOLDOUT" else v)
        for k, v in change.items()
    }
    forged = rebuilt(bundle, change=resolved)  # type: ignore[arg-type]
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.import_bundle(s, forged, store=store, ex5_allowlist=ALLOW)
    assert error.value.code == code, str(error.value)
    assert count(db, ResearchEvidence) == 0
    assert not list((store.root / "bundles").glob("*/*"))  # a refused bundle is never stored


def test_a_holdout_window_cannot_even_be_sealed_or_built(
    db: Database, store: EvidenceStore
) -> None:
    pkg = package()
    register(db, store, pkg)
    bundle = rezip_bundle(pkg)
    with pytest.raises(
        evidence.EvidenceError
    ) as built:  # a dataset window past the boundary: no bundle exists
        rebuilt(
            bundle, window=(datetime(2026, 8, 1, tzinfo=UTC), datetime(2026, 8, 12, tzinfo=UTC))
        )
    assert built.value.code == "holdout_refused"
    with pytest.raises(
        ValidationError, match="protected window"
    ):  # the package spec never reaches the boundary
        spec(to_date="2026-08-10")
    # a collection whose run reached the boundary is refused at the seal step of seal_and_import
    seal_refused(
        db,
        store,
        collection(pkg, items={"run.json": run_json(last_tick_utc=HOLDOUT)}),
        "holdout_refused",
    )
    assert count(db, ResearchEvidence) == 0


def test_validation_span_windows_are_refused_not_learned(
    db: Database, store: EvidenceStore
) -> None:
    pkg = package()
    register(db, store, pkg)
    bundle = rezip_bundle(pkg)
    # the declared dataset window sits in the reserved validation span V (2022-01-03 .. 2024-01-01)
    in_v = rebuilt(
        bundle, window=(datetime(2023, 9, 1, tzinfo=UTC), datetime(2023, 10, 1, tzinfo=UTC))
    )
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.import_bundle(s, in_v, store=store, ex5_allowlist=ALLOW)
    assert error.value.code == "v_span_refused"
    # a trade stamped in V is refused too, whatever the declared window says
    traded = rebuilt(bundle, change={"trades.csv": trades_with(entry_time="2023-09-05T10:00:00+00:00",
                                                               exit_time="2023-09-05T11:00:00+00:00")})  # fmt: skip
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.import_bundle(s, traded, store=store, ex5_allowlist=ALLOW)
    assert error.value.code == "v_span_refused"
    # a package spec whose tester window (plus warm-up) touches V cannot be issued at all
    with pytest.raises(ValidationError, match="span register"):
        spec(from_date="2023-12-15")
    assert count(db, ResearchEvidence) == 0


def test_a_second_import_of_the_same_run_is_idempotent_and_a_second_run_under_the_nonce_is_refused(
    db: Database, store: EvidenceStore
) -> None:
    pkg, first = imported_native(db, store)
    before = (
        count(db, ResearchEvidence),
        count(db, ResearchEvidenceTrade),
        count(db, ResearchPackageIssue),
    )
    assert before == (1, 2, 1)
    # the operator uploads the same collection again (the seal stamps a new time, so the bundle bytes differ)
    again, _ = seal_import(db, store, collection(pkg))
    assert again.status == "unchanged" and again.key == first.key
    # the same bytes through the host command path (import_bundle) and the same package again
    stored = store.get(first.details["storage_ref"])
    with db.session() as s:
        assert (
            importer.import_bundle(s, stored, store=store, ex5_allowlist=ALLOW).status
            == "unchanged"
        )
        assert importer.register_package(s, pkg, ex5_allowlist=ALLOW).status == "unchanged"
    assert (
        count(db, ResearchEvidence),
        count(db, ResearchEvidenceTrade),
        count(db, ResearchPackageIssue),
    ) == before
    # another run (other trades) under the same one-time nonce is NOT the evidence already imported: refused
    other = EA_TRADES.replace(b"38.10", b"12.00")
    seal_refused(db, store, collection(pkg, items={"ea_trades.csv": other}), "reused_nonce")
    assert count(db, ResearchEvidence) == 1


def test_a_package_registered_under_another_hash_is_a_conflict(
    db: Database, store: EvidenceStore
) -> None:
    register(db, store, package())
    other = package(inputs={"InpStrategy": "TX-XAU-M1-S01-MOM", "InpRiskPerTrade": 0.005, "InpLedgerAllBars": False,
                            "InpEvaluationStart": 1735776000})  # fmt: skip
    with pytest.raises(ImportRefused) as error, db.session() as s:
        importer.register_package(s, other, ex5_allowlist=ALLOW, store=store)
    assert error.value.code == "package_conflict"


def test_a_stored_file_that_changes_after_the_import_is_detected_by_verify_store(
    db: Database, store: EvidenceStore
) -> None:
    _, outcome = imported_native(db, store)
    with db.session() as s:
        assert importer.verify_store(s, store)["problems"] == []
    target = store.root / outcome.details["storage_ref"]
    os.chmod(target, 0o640)
    target.write_bytes(target.read_bytes() + b"x")
    with db.session() as s:
        problems = importer.verify_store(s, store)["problems"]
    assert [p["code"] for p in problems] == ["store_corrupt"] and problems[0]["key"] == outcome.key
    with pytest.raises(ImportRefused) as error:
        store.get(outcome.details["storage_ref"])
    assert error.value.code == "store_corrupt"


# ---------------------------------------------------------------------------- the dashboard routes are the same path
def test_the_dashboard_routes_register_seal_and_refuse_through_the_importer(
    make_client: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_research_dashboard_api import API, b64, reauth

    allowlist = write_allowlist(
        tmp_path / "ex5_allowlist.json", ex5=EX5_SHA
    )  # research_executor: also a package EX5
    lab = make_client(research_evidence_dir=tmp_path / "store", research_ex5_allowlist=allowlist)
    pkg = package()

    def post(path: str, data: bytes) -> Any:
        body = {"filename": "x.zip", "content_b64": b64(data), **reauth(lab)}
        return lab.post(f"{API}{path}", json=body)

    assert post("/packages", pkg).status_code == 201
    forged = rezip(unzip(collection(pkg)) | {"deals.csv": DEALS + b"\n"}, sums=False)
    refused = post(f"/packages/{PACKAGE_ID}/seal", forged)
    assert refused.status_code == 422 and refused.json()["code"] == "tampered"
    leaked = post(
        f"/packages/{PACKAGE_ID}/seal",
        collection(pkg, items={"run.json": run_json(last_tick_utc=HOLDOUT)}),
    )
    assert leaked.status_code == 422 and leaked.json()["code"] == "holdout_refused"
    sealed = post(f"/packages/{PACKAGE_ID}/seal", collection(pkg))
    assert sealed.status_code == 201 and sealed.json()["status"] == "imported"
    assert post(f"/packages/{PACKAGE_ID}/seal", collection(pkg)).json()["status"] == "unchanged"
    database = lab.app.state.context.database  # type: ignore[attr-defined]
    assert count(database, ResearchEvidence) == 1
    accepted = dataclasses.replace(
        native.SPEC_INTERPRETER, name=EXECUTOR, ex5_sha256=EX5_SHA, state=native.ACCEPTED
    )
    monkeypatch.setitem(native.NATIVE_EXECUTORS, EXECUTOR, accepted)
    monkeypatch.setitem(native._ALLOWLIST, "path", allowlist)
    with database.session() as s:
        python_row(s)
    with database.session() as s:
        assert native.accepted(s, VERSION)["accepted"] is True

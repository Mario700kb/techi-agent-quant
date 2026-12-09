"""P2-10: the read-only evidence consistency check (SQLite and a temporary store; synthetic data)."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text

from maq_api.db.models import ResearchEvidence
from maq_api.db.session import Database
from maq_api.research import evidence_check
from maq_api.research.importer import EvidenceStore

from .test_research_importer import legacy_zip, native, register


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(f"sqlite:///{tmp_path / 'p210.db'}")
    database.upgrade()
    yield database
    database.dispose()


@pytest.fixture
def store(tmp_path: Path) -> EvidenceStore:
    return EvidenceStore(tmp_path / "store")


def run_check(db: Database, store: EvidenceStore, **kw: Any) -> dict[str, Any]:
    with db.session() as s:
        return evidence_check.check(s, store.root, **kw)


def snapshot(root: Path) -> dict[str, tuple[int, int, bytes]]:
    """Every path under the root -> (mode, mtime_ns, content): the check must leave all of it unchanged."""
    out: dict[str, tuple[int, int, bytes]] = {}
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        out[str(path.relative_to(root))] = (
            info.st_mode,
            info.st_mtime_ns,
            path.read_bytes() if path.is_file() else b"",
        )
    return out


def test_a_consistent_store_is_ok(db: Database, store: EvidenceStore) -> None:
    native(db, store)
    report = run_check(db, store)
    assert report["ok"] is True and evidence_check.exit_code(report) == 0
    assert report["counts"] == {"bundles": {"rows": 1, "files": 1}}
    assert all(v == 0 for v in report["summary"].values()) and report["temporary_leftovers"] == []
    assert report["format"] == "techi-evidence-check/1"


def test_an_empty_database_and_store_is_ok(db: Database, tmp_path: Path) -> None:
    (tmp_path / "store").mkdir()
    assert run_check(db, EvidenceStore(tmp_path / "store"))["ok"] is True


def test_an_orphan_file_is_reported(db: Database, store: EvidenceStore) -> None:
    native(db, store)
    stray = store.put("bundles", b"a file no row names")
    report = run_check(db, store)
    assert report["ok"] is False and evidence_check.exit_code(report) == 1
    assert (
        report["orphans"] == [{"kind": "bundles", "ref": stray}]
        and report["summary"]["orphans"] == 1
    )
    assert report["missing"] == []


def test_a_missing_file_is_reported(db: Database, store: EvidenceStore) -> None:
    _, outcome = native(db, store)
    ref = outcome.details["storage_ref"]
    (store.root / ref).unlink()
    report = run_check(db, store)
    assert report["ok"] is False
    assert report["missing"] == [{"kind": "bundles", "key": outcome.key, "ref": ref}]
    assert report["orphans"] == []


def test_changed_bytes_are_a_sha_and_size_mismatch(db: Database, store: EvidenceStore) -> None:
    bundle, outcome = native(db, store)
    path = store.root / outcome.details["storage_ref"]
    path.chmod(0o640)
    path.write_bytes(bundle + b"x")
    report = run_check(db, store)
    assert [f["key"] for f in report["sha_mismatch"]] == [outcome.key]
    assert report["sha_mismatch"][0]["file_sha256"] == hashlib.sha256(bundle + b"x").hexdigest()
    assert report["size_mismatch"][0]["row_bytes"] == len(bundle)
    assert report["size_mismatch"][0]["file_bytes"] == len(bundle) + 1
    assert evidence_check.exit_code(report) == 1


def test_a_wrong_row_size_alone_is_a_size_mismatch(db: Database, store: EvidenceStore) -> None:
    bundle, _ = native(db, store)
    with (
        db.engine.begin() as connection
    ):  # the append-only triggers are dropped in this throw-away database
        for (name,) in connection.execute(
            text(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'research_evidence'"
            )
        ).all():
            connection.execute(text(f'DROP TRIGGER "{name}"'))
        connection.execute(text("UPDATE research_evidence SET bundle_bytes = bundle_bytes + 5"))
    report = run_check(db, store)
    assert len(report["size_mismatch"]) == 1 and report["sha_mismatch"] == []
    assert report["size_mismatch"][0]["row_bytes"] == len(bundle) + 5


def test_a_row_naming_another_path_is_a_ref_mismatch(db: Database, store: EvidenceStore) -> None:
    _, outcome = native(db, store)
    with db.engine.begin() as connection:
        for (name,) in connection.execute(
            text(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'research_evidence'"
            )
        ).all():
            connection.execute(text(f'DROP TRIGGER "{name}"'))
        connection.execute(
            text("UPDATE research_evidence SET storage_ref = 'bundles/00/" + "0" * 64 + ".zip'")
        )
    report = run_check(db, store)
    assert [f["key"] for f in report["ref_mismatch"]] == [outcome.key] and report["ok"] is False


def test_a_symlink_in_place_of_a_file_is_unsafe_and_never_followed(
    db: Database, store: EvidenceStore
) -> None:
    _, outcome = native(db, store)
    path = store.root / outcome.details["storage_ref"]
    target = store.root.parent / "elsewhere"
    target.write_bytes(b"secret")
    path.unlink()
    path.symlink_to(target)
    report = run_check(db, store)
    assert {"kind": "bundles", "ref": outcome.details["storage_ref"]} in report["unsafe"]
    assert report["missing"] and report["ok"] is False


def test_temporary_leftovers_are_listed_but_not_orphans(db: Database, store: EvidenceStore) -> None:
    ref = store.put("bundles", b"x")
    leftover = store.root / ref
    tmp = leftover.with_name(f".{leftover.stem}.123.abcd.tmp")
    tmp.write_bytes(b"partial")
    report = run_check(db, store)
    assert report["temporary_leftovers"] == [f"bundles/{leftover.parent.name}/{tmp.name}"]
    assert [o["ref"] for o in report["orphans"]] == [ref]


def test_legacy_kind_is_checked_on_request(db: Database, store: EvidenceStore) -> None:
    outcome = register(db, store, legacy_zip())
    ref = outcome.details["storage_ref"]
    assert run_check(db, store, kinds=("bundles", "legacy"))["ok"] is True
    (store.root / ref).unlink()
    report = run_check(db, store, kinds=("legacy",))
    assert [f["ref"] for f in report["missing"]] == [ref]
    assert run_check(db, store)["ok"] is True  # default scope = bundles only


def test_the_check_never_writes_or_deletes(db: Database, store: EvidenceStore) -> None:
    _, outcome = native(db, store)
    store.put("bundles", b"orphan")
    (store.root / outcome.details["storage_ref"]).with_name("not-a-ref.txt").write_bytes(b"junk")
    before = snapshot(store.root)
    with db.session() as s:
        rows_before = [r.evidence_id for r in s.scalars(select(ResearchEvidence))]
    report = run_check(db, store)
    assert report["ok"] is False and snapshot(store.root) == before
    with db.session() as s:
        assert [r.evidence_id for r in s.scalars(select(ResearchEvidence))] == rows_before


def test_an_unusable_store_cannot_be_checked(db: Database, tmp_path: Path) -> None:
    with pytest.raises(evidence_check.CheckError), db.session() as s:
        evidence_check.check(s, tmp_path / "absent")
    with pytest.raises(evidence_check.CheckError), db.session() as s:
        evidence_check.check(s, Path("relative"))
    link = tmp_path / "link"
    (tmp_path / "real").mkdir()
    os.symlink(tmp_path / "real", link)
    with pytest.raises(evidence_check.CheckError), db.session() as s:
        evidence_check.check(s, link)


def test_the_host_command_prints_json_and_exits_0_1_2(
    db: Database, store: EvidenceStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    native(db, store)
    url = f"sqlite:///{tmp_path / 'p210.db'}"
    assert evidence_check.main(["--database-url", url, "--store", str(store.root)]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    store.put("bundles", b"orphan")
    assert evidence_check.main(["--database-url", url, "--store", str(store.root)]) == 1
    assert json.loads(capsys.readouterr().out)["summary"]["orphans"] == 1
    assert evidence_check.main(["--database-url", url, "--store", str(tmp_path / "absent")]) == 2
    assert json.loads(capsys.readouterr().err)["ok"] is False


def test_the_maq_api_subcommand_uses_the_settings_store(
    db: Database, store: EvidenceStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:  # fmt: skip
    from types import SimpleNamespace

    from maq_api import cli

    native(db, store)
    settings = SimpleNamespace(
        database_url=f"sqlite:///{tmp_path / 'p210.db'}", research_evidence_dir=store.root
    )
    monkeypatch.setattr(cli.ApiSettings, "from_env", classmethod(lambda cls: settings))
    assert cli.main(["research-evidence", "check"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    store.put("bundles", b"orphan")
    assert cli.main(["research-evidence", "check", "--kind", "bundles"]) == 1
    assert json.loads(capsys.readouterr().out)["summary"]["orphans"] == 1
    settings.research_evidence_dir = None
    assert cli.main(["research-evidence", "check"]) == 2

"""R5-B5: the api state snapshot is consistent, read-only on the source and private."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import tarfile
from pathlib import Path

import pytest

from maq_api import cli
from maq_api.state_snapshot import SnapshotError, snapshot

POSIX = os.name == "posix"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def state(tmp_path: Path) -> tuple[Path, sqlite3.Connection]:
    root = tmp_path / "state"
    (root / "logs").mkdir(parents=True)
    (root / "kill_switch.json").write_text('{"mode": "halt_new"}')
    db = sqlite3.connect(root / "logs" / "events.db")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA wal_autocheckpoint=0")  # keep rows in the -wal
    db.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY, body TEXT)")
    db.executemany("INSERT INTO events (body) VALUES (?)", [(f"e{i}",) for i in range(50)])
    db.commit()
    # Windows needs a privilege (or developer mode) to create symbolic links
    with contextlib.suppress(OSError):
        os.symlink(root / "kill_switch.json", root / "logs" / "link")
    return root, db  # the writer stays open: a live database, rows only in the WAL


@pytest.fixture
def out(tmp_path: Path) -> Path:
    path = tmp_path / "out"
    path.mkdir(mode=0o700)
    path.chmod(0o700)
    return path


def test_snapshot_is_consistent_and_leaves_the_source_untouched(state, out: Path) -> None:
    root, writer = state
    wal = root / "logs" / "events.db-wal"
    assert wal.stat().st_size > 0

    def data_files() -> dict[str, str]:
        # -shm is SQLite's shared-memory index: every reader updates its read marks there.
        return {p.name: digest(p) for p in (root / "logs").iterdir()
                if p.is_file() and not p.name.endswith("-shm")}  # fmt: skip

    before = data_files()
    result = snapshot(root, out)
    assert data_files() == before  # the main file and the -wal are byte-identical
    writer.close()
    archive = out / result["archive"]
    assert result["databases"] == 1 and result["files"] == 2
    has_link = (root / "logs" / "link").is_symlink()
    assert result["skipped"] == (["logs/link (not a regular file)"] if has_link else [])
    assert (out / f"{archive.name}.sha256").read_text().split()[0] == digest(archive)
    assert not POSIX or oct(archive.stat().st_mode & 0o777) == "0o600"
    with tarfile.open(archive) as tar:
        names = tar.getnames()
        assert "logs/link" not in names and "logs/events.db-wal" not in names
        manifest = json.loads(tar.extractfile("MANIFEST.json").read())  # type: ignore[union-attr]
        tar.extract("logs/events.db", out / "x", filter="data")
    copy = sqlite3.connect(out / "x" / "logs" / "events.db")
    assert copy.execute("SELECT count(*) FROM events").fetchone() == (50,)  # WAL rows included
    assert copy.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    copy.close()
    members = {m["path"]: m for m in manifest["members"]}
    assert members["logs/events.db"]["sha256"] == digest(out / "x" / "logs" / "events.db")


@pytest.mark.skipif(not POSIX, reason="POSIX file modes")
def test_output_must_be_private(state, tmp_path: Path) -> None:
    root, _ = state
    public = tmp_path / "public"
    public.mkdir()
    public.chmod(0o755)
    with pytest.raises(SnapshotError, match="group/other"):
        snapshot(root, public)


def test_output_must_be_outside_the_state(state) -> None:
    root, _ = state
    inside = root / "inner"
    inside.mkdir(mode=0o700)
    inside.chmod(0o700)
    with pytest.raises(SnapshotError, match="outside"):
        snapshot(root, inside)


def test_an_existing_archive_is_never_replaced(state, out: Path) -> None:
    from datetime import UTC, datetime

    root, _ = state
    now = datetime(2026, 11, 16, 3, 0, tzinfo=UTC)
    existing = out / "techi-state-20261116T030000Z.tar"
    existing.write_bytes(b"keep me")
    with pytest.raises(SnapshotError, match="already exists"):
        snapshot(root, out, now=now)
    assert existing.read_bytes() == b"keep me"


def test_a_corrupt_database_fails_and_leaves_no_partial_archive(state, out: Path) -> None:
    root, _ = state
    (root / "logs" / "broken.db").write_bytes(b"not a database" * 100)
    with pytest.raises(SnapshotError, match=r"broken\.db"):
        snapshot(root, out)
    assert not list(out.glob("techi-state-*"))


def test_cli_needs_an_explicit_state_dir(state, out: Path, project: Path,
                                         monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    root, _ = state
    monkeypatch.delenv("MAQ_STATE_DIR", raising=False)
    assert cli.main(["state", "snapshot", "--out", str(out)]) == 2
    assert "--state-dir or MAQ_STATE_DIR" in capsys.readouterr().err
    assert cli.main(["state", "snapshot", "--state-dir", str(root), "--out", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["databases"] == 1

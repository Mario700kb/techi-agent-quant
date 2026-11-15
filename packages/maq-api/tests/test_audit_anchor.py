"""The external anchor of the config audit chain (R3 A-1, D-52).

Migration 0004a makes the table append-only in the database. The owner can still drop the
triggers, so the newest ``<id> <hash>`` is kept outside the database (next to each backup).
A consistently rewritten or truncated chain then fails ``verify-config --anchor``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from maq_api import cli
from maq_api.db.session import Database
from maq_api.security import audit


@pytest.fixture
def db_url(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = f"sqlite:///{tmp_path / 'audit.db'}"
    database = Database(url)
    database.upgrade()
    with database.session() as session:
        for i in range(5):
            audit.append(session, action="test.event", target_type="host", summary=f"event {i}")
    database.dispose()
    monkeypatch.setenv("MAQ_API_DATABASE_URL", url)
    return url


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = cli.main(["audit", *argv])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def owner_sql(url: str, *statements: str) -> None:
    """What the table owner could do: drop the 0004a triggers, then rewrite rows."""
    database = Database(url)
    try:
        with database.engine.begin() as connection:
            connection.execute(text("DROP TRIGGER config_audit_events_no_update"))
            connection.execute(text("DROP TRIGGER config_audit_events_no_delete"))
            for statement in statements:
                connection.execute(text(statement))
    finally:
        database.dispose()


def test_head_and_verify_with_the_anchor(db_url: str, capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(capsys, "head")
    anchor = audit.Anchor.parse(out.strip())
    assert code == 0 and anchor.id == 5
    code, out = run(capsys, "verify-config", "--anchor", str(anchor))
    assert code == 0 and "5 events, anchor 5 matches" in out


def test_events_after_the_anchor_are_fine(db_url: str,
                                          capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    _, out = run(capsys, "head")
    database = Database(db_url)
    with database.session() as session:
        audit.append(session, action="test.later", target_type="host", summary="later")
    database.dispose()
    assert run(capsys, "verify-config", "--anchor", out.strip())[0] == 0


def test_truncation_below_the_anchor_is_detected(db_url: str,
                                                 capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    _, out = run(capsys, "head")
    owner_sql(db_url, "DELETE FROM config_audit_events WHERE id >= 4")
    assert run(capsys, "verify-config")[0] == 0  # a cut-off tail is a valid chain on its own
    code, out = run(capsys, "verify-config", "--anchor", out.strip())
    assert code == 1 and "anchor not found" in out


def test_a_consistent_rewrite_is_detected(db_url: str,
                                          capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    _, out = run(capsys, "head")
    anchor = audit.Anchor.parse(out.strip())
    owner_sql(db_url, "DELETE FROM config_audit_events")
    database = Database(db_url)
    with database.session() as session:  # a forged chain of the same length, internally valid
        for i in range(5):
            audit.append(session, action="test.event", target_type="host", summary=f"forged {i}")
    database.dispose()
    assert run(capsys, "verify-config")[0] == 0
    code, out = run(capsys, "verify-config", "--anchor", str(anchor))
    assert code == 1 and "anchor" in out


def test_without_the_triggers_a_row_edit_still_breaks_the_chain(
    db_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    owner_sql(db_url, "UPDATE config_audit_events SET summary = 'edited' WHERE id = 2")
    code, out = run(capsys, "verify-config")
    assert code == 1 and "hash mismatch" in out and "event id 2" in out


@pytest.mark.parametrize("bad", ["5", "x " + "a" * 64, "5 " + "A" * 64, "5 abc"])
def test_a_malformed_anchor_is_refused(db_url: str, bad: str,
                                       capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    code, out = run(capsys, "verify-config", "--anchor", bad)
    assert code == 2 and "anchor" in out


def test_empty_chain_and_missing_table(project: Path, tmp_path: Path,
                                       monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    url = f"sqlite:///{tmp_path / 'empty.db'}"
    monkeypatch.setenv("MAQ_API_DATABASE_URL", url)
    assert run(capsys, "head")[0] == 2  # no schema yet
    database = Database(url)
    database.upgrade()
    database.dispose()
    assert run(capsys, "head") == (0, "empty\n")

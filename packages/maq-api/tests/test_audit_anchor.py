"""The external anchor of the config audit chain (R3 A-1, D-52).

Migration 0004a makes the table append-only in the database. The owner can still drop the
triggers, so the newest ``<id> <hash>`` is kept outside the database (next to each backup).
A consistently rewritten or truncated chain then fails ``verify-config --anchor``.
"""

from __future__ import annotations

import os
import threading
import time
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


@pytest.mark.skipif(not os.environ.get("MAQ_TEST_POSTGRES_URL"),
                    reason="set MAQ_TEST_POSTGRES_URL to test the audit chain lock on PostgreSQL")  # fmt: skip
def test_two_appends_in_one_transaction_and_a_concurrent_writer_do_not_deadlock() -> None:
    """Review F-1 (v03.4.6): transaction B appends twice (e.g. ``auth.lockout`` then
    ``auth.login_failed``); writer A appends between B's two appends. The advisory lock outlives
    ``append()``, so a process-local lock held as well formed a cycle PostgreSQL cannot see:
    A held the threading lock and waited for B's advisory lock, B waited for the threading lock,
    and every audited write hung. Both must finish and the chain must verify."""
    db = Database(os.environ["MAQ_TEST_POSTGRES_URL"])
    db.upgrade()
    before = threading.Event()
    a_done = threading.Event()
    errors: list[BaseException] = []

    def writer_a() -> None:
        try:
            before.set()
            with db.session() as a:
                audit.append(a, action="test.writer_a", target_type="test", summary="A")
        except BaseException as error:  # pragma: no cover - reported below
            errors.append(error)
        finally:
            a_done.set()

    with db.session() as b:
        audit.append(b, action="test.b_first", target_type="test", summary="B 1")
        thread_a = threading.Thread(target=writer_a, daemon=True)
        thread_a.start()
        before.wait(2)
        time.sleep(0.5)  # A is now waiting for B's transaction
        assert not a_done.is_set()
        finisher: list[str] = []
        second = threading.Thread(
            target=lambda: finisher.append(
                audit.append(b, action="test.b_second", target_type="test", summary="B 2").hash
            ),
            daemon=True,
        )
        second.start()
        second.join(5)
        assert not second.is_alive(), "B's second append hung (deadlock with writer A)"
        assert finisher
    assert a_done.wait(5), "writer A never finished"
    assert not errors
    with db.session() as s:
        report = audit.verify_chain(s)
        actions = [r for (r,) in s.execute(text(
            "SELECT action FROM config_audit_events WHERE target_type = 'test' ORDER BY id DESC LIMIT 3"
        ))]  # fmt: skip
    assert report.ok, report
    assert actions == ["test.writer_a", "test.b_second", "test.b_first"]
    db.dispose()


@pytest.mark.skipif(not os.environ.get("MAQ_TEST_POSTGRES_URL"),
                    reason="set MAQ_TEST_POSTGRES_URL to test the audit chain lock on PostgreSQL")  # fmt: skip
def test_the_audit_lock_wait_is_bounded_and_the_session_timeout_is_restored() -> None:
    """Review F-1: an audited write waits at most ``AUDIT_LOCK_TIMEOUT`` for another writer and
    leaves the transaction's own ``lock_timeout`` as it was."""
    db = Database(os.environ["MAQ_TEST_POSTGRES_URL"])
    db.upgrade()
    with db.session() as s:
        s.execute(text("SET LOCAL lock_timeout = '123ms'"))
        audit.append(s, action="test.timeout", target_type="test", summary="t")
        assert s.execute(text("SELECT current_setting('lock_timeout')")).scalar_one() == "123ms"
    db.dispose()

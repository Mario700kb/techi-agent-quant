"""AQ #13: techi-dbroles builds a least-privilege application role and never leaks the password."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from deploy.techi_ops import dbroles
from deploy.techi_ops.common import Result

PASSWORD = "Sx9-very-long-application-password-0001"


class Fake:
    def __init__(self, replies: dict[str, Result] | None = None) -> None:
        self.replies = replies or {}
        self.calls: list[tuple[list[str], str]] = []

    def __call__(self, args: Sequence[str], stdin: str) -> Result:
        self.calls.append((list(args), stdin))
        for needle, reply in self.replies.items():
            if needle in stdin:
                return reply
        if "current_database()" in stdin:
            return Result(0, "techi\n", "")
        if "_append_only" in stdin and "pg_trigger" in stdin:
            return Result(0, "config_audit_events\nfactory_trials\n", "")
        return Result(0, "", "")


def secret(tmp_path: Path, value: str = PASSWORD, mode: int = 0o600) -> Path:
    path = tmp_path / "app.pw"
    path.write_text(value + "\n")
    path.chmod(mode)
    return path


def test_apply_sql_is_least_privilege() -> None:
    sql = dbroles.apply_sql("techi_app", None, ["config_audit_events", "factory_trials"])
    for fragment in ("NOSUPERUSER", "NOBYPASSRLS", "NOCREATEDB", "NOCREATEROLE", "NOREPLICATION",
                     "REVOKE UPDATE, DELETE ON config_audit_events FROM techi_app",
                     "REVOKE UPDATE, DELETE ON factory_trials FROM techi_app",
                     "REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM techi_app",
                     "REVOKE CREATE ON SCHEMA public FROM techi_app",
                     "SET LOCAL log_min_duration_statement = -1", "'<redacted>'"):  # fmt: skip
        assert fragment in sql
    assert (
        "TRUNCATE" not in sql
        and "GRANT ALL" not in sql
        and "SUPERUSER " not in sql.replace("NOSUPERUSER", "")
    )


def test_identifiers_and_password_literal_are_safe() -> None:
    with pytest.raises(dbroles.Refused):
        dbroles.check_ident("techi_app; DROP TABLE x")
    with pytest.raises(dbroles.Refused):
        dbroles.apply_sql("x", None, ["bad name"])
    assert dbroles.quote_literal("a'b") == "'a''b'"


@pytest.mark.parametrize(("value", "mode"), [(PASSWORD, 0o644), ("short", 0o600), ("", 0o600)])
def test_password_file_rules(tmp_path: Path, value: str, mode: int) -> None:
    with pytest.raises(dbroles.Refused):
        dbroles.read_password(secret(tmp_path, value, mode))
    link = tmp_path / "link"
    link.symlink_to(secret(tmp_path))
    with pytest.raises(dbroles.Refused):
        dbroles.read_password(link)


def test_apply_dry_run_and_execute_never_put_the_password_on_a_command_line(tmp_path: Path,
                                                                             capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    fake = Fake()
    assert dbroles.main(["apply", "--password-file", str(secret(tmp_path))], run=fake) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and PASSWORD not in out
    assert not any("ALTER ROLE" in stdin for _, stdin in fake.calls)  # nothing applied
    assert (
        dbroles.main(["apply", "--password-file", str(secret(tmp_path)), "--execute"], run=fake)
        == 0
    )
    applied = [stdin for _, stdin in fake.calls if "ALTER ROLE techi_app" in stdin]
    assert (
        len(applied) == 1
        and PASSWORD in applied[0]
        and "GRANT CONNECT ON DATABASE techi" in applied[0]
    )
    assert all(PASSWORD not in " ".join(args) for args, _ in fake.calls)
    assert PASSWORD not in capsys.readouterr().out


def test_verify_maps_allowed_and_refused_probes(tmp_path: Path) -> None:
    def run(args: Sequence[str], stdin: str) -> Result:
        statement = stdin.splitlines()[2]
        refused = any(
            statement.startswith(p) for p in ("TRUNCATE", "ALTER TABLE", "CREATE TABLE")
        ) or (
            statement.startswith(
                ("UPDATE factory_trials", "DELETE FROM config_audit", "UPDATE alembic")
            )
        )
        return Result(3, "", "ERROR: permission denied") if refused else Result(0, "", "")

    report = dbroles.verify(dbroles.Db("pg", run=run), "techi_app", PASSWORD)
    assert all(r["ok"] for r in report) and len(report) == len(dbroles.PROBES)

    def lax(args: Sequence[str], stdin: str) -> Result:
        return Result(0, "", "")  # a superuser-like role passes everything: refusals must fail

    assert not all(
        r["ok"] for r in dbroles.verify(dbroles.Db("pg", run=lax), "techi_app", PASSWORD)
    )


def test_revert_refuses_while_connected(capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake({"pg_stat_activity": Result(0, "3\n", "")})
    assert dbroles.main(["revert", "--execute"], run=fake) == 2
    assert "still has 3 connection" in capsys.readouterr().err
    assert not any("DROP ROLE" in stdin for _, stdin in fake.calls)


def test_lock_waits_is_reversible_and_dry_by_default() -> None:
    fake = Fake()
    assert dbroles.main(["lock-waits", "on"], run=fake) == 0
    assert not any("ALTER SYSTEM" in stdin for _, stdin in fake.calls)
    assert dbroles.main(["lock-waits", "on", "--execute"], run=fake) == 0
    assert any(
        "ALTER SYSTEM SET log_lock_waits = on" in stdin and "pg_reload_conf" in stdin
        for _, stdin in fake.calls
    )
    assert dbroles.main(["lock-waits", "off", "--execute"], run=fake) == 0
    assert any("ALTER SYSTEM RESET log_lock_waits" in stdin for _, stdin in fake.calls)

"""AQ #9, OD-05 option B (prepared, not installed): the agents' host account gets fixed read-only commands and a
database role that sees codes and counts, never a price, a result or a free text."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Sequence
from pathlib import Path

import pytest
from sqlalchemy import JSON, Text

from deploy.techi_ops import common, readonly
from deploy.techi_ops.common import Result
from tests.markers import posix_only

PASSWORD = "synthetic-audit-password-0123456789"
ENV = {"SUDO_USER": readonly.ACCOUNT}


@pytest.fixture(autouse=True)
def _lock_in_a_test_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    defaults = list(readonly.main.__defaults__ or ())
    defaults[-1] = tmp_path / "lock"
    monkeypatch.setattr(readonly.main, "__defaults__", tuple(defaults))


def secret(tmp_path: Path) -> Path:
    path = tmp_path / "db-password"
    path.write_text(PASSWORD + "\n")
    path.chmod(0o600)
    return path


def test_the_role_reads_no_price_result_text_or_json() -> None:
    from maq_api.db.models import Base

    forbidden = re.compile(r"price|stop|profit|loss|target(?!_type)|money|balance|equity|volume|pips|score|confidence|message"
                           r"|reason|error|side|action|direction|run_id|^id$|summary|detail|provenance|hash|secret|password|token(?!s_)|actor|_ip")  # fmt: skip
    for table, columns in readonly.READABLE.items():
        if table == "alembic_version":
            continue
        if table == "config_audit_events":  # its action is the code of a configuration change, not a trade direction
            columns = tuple(c for c in columns if c != "action")
        model = Base.metadata.tables[table].columns
        for column in columns:
            assert column in model, f"{table}.{column} does not exist"
            assert not isinstance(model[column].type, (JSON, Text)), f"{table}.{column} holds free content"
            assert not forbidden.search(column), f"{table}.{column}"


def test_role_sql_takes_everything_back_before_it_grants_columns() -> None:
    sql = readonly.role_sql(None, "techi")
    assert sql.index("owns objects") < sql.index("DROP OWNED BY techi_audit") < sql.index("GRANT SELECT (")
    assert sql.index("RESET ALL") < sql.index("SET statement_timeout")
    assert "GRANT SELECT ON" not in sql and "DEFAULT PRIVILEGES" not in sql and "'<redacted>'" in sql
    assert not re.search(r"GRANT (INSERT|UPDATE|DELETE|ALL)", sql)
    with pytest.raises(readonly.dbroles.Refused):
        readonly.role_sql(PASSWORD, "techi")


def test_every_query_is_one_bounded_count_over_listed_columns() -> None:
    for name, (_, sql) in readonly.QUERIES.items():
        assert ";" not in sql and "\\" not in sql and sql.startswith("SELECT "), name
        assert ("count(*)" in sql and "LIMIT" in sql) or name in ("migration", "size")
        if name not in ("migration", "size"):
            assert "now() - interval '{d} days'" in sql, name
    text = " ".join(sql for _, sql in readonly.QUERIES.values())
    for table, columns in readonly.READABLE.items():  # nothing is granted that no query needs
        assert f"FROM {table}" in text and all(re.search(rf"\b{c}\b", text) for c in columns), table


@posix_only
def test_a_query_runs_as_the_audit_role_and_the_password_stays_off_the_command_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[tuple[list[str], str]] = []

    def run(args: Sequence[str], stdin: str) -> Result:
        seen.append((list(args), stdin))
        return Result(0, "2026-12-22|f|3\n", "")

    code = readonly.main(["query", "fusion", "--days", "3"], stdin_run=run, environ=ENV, password_file=secret(tmp_path))
    out = capsys.readouterr()
    assert code == 0 and out.out == "day|regime_ok|rows\n2026-12-22|f|3\n"
    assert "BEGIN READ ONLY;\nSELECT " in seen[0][1] and seen[0][1].endswith(";\nROLLBACK;\n")
    assert "interval '3 days'" in seen[0][1]
    assert seen[0][0][-1] == readonly.ROLE and PASSWORD not in " ".join(seen[0][0]) + out.out + out.err


@posix_only
def test_a_second_call_waits_and_is_then_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import fcntl

    monkeypatch.setattr(readonly, "lock_file", lambda fd, _seconds: common.lock_file(fd, 0.1))
    with open(tmp_path / "lock", "w") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        assert readonly.main(["health"], run=lambda _a: pytest.fail("nothing may run")) == 2
    assert "still running" in capsys.readouterr().err
    assert readonly.main(["health"], run=lambda _a: Result(0, "{}", "")) == 0


@posix_only
def test_a_command_that_outlives_the_tool_keeps_the_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``timeout 1 sudo techi-readonly backups`` in a loop must not start one command after the other."""
    import fcntl
    import signal
    import subprocess
    import sys
    import time

    lock, started = tmp_path / "lock", tmp_path / "started"
    code = (f"from pathlib import Path\nfrom deploy.techi_ops import readonly\n"
            f"readonly.COMMANDS['health'] = (('sh', '-c', 'touch {started}; sleep 2'),)\n"
            f"readonly.main(['health'], lock=Path({str(lock)!r}))")  # fmt: skip
    tool = subprocess.Popen([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1])
    while not started.exists():
        assert tool.poll() is None
        time.sleep(0.02)
    tool.send_signal(signal.SIGKILL)
    tool.wait()
    with open(lock, "r+") as other:
        with pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        common.lock_file(other.fileno(), 10.0)  # free once the command ended


def test_the_api_log_shows_codes_and_never_a_message(capsys: pytest.CaptureFixture[str]) -> None:
    lines = [json.dumps({"ts": "2026-12-22T10:00:00.000Z", "level": "ERROR", "component": "maq_api.services.signal_paper",
                         "message": "closed at 4322, R=-0.8", "event": "paper_closed", "profit": -12.4, "status": 503,
                         "code": "refused at 4322", "error": {"type": "ValueError", "message": "stop 1.08455", "traceback": "x"}}),
             "Traceback: price 31.42", '["4322"]', "[" * 200_000, json.dumps({"event": "price/4322", "code": "4322"})]  # fmt: skip
    assert readonly.main(["logs", "api"], run=lambda _a: Result(0, "\n".join(lines), "")) == 0
    out = capsys.readouterr().out
    assert "event=paper_closed" in out and "error=ValueError" in out and "status=503" in out
    assert "code=<hidden>" in out and "(3 lines of another form are not shown)" in out
    assert not re.search(r"4322|0\.8|12\.4|1\.08|31\.42|closed at", out)


def test_the_worker_log_shows_the_time_and_a_known_phrase(capsys: pytest.CaptureFixture[str]) -> None:
    lines = ["2026-12-22T10:00:00Z leased job-1 screen abc on def (development)", "2026-12-22T10:00:05Z slot error (job-1):",
             "ValueError: close 4322.5", "campaign net 4322"]  # fmt: skip
    assert readonly.main(["logs", "worker"], run=lambda _a: Result(0, "\n".join(lines), "")) == 0
    assert capsys.readouterr().out == ("2026-12-22T10:00:00 leased\n2026-12-22T10:00:05 slot error\n"
                                       "(2 other lines are not shown)\n")  # fmt: skip


@posix_only
def test_an_incomplete_answer_says_so(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for rows, text in ((readonly.MAX_ROWS, "2026|f|1\n"), (3, "x" * 40_000 + "\n")):
        assert readonly.main(["query", "fusion"], stdin_run=lambda _a, _i, r=rows, x=text: Result(0, x * r, ""),
                             password_file=secret(tmp_path)) == 0  # fmt: skip
        out = capsys.readouterr().out.splitlines()
        assert "INCOMPLETE" in out[-1] and set(out[1:-1]) <= {text.strip()}


@pytest.mark.parametrize("action", ["plan", "apply", "verify", "revert"])
def test_the_agent_account_never_manages_its_own_role(action: str) -> None:
    def never(_args: Sequence[str], _stdin: str) -> Result:
        raise AssertionError("nothing may run")

    assert readonly.main(["role", action, "--execute"], stdin_run=never, environ=ENV) == 2


@pytest.mark.parametrize("argv", [["sql"], ["query", "profit"], ["query", "runs", "--days", "0"], ["query", "runs", "--days", "1;x"],
                                  ["logs", "postgres"], ["logs", "api", "--minutes", "0"], ["logs", "api;id"],
                                  ["shell"], ["health", "--dir", "/etc"], ["containers", "exec"]])  # fmt: skip
def test_nothing_from_the_caller_reaches_a_command(argv: list[str]) -> None:
    with pytest.raises(SystemExit):
        readonly.main(argv, run=lambda _a: pytest.fail("nothing may run"))


def test_every_fixed_command_only_reads(capsys: pytest.CaptureFixture[str]) -> None:
    ran: list[Sequence[str]] = []

    def run(args: Sequence[str]) -> Result:
        ran.append(args)
        return Result(0, "refused: reward/risk 0.61 at 4321.5, 12.5 %", "")

    for argv in (*([name] for name in readonly.COMMANDS), *(["logs", name] for name in readonly.LOGS)):
        assert readonly.main(argv, run=run) == 0
    assert "4321" not in capsys.readouterr().out
    reading = {"cat", "df", "free", "ps", "stats", "logs", "show", "--failed", "list-timers", "-u", "status"}
    assert all({args[0], args[1]} & reading for args in ran)


@pytest.mark.skipif(not os.environ.get("TECHI_READONLY_PG_CONTAINER"), reason="needs a migrated PostgreSQL container")
def test_round_trip_against_a_real_postgres(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                            capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    monkeypatch.setattr(readonly, "CONTAINER", os.environ["TECHI_READONLY_PG_CONTAINER"])
    password = secret(tmp_path)

    def call(*argv: str, agent: bool = False) -> int:
        return readonly.main(list(argv), environ=ENV if agent else {}, password_file=password)

    db = readonly.dbroles.Db(readonly.CONTAINER)

    def as_role(sql: str) -> int:
        return db.as_role(readonly.ROLE, PASSWORD, sql).returncode

    assert call("role", "apply", "--execute") == 0 == call("role", "apply", "--execute")  # idempotent
    try:
        assert call("role", "verify") == 0, capsys.readouterr().out
        for name in readonly.QUERIES:
            assert call("query", name, "--days", "31", agent=True) == 0, name
        for sql in ("SELECT * FROM signal_paper_trades", "SELECT run_id FROM signal_paper_trades",
                    "SELECT research_action FROM signals", "SELECT pg_read_file('/etc/passwd')"):  # fmt: skip
            assert as_role(sql) != 0, sql
        # every way around the column list is found by verify and taken back by the next apply
        assert db.owner(
            "CREATE SCHEMA probe; CREATE TABLE probe.quotes (price float); GRANT USAGE ON SCHEMA probe TO techi_audit;"
            "GRANT SELECT ON probe.quotes TO techi_audit; GRANT MAINTAIN ON signals TO techi_audit;"
            "GRANT CREATE ON SCHEMA public TO techi_audit; GRANT EXECUTE ON FUNCTION pg_read_file(text) TO techi_audit;"
            "GRANT SELECT ON pg_catalog.pg_statistic TO techi_audit; ALTER ROLE techi_audit CONNECTION LIMIT -1;"
            "CREATE FUNCTION probe.leak() RETURNS float LANGUAGE sql SECURITY DEFINER AS 'SELECT 1.0::float';"
            "GRANT EXECUTE ON FUNCTION pg_read_file(text) TO PUBLIC; GRANT SELECT ON pg_authid TO PUBLIC;"
            "GRANT SELECT (rolpassword) ON pg_authid TO PUBLIC;"
            "ALTER ROLE techi_audit SET statement_timeout = 0; ALTER ROLE techi_audit RESET default_transaction_read_only;"
        ).returncode == 0  # fmt: skip
        capsys.readouterr()
        assert call("role", "verify") == 1
        problems = " ".join(json.loads(capsys.readouterr().out)["problems"])
        for expected in ("probe.quotes.price", "signals:MAINTAIN", "CREATE in schema public", "probe.leak()", "pg_read_file(text)",
                         "pg_statistic", "connection limit", "PUBLIC EXECUTE on function pg_read_file(text)",
                         "PUBLIC SELECT on table pg_authid", "PUBLIC SELECT on column rolpassword of table pg_authid",
                         "default_transaction_read_only=on", "statement_timeout=0"):  # fmt: skip
            assert expected in problems, problems
        assert db.owner("SELECT to_regclass('public.techi_probe') IS NULL;").stdout.strip() == "t"  # verify leaves nothing
        assert db.owner("REVOKE EXECUTE ON FUNCTION pg_read_file(text) FROM PUBLIC; REVOKE SELECT ON pg_authid FROM PUBLIC;"
                        "REVOKE SELECT (rolpassword) ON pg_authid FROM PUBLIC;").returncode == 0  # fmt: skip
        assert call("role", "apply", "--execute") == 0 == call("role", "verify")
    finally:
        db.owner("DROP SCHEMA IF EXISTS probe CASCADE;")
        assert call("role", "revert", "--execute") == 0

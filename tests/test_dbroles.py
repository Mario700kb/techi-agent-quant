"""AQ #13: techi-dbroles builds a least-privilege application role and never leaks the password."""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

import pytest

from deploy.techi_ops import dbroles
from deploy.techi_ops.common import Result
from tools.ci.check_ci_policy import load_compose

ROOT = Path(__file__).resolve().parents[1]
GOOD_FACTS = (
    '{"role": {"rolsuper": false, "rolinherit": false, "rolcreaterole": false, "rolcreatedb": false, '
    '"rolcanlogin": true, "rolreplication": false, "rolbypassrls": false, "rolconnlimit": 20}, '
    '"memberships": 0, "owned": 0, "schema_create": false, "forbidden": [], '
    '"deletable": ["operator_sessions"], "updatable_columns": ["factory_campaigns.id", '
    '"operator_sessions.last_seen_at"]}'
)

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
        if stdin.startswith("SELECT count(*) FROM pg_roles"):
            return Result(0, "1\n", "")
        if "current_database()" in stdin:
            return Result(0, "techi\n", "")
        if "_append_only" in stdin and "pg_trigger" in stdin:
            return Result(0, "config_audit_events\nfactory_campaigns\nfactory_trials\n", "")
        if "has_column_privilege" in stdin:
            return Result(0, GOOD_FACTS, "")
        return Result(0, "", "")


def secret(tmp_path: Path, value: str = PASSWORD, mode: int = 0o600) -> Path:
    path = tmp_path / "app.pw"
    path.write_text(value + "\n")
    path.chmod(mode)
    return path


def test_apply_sql_is_least_privilege() -> None:
    tables = ["config_audit_events", "factory_campaigns", "factory_trials"]
    sql = dbroles.apply_sql("techi_app", None, tables, "techi")
    for fragment in ("NOSUPERUSER", "NOBYPASSRLS", "NOCREATEDB", "NOCREATEROLE", "NOREPLICATION",
                     "CONNECTION LIMIT 20 ",
                     "REVOKE UPDATE, DELETE ON config_audit_events FROM techi_app",
                     "REVOKE UPDATE, DELETE ON factory_trials FROM techi_app",
                     "REVOKE UPDATE, DELETE ON factory_campaigns FROM techi_app",
                     "GRANT UPDATE (id) ON factory_campaigns TO techi_app",
                     "REVOKE DELETE ON config_versions FROM techi_app",
                     "REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM techi_app",
                     "REVOKE CREATE ON SCHEMA public FROM techi_app",
                     "GRANT CONNECT ON DATABASE techi TO techi_app",
                     "SET LOCAL log_min_duration_statement = -1",
                     "SET LOCAL log_min_error_statement = panic", "'<redacted>'"):  # fmt: skip
        assert fragment in sql
    # the column grant comes after the table-level revoke, or the revoke would remove it
    assert sql.index("GRANT UPDATE (id)") > sql.index("REVOKE UPDATE, DELETE ON factory_campaigns")
    assert (
        "TRUNCATE" not in sql
        and "GRANT ALL" not in sql
        and "SUPERUSER " not in sql.replace("NOSUPERUSER", "")
    )


def test_apply_sql_refuses_a_cleartext_password() -> None:
    with pytest.raises(dbroles.Refused):
        dbroles.apply_sql("techi_app", PASSWORD, [], "techi")
    verifier = dbroles.scram_verifier(PASSWORD)
    assert "'" + verifier + "'" in dbroles.apply_sql("techi_app", verifier, [], "techi")


def test_scram_verifier_matches_rfc7677() -> None:
    import base64
    import hashlib
    import hmac

    salt = base64.b64decode("W22ZaJ0SNY7soEsUEjb6gQ==")
    verifier = dbroles.scram_verifier("pencil", salt=salt)
    head, keys = verifier.rsplit("$", 1)
    assert head == "SCRAM-SHA-256$4096:W22ZaJ0SNY7soEsUEjb6gQ=="
    server_key = base64.b64decode(keys.split(":")[1])
    nonce = "rOprNGfwEbeRWgbNEkqO%hvYDpWUa2RaTCAfuxFIlj)hNlF$k0"
    auth = (f"n=user,r=rOprNGfwEbeRWgbNEkqO,r={nonce},s=W22ZaJ0SNY7soEsUEjb6gQ==,i=4096,"
            f"c=biws,r={nonce}")  # fmt: skip
    signature = hmac.new(server_key, auth.encode(), hashlib.sha256).digest()
    assert base64.b64encode(signature).decode() == "6rriTRBi23WpRR/wtup+mMhUZUn/dB5nLTJRsjl95G4="


def test_identifiers_and_password_literal_are_safe() -> None:
    with pytest.raises(dbroles.Refused):
        dbroles.check_ident("techi_app; DROP TABLE x")
    with pytest.raises(dbroles.Refused):
        dbroles.apply_sql("x", None, ["bad name"], "techi")
    with pytest.raises(dbroles.Refused):
        dbroles.apply_sql("x", None, [], "techi; DROP")
    assert dbroles.quote_literal("a'b") == "'a''b'"


@pytest.mark.parametrize(
    ("value", "mode"),
    [(PASSWORD, 0o644), ("short", 0o600), ("", 0o600), (PASSWORD + " x", 0o600),
     (PASSWORD + "\n", 0o600), (" " + PASSWORD, 0o600)],
)  # fmt: skip
def test_password_file_rules(tmp_path: Path, value: str, mode: int) -> None:
    with pytest.raises(dbroles.Refused):
        dbroles.read_password(secret(tmp_path, value, mode))
    link = tmp_path / "link"
    link.symlink_to(secret(tmp_path))
    with pytest.raises(dbroles.Refused):
        dbroles.read_password(link)


def test_password_file_matches_the_api_rule(tmp_path: Path) -> None:
    path = secret(tmp_path)  # one trailing newline, as the API reads it
    assert dbroles.read_password(path) == PASSWORD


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
        and PASSWORD not in applied[0]
        and "PASSWORD 'SCRAM-SHA-256$4096:" in applied[0]
        and "GRANT CONNECT ON DATABASE techi" in applied[0]
    )
    assert all(PASSWORD not in " ".join(args) for args, _ in fake.calls)
    assert PASSWORD not in capsys.readouterr().out


REFUSED_PREFIXES = ("TRUNCATE", "ALTER TABLE", "CREATE TABLE", "UPDATE factory_trials",
                    "DELETE FROM config_audit", "UPDATE alembic", "UPDATE factory_campaigns",
                    "DELETE FROM config_versions", "DELETE FROM operator_passkeys",
                    "UPDATE operator_passkeys SET public_key")  # fmt: skip


def test_verify_maps_allowed_and_refused_probes() -> None:
    fake = Fake()

    def run(args: Sequence[str], stdin: str) -> Result:
        if "psql-as" not in args:
            return fake(args, stdin)
        statement = stdin.splitlines()[2]
        refused = statement.startswith(REFUSED_PREFIXES)
        return Result(3, "", "ERROR: permission denied") if refused else Result(0, "", "")

    report = dbroles.verify(dbroles.Db("pg", run=run), "techi_app", PASSWORD)
    assert all(r["ok"] for r in report), report
    assert len(report) == len(dbroles.PROBES) + len(dbroles.OPTIONAL_PROBES) + 1
    assert all(
        r.get("skipped") for r in report[len(dbroles.PROBES) + 1 :]
    )  # tables absent in the fake


def test_verify_runs_the_research_probes_when_the_tables_exist() -> None:
    fake = Fake()
    tables = {t for t, *_ in dbroles.OPTIONAL_PROBES}

    def run(args: Sequence[str], stdin: str) -> Result:
        if "psql-as" in args:
            statement = stdin.splitlines()[2]
            refused = statement.startswith(
                (
                    *REFUSED_PREFIXES,
                    "DELETE FROM research",
                    "UPDATE research",
                    "TRUNCATE research",
                    "UPDATE execution",
                    "DELETE FROM execution",
                    "DELETE FROM terminal",
                    "UPDATE terminal",
                    "DELETE FROM trading",
                    "DELETE FROM scalp",
                    "UPDATE scalp_events",
                )
            )
            return Result(3, "", "ERROR: permission denied") if refused else Result(0, "", "")
        if "relname IN" in stdin:
            return Result(0, "\n".join(sorted(tables)) + "\n", "")
        return fake(args, stdin)

    report = dbroles.verify(dbroles.Db("pg", run=run), "techi_app", PASSWORD)
    research = [r for r in report if r["probe"] in {p[1] for p in dbroles.OPTIONAL_PROBES}]
    assert len(research) == len(dbroles.OPTIONAL_PROBES) and all(
        r["ok"] and not r.get("skipped") for r in research
    )

    def lax(args: Sequence[str], stdin: str) -> Result:
        # a superuser-like role passes everything: refusals must fail
        return fake(args, stdin) if "psql-as" not in args else Result(0, "", "")

    assert not all(
        r["ok"] for r in dbroles.verify(dbroles.Db("pg", run=lax), "techi_app", PASSWORD)
    )


def test_catalog_findings_catch_every_breach() -> None:
    import json

    facts = json.loads(GOOD_FACTS)
    tables = ["config_audit_events", "factory_campaigns"]
    assert dbroles.catalog_findings(facts, tables) == []
    facts["role"].update(rolsuper=True, rolconnlimit=-1, rolinherit=True)
    facts.update(memberships=1, owned=2, schema_create=True, forbidden=["x:TRUNCATE"],
                 deletable=["config_versions", "config_audit_events", "alembic_version"],
                 updatable_columns=["factory_campaigns.name", "config_audit_events.id"])  # fmt: skip
    problems = dbroles.catalog_findings(facts, tables)
    assert len(problems) == 12, problems
    assert dbroles.catalog_findings({}, tables) == ["role missing"]


def test_passkey_table_is_no_delete_and_column_limited() -> None:
    """OD-36 A: no DELETE and UPDATE of the mutable columns only, applied only when 0017a exists."""
    import json

    sql = dbroles.apply_sql("techi_app", None, ["config_audit_events"], "techi")
    assert "to_regclass(''public.operator_passkeys'')" not in sql  # quoted once, inside DO
    assert "to_regclass('public.operator_passkeys') IS NOT NULL" in sql
    assert "EXECUTE 'REVOKE DELETE ON operator_passkeys FROM techi_app;'" in sql
    assert ("REVOKE UPDATE ON operator_passkeys FROM techi_app; GRANT UPDATE (label, sign_count, "
            "backed_up, last_used_at, revoked_at) ON operator_passkeys TO techi_app;") in sql  # fmt: skip
    facts = json.loads(GOOD_FACTS)
    facts.update(deletable=["operator_passkeys"],
                 updatable_columns=["operator_passkeys.sign_count", "operator_passkeys.public_key"])  # fmt: skip
    assert dbroles.catalog_findings(facts, []) == [
        "DELETE allowed on operator_passkeys", "UPDATE allowed on operator_passkeys.public_key"]  # fmt: skip


def test_revert_refuses_while_connected(capsys: pytest.CaptureFixture[str]) -> None:
    fake = Fake({"pg_stat_activity": Result(0, "3\n", "")})
    assert dbroles.main(["revert", "--execute"], run=fake) == 2
    assert "still has 3 connection" in capsys.readouterr().err
    assert not any("DROP ROLE" in stdin for _, stdin in fake.calls)


def test_revert_refuses_a_missing_role_and_check_api_bad_output(
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake = Fake({"SELECT count(*) FROM pg_roles": Result(0, "0\n", "")})
    assert dbroles.main(["revert", "--execute"], run=fake) == 2
    assert "does not exist" in capsys.readouterr().err

    def run(args: Sequence[str], stdin: str) -> Result:
        if list(args[:2]) == ["docker", "inspect"]:
            return Result(0, "172.30.0.3\n", "")
        return Result(0, "not json", "")

    assert dbroles.main(["check-api"], run=run) == 2
    assert "unexpected" in capsys.readouterr().err


def test_revert_commits_nologin_then_rechecks_inside_the_transaction() -> None:
    sql = dbroles.revert_sql("techi_app", "techi")
    lines = sql.splitlines()
    assert lines[0] == "ALTER ROLE techi_app NOLOGIN;" and lines[1] == "BEGIN;"
    assert "pg_stat_activity" in lines[2] and "RAISE EXCEPTION" in lines[2]
    assert sql.index("DROP OWNED BY techi_app") < sql.index("DROP ROLE techi_app")


@pytest.mark.parametrize(
    ("counts", "code"),
    [('{"sessions": 4, "as_role": 4, "superuser": 0}', 0),
     ('{"sessions": 4, "as_role": 3, "superuser": 1}', 1),
     ('{"sessions": 0, "as_role": 0, "superuser": 0}', 1)],
)  # fmt: skip
def test_check_api_requires_every_api_session_on_the_role(counts: str, code: int) -> None:
    calls: list[tuple[list[str], str]] = []

    def run(args: Sequence[str], stdin: str) -> Result:
        calls.append((list(args), stdin))
        if list(args[:2]) == ["docker", "inspect"]:
            return Result(0, "172.30.0.3 172.31.0.5 \n", "")
        return Result(0, counts, "")

    assert dbroles.main(["check-api"], run=run) == code
    query = calls[-1][1]
    assert "'172.30.0.3'::inet, '172.31.0.5'::inet" in query and "usename = 'techi_app'" in query


def test_overlay_replaces_the_api_secrets_without_the_owner_password() -> None:
    base = load_compose(ROOT / "compose.yaml")["services"]["api"]["secrets"]
    mt5 = load_compose(ROOT / "compose.onprem.mt5.yaml")["services"]["api"]["secrets"]
    raw = (ROOT / "compose.onprem.db-app-role.yaml").read_text()
    assert "secrets: !override" in raw
    api = load_compose(ROOT / "compose.onprem.db-app-role.yaml")["services"]["api"]
    expected = [s for s in [*base, *mt5] if s != "techi_db_password"]
    assert api["secrets"] == ["techi_db_app_password", *expected]
    assert "techi_app@" in api["environment"]["MAQ_API_DATABASE_URL"]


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


@pytest.mark.skipif(
    not os.environ.get("TECHI_DBROLES_PG_CONTAINER"),
    reason="needs a throw-away PostgreSQL container at schema head (TECHI_DBROLES_PG_CONTAINER)",
)
def test_round_trip_against_a_real_postgres(tmp_path: Path) -> None:
    container = os.environ["TECHI_DBROLES_PG_CONTAINER"]
    role = "techi_app_it"
    base = ["--container", container, "--role", role]
    pw = secret(tmp_path)
    assert dbroles.main([*base, "apply", "--password-file", str(pw), "--execute"]) == 0
    try:
        assert dbroles.main([*base, "verify", "--password-file", str(pw)]) == 0
    finally:
        assert dbroles.main([*base, "revert", "--execute"]) == 0

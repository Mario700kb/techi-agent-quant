"""``techi-dbroles``: PostgreSQL role separation and lock-wait logging (AQ #13, A0 M-07/M-25).

Host tool, standard library only, dry run unless ``--execute``. It talks to the database through
``docker exec -i <container> psql`` as the owner role (the container's POSTGRES_USER), reading the
owner password from the container's own secret file. Every statement is sent on stdin, never on a
command line; the application password is read from a root-only file and never printed.

``plan``        the SQL ``apply`` would run (password redacted) and the detected append-only tables
``apply``       create or update the application role: LOGIN, NOSUPERUSER, NOBYPASSRLS, no CREATEDB /
                CREATEROLE / REPLICATION; SELECT/INSERT/UPDATE/DELETE on ordinary tables, SELECT and
                INSERT only on append-only tables (those with a ``<table>_append_only`` trigger),
                SELECT only on ``alembic_version``, no DELETE on ``config_versions``, UPDATE of the id
                column only on ``factory_campaigns`` (its row lock); sequences USAGE/SELECT; no
                TRUNCATE, no DDL. The server receives a SCRAM-SHA-256 verifier, never the password.
                Idempotent: run it again after every migration (new tables, new append-only tables).
``verify``      connects AS the application role and proves the boundary: not a superuser; TRUNCATE,
                DISABLE TRIGGER, UPDATE/DELETE on an append-only table and CREATE TABLE are refused;
                SELECT, INSERT and UPDATE of an ordinary table are allowed (all in rolled-back
                transactions), and checks the catalog (attributes, memberships, ownership, per-table
                TRUNCATE / TRIGGER / REFERENCES / DELETE / column UPDATE).
``check-api``   post-deploy: every connection from the API container authenticates as the role and
                none is a superuser.
``revert``      NOLOGIN first (committed), then re-check connections, revoke, DROP OWNED, DROP ROLE.
``lock-waits``  ``on`` / ``off`` / ``status``: ``ALTER SYSTEM SET log_lock_waits = on`` or
                ``ALTER SYSTEM RESET log_lock_waits``, then ``pg_reload_conf()`` (no restart).

The API switches to the application role only through ``compose.onprem.db-app-role.yaml``; the
``migrate`` and ``backup`` services keep the owner role. ``restore`` (pg_restore --no-privileges)
drops every grant: run ``apply`` again after a restore, before the API is switched to the new database.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from deploy.techi_ops.common import Result

StdinRunner = Callable[[Sequence[str], str], Result]


def run_with_input(args: Sequence[str], stdin: str, pass_fds: Sequence[int] = ()) -> Result:
    """argv list, shell=False; SQL and secrets travel on stdin only, never on a command line."""
    completed = subprocess.run(list(args), input=stdin, capture_output=True, text=True, check=False, pass_fds=pass_fds)  # noqa: S603
    return Result(completed.returncode, completed.stdout, completed.stderr)


APP_ROLE = "techi_app"
IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
OWNER_PSQL = (
    'PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")" exec psql -h 127.0.0.1 -U "$POSTGRES_USER" '
    '-d "$POSTGRES_DB" -X -q -At -v ON_ERROR_STOP=1 -f -'
)
# The application password is the first stdin line; the rest of stdin is the SQL.
APP_PSQL = (
    'IFS= read -r PGPASSWORD; export PGPASSWORD; exec psql -h 127.0.0.1 -U "$1" '
    '-d "$POSTGRES_DB" -X -q -At -v ON_ERROR_STOP=1 -f -'
)
APPEND_ONLY_SQL = (
    "SELECT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE NOT t.tgisinternal AND n.nspname = 'public' AND t.tgname = c.relname || '_append_only' "
    "ORDER BY 1;"
)
# Tables whose rows are never deleted but whose status may change (config_versions, 0016;
# operator_passkeys, 0017a: a removal sets revoked_at).
NO_DELETE_TABLES = (
    "config_versions",
    "operator_passkeys",
    "research_jobs",
    "trading_terminals",
    "terminal_account_bindings",
    "scalp_account",
    "scalp_days",
    "scalp_positions",
)  # research_jobs: IRE-2, 0019; terminals and bindings: 0021; scalp_*: 0026 (guarded, never deleted)
# Tables the application role may UPDATE only in these columns (OD-36 A: a passkey's identity and
# public key never change; the 0017a trigger refuses it for every writer as well).
COLUMN_UPDATE_ONLY = {
    "operator_passkeys": ("label", "sign_count", "backed_up", "last_used_at", "revoked_at"),
    # 0021: a terminal's descriptive fields and its installed flag; a binding is only ever closed (unbound_at)
    "trading_terminals": ("label", "installed", "broker_name", "broker_server", "service"),
    "terminal_account_bindings": ("unbound_at",),
}
# Tables newer than some supported schemas: their statements run only when the table exists.
OPTIONAL_TABLES = frozenset({
    "operator_passkeys", "research_jobs", "trading_terminals", "terminal_account_bindings",
    "account_risk_limits", "execution_orders", "execution_deals", "account_position_snapshots",
    "scalp_account", "scalp_days", "scalp_positions",
})  # fmt: skip  # research_* (0020): append-only, detected; 0021 tables listed for the guarded statements
# Append-only tables the API row-locks (SELECT ... FOR UPDATE needs an UPDATE privilege): only the
# id column is granted, so the lock works and the append-only trigger still refuses every update.
ROW_LOCKED = {"factory_campaigns": "id"}  # factory/generator.py reserve()
CONNECTION_LIMIT = 20


class Refused(Exception):
    pass


@dataclass
class Db:
    container: str
    run: StdinRunner = run_with_input

    def owner(self, sql: str) -> Result:
        return self._exec(["sh", "-c", OWNER_PSQL], sql)

    def as_role(self, role: str, password: str, sql: str) -> Result:
        return self._exec(["sh", "-c", APP_PSQL, "psql-as", role], f"{password}\n{sql}")

    def _exec(self, command: list[str], stdin: str) -> Result:
        return self.run(["docker", "exec", "-i", self.container, *command], stdin)


def check_ident(name: str) -> str:
    if not IDENT.fullmatch(name):
        raise Refused(f"invalid identifier: {name!r}")
    return name


PASSWORD_CHARS = re.compile(r"^[A-Za-z0-9._~+/=-]{24,128}$")


def read_password(path: Path) -> str:
    """A root-only secret file: regular, not a symlink, mode 0400/0600, one line.

    Same rule as the API's ``secret_files.read_secret_file`` (one trailing newline removed, nothing
    else trimmed), restricted to printable ASCII without spaces so both sides read the same bytes and
    SASLprep leaves the password unchanged (the SCRAM verifier is computed here).
    """
    if path.is_symlink() or not path.is_file():
        raise Refused("the password file must be a regular file")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise Refused("the password file must not be readable by group or others")
    value = path.read_text().removesuffix("\n").removesuffix("\r")
    if not PASSWORD_CHARS.fullmatch(value):
        raise Refused("the password must be one line of 24-128 characters [A-Za-z0-9._~+/=-]")
    return value


def scram_verifier(password: str, salt: bytes | None = None, iterations: int = 4096) -> str:
    """PostgreSQL's SCRAM-SHA-256 verifier: the server stores it as-is and never sees the password."""
    salt = salt if salt is not None else os.urandom(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()

    def b64(raw: bytes) -> str:
        return base64.b64encode(raw).decode()

    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def append_only_tables(db: Db) -> list[str]:
    result = db.owner(APPEND_ONLY_SQL)
    if result.returncode != 0:
        raise Refused("could not read the append-only tables")
    return [check_ident(line.strip()) for line in result.stdout.splitlines() if line.strip()]


def quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def apply_sql(role: str, verifier: str | None, append_only: Sequence[str], database: str) -> str:
    """``verifier`` is a SCRAM-SHA-256 verifier (never the password); ``None`` renders a redacted plan."""
    role, database = check_ident(role), check_ident(database)
    if verifier is not None and not verifier.startswith("SCRAM-SHA-256$"):
        raise Refused("apply needs a SCRAM-SHA-256 verifier, never a password")
    secret = quote_literal(verifier) if verifier is not None else "'<redacted>'"
    # role passed check_ident (^[a-z_][a-z0-9_]{0,62}$): safe to interpolate as an identifier
    exists = f"SELECT 1 FROM pg_roles WHERE rolname = '{role}'"  # noqa: S608
    create_if_missing = (
        f"DO $$ BEGIN IF NOT EXISTS ({exists}) THEN CREATE ROLE {role}; END IF; END $$;"
    )
    lines = [
        "BEGIN;",
        # Neither a slow-statement nor an error log line may carry the role statement.
        "SET LOCAL log_min_duration_statement = -1;",
        "SET LOCAL log_statement = 'none';",
        "SET LOCAL log_min_error_statement = panic;",
        create_if_missing,
        f"ALTER ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION "
        f"NOBYPASSRLS CONNECTION LIMIT {CONNECTION_LIMIT} PASSWORD {secret};",
        f"GRANT CONNECT ON DATABASE {database} TO {role};",
        f"REVOKE CREATE ON SCHEMA public FROM {role};",
        f"GRANT USAGE ON SCHEMA public TO {role};",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role};",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role};",
        f"REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {role};",
    ]
    lines += [f"REVOKE UPDATE, DELETE ON {check_ident(t)} FROM {role};" for t in append_only]
    lines += [_when_exists(t, f"REVOKE DELETE ON {t} FROM {role};") for t in NO_DELETE_TABLES]
    for table, columns in COLUMN_UPDATE_ONLY.items():
        cols = ", ".join(check_ident(c) for c in columns)
        lines.append(_when_exists(table, f"REVOKE UPDATE ON {check_ident(table)} FROM {role};"
                                         f" GRANT UPDATE ({cols}) ON {table} TO {role};"))  # fmt: skip
    lines += [
        f"GRANT UPDATE ({column}) ON {table} TO {role};"
        for table, column in ROW_LOCKED.items()
        if table in append_only
    ]
    lines += [
        f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role};",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role};",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role};",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {role};",
        "COMMIT;",
    ]
    return "\n".join(lines) + "\n"


def _when_exists(table: str, statements: str) -> str:
    """``statements`` as is, or (for a table newer than some schemas) only when the table exists."""
    if table not in OPTIONAL_TABLES:
        return statements
    # table and every identifier in statements passed check_ident: safe to embed
    quoted = statements.replace("'", "''")
    return (f"DO $$ BEGIN IF to_regclass('public.{check_ident(table)}') IS NOT NULL THEN "
            f"EXECUTE '{quoted}'; END IF; END $$;")  # fmt: skip


def revert_sql(role: str, database: str) -> str:
    """Step 1 commits NOLOGIN (no new session can start); step 2 re-checks, then drops."""
    role, database = check_ident(role), check_ident(database)
    # role passed check_ident above
    busy = f"SELECT count(*) FROM pg_stat_activity WHERE usename = '{role}'"  # noqa: S608
    return "\n".join([
        f"ALTER ROLE {role} NOLOGIN;",
        "BEGIN;",
        f"DO $$ BEGIN IF ({busy}) > 0 THEN RAISE EXCEPTION '{role} still has connections'; END IF; END $$;",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {role};",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM {role};",
        f"REVOKE ALL ON DATABASE {database} FROM {role};",
        f"DROP OWNED BY {role};",
        f"DROP ROLE {role};",
        "COMMIT;",
    ]) + "\n"  # fmt: skip


def database_name(db: Db) -> str:
    result = db.owner("SELECT current_database();")
    if result.returncode != 0:
        raise Refused("could not read the database name")
    return check_ident(result.stdout.strip())


# Each probe runs in its own rolled-back transaction as the application role.
PROBES: list[tuple[str, str, bool]] = [
    (
        "not_superuser",
        "DO $$ BEGIN IF (SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user) "
        "THEN RAISE EXCEPTION 'privileged role'; END IF; END $$;",
        True,
    ),
    ("select_ok", "SELECT count(*) FROM operator_sessions;", True),
    ("update_mutable_ok", "UPDATE operator_sessions SET last_seen_at = last_seen_at WHERE false;", True),
    ("insert_append_only_ok", "INSERT INTO config_audit_events SELECT * FROM config_audit_events WHERE false;",
     True),
    ("truncate_refused", "TRUNCATE config_audit_events;", False),
    ("disable_trigger_refused", "ALTER TABLE config_audit_events DISABLE TRIGGER ALL;", False),
    ("update_append_only_refused", "UPDATE factory_trials SET id = id WHERE false;", False),
    ("delete_append_only_refused", "DELETE FROM config_audit_events WHERE false;", False),
    ("ddl_refused", "CREATE TABLE techi_dbroles_probe (id int);", False),
    ("alembic_write_refused", "UPDATE alembic_version SET version_num = version_num WHERE false;", False),
    ("factory_campaign_row_lock_ok", "SELECT id FROM factory_campaigns WHERE false FOR UPDATE;", True),
    ("factory_campaign_update_refused", "UPDATE factory_campaigns SET name = name WHERE false;", False),
    ("config_versions_delete_refused", "DELETE FROM config_versions WHERE false;", False),
    # OD-36 A (schema 0017a and later)
    ("passkey_use_update_ok",
     "UPDATE operator_passkeys SET sign_count = sign_count, last_used_at = last_used_at WHERE false;", True),
    ("passkey_key_update_refused", "UPDATE operator_passkeys SET public_key = public_key WHERE false;", False),
    ("passkey_delete_refused", "DELETE FROM operator_passkeys WHERE false;", False),
]  # fmt: skip
# Probes on tables newer than some supported schemas: run only when the table exists (else recorded as skipped).
# research_jobs: IRE-2, 0019; research_*: A4-1, 0020 (append-only: SELECT / INSERT only, no new privilege).
OPTIONAL_PROBES: list[tuple[str, str, str, bool]] = [
    ("research_jobs", "research_jobs_delete_refused", "DELETE FROM research_jobs WHERE false;", False),
    ("research_evidence", "research_evidence_insert_ok",
     "INSERT INTO research_evidence SELECT * FROM research_evidence WHERE false;", True),
    ("research_evidence", "research_evidence_update_refused", "UPDATE research_evidence SET net = net WHERE false;",
     False),
    ("research_evidence", "research_evidence_delete_refused", "DELETE FROM research_evidence WHERE false;", False),
    ("research_evidence", "research_evidence_truncate_refused", "TRUNCATE research_evidence_trades, research_evidence;",
     False),
    ("research_evidence_trades", "research_trades_update_refused",
     "UPDATE research_evidence_trades SET net = net WHERE false;", False),
    ("research_package_issues", "research_issues_delete_refused", "DELETE FROM research_package_issues WHERE false;",
     False),
    ("research_legacy_evidence", "research_legacy_update_refused",
     "UPDATE research_legacy_evidence SET learning_eligible = learning_eligible WHERE false;", False),
    # 0021 multi-terminal (append-only ledgers; guarded registry and bindings)
    ("execution_deals", "execution_deals_insert_ok",
     "INSERT INTO execution_deals SELECT * FROM execution_deals WHERE false;", True),
    ("execution_deals", "execution_deals_update_refused", "UPDATE execution_deals SET profit = profit WHERE false;",
     False),
    ("execution_deals", "execution_deals_delete_refused", "DELETE FROM execution_deals WHERE false;", False),
    ("terminal_account_bindings", "bindings_delete_refused", "DELETE FROM terminal_account_bindings WHERE false;",
     False),
    ("terminal_account_bindings", "bindings_account_update_refused",
     "UPDATE terminal_account_bindings SET account_id = account_id WHERE false;", False),
    ("trading_terminals", "terminals_delete_refused", "DELETE FROM trading_terminals WHERE false;", False),
    # 0026 Scalping Experimental PAPER (virtual account: never deleted; its events and experiments are append-only)
    ("scalp_positions", "scalp_position_update_ok", "UPDATE scalp_positions SET status = status WHERE false;", True),
    ("scalp_positions", "scalp_positions_delete_refused", "DELETE FROM scalp_positions WHERE false;", False),
    ("scalp_days", "scalp_days_delete_refused", "DELETE FROM scalp_days WHERE false;", False),
    ("scalp_events", "scalp_events_update_refused", "UPDATE scalp_events SET code = code WHERE false;", False),
]  # fmt: skip


def existing_tables(db: Db, names: Sequence[str]) -> set[str]:
    listed = ", ".join(f"'{check_ident(n)}'" for n in sorted(set(names)))
    # every name passed check_ident
    result = db.owner(f"SELECT relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "  # noqa: S608
                      f"WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND relname IN ({listed});")  # fmt: skip
    if result.returncode != 0:
        return set()
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def catalog_sql(role: str) -> str:
    """Owner-side facts about the role, as one JSON document (read only)."""
    role = check_ident(role)
    # role passed check_ident; every value below is a catalog read
    return f"""SELECT json_build_object(
 'role', (SELECT row_to_json(r) FROM (SELECT rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin,
    rolreplication, rolbypassrls, rolconnlimit FROM pg_roles WHERE rolname = '{role}') r),
 'memberships', (SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid IN (m.member, m.roleid)
    WHERE r.rolname = '{role}'),
 'owned', (SELECT count(*) FROM pg_shdepend d JOIN pg_roles r ON r.oid = d.refobjid
    WHERE r.rolname = '{role}' AND d.deptype = 'o'),
 'schema_create', has_schema_privilege('{role}', 'public', 'CREATE'),
 'forbidden', (SELECT coalesce(json_agg(c.relname || ':' || p), '[]') FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
    CROSS JOIN unnest(ARRAY['TRUNCATE', 'TRIGGER', 'REFERENCES']) p
    WHERE c.relkind IN ('r', 'p') AND has_table_privilege('{role}', c.oid, p)),
 'deletable', (SELECT coalesce(json_agg(c.relname ORDER BY c.relname), '[]') FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
    WHERE c.relkind IN ('r', 'p') AND has_table_privilege('{role}', c.oid, 'DELETE')),
 'updatable_columns', (SELECT coalesce(json_agg(c.relname || '.' || a.attname ORDER BY 1), '[]')
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'
    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    WHERE c.relkind IN ('r', 'p') AND has_column_privilege('{role}', c.oid, a.attnum, 'UPDATE'))
);"""  # noqa: S608


def catalog_findings(facts: dict[str, object], append_only: Sequence[str]) -> list[str]:
    """Every breach of the boundary the catalog shows; empty means the role is as designed."""
    problems: list[str] = []
    role = facts.get("role")
    if not isinstance(role, dict):
        return ["role missing"]
    for flag in (
        "rolsuper",
        "rolcreaterole",
        "rolcreatedb",
        "rolreplication",
        "rolbypassrls",
        "rolinherit",
    ):
        if role.get(flag):
            problems.append(f"{flag} is set")
    if not role.get("rolcanlogin"):
        problems.append("role cannot log in")
    if role.get("rolconnlimit") != CONNECTION_LIMIT:
        problems.append(f"connection limit is {role.get('rolconnlimit')}, not {CONNECTION_LIMIT}")
    if facts.get("memberships"):
        problems.append("role has memberships")
    if facts.get("owned"):
        problems.append("role owns objects")
    if facts.get("schema_create"):
        problems.append("role may CREATE in schema public")
    for item in facts.get("forbidden") or []:  # type: ignore[attr-defined]
        problems.append(f"forbidden privilege {item}")
    protected = set(append_only) | set(NO_DELETE_TABLES) | {"alembic_version"}
    for table in facts.get("deletable") or []:  # type: ignore[attr-defined]
        if table in protected:
            problems.append(f"DELETE allowed on {table}")
    allowed = {f"{t}.{c}" for t, c in ROW_LOCKED.items()}
    for column in facts.get("updatable_columns") or []:  # type: ignore[attr-defined]
        table = str(column).split(".", 1)[0]
        if table in set(append_only) | {"alembic_version"} and column not in allowed:
            problems.append(f"UPDATE allowed on {column}")
        limited = COLUMN_UPDATE_ONLY.get(table)
        if limited is not None and str(column).split(".", 1)[1] not in limited:
            problems.append(f"UPDATE allowed on {column}")
    return problems


def verify(db: Db, role: str, password: str) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []
    facts = db.owner(catalog_sql(role))
    try:
        parsed = json.loads(facts.stdout) if facts.returncode == 0 else {}
    except ValueError:
        parsed = {}
    problems = (
        catalog_findings(parsed, append_only_tables(db)) if parsed else ["catalog unreadable"]
    )
    results.append({"probe": "catalog", "ok": not problems, "expected": "as designed",
                    "problems": problems})  # fmt: skip
    for name, statement, should_pass in PROBES:
        outcome = db.as_role(role, password, f"BEGIN;\n{statement}\nROLLBACK;\n")
        passed = outcome.returncode == 0
        denied = "permission denied" in outcome.stderr or "must be owner" in outcome.stderr
        ok = passed if should_pass else (not passed and denied)
        results.append(
            {"probe": name, "ok": ok, "expected": "allowed" if should_pass else "refused"}
        )
    present = existing_tables(db, [table for table, *_ in OPTIONAL_PROBES])
    for table, name, statement, should_pass in OPTIONAL_PROBES:
        expected = "allowed" if should_pass else "refused"
        if table not in present:
            results.append(
                {"probe": name, "ok": True, "expected": expected, "skipped": f"{table} absent"}
            )
            continue
        outcome = db.as_role(role, password, f"BEGIN;\n{statement}\nROLLBACK;\n")
        passed = outcome.returncode == 0
        denied = "permission denied" in outcome.stderr or "must be owner" in outcome.stderr
        results.append({"probe": name, "ok": passed if should_pass else (not passed and denied),
                        "expected": expected})  # fmt: skip
    return results


def lock_waits_sql(action: str) -> str:
    if action == "on":
        return "ALTER SYSTEM SET log_lock_waits = on;\nSELECT pg_reload_conf();\n"
    if action == "off":
        return "ALTER SYSTEM RESET log_lock_waits;\nSELECT pg_reload_conf();\n"
    raise Refused(f"unknown lock-waits action {action!r}")


def api_connections_sql(role: str, addresses: Sequence[str]) -> str:
    """Who the API container's connections authenticate as (owner-side, read only)."""
    role = check_ident(role)
    for address in addresses:
        if not re.fullmatch(r"[0-9a-f:.]{2,45}", address):
            raise Refused(f"invalid address {address!r}")
    listed = ", ".join(f"'{a}'::inet" for a in addresses)
    return (
        "SELECT json_build_object('sessions', count(*), "  # noqa: S608
        f"'as_role', count(*) FILTER (WHERE a.usename = '{role}'), "
        "'superuser', count(*) FILTER (WHERE r.rolsuper)) "
        "FROM pg_stat_activity a JOIN pg_roles r ON r.oid = a.usesysid "
        f"WHERE a.client_addr IN ({listed});"
    )


LOCK_WAITS_STATUS = (
    "SELECT json_build_object('log_lock_waits', current_setting('log_lock_waits'), "
    "'source', (SELECT source FROM pg_settings WHERE name = 'log_lock_waits'), "
    "'deadlock_timeout', current_setting('deadlock_timeout'));"
)


def main(argv: Sequence[str] | None = None, run: StdinRunner = run_with_input) -> int:
    parser = argparse.ArgumentParser(prog="techi-dbroles", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    parser.add_argument("--container", default="techi-postgres-1")
    parser.add_argument("--role", default=APP_ROLE)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    for name in ("apply", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--password-file", required=True, type=Path)
        if name == "apply":
            p.add_argument("--execute", action="store_true")
    check = sub.add_parser("check-api", help="post-deploy: the API connects only as the role")
    check.add_argument("--api-container", default="techi-api-1")
    revert = sub.add_parser("revert")
    revert.add_argument("--execute", action="store_true")
    locks = sub.add_parser("lock-waits")
    locks.add_argument("action", choices=["on", "off", "status"])
    locks.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    db = Db(args.container, run=run)
    try:
        role = check_ident(args.role)
        if args.command == "plan":
            tables = append_only_tables(db)
            print(apply_sql(role, None, tables, database_name(db)), end="")
            print(json.dumps({"append_only_tables": tables}))
            return 0
        if args.command == "apply":
            password = read_password(args.password_file)
            tables = append_only_tables(db)
            database = database_name(db)
            if not args.execute:
                print(apply_sql(role, None, tables, database), end="")
                print("techi-dbroles: DRY RUN (add --execute)")
                return 0
            result = db.owner(apply_sql(role, scram_verifier(password), tables, database))
            if result.returncode != 0:
                print("techi-dbroles: apply FAILED (transaction rolled back)", file=sys.stderr)
                return 1
            print(json.dumps({"applied": role, "append_only_tables": len(tables)}))
            return 0
        if args.command == "verify":
            report = verify(db, role, read_password(args.password_file))
            print(json.dumps({"role": role, "probes": report}, indent=2))
            return 0 if all(r["ok"] for r in report) else 1
        if args.command == "check-api":
            inspect = run(["docker", "inspect", "-f",
                           "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}",
                           args.api_container], "")  # fmt: skip
            addresses = inspect.stdout.split() if inspect.returncode == 0 else []
            if not addresses:
                raise Refused("could not read the API container's addresses")
            result = db.owner(api_connections_sql(role, addresses))
            if result.returncode != 0:
                raise Refused("could not read pg_stat_activity")
            try:
                counts = json.loads(result.stdout)
            except ValueError as error:
                raise Refused("unexpected pg_stat_activity output") from error
            ok = counts["sessions"] > 0 and counts["as_role"] == counts["sessions"]
            ok = ok and counts["superuser"] == 0
            print(json.dumps({"role": role, **counts, "ok": ok}))
            return 0 if ok else 1
        if args.command == "revert":
            # role passed check_ident (^[a-z_][a-z0-9_]{0,62}$) above
            known = db.owner(f"SELECT count(*) FROM pg_roles WHERE rolname = '{role}';")  # noqa: S608
            if known.returncode != 0 or known.stdout.strip() != "1":
                raise Refused(f"role {role} does not exist (nothing to revert)")
            busy = db.owner(f"SELECT count(*) FROM pg_stat_activity WHERE usename = '{role}';")  # noqa: S608
            if busy.returncode != 0:
                raise Refused("could not read pg_stat_activity")
            if busy.stdout.strip() not in ("", "0"):
                raise Refused(
                    f"{role} still has {busy.stdout.strip()} connection(s); switch the API back first"
                )
            sql = revert_sql(role, database_name(db))
            if not args.execute:
                print(sql, end="")
                print("techi-dbroles: DRY RUN (add --execute)")
                return 0
            if db.owner(sql).returncode != 0:
                print("techi-dbroles: revert FAILED; the role may be NOLOGIN (apply re-enables it)",
                      file=sys.stderr)  # fmt: skip
                return 1
            return 0
        if args.command == "lock-waits":
            if args.action == "status" or not args.execute:
                if args.action != "status":
                    print(lock_waits_sql(args.action), end="")
                    print("techi-dbroles: DRY RUN (add --execute)")
                result = db.owner(LOCK_WAITS_STATUS)
                print(result.stdout.strip())
                return 0 if result.returncode == 0 else 1
            result = db.owner(lock_waits_sql(args.action))
            status = db.owner(LOCK_WAITS_STATUS)
            print(status.stdout.strip())
            return 0 if result.returncode == 0 else 1
    except Refused as error:
        print(f"techi-dbroles: REFUSED: {error}", file=sys.stderr)
        return 2
    return 2

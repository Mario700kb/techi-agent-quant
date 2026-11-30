"""``techi-dbroles``: PostgreSQL role separation and lock-wait logging (AQ #13, A0 M-07/M-25).

Host tool, standard library only, dry run unless ``--execute``. It talks to the database through
``docker exec -i <container> psql`` as the owner role (the container's POSTGRES_USER), reading the
owner password from the container's own secret file. Every statement is sent on stdin, never on a
command line; the application password is read from a root-only file and never printed.

``plan``        the SQL ``apply`` would run (password redacted) and the detected append-only tables
``apply``       create or update the application role: LOGIN, NOSUPERUSER, NOBYPASSRLS, no CREATEDB /
                CREATEROLE / REPLICATION; SELECT/INSERT/UPDATE/DELETE on ordinary tables, SELECT and
                INSERT only on append-only tables (those with a ``<table>_append_only`` trigger),
                SELECT only on ``alembic_version``; sequences USAGE/SELECT; no TRUNCATE, no DDL.
                Idempotent: run it again after every migration (new tables, new append-only tables).
``verify``      connects AS the application role and proves the boundary: not a superuser; TRUNCATE,
                DISABLE TRIGGER, UPDATE/DELETE on an append-only table and CREATE TABLE are refused;
                SELECT, INSERT and UPDATE of an ordinary table are allowed (all in rolled-back
                transactions).
``revert``      revoke every grant and drop the application role; refused while it has connections.
``lock-waits``  ``on`` / ``off`` / ``status``: ``ALTER SYSTEM SET log_lock_waits = on`` or
                ``ALTER SYSTEM RESET log_lock_waits``, then ``pg_reload_conf()`` (no restart).

The API switches to the application role only through ``compose.onprem.db-app-role.yaml``; the
``migrate`` and ``backup`` services keep the owner role.
"""

from __future__ import annotations

import argparse
import json
import re
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from deploy.techi_ops.common import Result

StdinRunner = Callable[[Sequence[str], str], Result]


def run_with_input(args: Sequence[str], stdin: str) -> Result:
    """argv list, shell=False; SQL and secrets travel on stdin only, never on a command line."""
    completed = subprocess.run(list(args), input=stdin, capture_output=True, text=True, check=False)  # noqa: S603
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


def read_password(path: Path) -> str:
    """A root-only secret file: regular, not a symlink, mode 0400/0600, one non-empty line."""
    if path.is_symlink() or not path.is_file():
        raise Refused("the password file must be a regular file")
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise Refused("the password file must not be readable by group or others")
    value = path.read_text().strip()
    if not value or "\n" in value or len(value) < 24:
        raise Refused("the password must be one line of at least 24 characters")
    return value


def append_only_tables(db: Db) -> list[str]:
    result = db.owner(APPEND_ONLY_SQL)
    if result.returncode != 0:
        raise Refused("could not read the append-only tables")
    return [check_ident(line.strip()) for line in result.stdout.splitlines() if line.strip()]


def quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def apply_sql(role: str, password: str | None, append_only: Sequence[str]) -> str:
    role = check_ident(role)
    secret = quote_literal(password) if password is not None else "'<redacted>'"
    # role passed check_ident (^[a-z_][a-z0-9_]{0,62}$): safe to interpolate as an identifier
    exists = f"SELECT 1 FROM pg_roles WHERE rolname = '{role}'"  # noqa: S608
    create_if_missing = (
        f"DO $$ BEGIN IF NOT EXISTS ({exists}) THEN CREATE ROLE {role}; END IF; END $$;"
    )
    lines = [
        "BEGIN;",
        # The password statement must never reach the server log (log_min_duration_statement).
        "SET LOCAL log_min_duration_statement = -1;",
        "SET LOCAL log_statement = 'none';",
        create_if_missing,
        f"ALTER ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION "
        f"NOBYPASSRLS CONNECTION LIMIT 30 PASSWORD {secret};",
        f"GRANT CONNECT ON DATABASE {{database}} TO {role};",
        f"REVOKE CREATE ON SCHEMA public FROM {role};",
        f"GRANT USAGE ON SCHEMA public TO {role};",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role};",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role};",
        f"REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {role};",
    ]
    lines += [f"REVOKE UPDATE, DELETE ON {check_ident(t)} FROM {role};" for t in append_only]
    lines += [
        f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role};",
        f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role};",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role};",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {role};",
        "COMMIT;",
    ]
    return "\n".join(lines) + "\n"


def revert_sql(role: str) -> str:
    role = check_ident(role)
    return "\n".join([
        "BEGIN;",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {role};",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM {role};",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role};",
        f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role};",
        f"REVOKE ALL ON SCHEMA public FROM {role};",
        f"REVOKE ALL ON DATABASE {{database}} FROM {role};",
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
]  # fmt: skip


def verify(db: Db, role: str, password: str) -> list[dict[str, object]]:
    results = []
    for name, statement, should_pass in PROBES:
        outcome = db.as_role(role, password, f"BEGIN;\n{statement}\nROLLBACK;\n")
        passed = outcome.returncode == 0
        denied = "permission denied" in outcome.stderr or "must be owner" in outcome.stderr
        ok = passed if should_pass else (not passed and denied)
        results.append(
            {"probe": name, "ok": ok, "expected": "allowed" if should_pass else "refused"}
        )
    return results


def lock_waits_sql(action: str) -> str:
    if action == "on":
        return "ALTER SYSTEM SET log_lock_waits = on;\nSELECT pg_reload_conf();\n"
    if action == "off":
        return "ALTER SYSTEM RESET log_lock_waits;\nSELECT pg_reload_conf();\n"
    raise Refused(f"unknown lock-waits action {action!r}")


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
            print(apply_sql(role, None, tables).replace("{database}", database_name(db)), end="")
            print(json.dumps({"append_only_tables": tables}))
            return 0
        if args.command == "apply":
            password = read_password(args.password_file)
            tables = append_only_tables(db)
            sql = apply_sql(role, password, tables).replace("{database}", database_name(db))
            if not args.execute:
                print(apply_sql(role, None, tables).replace("{database}", "<database>"), end="")
                print("techi-dbroles: DRY RUN (add --execute)")
                return 0
            result = db.owner(sql)
            if result.returncode != 0:
                print("techi-dbroles: apply FAILED (transaction rolled back)", file=sys.stderr)
                return 1
            print(json.dumps({"applied": role, "append_only_tables": len(tables)}))
            return 0
        if args.command == "verify":
            report = verify(db, role, read_password(args.password_file))
            print(json.dumps({"role": role, "probes": report}, indent=2))
            return 0 if all(r["ok"] for r in report) else 1
        if args.command == "revert":
            # role passed check_ident (^[a-z_][a-z0-9_]{0,62}$) above
            busy = db.owner(f"SELECT count(*) FROM pg_stat_activity WHERE usename = '{role}';")  # noqa: S608
            if busy.returncode != 0:
                raise Refused("could not read pg_stat_activity")
            if busy.stdout.strip() not in ("", "0"):
                raise Refused(
                    f"{role} still has {busy.stdout.strip()} connection(s); switch the API back first"
                )
            sql = revert_sql(role).replace("{database}", database_name(db))
            if not args.execute:
                print(sql, end="")
                print("techi-dbroles: DRY RUN (add --execute)")
                return 0
            return 0 if db.owner(sql).returncode == 0 else 1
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

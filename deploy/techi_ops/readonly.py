"""``techi-readonly``: the only thing the AI agents' host account may run as root (AQ #9, M-06, OD-05 option B).

The account ``techi-audit`` has no other sudo rule, no docker group and no lxd group. Every subcommand is fixed:
no path, unit, container, SQL or option comes from the caller except the closed choices below. Nothing here writes,
restarts, deploys or opens a shell. Standard library only. Runbook: deploy/runbooks/agent-access.md.

    techi-readonly health | containers | units | timers | resources | backups
    techi-readonly logs {api|worker|healthcheck|backup|alerts} [--minutes N]
    techi-readonly query NAME [--days N]           one of ``QUERIES``, run as the database role ``techi_audit``
    techi-readonly role plan|apply|verify|revert   set-up by the operator (refused for the agent account)

There is no free SQL on purpose: one SELECT can make PostgreSQL run out of memory (every session ends), hold the
advisory locks of paid analyses and of the audit chain, or fill the disk; no text filter stops that (security review
2026-12-22). A new question is a reviewed entry in ``QUERIES``: counts per UTC day or per code, never a single row, a
trade direction, a price or a result. ``READABLE`` holds only the columns those queries need. The api log shows
codes and the worker log the time and a known phrase, never the message: it can name a price or a result (incident I-12).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Final

from deploy.techi_ops import dbroles
from deploy.techi_ops.common import Result, lock_file, run_command

ROLE: Final = "techi_audit"
ACCOUNT: Final = "techi-audit"
PASSWORD_FILE: Final = Path("/etc/techi/audit/db-password")
CONTAINER: Final = "techi-postgres-1"
LOCK_FILE: Final = Path("/run/techi-readonly.lock")  # one call at a time: a loop cannot multiply the load
MAX_OUTPUT: Final = 64_000
MAX_ROWS: Final = 2_000
PRICE: Final = re.compile(r"\d{3,}\.\d+")

READABLE: Final[dict[str, tuple[str, ...]]] = {
    "alembic_version": ("version_num",),
    "analysis_requests": ("mode", "state", "paid_calls", "created_at"),
    "analysis_runs": ("status", "agents_ok", "agents_failed", "mode", "simulated", "started_at"),
    "agent_outputs": ("agent_id", "model", "status", "latency_ms", "tokens_in", "tokens_out", "cost_usd", "created_at"),
    "fusion_decisions": ("regime_ok", "created_at"),
    "signals": ("risk_outcome", "created_at"),
    "signal_paper_trades": ("engine", "status", "opened_at"),
    "scheduler_scan_events": ("kind", "decision", "created_at"),
    "system_events": ("ts", "category", "severity", "code"),
    "config_audit_events": ("ts", "action", "severity"),
}  # fmt: skip


def _per_day(table: str, at: str, codes: str, more: str = "") -> tuple[str, str]:
    """Header and statement: rows of the last {d} days counted per UTC day and code. Constants of this module only."""
    return (f"day|{codes.replace(', ', '|')}|rows{'|' + more.split(' AS ')[1] if more else ''}",
            f"SELECT ({at} AT TIME ZONE 'UTC')::date, {codes}, count(*){', ' + more if more else ''} FROM {table} "  # noqa: S608
            f"WHERE {at} >= now() - interval '{{d}} days' GROUP BY {', '.join(str(n + 1) for n in range(codes.count(',') + 2))} "
            f"ORDER BY 1 DESC, count(*) DESC LIMIT {MAX_ROWS}")  # fmt: skip


QUERIES: Final[dict[str, tuple[str, str]]] = {
    "migration": ("version", "SELECT version_num FROM alembic_version"),
    "runs": _per_day("analysis_runs", "started_at", "mode, status, simulated, agents_ok, agents_failed"),
    "requests": _per_day("analysis_requests", "created_at", "mode, state", "sum(paid_calls) AS paid_calls"),
    "agents": ("agent|model|status|answers|median_ms|tokens_in|tokens_out|cost_cents",
               "SELECT agent_id, model, status, count(*), (percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms))::int, "
               "sum(tokens_in), sum(tokens_out), round(sum(cost_usd) * 100)::int FROM agent_outputs "
               "WHERE created_at >= now() - interval '{d} days' GROUP BY 1, 2, 3 ORDER BY 1, 4 DESC LIMIT 500"),
    "fusion": _per_day("fusion_decisions", "created_at", "regime_ok"),
    "signals": _per_day("signals", "created_at", "risk_outcome"),
    "trades": _per_day("signal_paper_trades", "opened_at", "engine, status"),
    "scans": _per_day("scheduler_scan_events", "created_at", "kind, decision"),
    "events": _per_day("system_events", "ts", "category, severity, code"),
    "audit": _per_day("config_audit_events", "ts", "action, severity"),
    "size": ("table|mb", "SELECT relname, pg_total_relation_size(oid) / 1048576 FROM pg_class WHERE relkind = 'r' "
             "ORDER BY 2 DESC LIMIT 20"),
}  # fmt: skip

UNITS: Final = ("techi-backup.service", "techi-healthcheck.service", "techi-alert-telegram.service",
                "techi-daily-summary.service", "techi-research-launcher.service")  # fmt: skip
LOGS: Final[dict[str, tuple[str, ...]]] = {
    "api": ("docker", "logs", "--tail", "5000", "--since", "{m}m", "techi-api-1"),
    "worker": ("docker", "logs", "--tail", "5000", "--since", "{m}m", "techi-research-research-worker-1"),
    "healthcheck": ("journalctl", "-u", "techi-healthcheck.service", "--no-pager", "-n", "2000", "-o", "short-iso", "--since", "-{m}min"),
    "backup": ("journalctl", "-u", "techi-backup.service", "--no-pager", "-n", "2000", "-o", "short-iso", "--since", "-{m}min"),
    "alerts": ("journalctl", "-u", "techi-alert-telegram.service", "--no-pager", "-n", "2000", "-o", "short-iso", "--since", "-{m}min"),
}  # fmt: skip
COMMANDS: Final[dict[str, tuple[tuple[str, ...], ...]]] = {
    "health": (("cat", "/var/lib/techi-host-health/health.json"),),
    "containers": (("docker", "ps", "--all", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}"),),
    "units": (("systemctl", "show", "--property=Id,ActiveState,Result,ExecMainExitTimestamp", *UNITS),
              ("systemctl", "--failed", "--no-legend", "--no-pager")),
    "timers": (("systemctl", "list-timers", "techi-*", "--no-pager"),),
    "resources": (("df", "-h", "/", "/var/lib/docker"), ("free", "-m"),
                  ("docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}")),
    "backups": (("/opt/techi/deploy/bin/techi-backupctl", "status", "--dir", "/var/backups/techi", "--max-age-hours", "7"),),
}  # fmt: skip


#: settings of the role, exactly as pg_db_role_setting stores them; they are defence in depth, the closed list is the barrier
SETTINGS: Final[dict[str, str]] = {"default_transaction_read_only": "on", "statement_timeout": "20s", "lock_timeout": "1s",
                                   "temp_file_limit": "256MB"}  # fmt: skip


def role_sql(verifier: str | None, database: str) -> str:
    """Create or update the role. ``None`` renders a redacted plan. Idempotent: every grant (any schema) and every
    setting is taken back first. New tables are never readable by themselves."""
    database = dbroles.check_ident(database)
    if verifier is not None and not verifier.startswith("SCRAM-SHA-256$"):
        raise dbroles.Refused("a SCRAM-SHA-256 verifier, never a password")
    secret = dbroles.quote_literal(verifier) if verifier is not None else "'<redacted>'"
    # every identifier below is a constant of this module or passed check_ident
    lines = [
        "BEGIN;",
        "SET LOCAL log_min_duration_statement = -1;",
        "SET LOCAL log_statement = 'none';",
        "SET LOCAL log_min_error_statement = panic;",
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}') "  # noqa: S608
        f"THEN CREATE ROLE {ROLE}; END IF; END $$;",
        f"ALTER ROLE {ROLE} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS "
        f"CONNECTION LIMIT 2 PASSWORD {secret};",
        f"ALTER ROLE {ROLE} RESET ALL;",
        f"ALTER ROLE {ROLE} IN DATABASE {database} RESET ALL;",
        *(f"ALTER ROLE {ROLE} SET {name} = '{value}';" for name, value in SETTINGS.items()),
        # DROP OWNED takes back every grant in every schema; it would also drop objects, so it runs only when none exists
        "DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_shdepend d JOIN pg_roles r ON r.oid = d.refobjid "  # noqa: S608
        f"WHERE d.refclassid = 'pg_authid'::regclass AND d.deptype = 'o' AND r.rolname = '{ROLE}') "
        f"THEN RAISE EXCEPTION '{ROLE} owns objects'; END IF; END $$;",
        f"DROP OWNED BY {ROLE};",
        f"GRANT CONNECT ON DATABASE {database} TO {ROLE};",
        f"GRANT USAGE ON SCHEMA public TO {ROLE};",
        *(f"GRANT SELECT ({', '.join(columns)}) ON {table} TO {ROLE};" for table, columns in READABLE.items()),
        "COMMIT;",
    ]
    return "\n".join(lines) + "\n"


_OBJECTS: Final = """FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\\_%'"""
_TABLES: Final = ", ".join(f"'{table}'" for table in READABLE)
_NAME: Final = "CASE n.nspname WHEN 'public' THEN '' ELSE n.nspname || '.' END || c.relname"

#: every column the role can read in any schema, and every privilege it must not have, as the server sees them
CATALOG_SQL: Final = f"""SELECT json_build_object(
 'role', (SELECT row_to_json(r) FROM (SELECT rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolreplication,
    rolbypassrls, rolconnlimit <> 2 AS "a connection limit other than 2" FROM pg_roles WHERE rolname = '{ROLE}') r),
 'memberships', (SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid IN (m.member, m.roleid)
    WHERE r.rolname = '{ROLE}'),
 'settings', (SELECT coalesce(json_agg(CASE s.setdatabase WHEN 0 THEN '' ELSE 'one database: ' END || c), '[]')
    FROM pg_db_role_setting s JOIN pg_roles r ON r.oid = s.setrole CROSS JOIN unnest(s.setconfig) c
    WHERE r.rolname = '{ROLE}'),
 'readable', (SELECT coalesce(json_agg({_NAME} || '.' || a.attname), '[]') {_OBJECTS}
    JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND has_schema_privilege('{ROLE}', n.oid, 'USAGE')
      AND has_column_privilege('{ROLE}', c.oid, a.attnum, 'SELECT')),
 'forbidden', (SELECT coalesce(json_agg(x), '[]') FROM (
    SELECT {_NAME} || ':' || p x {_OBJECTS}
      CROSS JOIN unnest(ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'TRIGGER', 'REFERENCES', 'MAINTAIN']) p
      WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND (has_table_privilege('{ROLE}', c.oid, p)
        OR (p IN ('INSERT', 'UPDATE', 'REFERENCES') AND has_any_column_privilege('{ROLE}', c.oid, p)))
    UNION ALL SELECT {_NAME} || ':sequence' {_OBJECTS}
      WHERE CASE c.relkind WHEN 'S' THEN has_sequence_privilege('{ROLE}', c.oid, 'USAGE, SELECT, UPDATE') END
    UNION ALL SELECT 'function ' || p.oid::regprocedure || ' (SECURITY DEFINER)' FROM pg_proc p
      JOIN pg_namespace n ON n.oid = p.pronamespace AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      WHERE p.prosecdef AND has_schema_privilege('{ROLE}', n.oid, 'USAGE') AND has_function_privilege('{ROLE}', p.oid, 'EXECUTE')
    UNION ALL SELECT 'CREATE in schema ' || nspname FROM pg_namespace WHERE has_schema_privilege('{ROLE}', oid, 'CREATE')
    UNION ALL SELECT 'grant on ' || pg_describe_object(d.classid, d.objid, d.objsubid) FROM pg_shdepend d
      JOIN pg_roles r ON r.oid = d.refobjid AND r.rolname = '{ROLE}'
      WHERE d.refclassid = 'pg_authid'::regclass AND d.deptype = 'a'
        AND d.dbid IN (0, (SELECT oid FROM pg_database WHERE datname = current_database()))
        AND NOT (d.classid = 'pg_class'::regclass AND d.objid IN (SELECT c.oid FROM pg_class c
          WHERE c.relnamespace = 'public'::regnamespace AND c.relname IN ({_TABLES})))
        AND NOT (d.classid = 'pg_namespace'::regclass AND d.objid = 'public'::regnamespace)
        AND NOT (d.classid = 'pg_database'::regclass AND d.objid = (SELECT oid FROM pg_database WHERE datname = current_database()))
    UNION ALL SELECT 'PUBLIC ' || x.privilege_type || ' on ' || pg_describe_object(o.class, o.oid, o.sub) FROM (
      SELECT 'pg_proc'::regclass AS class, oid, 0 AS sub, proacl AS acl, pronamespace AS ns FROM pg_proc
      UNION ALL SELECT 'pg_class'::regclass, oid, 0, relacl, relnamespace FROM pg_class
      UNION ALL SELECT 'pg_class'::regclass, c.oid, a.attnum, a.attacl, c.relnamespace FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid) o
      JOIN pg_namespace n ON n.oid = o.ns AND n.nspname = 'pg_catalog'
      CROSS JOIN LATERAL aclexplode(o.acl) x
      LEFT JOIN pg_init_privs i ON i.classoid = o.class AND i.objoid = o.oid AND i.objsubid = o.sub
      WHERE x.grantee = 0 AND CASE WHEN i.objoid IS NULL THEN o.class <> 'pg_proc'::regclass
        ELSE NOT EXISTS (SELECT 1 FROM aclexplode(i.initprivs) y WHERE y.grantee = 0 AND y.privilege_type = x.privilege_type) END
    UNION ALL SELECT 'CREATE in the database' WHERE has_database_privilege('{ROLE}', current_database(), 'CREATE')) f));"""  # noqa: S608

PROBES: Final[tuple[tuple[str, str, bool], ...]] = (
    ("codes_ok", "SELECT count(started_at) FROM analysis_runs;", True),
    ("price_refused", "SELECT entry_price FROM signal_paper_trades LIMIT 1;", False),
    ("direction_refused", "SELECT final_action FROM signals LIMIT 1;", False),
    ("result_refused", "SELECT profit FROM signal_paper_trades LIMIT 1;", False),
    ("free_text_refused", "SELECT message FROM system_events LIMIT 1;", False),
    ("json_refused", "SELECT provenance FROM analysis_runs LIMIT 1;", False),
    ("quotes_refused", "SELECT * FROM market_snapshots LIMIT 1;", False),
    ("secrets_refused", "SELECT * FROM operators LIMIT 1;", False),
    ("write_refused", "SET default_transaction_read_only = off; DELETE FROM system_events WHERE false;", False),
    ("ddl_refused", "SET default_transaction_read_only = off; BEGIN; CREATE TABLE techi_probe (id int); ROLLBACK;", False),
)


def verify(db: dbroles.Db, password: str) -> list[str]:
    """Every breach of the boundary; empty = as designed."""
    raw = db.owner(CATALOG_SQL)
    try:
        facts = json.loads(raw.stdout) if raw.returncode == 0 else {}
    except ValueError:
        facts = {}
    if not isinstance(facts.get("role"), dict):
        return ["catalog unreadable or role missing"]
    problems = [f"{flag} is set" for flag, value in facts["role"].items() if value]
    if facts["memberships"]:
        problems.append("the role has memberships")
    problems += [f"forbidden privilege: {item}" for item in sorted(facts["forbidden"])]
    settings = {f"{name}={value}" for name, value in SETTINGS.items()}
    problems += [f"setting missing or changed: {item}" for item in sorted(settings - set(facts["settings"]))]
    problems += [f"unexpected setting: {item}" for item in sorted(set(facts["settings"]) - settings)]
    wanted = {f"{table}.{column}" for table, columns in READABLE.items() for column in columns}
    problems += [f"readable but not listed: {item}" for item in sorted(set(facts["readable"]) - wanted)]
    problems += [f"listed but not readable: {item}" for item in sorted(wanted - set(facts["readable"]))]
    for name, statement, allowed in PROBES:
        result = db.as_role(ROLE, password, statement + "\n")
        if (result.returncode == 0) is not allowed or (not allowed and "permission denied" not in result.stderr):
            problems.append(f"probe {name}: expected {'allowed' if allowed else 'permission denied'}")
    return problems


def statement(name: str, days: int) -> str:
    return f"BEGIN READ ONLY;\n{QUERIES[name][1].replace('{d}', str(int(days)))};\nROLLBACK;\n"


SAFE_VALUE: Final = re.compile(r"[A-Za-z0-9_./:+-]{1,120}")  # a code, a path or a time; never a sentence
CODE: Final = re.compile(r"[A-Za-z][A-Za-z_.-]{0,79}")  # an event or a refusal code holds no number
LOG_FIELDS: Final = ("ts", "level", "component", "event", "code", "method", "path", "status", "request_id")


def project_log(text: str) -> str:
    """The codes of JSON log lines. Messages, error texts and lines of another form are only counted."""
    out, hidden = [], 0
    for line in text.splitlines():
        try:
            body = json.loads(line)
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            hidden += 1
            continue
        fields = {key: str(body[key]) for key in LOG_FIELDS if key in body}
        if isinstance(body.get("error"), dict):
            fields["error"] = str(body["error"].get("type"))
        out.append(" ".join(
            f"{key}={value if (CODE if key in ('event', 'code') else SAFE_VALUE).fullmatch(value) else '<hidden>'}"
            for key, value in fields.items()))  # fmt: skip
    return "\n".join([*out, *([f"({hidden} lines of another form are not shown)"] if hidden else [])])


#: the worker prints sentences; only the time and one of these phrases are shown (deploy/research-worker/research_worker.py)
WORKER_PHRASES: Final = ("heartbeat not written", "screening paused", "admission deferred", "admission: a queued", "leased", "screened",
                         "NOT imported", "slot error", "lifecycle error", "error:", "draining", "submitted", "lifecycle", "telemetry",
                         "tick failed", "Traceback", "stopped", "evidence", "concurrency")  # fmt: skip
WORKER_TIME: Final = re.compile(r"\[?(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d)")


def project_worker(text: str) -> str:
    out, hidden = [], 0
    for line in text.splitlines():
        phrase = next((p for p in WORKER_PHRASES if p in line), None)
        at = WORKER_TIME.search(line[:40])
        if phrase is None:
            hidden += 1
        else:
            out.append(f"{at[1] if at else '-'} {phrase.rstrip(':')}")
    return "\n".join([*out, *([f"({hidden} other lines are not shown)"] if hidden else [])])


def by_agent(environ: dict[str, str]) -> bool:
    return environ.get("SUDO_USER") == ACCOUNT


def _show(text: str) -> None:
    text = PRICE.sub("<number>", text)
    if len(text) <= MAX_OUTPUT:
        print(text.rstrip())
        return
    print(text[:MAX_OUTPUT].rpartition("\n")[0])
    print(f"... INCOMPLETE: cut at {MAX_OUTPUT} characters; ask for fewer days or minutes")


READ: Final = partial(run_command, errors="replace")  # one bad byte in a log must not hide the log


def main(argv: Sequence[str] | None = None, run: Callable[[Sequence[str]], Result] = READ,
         stdin_run: dbroles.StdinRunner = dbroles.run_with_input, environ: dict[str, str] | None = None,
         password_file: Path = PASSWORD_FILE, lock: Path = LOCK_FILE) -> int:  # fmt: skip
    parser = argparse.ArgumentParser(prog="techi-readonly", description=__doc__, allow_abbrev=False,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    sub = parser.add_subparsers(dest="command", required=True)
    for name in COMMANDS:
        sub.add_parser(name)
    logs = sub.add_parser("logs")
    logs.add_argument("source", choices=sorted(LOGS))
    logs.add_argument("--minutes", type=int, default=15, choices=range(1, 1441), metavar="1..1440")
    query = sub.add_parser("query")
    query.add_argument("name", choices=sorted(QUERIES))
    query.add_argument("--days", type=int, default=7, choices=range(1, 32), metavar="1..31")
    role = sub.add_parser("role")
    role.add_argument("action", choices=["plan", "apply", "verify", "revert"])
    role.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    db = dbroles.Db(CONTAINER, run=stdin_run)
    held = None
    try:
        if args.command != "role":
            held = os.open(lock, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
            try:
                lock_file(held, 30.0)
            except BlockingIOError:
                raise dbroles.Refused("another call is still running") from None
            # the command inherits the lock: when this process is killed, the lock lasts as long as the command
            run = partial(READ, pass_fds=(held,)) if run is READ else run
            if stdin_run is dbroles.run_with_input:
                db = dbroles.Db(CONTAINER, run=partial(dbroles.run_with_input, pass_fds=(held,)))
        if args.command in COMMANDS or args.command == "logs":
            commands = COMMANDS.get(args.command) or (tuple(p.replace("{m}", str(args.minutes)) for p in LOGS[args.source]),)
            status = 0
            for command in commands:
                result = run(command)
                text = result.stdout + result.stderr
                project = {"api": project_log, "worker": project_worker}.get(getattr(args, "source", ""))
                _show(project(text) if project else text)
                status = max(status, 1 if result.returncode else 0)
            return status
        if args.command == "query":
            result = db.as_role(ROLE, dbroles.read_password(password_file), statement(args.name, args.days))
            _show(f"{QUERIES[args.name][0]}\n{result.stdout}" if result.returncode == 0 else result.stderr)
            if result.stdout.count("\n") >= MAX_ROWS:
                print(f"... INCOMPLETE: only the first {MAX_ROWS} rows; ask for fewer days")
            return 1 if result.returncode else 0
        if by_agent(dict(os.environ) if environ is None else environ):
            raise dbroles.Refused("the role is managed by the operator")
        if args.action == "plan" or (args.action in ("apply", "revert") and not args.execute):
            database = dbroles.database_name(db)
            print(role_sql(None, database) if args.action != "revert" else dbroles.revert_sql(ROLE, database), end="")
            print("techi-readonly: DRY RUN (role apply|revert --execute)")
            return 0
        if args.action == "verify":
            problems = verify(db, dbroles.read_password(password_file))
            print(json.dumps({"role": ROLE, "ok": not problems, "problems": problems}, indent=2))
            return 1 if problems else 0
        database = dbroles.database_name(db)
        sql = (dbroles.revert_sql(ROLE, database) if args.action == "revert"
               else role_sql(dbroles.scram_verifier(dbroles.read_password(password_file)), database))  # fmt: skip
        if db.owner(sql).returncode != 0:
            hint = ("the role can no longer log in, but it still exists: end its sessions and run revert again"
                    if args.action == "revert" else "transaction rolled back")  # fmt: skip
            print(f"techi-readonly: role {args.action} FAILED ({hint})", file=sys.stderr)
            return 1
        print(json.dumps({"role": ROLE, "done": args.action}))
        return 0
    except dbroles.Refused as error:
        print(f"techi-readonly: REFUSED: {error}", file=sys.stderr)
        return 2
    except (OSError, subprocess.SubprocessError) as error:
        print(f"techi-readonly: FAILED: {type(error).__name__}", file=sys.stderr)
        return 1
    finally:
        if held is not None:
            os.close(held)

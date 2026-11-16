"""``techi-restore-promote``: make a restored database the live one (R5-B5, DR step D2/D6).

**Dry run by default**: it prints the plan and runs only read-only checks. Executing needs
``--apply`` **and** ``--confirm "PROMOTE <restored> TO techi"`` typed exactly. It never drops a
database: the current live database is renamed to ``techi_pre_promote_<stamp>`` and kept until
the operator removes it by hand after the recovery is accepted. If the restored database cannot
take the name ``techi``, the parked live database is renamed back at once (R5-D P2-1).

Preconditions, all checked before anything changes:

1. the restored database exists, is not ``techi`` and is a plain lower-case name;
2. its schema is at this build's head (``maq-api ready --no-auth`` against it);
3. its audit chain verifies against the anchor from the backup set
   (``maq-api audit verify-config --anchor``), so a rewritten or truncated chain is never
   promoted;
4. ``api`` is stopped (the plan stops it) and no other session is connected to either database.

Then: rename live -> ``techi_pre_promote_<stamp>``, rename restored -> ``techi``, run the
``migrate`` job, start ``api`` and wait for ``maq-api ready``. The api never starts on a
database that failed a check. All commands go through ``docker compose`` on the host.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from deploy.techi_ops.common import EXIT_OK, OpsError, Refused, Runner, dump_json, run_command

NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
LIVE = "techi"
ANCHOR = re.compile(r"^\d+ [0-9a-f]{64}$")


@dataclass
class Promotion:
    compose: list[str]
    restored: str
    anchor: str
    run: Runner = run_command
    stamp: str = field(default_factory=lambda: datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"))

    def __post_init__(self) -> None:
        if not NAME.match(self.restored) or self.restored in (LIVE, "postgres", "template0",
                                                              "template1"):  # fmt: skip
            raise Refused(f"refusing restored database name {self.restored!r}")
        if not ANCHOR.match(self.anchor):
            raise Refused('the anchor must be "<id> <64 hex>" from the backup set')

    @property
    def parked(self) -> str:
        return f"techi_pre_promote_{self.stamp.lower()}"

    def psql(self, sql: str) -> list[str]:
        return [*self.compose, "exec", "-T", "postgres", "psql", "-X", "-At", "-v",
                "ON_ERROR_STOP=1", "-U", "techi", "-d", "postgres", "-c", sql]  # fmt: skip

    def api_against(self, database: str, *command: str) -> list[str]:
        url = f"postgresql+psycopg://techi@postgres:5432/{database}"
        return [*self.compose, "run", "--rm", "--no-deps", "-e", f"MAQ_API_DATABASE_URL={url}",
                "migrate", *command]  # fmt: skip

    def checks(self) -> list[tuple[str, list[str]]]:
        # self.restored matched NAME (^[a-z_][a-z0-9_]{0,62}$) in __post_init__: no quoting
        # character can reach the SQL.
        exists = f"SELECT 1 FROM pg_database WHERE datname = '{self.restored}'"  # noqa: S608
        return [
            ("restored database exists", self.psql(exists)),
            ("restored schema is at head", self.api_against(self.restored, "ready", "--no-auth",
                                                            "--require-postgres")),
            ("audit chain matches the backup anchor", self.api_against(
                self.restored, "audit", "verify-config", "--anchor", self.anchor)),
        ]  # fmt: skip

    def steps(self) -> list[tuple[str, list[str]]]:
        # both names are validated identifiers (NAME), see checks()
        names = f"('{LIVE}', '{self.restored}')"
        sessions = f"SELECT count(*) FROM pg_stat_activity WHERE datname IN {names} AND pid <> pg_backend_pid()"  # noqa: S608
        return [
            ("stop api", [*self.compose, "stop", "api"]),
            ("no session on either database", self.psql(sessions)),
            (f"park live database as {self.parked}",
             self.psql(f'ALTER DATABASE "{LIVE}" RENAME TO "{self.parked}"')),
            ("promote restored database",
             self.psql(f'ALTER DATABASE "{self.restored}" RENAME TO "{LIVE}"')),
            ("migrate job", [*self.compose, "run", "--rm", "migrate"]),
            ("start api", [*self.compose, "up", "-d", "api"]),
            ("api ready", [*self.compose, "exec", "-T", "api", "maq-api", "ready"]),
        ]  # fmt: skip

    def _run(self, what: str, command: list[str]) -> str:
        result = self.run(command)
        if result.returncode != 0:
            raise OpsError(f"{what}: FAILED (exit {result.returncode}); stopped here")
        return result.stdout.strip()

    def execute(self, apply: bool, confirm: str | None) -> dict[str, Any]:
        plan = {"restored": self.restored, "parked_as": self.parked,
                "checks": [w for w, _ in self.checks()],
                "steps": [w for w, _ in self.steps()],
                "commands": [" ".join(c) for _, c in self.checks() + self.steps()]}  # fmt: skip
        if not apply:
            return {"dry_run": True, **plan}
        expected = f"PROMOTE {self.restored} TO {LIVE}"
        if confirm != expected:
            raise Refused(f'executing needs --apply --confirm "{expected}"')
        done = []
        for what, command in self.checks():
            output = self._run(what, command)
            if what == "restored database exists" and output != "1":
                raise OpsError(f"{self.restored} does not exist; nothing was changed")
            done.append(what)
        for what, command in self.steps():
            try:
                output = self._run(what, command)
            except OpsError:
                if what == "promote restored database" and "park live database" in " ".join(done):
                    self._undo_park(done)  # raises with the outcome of the compensation
                raise
            if what == "no session on either database" and output != "0":
                raise OpsError(f"{output} session(s) still connected; stopped before renaming")
            done.append(what)
        return {"dry_run": False, "done": done, **plan}

    def _undo_park(self, done: list[str]) -> None:
        """R5-D P2-1: the live DB was parked but the restored one could not take its name.
        Give the live database its name back, so the system is never left without `techi`.
        Nothing is dropped either way; the restored database keeps its own name."""
        undo = self.psql(f'ALTER DATABASE "{self.parked}" RENAME TO "{LIVE}"')
        result = self.run(undo)
        if result.returncode == 0:
            raise OpsError(f"promoting {self.restored} failed; the live database was renamed back "
                           f"to {LIVE} (rolled back). api is still stopped: start it after "
                           "checking (`up -d api`)")  # fmt: skip
        raise OpsError(
            f"promoting {self.restored} failed AND renaming {self.parked} back to "
            f"{LIVE} failed: there is no `{LIVE}` database now. Manual step: "
            f'ALTER DATABASE "{self.parked}" RENAME TO "{LIVE}" (nothing was dropped)'
        )


def main(argv: list[str] | None = None, runner: Runner | None = None) -> int:
    parser = argparse.ArgumentParser(prog="techi-restore-promote", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    parser.add_argument("--restored", required=True, help="e.g. techi_restore")
    parser.add_argument("--anchor", required=True, help='"<id> <hash>" from the backup set')
    parser.add_argument("--project-dir", default="/opt/techi")
    parser.add_argument("--env-file", default="/opt/techi/techi.env")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm")
    args = parser.parse_args(argv)
    compose = ["docker", "compose", "--project-directory", args.project_dir, "--env-file",
               args.env_file, "-f", f"{args.project_dir}/compose.yaml", "-f",
               f"{args.project_dir}/compose.linode.yaml"]  # fmt: skip
    try:
        promotion = Promotion(compose, args.restored, args.anchor, run=runner or run_command)
        result = promotion.execute(args.apply, args.confirm)
    except OpsError as error:
        print(f"techi-restore-promote: {type(error).__name__.upper()}: {error}", file=sys.stderr)
        return error.exit_code
    print(dump_json(result))
    return EXIT_OK

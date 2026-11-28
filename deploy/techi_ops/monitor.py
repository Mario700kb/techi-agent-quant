"""``techi-healthcheck``: host-side health of the TECHI stack (R5-B7). Read-only.

Run by ``techi-healthcheck.timer`` every few minutes. Each check reports ``ok`` / ``warn`` /
``crit``; the exit status is the worst one (0 / 1 / 2). Checks:

``containers``  postgres and api running and Docker-healthy (the api's health check is
                ``/api/v1/livez``, i.e. API availability), migrate exited 0
``postgres``    ``pg_isready`` inside the postgres container
``readiness``   ``maq-api ready --json`` inside the api container: database, schema at head
                (migration revision), auth
``backup``      the newest sealed backup set is intact and younger than ``--backup-max-age-hours``
``disk``        used space per path (warn ≥ 70 %, crit ≥ 85 %; LINODE_DEPLOYMENT_DESIGN §4)
``memory``      MemAvailable (warn < 30 %, crit < 10 %) and PSI ``some avg60`` (warn ≥ 10)
``app_errors``  ERROR / CRITICAL lines in the api's JSON log for the last ``--log-window``

Notifications go through an adapter and only on a **state change** (``--state`` file):
``stdout`` (journal) and ``outbox:<file>`` (JSONL, 0600, for the later mail agent) are
implemented. ``email`` is BLOCKED until the operator chooses the provider (OD-12); nothing here
calls a paid or external service.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from deploy.techi_ops.backup import Ctl as BackupCtl
from deploy.techi_ops.common import Blocked, Runner, dump_json, run_command, write_exclusive

LEVELS = {"ok": 0, "warn": 1, "crit": 2}


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "status": self.status, "detail": self.detail, **self.data}


def worst(checks: list[Check]) -> str:
    return max((c.status for c in checks), key=LEVELS.__getitem__, default="ok")


@dataclass
class Monitor:
    compose: list[str]
    run: Runner = run_command
    disk_usage: Callable[[str], Any] = shutil.disk_usage
    meminfo: Path = Path("/proc/meminfo")
    pressure: Path = Path("/proc/pressure/memory")
    now: Callable[[], datetime] = lambda: datetime.now(UTC)

    # ------------------------------------------------------------------ containers
    def containers(self) -> Check:
        result = self.run([*self.compose, "ps", "--all", "--format", "json"])
        if result.returncode != 0:
            return Check("containers", "crit", "docker compose ps failed")
        rows = _json_rows(result.stdout)
        by_service = {row.get("Service"): row for row in rows}
        problems = []
        for service in ("postgres", "api"):
            row = by_service.get(service)
            if row is None or row.get("State") != "running":
                problems.append(f"{service} not running")
            elif row.get("Health") not in ("healthy", ""):
                problems.append(f"{service} {row.get('Health')}")
        migrate = by_service.get("migrate")
        if (
            migrate is not None
            and migrate.get("State") == "exited"
            and migrate.get("ExitCode", 0) != 0
        ):
            problems.append(f"migrate exited {migrate.get('ExitCode')}")
        states = {s: (r.get("State"), r.get("Health")) for s, r in by_service.items()}
        if problems:
            return Check("containers", "crit", "; ".join(problems), {"services": states})
        return Check("containers", "ok", "postgres and api running and healthy",
                     {"services": states})  # fmt: skip

    def postgres(self) -> Check:
        result = self.run([*self.compose, "exec", "-T", "postgres", "pg_isready", "-U", "techi",
                           "-d", "techi", "-h", "127.0.0.1"])  # fmt: skip
        if result.returncode == 0:
            return Check("postgres", "ok", "accepting connections")
        return Check("postgres", "crit", f"pg_isready exit {result.returncode}")

    def readiness(self) -> Check:
        result = self.run([*self.compose, "exec", "-T", "api", "maq-api", "ready", "--json"])
        try:
            report = json.loads(result.stdout)
        except ValueError:
            return Check("readiness", "crit", f"maq-api ready gave no report (exit "
                                              f"{result.returncode})")  # fmt: skip
        schema = (report.get("checks") or {}).get("schema") or {}
        data = {"revision": schema.get("current"), "head": schema.get("head")}
        if report.get("ready"):
            return Check("readiness", "ok", "ready", data)
        failed = [f"{name}: {c.get('detail')}" for name, c in (report.get("checks") or {}).items()
                  if not c.get("ok")]  # fmt: skip
        return Check("readiness", "crit", "; ".join(failed) or "not ready", data)

    # ------------------------------------------------------------------ backup
    def backup(self, directory: Path, max_age_hours: float, *, full: bool = False) -> Check:
        report = BackupCtl(now=self.now()).status(directory, max_age_hours, offsite=full, full_only=full)
        status = "ok" if report["fresh"] else ("crit" if not report.get("sets") or not report.get(
            "intact", True) else "warn")  # fmt: skip
        return Check("backup", status, str(report["detail"]),
                     {k: report.get(k) for k in ("newest", "age_hours", "sets")})  # fmt: skip

    # ------------------------------------------------------------------ host
    def disk(self, paths: list[str], warn: float = 70.0, crit: float = 85.0) -> Check:
        used: dict[str, float] = {}
        for path in paths:
            try:
                usage = self.disk_usage(path)
            except OSError:
                return Check("disk", "crit", f"{path}: cannot read usage")
            used[path] = round(100.0 * usage.used / usage.total, 1) if usage.total else 100.0
        top = max(used.values(), default=0.0)
        status = "crit" if top >= crit else "warn" if top >= warn else "ok"
        return Check("disk", status, f"max {top} % used", {"used_percent": used})

    def memory(self) -> Check:
        try:
            info = dict(_meminfo(self.meminfo.read_text()))
        except OSError:
            return Check("memory", "warn", "/proc/meminfo unreadable (not Linux?)")
        total, available = info.get("MemTotal", 0), info.get("MemAvailable", 0)
        percent = round(100.0 * available / total, 1) if total else 0.0
        status = "crit" if percent < 10 else "warn" if percent < 30 else "ok"
        data: dict[str, Any] = {"available_percent": percent, "total_mb": total // 1024}
        try:
            some = self.pressure.read_text().splitlines()[0]
            avg60 = float(dict(p.split("=") for p in some.split()[1:])["avg60"])
            data["psi_some_avg60"] = avg60
            if avg60 >= 10 and status == "ok":
                status = "warn"
        except (OSError, IndexError, KeyError, ValueError):
            data["psi_some_avg60"] = None
        return Check("memory", status, f"{percent} % available", data)

    def app_errors(self, window: str) -> Check:
        result = self.run([*self.compose, "logs", "--no-log-prefix", "--since", window, "api"])
        if result.returncode != 0:
            return Check("app_errors", "warn", "docker compose logs failed")
        counts = {"ERROR": 0, "CRITICAL": 0}
        for line in result.stdout.splitlines():
            try:
                level = json.loads(line).get("level")
            except (ValueError, AttributeError):
                continue
            if level in counts:
                counts[level] += 1
        status = "crit" if counts["CRITICAL"] else "warn" if counts["ERROR"] else "ok"
        return Check("app_errors", status, f"{counts['ERROR']} error(s), {counts['CRITICAL']} "
                                           f"critical in {window}", counts)  # fmt: skip


def _json_rows(text: str) -> list[dict[str, Any]]:
    text = text.strip()
    if not text:
        return []
    if text.startswith("["):
        value = json.loads(text)
        return [row for row in value if isinstance(row, dict)]
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _meminfo(text: str) -> list[tuple[str, int]]:
    out = []
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            out.append((key, int(parts[0])))
    return out


# ---------------------------------------------------------------------- notification
class Notifier:
    def send(self, event: dict[str, Any]) -> None:  # pragma: no cover - interface
        raise NotImplementedError


class StdoutNotifier(Notifier):
    def send(self, event: dict[str, Any]) -> None:
        print("ALERT " + json.dumps(event, sort_keys=True))


class OutboxNotifier(Notifier):
    """Appends one JSON line per alert; the future mail agent (OD-12) drains it."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def send(self, event: dict[str, Any]) -> None:
        if not self.path.exists():
            write_exclusive(self.path, b"")
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, sort_keys=True) + "\n")


def notifier(spec: str) -> Notifier:
    if spec == "stdout":
        return StdoutNotifier()
    if spec.startswith("outbox:"):
        return OutboxNotifier(Path(spec.split(":", 1)[1]))
    if spec == "email":
        raise Blocked("email alerts need the provider decision (OD-12); use stdout or outbox")
    raise ValueError(f"unknown notifier {spec!r}")


def transitions(checks: list[Check], state_file: Path | None,
                now: datetime) -> list[dict[str, Any]]:  # fmt: skip
    """Alerts for checks whose status changed since the last run (state file, 0600)."""
    previous: dict[str, str] = {}
    if state_file is not None and state_file.is_file():
        try:
            previous = json.loads(state_file.read_text())
        except ValueError:
            previous = {}
    events = []
    current = {c.name: c.status for c in checks}
    for check in checks:
        before = previous.get(check.name, "ok")
        if before != check.status:
            events.append({"ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "check": check.name,
                           "from": before, "to": check.status, "detail": check.detail})  # fmt: skip
    if state_file is not None:
        tmp = state_file.with_name(state_file.name + ".tmp")
        tmp.unlink(missing_ok=True)
        write_exclusive(tmp, json.dumps(current).encode())
        os.replace(tmp, state_file)
    return events


def main(argv: list[str] | None = None, monitor: Monitor | None = None) -> int:
    parser = argparse.ArgumentParser(prog="techi-healthcheck", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    parser.add_argument("--project-dir", default="/opt/techi")
    parser.add_argument("--env-file", default="/opt/techi/techi.env")
    parser.add_argument("--backup-dir", default="/var/backups/techi")
    parser.add_argument("--backup-max-age-hours", type=float)
    parser.add_argument("--backup-full", action="store_true", help="monitor full application backup sets")
    parser.add_argument("--disk", action="append", default=None, help="path to watch (repeat)")
    parser.add_argument("--log-window", default="15m")
    parser.add_argument("--state", help="state file for change-only alerts")
    parser.add_argument("--notify", action="append", default=[], help="stdout | outbox:FILE")
    parser.add_argument("--skip", action="append", default=[], help="check name to skip")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    compose = ["docker", "compose", "--project-directory", args.project_dir, "--env-file",
               args.env_file, "-f", f"{args.project_dir}/compose.yaml", "-f",
               f"{args.project_dir}/compose.linode.yaml"]  # fmt: skip
    try:
        notifiers = [notifier(spec) for spec in args.notify]
    except Blocked as error:
        print(f"techi-healthcheck: BLOCKED: {error}", file=sys.stderr)
        return 3
    monitor = monitor or Monitor(compose)
    collectors: dict[str, Callable[[], Check]] = {
        "containers": monitor.containers,
        "postgres": monitor.postgres,
        "readiness": monitor.readiness,
        "backup": lambda: monitor.backup(
            Path(args.backup_dir),
            args.backup_max_age_hours or (26.0 if args.backup_full else 7.0),
            full=args.backup_full,
        ),
        "disk": lambda: monitor.disk(args.disk or ["/", "/var/lib/docker"]),
        "memory": monitor.memory,
        "app_errors": lambda: monitor.app_errors(args.log_window),
    }
    checks = [collect() for name, collect in collectors.items() if name not in args.skip]
    overall = worst(checks)
    now = monitor.now()
    for event in transitions(checks, Path(args.state) if args.state else None, now):
        for target in notifiers:
            target.send(event)
    if args.json:
        print(dump_json({"status": overall, "checks": [c.as_dict() for c in checks]}))
    else:
        for check in checks:
            print(f"{check.status.upper():<5} {check.name:<11} {check.detail}")
    return LEVELS[overall]

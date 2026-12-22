"""``techi-healthcheck``: host-side health of the TECHI stack (R5-B7). Read-only.

Run by ``techi-healthcheck.timer`` every few minutes. Each check reports ``ok`` / ``warn`` /
``crit``; the exit status is the worst one (0 / 1 / 2). Checks:

``containers``  postgres and api running and Docker-healthy (the api's health check is
                ``/api/v1/livez``, i.e. API availability), migrate exited 0
``postgres``    ``pg_isready`` inside the postgres container
``readiness``   ``maq-api ready --json`` inside the api container: database, schema at head
                (migration revision), auth
``backup``      the newest sealed backup set is intact and younger than ``--backup-max-age-hours``; crit at once
                when the last run of the backup or retention unit failed (a stale set shows only hours later);
                warn when the next set comes near the memory limit of the backup jobs
``backup_offsite`` (only with ``--backup-offsite DIR`` or ``TECHI_OFFSITE_DIR``) the off-VM share is
                the expected mount (mount table, filesystem, identity marker) and its newest set is
                complete (recorded sizes, age structure; the daily off-VM prune re-hashes) and younger
                than ``--offsite-max-age-hours`` (default ``TECHI_OFFSITE_MAX_AGE_HOURS``, else 26 h in full or
                local mode, else 7 h). Unavailable or broken = crit, stale or a quarantined set = warn; an active
                operator deferral (``techi-backupctl offsite-defer``) lowers crit to warn and is named
``disk``        used space per path (warn ≥ 70 %, crit ≥ 85 %; LINODE_DEPLOYMENT_DESIGN §4)
``memory``      MemAvailable (warn < 30 %, crit < 10 %) and PSI ``some avg60`` (warn ≥ 10)
``app_errors``  ERROR / CRITICAL lines in the api's JSON log for the last ``--log-window``
``gateway_data`` age of the newest market snapshot (written every few seconds, also while the market
                is closed): warn > 5 min, crit > 15 min (AQ #14)
``scheduler``   scheduled analysis: OFF or dry run is the operator's choice (ok); ON without a scheduled
                real run within twice its interval is warn, except in the XAUUSD weekend closure (AQ #14)
``sandbox_image`` the execution sandbox image ID pinned in the research launcher config exists locally
                (``docker image inspect``); missing = crit, because the worker could not start any job (P0-02)
``worker``      the research worker of its own Compose project is running and healthy; warn otherwise (research only, AQ #14);
                crit when the research launcher unit is not running
``terminals``   the MT5 link of every terminal after the first, from the states the api stores: not connected for more than five
                minutes is warn. ``containers`` sees a closed port only, not a lost MT5 link
``scalping``    Scalping Experimental PAPER: off is the operator's choice (ok); a halted engine, or an open virtual position that
                is past its time limit by more than two minutes, is warn (AQ #14). Counts only: no price, balance or result.
                The status is the stored one, not a sign of life. The API must know every check name (``routes/host_health``), so
                the API image of the same release is deployed before this tool is installed, and a rollback restores this
                file before the older API image

The compose overlay set comes from ``--overlay`` or ``TECHI_COMPOSE_OVERLAYS`` (as in
``techi-backup-run``; default ``compose.linode.yaml``), and ``--env-file`` may be repeated, so the
checks see exactly the running on-prem stack.

Notifications go through an adapter and only on a **state change** (``--state`` file):
``stdout`` (journal) and ``outbox:<file>`` (JSONL, 0600) are implemented. E-mail is the decided
channel (OD-27), but the health check never sends mail itself: ``techi-alert drain``
(deploy/techi_ops/alerting.py) delivers the outbox once the operator configures the sender, so
``--notify email`` is BLOCKED (exit 3). Nothing here calls a paid or external service.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from deploy.techi_ops.backup import DEFER_FILE, default_max_age_hours, offsite_deferral, set_sizes
from deploy.techi_ops.backup import Ctl as BackupCtl
from deploy.techi_ops.common import (
    Blocked,
    OpsError,
    Runner,
    dump_json,
    run_command,
    write_exclusive,
)

LEVELS = {"ok": 0, "warn": 1, "crit": 2}
OVERLAY = re.compile(r"^compose\.[a-z0-9.-]+\.yaml$")
# One read-only query inside the postgres container; no value of the query reaches the alert text.
OPS_QUERY = (
    "SELECT json_build_object("
    "'snapshot_age_s', extract(epoch from now() - (SELECT max(observed_at) FROM market_snapshots"
    " WHERE source = 'mt5-gateway')),"  # Binance rows must never hide a silent MT5 gateway
    "'schedule', (SELECT value FROM dashboard_settings WHERE key = 'analysis_schedule'),"
    "'mode', (SELECT value FROM dashboard_settings WHERE key = 'analysis_scheduler_mode'),"
    "'last_scheduled_run_age_s', extract(epoch from now() - (SELECT max(started_at) FROM analysis_requests"
    " WHERE idempotency_key LIKE 'sched-%' AND mode = 'research'"
    " AND provenance->'trigger'->>'kind' = 'schedule')))"
)
# The last stored link state of every MT5 terminal after the first (broker_status keeps changes only).
# ``age_s``: since when the link is down (the first row after the last connected one), or since it is connected.
# ``seen_s``: the api repeats the state every ten minutes, so an old row means that nobody reports any more.
TERMINALS_QUERY = (
    "WITH rows AS (SELECT venue, state, ts, id, max(id) OVER (PARTITION BY venue) AS newest,"
    " max(id) FILTER (WHERE state IN ('connected', 'not_configured')) OVER (PARTITION BY venue) AS good"
    " FROM broker_status WHERE venue LIKE 'mt5:%')"
    " SELECT json_build_object('terminals', (SELECT json_object_agg(venue, json_build_object("
    "'state', state, 'age_s', age, 'seen_s', seen)) FROM (SELECT venue, max(state) FILTER (WHERE id = newest) AS state,"
    " extract(epoch from now() - min(ts) FILTER (WHERE id > coalesce(good, 0) OR id = newest)) AS age,"
    " extract(epoch from now() - max(ts) FILTER (WHERE id = newest)) AS seen FROM rows GROUP BY venue) last"
    " WHERE state <> 'not_configured'))"
)
# Scalping Experimental PAPER: its status and the virtual positions nobody closed in time.
SCALPING_QUERY = (
    "SELECT json_build_object("
    "'status', (SELECT status FROM scalp_account LIMIT 1),"
    "'overdue', (SELECT count(*) FROM scalp_positions WHERE (status = 'open' AND expires_at < now() - interval '2 minutes')"
    " OR (status = 'reserved' AND reserve_expires_at < now() - interval '2 minutes')),"
    "'open', (SELECT count(*) FROM scalp_positions WHERE status IN ('reserved', 'open')))"
)
OPTIONAL_SERVICES = ("mt5", "mt5-ea", "proxy")
WORKER = (
    "techi-research",
    "research-worker",
)  # its Compose project and service (compose.research-worker.yaml)
LAUNCHER_CONFIG = Path(
    "/etc/techi/research-launcher.json"
)  # root-owned launcher config (not a secret)
IMAGE_ID = re.compile(r"^sha256:[0-9a-f]{64}$")
BACKUP_UNITS = ("techi-backup.service", "techi-backup-prune.service")
LAUNCHER_UNIT = "techi-research-launcher.service"
JOB_MEMORY_BYTES = (
    768 * 1024**2
)  # mem_limit of the backup jobs in compose.onprem.yaml (a test binds the two)
JOB_MEMORY_WARN = 0.7
STAGING = Path("/run/techi/backup-staging")
STAGING_WARN = 1.5  # staging should hold this multiple of the last set; a cycle is refused below 1.1


def weekend_closure(now: datetime) -> bool:
    """Conservative XAUUSD weekly closure: Friday 21:00 UTC to Monday 00:00 UTC."""
    weekday, hour = now.weekday(), now.hour
    return (weekday == 4 and hour >= 21) or weekday in (5, 6)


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
    launcher_config: Path = LAUNCHER_CONFIG
    mounts: Path = Path("/proc/mounts")
    defer_file: Path = DEFER_FILE
    staging: Path = STAGING

    # ------------------------------------------------------------------ systemd units
    def failed_units(self, names: tuple[str, ...], *, resident: bool = False) -> tuple[list[str], bool]:
        """The units whose last run failed, and whether systemd answered for every one of them. A ``resident``
        unit must also be active: with Restart=always a crash loop stays `activating` and never `failed`."""
        try:
            result = self.run(["systemctl", "show", "--property=Id,LoadState,ActiveState,Result", *names])
        except OSError:
            return [], False
        units = [dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
                 for block in result.stdout.split("\n\n") if block.strip()]  # fmt: skip
        failed = []
        for u in units:
            state = u.get("ActiveState")
            if u.get("LoadState") != "loaded":
                failed.append(f"{u.get('Id')} is not installed ({u.get('LoadState')})")
            elif state == "failed":
                failed.append(f"{u.get('Id')} failed ({u.get('Result')})")
            elif resident and state != "active":
                failed.append(f"{u.get('Id')} is not running ({state}, {u.get('Result')})")
        return failed, result.returncode == 0 and {u.get("Id") for u in units} >= set(names)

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
        # On-prem services (AQ #14): checked when they are part of the running stack.
        warnings = []
        listed = self.run([*self.compose, "config", "--services"])
        configured = set(listed.stdout.split()) if listed.returncode == 0 else set()
        if not configured:
            warnings.append("the configured services are not readable")
        for service in OPTIONAL_SERVICES:
            row = by_service.get(service)
            if row is None:
                if service in configured:  # part of the stack, but its container is gone
                    problems.append(f"{service} container missing")
                continue
            if row.get("State") != "running":
                problems.append(f"{service} not running")
            elif row.get("Health") not in ("healthy", ""):
                warnings.append(f"{service} {row.get('Health')}")
        states = {s: (r.get("State"), r.get("Health")) for s, r in by_service.items()}
        if problems:
            return Check("containers", "crit", "; ".join(problems + warnings), {"services": states})
        if warnings:
            return Check("containers", "warn", "; ".join(warnings), {"services": states})
        running = sorted(str(s) for s in by_service if by_service[s].get("State") == "running")
        return Check("containers", "ok", f"{', '.join(running)} running and healthy",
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

    def sandbox_image(self) -> Check:
        """The sandbox image ID pinned in the launcher config must exist locally (a prune removes untagged ones)."""
        if not self.launcher_config.is_file():
            return Check("sandbox_image", "ok", "no research launcher configured on this host")
        try:
            pinned = json.loads(self.launcher_config.read_text(encoding="utf-8")).get("image")
        except (OSError, ValueError, AttributeError):
            return Check("sandbox_image", "crit", "launcher config unreadable")
        if not isinstance(pinned, str) or not IMAGE_ID.fullmatch(pinned):
            return Check("sandbox_image", "crit", "launcher config has no pinned sha256 image ID")
        result = self.run(["docker", "image", "inspect", pinned, "--format", "{{.Id}}"])
        if result.returncode != 0:
            return Check("sandbox_image", "crit", f"pinned sandbox image {pinned[:19]} is missing locally",
                         {"image": pinned[:19]})  # fmt: skip
        return Check("sandbox_image", "ok", f"pinned sandbox image {pinned[:19]} present",
                     {"image": pinned[:19]})  # fmt: skip

    def worker(self) -> Check:
        """The research worker runs in its own Compose project, so ``containers`` never sees it."""
        if not self.launcher_config.is_file():
            return Check("worker", "ok", "no research worker configured on this host")
        failed, known = self.failed_units((LAUNCHER_UNIT,), resident=True)
        if failed:
            return Check("worker", "crit", failed[0])
        if not known:
            return Check(
                "worker", "warn", "the state of the research launcher unit is not readable"
            )
        result = self.run(["docker", "ps", "--all", "--filter", f"label=com.docker.compose.project={WORKER[0]}",
                           "--filter", f"label=com.docker.compose.service={WORKER[1]}", "--format", "{{.State}}|{{.Status}}"])  # fmt: skip
        if result.returncode != 0:
            return Check("worker", "warn", "docker ps failed")
        rows = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        running = [r for r in rows if r.startswith("running|")]
        if not running:
            return Check(
                "worker",
                "warn",
                "research worker not running" if rows else "research worker container missing",
            )
        if not any("(healthy)" in r for r in running):
            return Check(
                "worker",
                "warn",
                "research worker starting"
                if "starting" in running[0]
                else "research worker unhealthy",
            )
        return Check("worker", "ok", "research worker running and healthy")

    # ------------------------------------------------------------------ application data
    def scalping(self) -> Check:
        data = self.ops_data(SCALPING_QUERY)
        if data is None:
            return Check("scalping", "warn", "database not readable for the scalping check")
        try:
            status, overdue, held = (
                data.get("status"),
                int(data.get("overdue") or 0),
                int(data.get("open") or 0),
            )
        except (TypeError, ValueError, OverflowError):
            return Check("scalping", "warn", "the scalping check got no usable counts")
        info = {"status": status, "open": held, "overdue": overdue}
        if overdue:
            return Check(
                "scalping", "warn", f"{overdue} virtual position(s) past their time limit", info
            )
        if status == "halted":
            return Check(
                "scalping", "warn", "the engine halted itself; the dashboard names the reason", info
            )
        return Check(
            "scalping",
            "ok",
            "not activated" if status is None else f"stored status: {status}",
            info,
        )

    def terminals(self, grace_s: float = 300, silent_s: float = 1500) -> Check:
        """The MT5 link of each further terminal, as the api stored it. Its container can be healthy while the link is down."""
        data = self.ops_data(TERMINALS_QUERY)
        if data is None:
            return Check("terminals", "warn", "database not readable for the terminal check")
        found = _json_value(data.get("terminals")) or {}
        if not found:
            return Check("terminals", "ok", "no further MT5 terminal recorded")
        try:
            rows = {
                name.removeprefix("mt5:"): (str(v["state"]), float(v["age_s"]), float(v["seen_s"]))
                for name, v in found.items()
            }
        except (AttributeError, KeyError, TypeError, ValueError):
            return Check("terminals", "warn", "the terminal check got no usable states")
        info = {"terminals": {name: state for name, (state, _, _) in rows.items()}}
        down = [f"{name}: no report for {int(seen // 60)} min" if seen > silent_s else f"{name} {state} for {int(age // 60)} min"
                for name, (state, age, seen) in sorted(rows.items())
                if seen > silent_s or (state != "connected" and age > grace_s)]  # fmt: skip
        if down:
            return Check("terminals", "warn", "; ".join(down), info)
        return Check(
            "terminals",
            "ok",
            ", ".join(f"{name} {state}" for name, (state, _, _) in sorted(rows.items())),
            info,
        )

    def ops_data(self, query: str = OPS_QUERY) -> dict[str, Any] | None:
        """The read-only result of one fixed query (default OPS_QUERY), or None when the database cannot be read."""
        shell = ('PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")" psql -h 127.0.0.1 '
                 '-U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -v ON_ERROR_STOP=1 '
                 '-c "SET default_transaction_read_only = on" -c "$1"')  # fmt: skip
        result = self.run([*self.compose, "exec", "-T", "postgres", "sh", "-c", shell, "ops",
                           query])  # fmt: skip
        if result.returncode != 0:
            return None
        lines = [line for line in result.stdout.splitlines() if line.strip().startswith("{")]
        try:
            value = json.loads(lines[-1]) if lines else None
        except ValueError:
            return None
        return value if isinstance(value, dict) else None

    def gateway_data(self, data: dict[str, Any] | None, warn_s: float = 300,
                     crit_s: float = 900) -> Check:  # fmt: skip
        if data is None:
            return Check("gateway_data", "warn", "database not readable for the market data check")
        age = data.get("snapshot_age_s")
        if age is None:
            return Check("gateway_data", "warn", "no market snapshot recorded")
        age = float(age)
        status = "crit" if age > crit_s else "warn" if age > warn_s else "ok"
        return Check("gateway_data", status, f"newest market snapshot {int(age)} s old",
                     {"snapshot_age_s": round(age)})  # fmt: skip

    def scheduler(self, data: dict[str, Any] | None) -> Check:
        if data is None:
            return Check("scheduler", "warn", "database not readable for the scheduler check")
        schedule = _json_value(data.get("schedule")) or {}
        mode_cfg = _json_value(data.get("mode")) or {}
        if not schedule.get("enabled"):
            return Check(
                "scheduler", "ok", "scheduled analysis OFF (operator choice)", {"enabled": False}
            )
        mode = str(mode_cfg.get("mode") or "FIXED_INTERVAL")
        if mode != "FIXED_INTERVAL" and mode_cfg.get("dry_run"):
            return Check("scheduler", "ok", f"{mode} in dry run", {"enabled": True, "mode": mode})
        if mode == "EVENT_DRIVEN":
            return Check("scheduler", "ok", "event-driven: no fixed cadence", {"mode": mode})
        minutes = max(1, int(mode_cfg.get("periodic_context_minutes") or 60)
                      if mode == "ADAPTIVE_HYBRID" else int(schedule.get("interval_minutes") or 15))  # fmt: skip
        info = {"enabled": True, "mode": mode, "interval_minutes": minutes}
        if weekend_closure(self.now()):
            return Check("scheduler", "ok", "XAUUSD weekend closure: cadence not checked", info)
        age = data.get("last_scheduled_run_age_s")
        limit = timedelta(minutes=2 * minutes).total_seconds()
        if age is None or float(age) > limit:
            last = "none" if age is None else f"{int(float(age) // 60)} min ago"
            return Check("scheduler", "warn", f"schedule ON but no scheduled real run within "
                                              f"{2 * minutes} min (last: {last})", info)  # fmt: skip
        return Check(
            "scheduler", "ok", f"last scheduled real run {int(float(age) // 60)} min ago", info
        )

    # ------------------------------------------------------------------ backup
    def backup(self, directory: Path, max_age_hours: float, *, full: bool = False) -> Check:
        report = BackupCtl(now=self.now()).status(
            directory, max_age_hours, offsite=full, full_only=full
        )
        status = "ok" if report["fresh"] else ("crit" if not report.get("sets") or not report.get(
            "intact", True) else "warn")  # fmt: skip
        details = [str(report["detail"])]
        if report.get("newest_manifest"):
            sizes = set_sizes(Path(report["newest_manifest"]))
            # the dump job holds two copies of its file in tmpfs, the snapshot job one
            used = max(2 * sizes.get("dump", 0), sizes.get("state", 0)) / JOB_MEMORY_BYTES
            if used >= JOB_MEMORY_WARN:
                status = "warn" if status == "ok" else status
                details.append(f"the backup jobs need {round(100 * used)} % of their memory limit")
            try:
                room = self.disk_usage(str(self.staging)).total
            except OSError:
                room = None  # no staging on this host; the cycle itself refuses without it
            if room is not None and room < STAGING_WARN * sum(sizes.values()):
                status = "warn" if status == "ok" else status
                details.append(f"staging ({room >> 20} MiB) is getting too small for the next sets")
        failed, known = self.failed_units(BACKUP_UNITS)
        if failed:
            status = "crit"
        elif not known:
            status = "warn" if status == "ok" else status
            details.append("the state of the backup units is not readable")
        return Check("backup", status, "; ".join(failed + details),
                     {k: report.get(k) for k in ("newest", "age_hours", "sets")})  # fmt: skip

    def backup_offsite(self, directory: Path, mount: Path, expected_id: str | None,
                       fstype: str | None, max_age_hours: float, *, full: bool = False) -> Check:  # fmt: skip
        """The off-VM copy (P0-08): mount identity first, then the newest set (sizes only: this runs
        every few minutes over the network; upload and the daily prune re-hash every set)."""
        ctl = BackupCtl(now=self.now(), mounts=self.mounts)
        data: dict[str, Any] = {}
        try:
            ctl.guard(mount, expected_id, fstype).check(directory)
            report = ctl.status(directory, max_age_hours, offsite=True, full_only=full, quick=True)
        except (OpsError, OSError) as error:
            reason = str(error) if isinstance(error, OpsError) else type(error).__name__
            status, detail = "crit", f"off-VM target unavailable: {reason[:150]}"
        else:
            data = {k: report.get(k) for k in ("newest", "age_hours", "sets")}
            status = "ok" if report["fresh"] else ("crit" if not report.get("sets") or not report.get(
                "intact", True) else "warn")  # fmt: skip
            detail = (f"newest off-VM set {report['newest']} is {report['age_hours']} h old"
                      if report["fresh"] else f"off-VM: {report['detail']}")  # fmt: skip
            if report.get("quarantined"):  # a set that failed verification after publication
                status = "warn" if status == "ok" else status
                detail += f"; {report['quarantined']} quarantined set(s) to inspect"
                data["quarantined"] = report["quarantined"]
        deferral = offsite_deferral(self.defer_file, self.now())
        if deferral is not None and status != "ok":
            status = "warn" if status == "crit" else status
            detail += f" (deferred by the operator until {deferral['until']})"
        return Check("backup_offsite", status, detail, data)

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


def _json_value(value: Any) -> dict[str, Any] | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def compose_command(project_dir: str, env_files: list[str], overlays: list[str]) -> list[str]:
    """The running stack's compose invocation; overlay names are validated like techi-backup-run."""
    command = ["docker", "compose", "--project-directory", project_dir]
    for env_file in env_files:
        command += ["--env-file", env_file]
    command += ["-f", f"{project_dir}/compose.yaml"]
    for overlay in overlays:
        if not OVERLAY.fullmatch(overlay):
            raise ValueError(f"invalid overlay name: {overlay!r}")
        command += ["-f", f"{project_dir}/{overlay}"]
    return command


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
    """Appends one JSON line per alert; ``techi-alert drain`` mails it (OD-27, sender not configured)."""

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
        raise Blocked(
            "e-mail (OD-27) is sent by `techi-alert drain` from the outbox, never by the "
            "health check itself; use --notify outbox:FILE"
        )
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


def write_report(path: Path, overall: str, checks: list[Check], now: datetime) -> None:
    """Atomic, world-readable dashboard report: names, levels and short details only (no data)."""
    body = {
        "version": 1,
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": overall,
        "checks": [{"name": c.name, "status": c.status, "detail": c.detail[:200]} for c in checks],
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    write_exclusive(tmp, json.dumps(body).encode())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def main(argv: list[str] | None = None, monitor: Monitor | None = None) -> int:
    parser = argparse.ArgumentParser(prog="techi-healthcheck", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    parser.add_argument("--project-dir", default="/opt/techi")
    parser.add_argument(
        "--env-file",
        action="append",
        default=None,
        help="compose env file (repeat; default /opt/techi/techi.env)",
    )
    parser.add_argument("--overlay", action="append", default=None,
                        help="compose overlay of the running stack (repeat; default TECHI_COMPOSE_OVERLAYS "
                             "or compose.linode.yaml)")  # fmt: skip
    parser.add_argument("--launcher-config", default=str(LAUNCHER_CONFIG),
                        help="research launcher config that pins the sandbox image ID")  # fmt: skip
    parser.add_argument("--backup-dir", default="/var/backups/techi")
    parser.add_argument("--backup-max-age-hours", type=float)
    parser.add_argument(
        "--backup-full", action="store_true", help="monitor full application backup sets"
    )
    parser.add_argument("--backup-offsite", default=os.environ.get("TECHI_OFFSITE_DIR", ""),
                        help="off-VM set directory to check (default $TECHI_OFFSITE_DIR; empty = "
                             "no off-VM check)")  # fmt: skip
    parser.add_argument("--offsite-mount", default=os.environ.get("TECHI_OFFSITE_MOUNT", ""),
                        help="its mount point (default $TECHI_OFFSITE_MOUNT, else the directory)")  # fmt: skip
    parser.add_argument("--offsite-id", default=os.environ.get("TECHI_OFFSITE_ID", ""),
                        help="expected identity marker (default $TECHI_OFFSITE_ID)")  # fmt: skip
    parser.add_argument("--offsite-fstype", default=os.environ.get("TECHI_OFFSITE_FSTYPE", ""),
                        help="expected filesystem type (default $TECHI_OFFSITE_FSTYPE)")  # fmt: skip
    parser.add_argument("--offsite-max-age-hours", type=float)
    parser.add_argument("--disk", action="append", default=None, help="path to watch (repeat)")
    parser.add_argument("--log-window", default="15m")
    parser.add_argument("--state", help="state file for change-only alerts")
    parser.add_argument("--notify", action="append", default=[], help="stdout | outbox:FILE")
    parser.add_argument("--skip", action="append", default=[], help="check name to skip")
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--report", help="write the sanitized report (0644) for the dashboard (AQ #14)"
    )
    args = parser.parse_args(argv)
    overlays = (
        args.overlay or os.environ.get("TECHI_COMPOSE_OVERLAYS", "compose.linode.yaml").split()
    )
    try:
        compose = compose_command(
            args.project_dir, args.env_file or ["/opt/techi/techi.env"], overlays
        )
    except ValueError as error:
        print(f"techi-healthcheck: REFUSED: {error}", file=sys.stderr)
        return 2
    try:
        notifiers = [notifier(spec) for spec in args.notify]
    except Blocked as error:
        print(f"techi-healthcheck: BLOCKED: {error}", file=sys.stderr)
        return 3
    monitor = monitor or Monitor(compose, launcher_config=Path(args.launcher_config))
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
        "sandbox_image": monitor.sandbox_image,
        "worker": monitor.worker,
        "scalping": monitor.scalping,
        "terminals": monitor.terminals,
    }
    if args.backup_offsite:

        def offsite_check() -> Check:
            try:
                limit = args.offsite_max_age_hours or default_max_age_hours(
                    full=args.backup_full, offsite=True
                )
            except OpsError as error:
                return Check("backup_offsite", "crit", str(error))
            return monitor.backup_offsite(
                Path(args.backup_offsite),
                Path(args.offsite_mount or args.backup_offsite),
                args.offsite_id or None,
                args.offsite_fstype or None,
                limit,
                full=args.backup_full,
            )

        collectors["backup_offsite"] = offsite_check
    if not {"gateway_data", "scheduler"} <= set(args.skip):
        ops = monitor.ops_data()
        collectors["gateway_data"] = lambda: monitor.gateway_data(ops)
        collectors["scheduler"] = lambda: monitor.scheduler(ops)
    checks = [collect() for name, collect in collectors.items() if name not in args.skip]
    overall = worst(checks)
    now = monitor.now()
    for event in transitions(checks, Path(args.state) if args.state else None, now):
        for target in notifiers:
            target.send(event)
    if args.report:
        write_report(Path(args.report), overall, checks, now)
    if args.json:
        print(dump_json({"status": overall, "checks": [c.as_dict() for c in checks]}))
    else:
        for check in checks:
            print(f"{check.status.upper():<5} {check.name:<11} {check.detail}")
    return LEVELS[overall]

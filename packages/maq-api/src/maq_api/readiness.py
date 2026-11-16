"""Readiness, separate from liveness (R5-B2).

* **Liveness** is ``GET /api/v1/livez``: the process answers, exactly ``{"status": "ok"}``,
  nothing else (B2, T-LIVE-01). Docker's ``HEALTHCHECK`` uses it, so a database outage does
  not make Docker restart a healthy process in a loop.
* **Readiness** is ``maq-api ready``: can this build serve real traffic *now*? It is a host
  command (``docker compose exec -T api maq-api ready --json``), **not** an HTTP route, so the
  public route list stays exactly four (``maq_api.permissions``) and nothing about the database,
  the schema or the operators is ever served to an anonymous client.

Checks, in order (each one is reported; the first failure does not hide the others):

``database``  configured (no silent SQLite default when PostgreSQL is required), the
              driver is installed (``driver_missing`` otherwise, never "unavailable") and a
              ``SELECT 1`` answers within the connect timeout;
``schema``    the database revision equals this build's Alembic head (T-CMP-04);
``auth``      an admin that is enrolled (or inside its enrolment window) exists and the
              credential store opens, i.e. ``serve --behind-proxy`` would start (D-42).

The report never contains the URL, a host name, a password or an exception message: only the
exception class. Exit status: 0 ready, 1 not ready (``maq-api`` exits 2 on refused settings).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from maq_api.settings import ApiSettings


@dataclass(frozen=True)
class Check:
    ok: bool
    detail: str
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "detail": self.detail, **self.data}


@dataclass(frozen=True)
class Readiness:
    checks: dict[str, Check]

    @property
    def ready(self) -> bool:
        return all(check.ok for check in self.checks.values())

    def as_dict(self) -> dict[str, Any]:
        return {"ready": self.ready,
                "checks": {name: c.as_dict() for name, c in self.checks.items()}}  # fmt: skip


def check_readiness(
    settings: ApiSettings, *, require_postgres: bool = False, check_auth: bool = True
) -> Readiness:
    from maq_api.db.session import Database

    checks: dict[str, Check] = {}
    backend = settings.database_kind
    if require_postgres and not settings.database_url_configured:
        checks["database"] = Check(False, "not_configured: MAQ_API_DATABASE_URL(_FILE) is not set")
    elif require_postgres and backend != "postgresql":
        checks["database"] = Check(False, f"wrong_backend: {backend}, PostgreSQL is required")
    if "database" in checks:
        checks["schema"] = Check(False, "skipped: no usable database")
        if check_auth:
            checks["auth"] = Check(False, "skipped: no usable database")
        return Readiness(checks)

    missing = _missing_sqlite_file(settings.database_url)
    if missing:
        # R5-D P3-1: a readiness check never creates a database (SQLite would create an empty
        # file on connect and then report it "reachable").
        return _unavailable(checks, FileNotFoundError(missing), backend, check_auth,
                            detail=f"missing: {missing}")  # fmt: skip
    try:
        # Constructing the engine can already fail (e.g. the SQLite default under a missing
        # state volume): a report, never a traceback.
        database = Database(settings.database_url, connect_timeout=settings.db_connect_timeout)
    except ImportError as error:
        # R5-F F2: a missing database driver is a broken installation, never "the database is
        # unavailable" (which would send the operator to look at the server).
        return _unavailable(checks, error, backend, check_auth,
                            detail=f"driver_missing: {type(error).__name__} (install the "
                                   f"database driver for {backend})")  # fmt: skip
    except Exception as error:
        return _unavailable(checks, error, backend, check_auth)
    try:
        try:
            latency = database.ping()
        except Exception as error:  # unreachable, refused, auth failure: class name only
            return _unavailable(checks, error, backend, check_auth)
        checks["database"] = Check(True, "reachable",
                                   {"backend": backend, "latency_ms": round(latency, 1)})  # fmt: skip
        try:
            current, head = database.current_revision(), database.head_revision()
        except Exception as error:
            checks["schema"] = Check(False, f"unreadable: {type(error).__name__}")
        else:
            checks["schema"] = Check(
                current == head,
                "at_head" if current == head else "mismatch: run the migrate job (db upgrade)",
                {"current": current, "head": head},
            )
    finally:
        database.dispose()
    if check_auth:
        from maq_api.auth_readiness import auth_ready

        ok, why = auth_ready(settings)
        checks["auth"] = Check(ok, why)
    return Readiness(checks)


def _missing_sqlite_file(url: str) -> str | None:
    from pathlib import Path

    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite" or not parsed.database:
        return None
    if parsed.database == ":memory:" or parsed.database.startswith("file:"):
        return None
    return None if Path(parsed.database).is_file() else "the SQLite database file does not exist"


def _unavailable(checks: dict[str, Check], error: Exception, backend: str,
                 check_auth: bool, detail: str | None = None) -> Readiness:  # fmt: skip
    checks["database"] = Check(False, detail or f"unavailable: {type(error).__name__}",
                               {"backend": backend})  # fmt: skip
    checks["schema"] = Check(False, "skipped: database unavailable")
    if check_auth:
        checks["auth"] = Check(False, "skipped: database unavailable")
    return Readiness(checks)

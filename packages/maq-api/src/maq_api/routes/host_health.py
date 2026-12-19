"""Read the host health check report (``techi-healthcheck --report``) without host access (AQ #14).

The report is a sanitized JSON file written by the host timer into a directory that Compose mounts
read-only. The API never reaches the Docker socket, the host or the database of the checks.
"""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Response
from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from maq_api.routes.deps import Ctx

router = APIRouter(tags=["system"])

Level = Literal["ok", "warn", "crit"]
# every check name deploy/techi_ops/monitor.py can emit: one unknown name rejects the whole report
CheckName = Literal[
    "containers", "postgres", "readiness", "backup", "disk", "memory", "app_errors",
    "gateway_data", "scheduler", "sandbox_image", "worker", "scalping", "terminals", "backup_offsite",
]  # fmt: skip
MAX_REPORT = 32 * 1024
STALE_AFTER = timedelta(minutes=15)  # the timer runs every 5 minutes


class HostCheck(BaseModel):
    name: CheckName
    status: Level
    detail: str = Field(max_length=200)


class HostReport(BaseModel):
    version: Literal[1]
    generated_at: AwareDatetime
    status: Level
    checks: list[HostCheck] = Field(max_length=20)


class HostHealthView(BaseModel):
    configured: bool
    available: bool
    stale: bool = False
    generated_at: AwareDatetime | None = None
    age_seconds: int | None = None
    status: Level | None = None
    checks: list[HostCheck] = Field(default_factory=list)


def read_report(path: Path | None, now: datetime) -> HostHealthView:
    if path is None:
        return HostHealthView(configured=False, available=False)
    unavailable = HostHealthView(configured=True, available=False)
    try:
        if path.is_symlink():
            return unavailable
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_REPORT:
                return unavailable
            payload = handle.read(MAX_REPORT + 1)
        if len(payload) > MAX_REPORT:
            return unavailable
        report = HostReport.model_validate_json(payload)
    except (OSError, ValidationError):
        return unavailable
    if report.generated_at > now + timedelta(minutes=1):
        return unavailable
    age = now - report.generated_at
    return HostHealthView(
        configured=True,
        available=True,
        stale=age > STALE_AFTER,
        generated_at=report.generated_at,
        age_seconds=max(0, int(age.total_seconds())),
        status=report.status,
        checks=report.checks,
    )


@router.get("/host-health")
def host_health(ctx: Ctx, response: Response) -> HostHealthView:
    response.headers["Cache-Control"] = "no-store"
    return read_report(ctx.settings.host_health_file, datetime.now(UTC))

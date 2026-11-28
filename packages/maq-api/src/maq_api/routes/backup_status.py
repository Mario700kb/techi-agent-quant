"""Read sanitized host backup metadata without access to archives or host controls."""

from __future__ import annotations

import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Response
from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from maq_api.routes.deps import Ctx

router = APIRouter(tags=["system"])

BackupStatus = Literal["SUCCESS", "RUNNING", "FAILED", "STALE", "NEVER_RUN", "UNKNOWN"]
CleanupStatus = Literal[
    "SUCCESS", "NOTHING_TO_DELETE", "FAILED", "SKIPPED", "RUNNING", "NEVER_RUN", "UNKNOWN"
]
Reason = Literal[
    "preflight",
    "image-inventory",
    "database-dump",
    "state-snapshot",
    "configuration",
    "verification",
    "publication",
    "backup-failed",
    "preview-only",
    "retention",
    "metadata-stale",
]
Count = Annotated[int, Field(ge=0)]
MAX_METADATA = 64 * 1024
FRESHNESS = timedelta(hours=26)
RUN_TIMEOUT = timedelta(minutes=35)


class BackupAttempt(BaseModel):
    status: BackupStatus = "UNKNOWN"
    attempted_at: AwareDatetime | None = None
    succeeded_at: AwareDatetime | None = None
    duration_seconds: Count | None = None
    size_bytes: Count | None = None
    integrity: Literal["VERIFIED", "FAILED"] | None = None
    encrypted: bool | None = None
    reason: Reason | None = None


class CleanupAttempt(BaseModel):
    status: CleanupStatus = "UNKNOWN"
    attempted_at: AwareDatetime | None = None
    succeeded_at: AwareDatetime | None = None
    removed_sets: Count | None = None
    reclaimed_bytes: Count | None = None
    reason: Reason | None = None


class BackupView(BaseModel):
    backup: BackupAttempt = Field(default_factory=BackupAttempt)
    cleanup: CleanupAttempt = Field(default_factory=CleanupAttempt)
    backup_type: Literal["FULL_APPLICATION"] | None = None
    location: Literal["LOCAL"] | None = None
    capacity_bytes: Count | None = None
    used_bytes: Count | None = None
    retained_sets: Count | None = None
    next_at: AwareDatetime | None = None
    history: list[BackupAttempt] = Field(default_factory=list, max_length=30)
    retention_days: Literal[5] = 5
    minimum_verified_sets: Literal[2] = 2
    freshness_hours: Literal[26] = 26


class HostStatus(BackupView):
    version: Literal[1]
    updated_at: AwareDatetime
    backup: BackupAttempt
    cleanup: CleanupAttempt


def read_status(path: Path | None, now: datetime) -> BackupView:
    if path is None:
        return BackupView()
    try:
        if path.is_symlink():
            return BackupView()
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_METADATA:
                return BackupView()
            payload = handle.read(MAX_METADATA + 1)
            if len(payload) > MAX_METADATA:
                return BackupView()
        state = HostStatus.model_validate_json(payload)
    except (OSError, ValidationError):
        return BackupView()

    if state.updated_at > now + timedelta(minutes=1):
        return BackupView()
    for attempt in (state.backup, state.cleanup):
        if attempt.status == "RUNNING" and (
            attempt.attempted_at is None or now - attempt.attempted_at > RUN_TIMEOUT
        ):
            attempt.status, attempt.reason = "UNKNOWN", "metadata-stale"
    if state.backup.status == "SUCCESS":
        if state.backup.succeeded_at is None or state.backup.integrity != "VERIFIED":
            state.backup.status = "UNKNOWN"
        elif now - state.backup.succeeded_at > FRESHNESS:
            state.backup.status = "STALE"
    if state.next_at is not None and state.next_at <= now:
        state.next_at = None
    return BackupView.model_validate(state.model_dump())


@router.get("/backup-status")
def backup_status(ctx: Ctx, response: Response) -> BackupView:
    response.headers["Cache-Control"] = "no-store"
    return read_status(ctx.settings.backup_status_file, datetime.now(UTC))

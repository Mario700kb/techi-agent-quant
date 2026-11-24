"""Strategy Factory SF-1 routes: the version registry and spread profiles (research only).

GET routes read; the two POST routes register a bundled specification file or store a spread
profile (CONFIGURE permission, CSRF, recorded as events). None backtests, opens a PAPER
position or reaches a broker.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from maq_api.factory import costs, overview, registry
from maq_api.routes.deps import Ctx, Db
from maq_api.status import EventCategory, Severity

router = APIRouter(prefix="/factory", tags=["strategy factory (research only)"])
INSTRUMENT = Annotated[str, Query(pattern=r"^[A-Z0-9._]{3,16}$")]
PROFILE_DAYS = 28  # the live profile and a stored one cover the last four weeks


class RegisterBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file: str = Field(max_length=128)


class ProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument: str = Field(pattern=r"^[A-Z0-9._]{3,16}$")


def _config_dir(ctx: Ctx) -> Path:
    return Path(ctx.settings.config_dir)


@router.get("/strategies")
def strategies(ctx: Ctx, db: Db) -> dict[str, Any]:
    """Registered versions and the bundled specification files."""
    return registry.view(db, _config_dir(ctx))


@router.get("/research")
def research_overview(db: Db) -> dict[str, Any]:
    """The research dashboard: versions with readiness / outcome / eligibility kept apart,
    recorded backtests (gate matrix, corrected DSR), analysis artifacts, campaigns and candidates,
    the activity trail, broker cost profiles, program accounting and the chain check."""
    return overview.build(db)


@router.get("/versions/{version_id}")
def version(version_id: str, db: Db) -> dict[str, Any]:
    try:
        found = registry.detail(db, version_id)
    except registry.RegistryError as error:  # a version in a newer format than this build
        raise HTTPException(409, detail=str(error)) from None
    if found is None:
        raise HTTPException(404, detail="unknown strategy version")
    return found


@router.post("/versions")
def register(body: RegisterBody, request: Request, ctx: Ctx, db: Db) -> JSONResponse:
    """Register a bundled file as an immutable version (same content: the existing row)."""
    operator = getattr(request.state, "operator_id", None)
    try:
        row, created = registry.register(db, _config_dir(ctx), body.file, operator)
    except registry.RegistryError as error:
        status = (
            404
            if error.code == "not_found"
            else 409
            if error.code == "version_label_taken"
            else 422
        )
        return JSONResponse({"error": error.code, "detail": str(error)}, status)
    if created:
        ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_version_registered",
                            f"strategy {row.strategy_id} {row.version_label} registered ({row.id[:12]})",
                            details={"version_id": row.id, "file": body.file})  # fmt: skip
        ctx.bump()
    found = registry.detail(db, row.id)
    return JSONResponse({**(found or {}), "created": created}, 201 if created else 200)


@router.get("/cost-profile")
def cost_profile(db: Db, instrument: INSTRUMENT = "XAUUSD") -> dict[str, Any]:
    """The live spread profile of the last four weeks (computed, not stored)."""
    since = datetime.now(UTC) - timedelta(days=PROFILE_DAYS)
    return {**costs.profile(db, instrument, since=since), "days_window": PROFILE_DAYS}


@router.get("/cost-profiles")
def cost_profiles(db: Db, instrument: INSTRUMENT | None = None) -> list[dict[str, Any]]:
    return costs.stored(db, instrument)


@router.post("/cost-profiles")
def store_cost_profile(body: ProfileBody, request: Request, ctx: Ctx, db: Db) -> JSONResponse:
    """Store the current four-week profile; SF-2 refers to it by its id."""
    operator = getattr(request.state, "operator_id", None)
    since = datetime.now(UTC) - timedelta(days=PROFILE_DAYS)
    try:
        row = costs.store(db, body.instrument, operator, since=since)
    except ValueError as error:
        return JSONResponse({"error": "no_quotes", "detail": str(error)}, 422)
    ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "factory_cost_profile_stored",
                        f"{body.instrument} spread profile stored ({row.samples} ticks, {row.id[:12]})",
                        details={"profile_id": row.id})  # fmt: skip
    return JSONResponse({"id": row.id, "samples": row.samples,
                         "representative": bool(row.profile.get("representative"))}, 201)  # fmt: skip

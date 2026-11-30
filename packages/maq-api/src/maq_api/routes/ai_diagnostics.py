"""A7 AI diagnostics: read-only views of agent performance, consensus and PAPER plan outcomes.

GET only, no side effects (ADR-0015 §3); the computation lives in ``services.ai_diagnostics``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response

from maq_api.routes.deps import Db
from maq_api.services import a7_experiments, ai_diagnostics

router = APIRouter(tags=["analysis"])

Engine = Literal["mt5", "binance_spot", "binance_rule", "binance_veto"]


def _since(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        day = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(422, detail=f"not an ISO date: {value!r}") from None
    return (day if day.tzinfo else day.replace(tzinfo=UTC)).astimezone(UTC)


@router.get("/ai-diagnostics")
def get_diagnostics(
    db: Db, response: Response, engine: Engine = "mt5", since: str | None = None
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return ai_diagnostics.diagnostics(db, engine=engine, since=_since(since))


@router.get("/ai-diagnostics/evidence")
def get_evidence(
    db: Db,
    response: Response,
    engine: Engine = "mt5",
    since: str | None = None,
    limit: Annotated[int, Query(ge=1, le=ai_diagnostics.MAX_TRADES)] = ai_diagnostics.MAX_TRADES,
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return ai_diagnostics.evidence(db, engine=engine, since=_since(since), limit=limit)


@router.get("/ai-diagnostics/experiments")
def get_experiments(db: Db, response: Response) -> dict[str, Any]:
    """Recorded A7 shadow experiments (metrics only; never validation, tuning or learning)."""
    response.headers["Cache-Control"] = "no-store"
    return {"experiments": a7_experiments.listing(db)}

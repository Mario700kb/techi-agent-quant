"""What the system knows around the gold price: sessions, scheduled releases, and the context of the latest analysis. Read only; it
reads the clock, the shipped calendar and one recorded run, never a terminal."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Response
from sqlalchemy import select

from maq_api.db.models import AnalysisRun
from maq_api.research import comex
from maq_api.routes.deps import Ctx, Db
from maq_api.services import market_context

router = APIRouter(tags=["market"])


@router.get("/market-context")
def get_market_context(ctx: Ctx, db: Db, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    now = datetime.now(UTC)
    row = db.execute(
        select(AnalysisRun.id, AnalysisRun.started_at, AnalysisRun.provenance["decision_snapshot"]["body"]["market_context"])
        .where(AnalysisRun.simulated.is_(False), AnalysisRun.instrument == market_context.INSTRUMENT, AnalysisRun.completed_at.is_not(None))
        .order_by(AnalysisRun.started_at.desc()).limit(1)).first()  # fmt: skip
    section = row[2] if row is not None and isinstance(row[2], dict) and row[2].get("schema") in market_context.READABLE else None
    closed = comex.status()
    return {
        "schema": "techi-market-context-view/1", "as_of": now.isoformat(), "sent_to_agents": ctx.analysis.with_market_context,
        "sessions": market_context.sessions(now), "events": market_context.events(now),
        "latest_analysis": None if row is None else {
            "run_id": row[0], "started_at": market_context.utc_text(row[1]), "with_context": section is not None,
            "trend": section["trend"] if section else None, "dollar": section["dollar"] if section else None,
            "silver": section["silver"] if section else None},
        "comex": {"available": False, "dataset": closed["dataset"], "real_data": closed["real_data"],
                  "confirmed_uses": sorted(k for k, v in closed["grants"].items() if v), "open_uses": sorted(k for k, v in closed["grants"].items() if not v)},
    }  # fmt: skip

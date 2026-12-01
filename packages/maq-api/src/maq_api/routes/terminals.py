"""Multi-terminal read-only view (MT-1..MT-4 foundations, no migration): ``GET /terminals``.

Terminal registry, account binding (masked login), fail-closed identity verification, health and account-specific
exposure from the gateway's live positions, the central exposure and the routing rules. Read only: nothing here can
route, place, change or close an order.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from fastapi.encoders import jsonable_encoder

from maq_api import terminals
from maq_api.routes.deps import Ctx, Db

router = APIRouter(tags=["terminals"])


@router.get("/terminals")
def list_terminals(db: Db, ctx: Ctx, response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder(terminals.view(db, getattr(ctx.monitor, "snapshot", None)))

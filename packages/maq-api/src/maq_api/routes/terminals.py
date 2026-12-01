"""Multi-terminal read-only view (MT-1..MT-4 foundations, no migration): ``GET /terminals``.

Terminal registry, account binding (masked login), fail-closed identity verification, health and account-specific
exposure from the gateway's live positions, the central exposure and the routing rules. Read only: nothing here can
route, place, change or close an order.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Response
from fastapi import Path as PathParam
from fastapi.encoders import jsonable_encoder

from maq_api import terminals
from maq_api.routes.deps import Ctx, Db

router = APIRouter(tags=["terminals"])


@router.get("/terminals")
def list_terminals(db: Db, ctx: Ctx, response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    return jsonable_encoder(
        terminals.view(
            db, getattr(ctx.monitor, "snapshot", None), monitors=getattr(ctx, "terminals", None)
        )
    )


TERMINAL_ID = Annotated[str, PathParam(pattern=r"^[a-z0-9][a-z0-9-]{1,31}$")]


@router.get("/terminals/{terminal_id}")
def get_terminal(db: Db, ctx: Ctx, response: Response, terminal_id: TERMINAL_ID) -> Any:
    """One terminal: binding history, assignments, positions, deals, performance and risk (genuine data only)."""
    response.headers["Cache-Control"] = "no-store"
    data = terminals.detail(
        db,
        getattr(ctx.monitor, "snapshot", None),
        terminal_id,
        monitors=getattr(ctx, "terminals", None),
    )
    if data is None:
        raise HTTPException(404, detail="terminal not found")
    return jsonable_encoder(data)

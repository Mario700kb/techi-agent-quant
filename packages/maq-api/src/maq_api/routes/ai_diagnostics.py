"""A7 AI diagnostics: read-only views of agent performance, consensus and PAPER plan outcomes.

GET only, no side effects (ADR-0015 §3); the computation lives in ``services.ai_diagnostics``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Response

from maq_api.routes.deps import Ctx, Db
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


@router.get("/ai-diagnostics/replay")
def get_replay(ctx: Ctx, db: Db, response: Response, since: str | None = None) -> dict[str, Any]:
    """Recorded live answers re-fused with the V1 fusion variants (zero AI calls, no outcomes)."""
    from maq_api.intelligence.replay import replay_recorded
    from maq_api.services import ai_profiles
    from maq_api.services.analysis import legacy

    response.headers["Cache-Control"] = "no-store"
    root = ctx.analysis.project_root
    config = legacy("tools.config_loader", root).load_yaml(
        ctx.settings.config_dir / "fusion_config.yaml"
    )
    patch = ctx.analysis.live_profile().fusion_patch
    if patch:  # exactly as the live MT5 fusion: the live AI profile's bounded overrides
        config = ai_profiles.merged_fusion(config, patch)
    engine = legacy("fusion.fusion_engine", root)
    return replay_recorded(db, engine.fuse_signals, config, since=_since(since))


@router.get("/ai-diagnostics/cost-optimization")
def get_cost_optimization(ctx: Ctx, db: Db, response: Response) -> dict[str, Any]:
    """Estimated savings of a compact context + cacheable prefix, from recorded snapshots and usage.
    Live AI requests are not changed."""
    from maq_api.intelligence import cost_opt
    from maq_api.services import ai_costs
    from maq_api.services.analysis import legacy

    response.headers["Cache-Control"] = "no-store"
    loader = legacy("agents.prompt_loader", ctx.analysis.project_root)
    prices = {m: (p.input_per_mtok, p.output_per_mtok) for m, p in ai_costs.prices(db).items()}
    return cost_opt.from_recorded(
        db, loader.load_system_prompt(), loader.load_output_schema(), prices
    )

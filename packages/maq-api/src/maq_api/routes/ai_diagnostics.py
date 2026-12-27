"""A7 AI diagnostics: read-only views of agent performance, consensus and PAPER plan outcomes.

GET only, no side effects (ADR-0015 §3); the computation lives in ``services.ai_diagnostics``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response

from maq_api.routes.deps import Ctx, Db
from maq_api.services import (
    a7_experiments,
    ai_diagnostics,
    ai_usage,
    decision_stats,
    scorecard_view,
)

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


@router.get("/ai-diagnostics/decision-statistics")
def get_decision_statistics(db: Db, response: Response) -> dict[str, Any]:
    """Continuous figures by agent, model, prompt and fusion version, for the day, week, month and all time."""
    response.headers["Cache-Control"] = "no-store"
    return decision_stats.statistics(db, datetime.now(UTC))


@router.get("/ai-diagnostics/scorecard")
def get_scorecard(ctx: Ctx, response: Response) -> dict[str, Any]:
    """The recorded OD-07 measurement as the host command last wrote it. No database, no quote, no calculation."""
    response.headers["Cache-Control"] = "no-store"
    return scorecard_view.view(ctx.settings.scorecard_view_file, datetime.now(UTC))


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
    from maq_api.services.analysis import legacy, with_extra_agents

    response.headers["Cache-Control"] = "no-store"
    root = ctx.analysis.project_root
    config = legacy("tools.config_loader", root).load_yaml(
        ctx.settings.config_dir / "fusion_config.yaml"
    )
    patch = ctx.analysis.live_profile(db).fusion_patch
    if patch:  # exactly as the live MT5 fusion: the live AI profile's bounded overrides
        config = ai_profiles.merged_fusion(config, patch)
    engine = legacy("fusion.fusion_engine", root)
    return replay_recorded(db, engine.fuse_signals, config, since=_since(since), extend=with_extra_agents)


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


@router.get("/ai-usage")
def get_ai_usage(db: Db, response: Response) -> dict[str, Any]:
    """AI cost & usage from provider telemetry, with advisory budget warnings (no enforcement)."""
    response.headers["Cache-Control"] = "no-store"
    return ai_usage.usage(db)


@router.put("/settings/ai-budget")
def put_ai_budget(body: ai_usage.Budget, ctx: Ctx, db: Db, http: Request) -> dict[str, Any]:
    """Daily / monthly AI budget WARNINGS. The scheduler and the analysis never read this."""
    from maq_api.security import audit
    from maq_api.status import EventCategory, Severity

    try:
        saved = ai_usage.save_budget(db, body)
    except ai_usage.BudgetRefused as error:
        raise HTTPException(409, detail={"error": "not_active", "message": str(error)}) from None
    audit.append(db, action="config.ai_budget_updated", target_type="dashboard_setting",
                 target_id=ai_usage.BUDGET_KEY, actor=getattr(http.state, "operator_id", None),
                 summary="AI budget warnings updated", details=saved.model_dump())  # fmt: skip
    ctx.recorder.record(db, EventCategory.CONFIG, Severity.INFO, "ai_budget_updated",
                        "AI budget warnings updated (warnings only)", details=saved.model_dump())  # fmt: skip
    ctx.bump()
    return ai_usage.usage(db)


@router.get("/ai-diagnostics/snapshots")
def get_snapshot_status(ctx: Ctx, db: Db, response: Response) -> dict[str, Any]:
    """Decision snapshot coverage, integrity, retention and replay status (zero AI calls)."""
    response.headers["Cache-Control"] = "no-store"
    status = ai_diagnostics.snapshot_status(db)
    replay = get_replay(ctx, db, response)
    status["replay"] = {"runs_with_snapshot": replay["runs_with_snapshot"], "integrity": replay["integrity"],
                        "compatibility": replay["compatibility"], "outcomes": replay["outcomes"]}  # fmt: skip
    return status


@router.get("/ai-diagnostics/learning-evidence")
def get_learning_evidence(db: Db, response: Response, engine: Engine = "mt5") -> dict[str, Any]:
    """The Learning Engine gate: only strictly eligible records (none from the protected window)."""
    from maq_api.intelligence import learning

    response.headers["Cache-Control"] = "no-store"
    return learning.ingest(ai_diagnostics.evidence(db, engine=engine))


@router.get("/ai-diagnostics/malformed")
def malformed_responses(db: Db) -> dict[str, Any]:
    """Sanitized diagnostics of unparseable AI answers (bounded ring; no answer text, digits masked)."""
    from maq_api.services import response_diagnostics

    return response_diagnostics.recent(db)

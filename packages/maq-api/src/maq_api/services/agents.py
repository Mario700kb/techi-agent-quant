"""The agent inventory: what is configured, whether its provider is usable, how it last did.

Read from ``config/model_config.yaml`` and ``config/deepseek_config.yaml``.
"Configured" is checked without calling anything: a CLI agent needs its
command on ``PATH``; the DeepSeek agent needs its API-key environment variable
to be *set* (the value is never read into a response). Opening the dashboard
never starts an analysis or calls a provider.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.orm import Session

from maq_api.db.models import Agent, AgentOutput, AnalysisRun
from maq_api.services.agent_probe import ProbeResult
from maq_core.config import AppConfig

_CLI_PROVIDERS = {
    "gpt": ("OpenAI (Codex CLI)", "GPT / Codex"),
    "claude": ("Anthropic (Claude Code CLI)", "Claude"),
    "gemini": ("Google (Gemini CLI)", "Gemini"),
}


@dataclass(frozen=True)
class AgentDefinition:
    id: str
    display_name: str
    role: str
    provider: str
    model: str
    transport: str
    enabled: bool
    configured: bool
    configuration_detail: str


def agent_definitions(
    config: AppConfig,
    environ: Mapping[str, str],
    which: Callable[[str], str | None] = shutil.which,
) -> list[AgentDefinition]:
    out: list[AgentDefinition] = []
    cli = config.model.cli
    for name, (provider, display) in _CLI_PROVIDERS.items():
        settings = getattr(cli, name)
        command = settings.command or ""
        found = bool(command) and which(command) is not None
        if not settings.enabled:
            detail = "disabled in config/model_config.yaml"
        elif found:
            detail = f"CLI `{command}` found on PATH"
        else:
            detail = f"CLI `{command or '?'}` not found on PATH"
        out.append(
            AgentDefinition(
                id=name,
                display_name=display,
                role="research",
                provider=provider,
                model=getattr(settings, "model", None) or name,
                transport="cli",
                enabled=settings.enabled,
                configured=found,
                configuration_detail=detail,
            )
        )
    deepseek = config.deepseek
    key_env = deepseek.api.api_key_env or ""
    key_set = bool(key_env) and bool(environ.get(key_env))
    if not deepseek.enabled:
        detail = "disabled in config/deepseek_config.yaml"
    elif key_set:
        detail = f"API key variable {key_env} is set"
    else:
        detail = f"API key variable {key_env or '?'} is not set"
    for agent_id, display, role in (
        ("deepseek", "DeepSeek (research)", "research"),
        ("trading", "DeepSeek (trading department)", "trading"),
    ):
        out.append(
            AgentDefinition(
                id=agent_id,
                display_name=display,
                role=role,
                provider="NVIDIA NIM (DeepSeek)",
                model=deepseek.api.model or "deepseek",
                transport="api",
                enabled=deepseek.enabled,
                configured=key_set,
                configuration_detail=detail,
            )
        )
    return out


# Simulated (offline) and fixture outputs say nothing about a real provider: last success and
# failure, latency and statistics count real outputs only. ``simulated`` is the authority (an
# offline simulation on Demo bars has origin "demo"); the origin check is a second guard.
_REAL = and_(
    AnalysisRun.simulated.is_(False), AnalysisRun.data_origin.not_in(("fixture", "synthetic"))
)
_NEWEST = AgentOutput.created_at.desc()


def _real_outputs(*conditions: Any) -> Select[AgentOutput]:
    return (
        select(AgentOutput)
        .join(AnalysisRun, AnalysisRun.id == AgentOutput.run_id)
        .where(_REAL, *conditions)
        .order_by(_NEWEST)
        .limit(1)
    )


def sync_agents(session: Session, definitions: list[AgentDefinition]) -> list[Agent]:
    """Upsert the configured agents and refresh their last-run summary (real outputs only)."""
    rows: list[Agent] = []
    for definition in definitions:
        row = session.get(Agent, definition.id) or Agent(id=definition.id)
        for field in (
            "display_name", "role", "provider", "model", "transport", "enabled", "configured",
            "configuration_detail",
        ):  # fmt: skip
            setattr(row, field, getattr(definition, field))
        mine = AgentOutput.agent_id == definition.id
        last = session.scalars(_real_outputs(mine)).first()
        success = session.scalars(_real_outputs(mine, AgentOutput.status == "ok")).first()
        failure = session.scalars(_real_outputs(mine, AgentOutput.status != "ok")).first()
        row.last_run_at = last.created_at if last else None
        row.last_status = last.status if last else None
        row.last_error = last.error if last else None
        row.last_latency_ms = last.latency_ms if last else None
        row.last_success_at = success.created_at if success else None
        row.last_failure_at = failure.created_at if failure else None
        row.last_failure = failure.error if failure else None
        session.add(row)
        rows.append(row)
    return rows


def apply_probes(session: Session, results: list[ProbeResult]) -> None:
    """Store connectivity probe results (never configuration or credential values)."""
    for result in results:
        row = session.get(Agent, result.agent_id)
        if row is None:
            continue
        row.availability = (
            None
            if result.available is None
            else ("available" if result.available else "unavailable")
        )
        row.availability_detail = result.detail[:255]
        row.availability_checked_at = result.checked_at
        row.availability_latency_ms = result.latency_ms
        if result.readiness is not None:
            row.readiness = {
                **result.readiness,
                "checked_at": result.checked_at.isoformat(),
            }


def agent_stats(session: Session, agent_id: str) -> dict[str, float | int | None]:
    """Counts, latency, tokens and cost over real outputs (simulated/fixture runs excluded)."""
    joined = AnalysisRun.id == AgentOutput.run_id
    total, ok, latency, tokens_in, tokens_out, cost = session.execute(
        select(
            func.count(AgentOutput.id),
            func.sum(case((AgentOutput.status == "ok", 1), else_=0)),
            func.avg(AgentOutput.latency_ms),
            func.sum(AgentOutput.tokens_in),
            func.sum(AgentOutput.tokens_out),
            func.sum(AgentOutput.cost_usd),
        )
        .join(AnalysisRun, joined)
        .where(AgentOutput.agent_id == agent_id, _REAL)
    ).one()
    total = int(total or 0)
    ok = int(ok or 0)
    return {
        "outputs": total,
        "successes": ok,
        "failures": total - ok,
        "success_rate": (ok / total) if total else None,
        "avg_latency_ms": float(latency) if latency is not None else None,
        "tokens_in": int(tokens_in) if tokens_in is not None else None,
        "tokens_out": int(tokens_out) if tokens_out is not None else None,
        "cost_usd": float(cost) if cost is not None else None,
    }

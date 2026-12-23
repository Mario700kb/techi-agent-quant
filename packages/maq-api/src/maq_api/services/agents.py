"""The agent inventory: what is configured, whether its provider is usable, how it last did.

Read from ``config/model_config.yaml`` and ``config/deepseek_config.yaml``.
"Configured" is checked without calling anything: a CLI agent needs its
command on ``PATH``; the DeepSeek agent needs its API-key environment variable
to be *set* (the value is never read into a response). Opening the dashboard
never starts an analysis or calls a provider.
"""

from __future__ import annotations

import shutil
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select, and_, case, func, or_, select
from sqlalchemy.orm import Session

from maq_api import messages
from maq_api.db.models import Agent, AgentOutput, AiAccount, AnalysisRequest, AnalysisRun
from maq_api.messages import MessageRef
from maq_api.services.agent_probe import ProbeResult, dimension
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
    #: v03.4.7: code + params of ``configuration_detail`` (``maq_api.messages``)
    configuration_detail_msg: MessageRef | None = None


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
            detail, detail_msg = messages.coded("agents.cli_disabled")
        elif found:
            detail, detail_msg = messages.coded("agents.cli_found", command=command)
        else:
            detail, detail_msg = messages.coded("agents.cli_missing", command=command or "?")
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
                configuration_detail_msg=detail_msg,
            )
        )
    deepseek = config.deepseek
    key_env = deepseek.api.api_key_env or ""
    key_set = bool(key_env) and bool(environ.get(key_env))
    if not deepseek.enabled:
        detail, detail_msg = messages.coded("agents.api_disabled")
    elif key_set:
        detail, detail_msg = messages.coded("agents.api_key_set", variable=key_env)
    else:
        detail, detail_msg = messages.coded("agents.api_key_missing", variable=key_env or "?")
    out.append(
        AgentDefinition(
            id="deepseek",
            display_name="DeepSeek (research)",
            role="research",
            provider="NVIDIA NIM (DeepSeek)",
            model=deepseek.api.model or "deepseek",
            transport="api",
            enabled=deepseek.enabled,
            configured=key_set,
            configuration_detail=detail,
            configuration_detail_msg=detail_msg,
        )
    )
    # v03.25.0: the fifth agent exists only through its account (Settings → AI Providers)
    detail, detail_msg = messages.coded("agents.account_missing")
    out.append(
        AgentDefinition(
            id="nvidia",
            display_name="NVIDIA",
            role="research",
            provider="NVIDIA API",
            model="(no model chosen)",
            transport="api",
            enabled=False,
            configured=False,
            configuration_detail=detail,
            configuration_detail_msg=detail_msg,
        )
    )
    return out


# --------------------------------------------------------------------------- UI-managed accounts
def provider_accounts(session: Session) -> dict[str, AiAccount]:
    """Provider -> the account that represents it: the enabled one, else the newest with a key."""
    rows = session.scalars(select(AiAccount).where(
        AiAccount.deleted_at.is_(None), AiAccount.auth_method == "api_key",
    ).order_by(AiAccount.updated_at)).all()  # fmt: skip
    out: dict[str, AiAccount] = {}
    for row in rows:  # oldest first: later rows win, enabled rows always win
        current = out.get(row.provider)
        if current is not None and current.enabled and not row.enabled:
            continue
        if row.enabled or row.credential_id is not None or current is None:
            out[row.provider] = row
    return out


def with_accounts(definitions: list[AgentDefinition],
                  accounts: Mapping[str, AiAccount]) -> list[AgentDefinition]:  # fmt: skip
    """Research agents with a UI account (Settings → AI Providers) are API agents, not CLIs."""
    from maq_api.services import providers

    out: list[AgentDefinition] = []
    for definition in definitions:
        account = accounts.get(definition.id) if definition.role == "research" else None
        if account is None:
            out.append(definition)
            continue
        detail, detail_msg = messages.coded(
            "agents.ui_account",
            name=account.name,
            state=messages.ref(
                "agents.account_enabled" if account.enabled else "agents.account_disabled"
            ),
            key=messages.ref("agents.key_stored" if account.credential_id else "agents.no_key"),
        )
        out.append(AgentDefinition(
            id=definition.id, display_name=definition.display_name, role=definition.role,
            provider=f"{providers.PROVIDERS[definition.id].shown} API",
            model=account.default_model or "(no model chosen)", transport="api",
            enabled=account.enabled, configured=account.credential_id is not None,
            configuration_detail=detail, configuration_detail_msg=detail_msg,
        ))  # fmt: skip
    return out


def account_readiness(account: AiAccount) -> dict[str, Any]:
    """The readiness dimensions an account's last free test (models list) can show."""
    na = dimension("not_applicable", "HTTP API: nothing to install")
    test = (account.readiness or {}).get("authenticated")
    if not test:
        idle = dimension(
            "not_checked", "not tested yet: Test connection in Settings → AI Providers"
        )
        return {"installed": na, "authenticated": idle, "reachable": idle, "model_accessible": idle}
    state, detail = str(test.get("state")), str(test.get("detail") or "")
    if state in ("yes", "no") or "HTTP" in detail:
        reachable = dimension("yes", "the provider answered the free test")
    else:
        reachable = dimension("no" if "not reachable" in detail else "unverified", detail)
    model = (dimension("unverified", "the account's model is chosen from the provider's list; "
                       "only a real call proves access") if state == "yes"
             else dimension("not_checked", "the key test did not pass"))  # fmt: skip
    return {"installed": na, "authenticated": dimension(state, detail), "reachable": reachable,
            "model_accessible": model, "checked_at": test.get("checked_at")}  # fmt: skip


def apply_account_readiness(session: Session, accounts: Mapping[str, AiAccount]) -> None:
    for name, account in accounts.items():
        row = session.get(Agent, name)
        if row is None:
            continue
        readiness = account_readiness(account)
        state = readiness["authenticated"]["state"]
        row.readiness = readiness
        row.availability = {"yes": "available", "no": "unavailable"}.get(state)
        row.availability_detail = readiness["authenticated"]["detail"][:255]
        row.availability_checked_at = account.last_checked_at
        row.availability_latency_ms = None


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


def listed() -> Select[Agent]:
    """The agents the dashboard shows. The stored row of the legacy loop's trading department (removed from the inventory
    in v03.25.0: it read ``NVIDIA_API_KEY`` and never took part in an analysis) stays in the table, unseen."""
    return select(Agent).where(Agent.role == "research")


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


#: The provider answered, whether or not the answer was usable. Everything else (HTTP error, timeout, no connection) is
#: the provider not being available. A failure stays a failure in ``success_rate`` either way.
ANSWERED = or_(
    AgentOutput.status == "ok",
    AgentOutput.tokens_out > 0,
    AgentOutput.error.like("MalformedResponseError:%"),
    and_(AgentOutput.error.like("ProviderOutputError:%"),  # Gemini reports its HTTP errors under this name too
         AgentOutput.error.not_like("ProviderOutputError: the provider answered HTTP %")),
    AgentOutput.error.like("ValueError: Schema validation failed%"),
)


def left_out(session: Session, since: datetime | None = None) -> dict[str, int]:
    """Agent -> real runs the schedule made without it because it could not be called (``agents_left_out``). They have no
    output row, so a rate over the outputs alone would hide them."""
    names = AnalysisRequest.provenance["agents_left_out"]
    query = (select(names).join(AnalysisRun, AnalysisRun.id == AnalysisRequest.run_id)
             .where(_REAL, names.as_string().is_not(None)))  # fmt: skip
    if since is not None:
        query = query.where(AnalysisRun.started_at >= since)
    return dict(Counter(a for found in session.scalars(query) if isinstance(found, dict) for a in found))


def rates(outputs: int, answered: int, ok: int, missed: int) -> dict[str, float | None]:
    """Availability (answered, of the runs that wanted the agent) and validity (usable, of the answers), kept apart."""
    wanted = outputs + missed
    return {"availability_rate": round(answered / wanted, 4) if wanted else None,
            "validity_rate": round(ok / answered, 4) if answered else None}  # fmt: skip


def agent_stats(session: Session, agent_id: str,
                missed: Mapping[str, int] | None = None) -> dict[str, float | int | None]:  # fmt: skip
    """Counts, latency, tokens and cost over real outputs (simulated/fixture runs excluded)."""
    joined = AnalysisRun.id == AgentOutput.run_id
    total, ok, answered, latency, tokens_in, tokens_out, cost = session.execute(
        select(
            func.count(AgentOutput.id),
            func.sum(case((AgentOutput.status == "ok", 1), else_=0)),
            func.sum(case((ANSWERED, 1), else_=0)),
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
        "left_out": (missed or {}).get(agent_id, 0),
        **rates(total, int(answered or 0), ok, (missed or {}).get(agent_id, 0)),
        "avg_latency_ms": float(latency) if latency is not None else None,
        "tokens_in": int(tokens_in) if tokens_in is not None else None,
        "tokens_out": int(tokens_out) if tokens_out is not None else None,
        "cost_usd": float(cost) if cost is not None else None,
    }

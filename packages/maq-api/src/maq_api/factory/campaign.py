"""Strategy Factory Phase B: research campaigns (pre-registration, budget, freeze).

A campaign is fixed BEFORE any generation (operator decisions D-B3, D-C1, D-D1, D-D2, D-E1 of
2026-11-24): its scope (instrument, server, account type, dataset, cost profile, rule), the frozen
template version, the indicator allow-list, the budget (unique candidates, generation calls, USD),
the gates, the trial-count method and planned size, and the hold-out window with the selection
rule for a later hold-out run. Nothing here can raise a budget, change a gate or touch a broker.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    FactoryCampaign,
    FactoryCandidate,
    FactoryCandidateEvent,
    FactoryDataset,
    FactoryGenerationRun,
    FactoryStrategyVersion,
    FactoryTrial,
)
from maq_api.factory import evidence

# Operator decisions of 2026-11-24: hard ceilings a pre-registration can never exceed
MAX_CANDIDATES = 10
MAX_CALLS = 2
MAX_USD = 2.00
# D-C1: campaign 1 may use only the indicators with recorded MT5 parity (C-01/02/03)
PARITY_INDICATORS: dict[str, dict[str, Any]] = {
    "ema20": {"kind": "ema", "period": 20, "source": "close", "exclude_current": False},
    "ema50": {"kind": "ema", "period": 50, "source": "close", "exclude_current": False},
    "rsi14": {"kind": "rsi", "period": 14, "source": "close", "exclude_current": False},
    "atr14": {"kind": "atr", "period": 14, "source": "close", "exclude_current": False},
}
GATES = "G1 expectancy > 0; G2 OOS net > p95 of 200 seeded random strategies; G3 max drawdown <= 10 %; G4 DSR >= 0.95; G5 >= 100 OOS trades; PASS only if all six gate runs pass"  # fmt: skip


class CampaignError(ValueError):
    pass


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExitBounds(_Model):
    stop_loss_atr: tuple[float, float] = (0.5, 5.0)
    take_profit_atr: tuple[float, float] = (0.5, 10.0)
    max_bars: tuple[int, int] = (1, 288)


class Budget(_Model):
    max_candidates: Annotated[int, Field(ge=1, le=MAX_CANDIDATES)] = MAX_CANDIDATES
    max_calls: Annotated[int, Field(ge=1, le=MAX_CALLS)] = MAX_CALLS
    max_usd: Annotated[float, Field(gt=0, le=MAX_USD)] = MAX_USD
    max_output_tokens: Annotated[int, Field(ge=1000, le=32_000)] = 12_000
    max_context_bytes: Annotated[int, Field(ge=1000, le=65_536)] = 65_536


class ResearchContext(_Model):
    """Dataset statistics computed on the Mac from bars BEFORE the hold-out only
    (``tools/factory/research_context.py``); stored in the pre-registration."""

    format: Literal["techi-research-context/1"]
    dataset: Annotated[str, Field(min_length=64, max_length=64)]
    rule: str
    holdout_from_utc: datetime
    holdout_to_utc: datetime
    last_bar_used_utc: datetime
    bars_used: Annotated[int, Field(ge=1)]
    statistics: dict[str, Any]

    @model_validator(mode="after")
    def _before_holdout(self) -> ResearchContext:
        if not self.last_bar_used_utc < self.holdout_from_utc < self.holdout_to_utc:
            raise ValueError("the statistics must end before the hold-out start (hold-out leak)")
        return self


class Preregistration(_Model):
    format: Literal["techi-campaign/1"] = "techi-campaign/1"
    name: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$")]
    program: Annotated[str, Field(pattern=r"^SF-[A-Z0-9]+(-[A-Z0-9]+)*$", max_length=48)]
    instrument: Literal["XAUUSD"]
    server: Annotated[str, Field(min_length=3, max_length=64)]
    account_type: Literal["standard", "raw"]
    template_version_id: Annotated[str, Field(min_length=64, max_length=64)]
    provider: Literal["claude"] = "claude"
    model: Annotated[str, Field(pattern=r"^claude-opus-[0-9-]+$")] = "claude-opus-5-5"
    budget: Budget = Budget()
    exit_bounds: ExitBounds = ExitBounds()
    research_context: ResearchContext
    # v03.4.1: which persisted AI research the generator may see. "excluded" (the default, fail closed):
    # none at all; "eligible_only": analyses that pass factory/research.eligible. Part of the stored
    # pre-registration and of its sha256: fixed before generation, auditable, never changed.
    ai_research: Literal["excluded", "eligible_only"] = "excluded"
    holdout_selection: Literal[
        "<=2 candidates passing all six gate runs, by corrected DSR, then OOS net / max DD; chosen before any hold-out result"
    ] = (  # fmt: skip
        "<=2 candidates passing all six gate runs, by corrected DSR, then OOS net / max DD; chosen before any hold-out result"
    )
    trial_count_method: Literal["raw runs, program-wide, failures included (conservative)"] = (
        "raw runs, program-wide, failures included (conservative)"
    )


def canonical_sha(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def program_versions(session: Session, program: str) -> set[str]:
    """Every registered version of the research program: the hand-written family (its strategy id
    is the program) and every generated strategy id that starts with ``program + '-C'``."""
    rows = session.scalars(select(FactoryStrategyVersion))
    return {
        v.id for v in rows if v.strategy_id == program or v.strategy_id.startswith(program + "-C")
    }


def program_accounting(session: Session, program: str) -> dict[str, Any]:
    """D-D2: every recorded backtest run of the program (failures included)."""
    ids = program_versions(session, program)
    rows = [t for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == evidence.BACKTEST_KIND))
            if t.strategy_version_id in ids]  # fmt: skip
    return {"program": program, "backtest_trials": len(rows),
            "backtest_runs": sum(len((t.result or {}).get("runs", [])) for t in rows)}  # fmt: skip


def create(session: Session, raw: bytes, operator: str | None) -> FactoryCampaign:
    """Record a campaign's pre-registration (append-only), after checking it against the records."""
    try:
        pre = Preregistration.model_validate_json(raw)
    except ValidationError as error:
        raise CampaignError(f"invalid pre-registration: {error.errors()[0]['msg']}") from None
    if session.scalars(select(FactoryCampaign).where(FactoryCampaign.name == pre.name)).first():
        raise CampaignError(f"campaign {pre.name!r} exists (a new budget needs a new campaign)")
    template = session.get(FactoryStrategyVersion, pre.template_version_id)
    if template is None:
        raise CampaignError("the template version is not registered")
    if template.strategy_id != pre.program or template.instrument != pre.instrument:
        raise CampaignError("the template version is not of the program and instrument")
    ctx = pre.research_context
    dataset = session.get(FactoryDataset, ctx.dataset)
    if dataset is None or evidence.dataset_server(dataset) != pre.server:
        raise CampaignError(
            "the research context's dataset is not a registered dataset of the server"
        )
    if not evidence.status(session, template.id, pre.server)["backtest_ready"]:
        raise CampaignError("the template version is not backtest-ready on the server")
    # the hold-out boundary must be the one the recorded trials of this dataset used
    recorded = {(t.result or {}).get("split", {}).get("holdout_from_utc")
                for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == evidence.BACKTEST_KIND))
                if t.dataset_id == ctx.dataset}  # fmt: skip
    recorded.discard(None)
    if recorded and {datetime.fromisoformat(r) for r in recorded} != {ctx.holdout_from_utc}:
        raise CampaignError("the hold-out start differs from the one of the recorded trials")
    body = pre.model_dump(mode="json")
    body["prior_runs_at_creation"] = program_accounting(session, pre.program)["backtest_runs"]
    body["planned_runs_max"] = pre.budget.max_candidates * 15
    body["parity_indicators"] = PARITY_INDICATORS
    body["gates"] = GATES
    row = FactoryCampaign(name=pre.name, program=pre.program, template_version_id=template.id,
                          dataset_id=ctx.dataset, server=pre.server, preregistration=body,
                          preregistration_sha256=canonical_sha(body), created_by=operator)  # fmt: skip
    session.add(row)
    session.flush()
    return row


def get(session: Session, name: str) -> FactoryCampaign:
    row = session.scalars(select(FactoryCampaign).where(FactoryCampaign.name == name)).first()
    if row is None:
        raise CampaignError(f"unknown campaign {name!r}")
    return row


def budget_state(session: Session, campaign: FactoryCampaign) -> dict[str, Any]:
    """Calls used, USD spent (a reservation counts its estimate until its outcome is recorded),
    unique candidates accepted, and whether the campaign is frozen."""
    runs = list(session.scalars(select(FactoryGenerationRun).where(
        FactoryGenerationRun.campaign_id == campaign.id).order_by(FactoryGenerationRun.id)))  # fmt: skip
    reserved = [r for r in runs if r.kind == "reserved"]
    outcomes = {r.reservation_id: r for r in runs if r.kind in ("completed", "failed")}
    spent = sum(outcomes[r.id].cost_usd if r.id in outcomes else r.cost_usd for r in reserved)
    accepted = session.scalars(select(FactoryCandidate).where(
        FactoryCandidate.campaign_id == campaign.id, FactoryCandidate.status == "accepted")).all()  # fmt: skip
    frozen = session.scalars(select(FactoryCandidateEvent).where(
        FactoryCandidateEvent.campaign_id == campaign.id, FactoryCandidateEvent.event == "frozen")).first()  # fmt: skip
    budget = campaign.preregistration["budget"]
    return {"calls_used": len(reserved), "max_calls": budget["max_calls"],
            "usd_spent": round(spent, 6), "max_usd": budget["max_usd"],
            "candidates_accepted": len(accepted), "max_candidates": budget["max_candidates"],
            "pending_reservations": [r.id for r in reserved if r.id not in outcomes],
            "frozen": frozen is not None}  # fmt: skip


def freeze(
    session: Session, campaign: FactoryCampaign, operator: str | None
) -> FactoryCandidateEvent:
    """D-D1: freeze every accepted candidate before any evaluation; nothing can be added later."""
    state = budget_state(session, campaign)
    if state["frozen"]:
        raise CampaignError("the campaign is already frozen")
    if state["pending_reservations"]:
        raise CampaignError("a generation call has no recorded outcome yet")
    accepted = session.scalars(select(FactoryCandidate).where(
        FactoryCandidate.campaign_id == campaign.id, FactoryCandidate.status == "accepted")
        .order_by(FactoryCandidate.id)).all()  # fmt: skip
    if not accepted:
        raise CampaignError("no accepted candidate to freeze")
    from maq_api.factory import lifecycle

    pending = [c.id for c in accepted if lifecycle.state(session, c.id) != "evidence_checked"]
    if pending:
        raise CampaignError(
            f"candidates {pending} are not registered with their evidence checked yet"
        )
    row = FactoryCandidateEvent(campaign_id=campaign.id, event="frozen", actor=operator,
                                details={"candidates": [{"id": c.id, "strategy_id": c.strategy_id,
                                                         "version_id": c.spec_sha256} for c in accepted]})  # fmt: skip
    try:
        with session.begin_nested():  # a concurrent freeze hits the campaign-event unique index
            session.add(row)
            session.flush()
    except IntegrityError:
        raise CampaignError("the campaign is already frozen") from None
    return row

"""Strategy Factory research laboratory (v03.5, local; not deployed): compose a campaign pre-registration from a
bounded form, preview its exact first request, and create it with reauth + an explicit budget approval.

* The form never carries free JSON: every field is closed and the pre-registration is composed here
  (``techi-campaign/1``, generator ``techi-generator/5``, the snapshot's own in-sample research context, the
  research-model registry for model / effort). ``campaign.create`` validates it exactly as the host command does.
* Preview = ``campaign.create(preview=True)`` + ``generator.preview`` in a transaction that is ALWAYS rolled back:
  nothing is recorded, reserved or sent (no provider, not even a token count). The preview shows the canonical
  request bytes, ``request_sha256``, ``preregistration_sha256``, the worst-case cost and the DSR N (now, max).
* Create = the same composition, ``campaign.create`` with the operator's approval of the exact USD budget (the
  host command's ``--approve-budget-usd``; the laboratory asks for it on every creation), then the first request
  is rendered again and must equal the approved ``request_sha256`` and the stored ``preregistration_sha256``
  must equal the previewed one; otherwise the caller rolls the whole transaction back (nothing recorded).
* PAID GENERATION IS NEVER STARTED HERE: no laboratory route, function or flag makes a provider call. Paid calls are
  the host command ``maq-api factory generate --campaign NAME --confirm-paid-call`` and, since the operator released
  ``PAID_GENERATION_FROM_UI`` (2026-12-04, v03.9.4-rc2), the api AI loop answering a RUNNING research campaign's
  queued requests (``research.campaigns.ai_step``) behind every paid-call gate and the campaign's reserved budget.
* Scheduled research exists as a setting only: ``SCHEDULED_RESEARCH_RELEASED`` is False, the setting defaults
  to disabled and nothing in this release can run it.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import FactoryCampaign, FactoryStrategyVersion, FactoryTrial
from maq_api.factory import campaign as campaigns
from maq_api.factory import cost_models, evidence, generator
from maq_api.factory import market_research as mr
from maq_api.factory import research_models as rm

LAB_FORMAT = "techi-research-lab/1"
LAB_GENERATOR = generator.GENERATOR_VERSION_V5
# Released by the operator 2026-12-04 (v03.9.4-rc2): research campaigns started from the dashboard may generate through
# the factory generator (reservations, parent budget lock, paid-call gates unchanged). Scheduled research stays False.
PAID_GENERATION_FROM_UI: Final = True
SCHEDULED_RESEARCH_RELEASED: Final = False
SCHEDULE_SETTING_KEY = "research_schedule"
PAID_CALL_COMMAND = "maq-api factory generate --campaign {name} --confirm-paid-call"
NAME_RE = r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,63}$"
HEX64 = r"^[0-9a-f]{64}$"


class LabError(ValueError):
    pass


class LabForm(BaseModel):
    """What the operator chooses in the laboratory (closed; no free JSON)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: Annotated[str, Field(pattern=NAME_RE)]
    template_version_id: Annotated[str, Field(pattern=HEX64)]
    server: Annotated[str, Field(min_length=3, max_length=64)]
    research_snapshot_sha256: Annotated[str, Field(pattern=HEX64)]
    model: Annotated[str, Field(pattern=rm.MODEL_ID)] = rm.DEFAULT_MODEL
    effort: Literal["low", "medium", "high", "xhigh"] | None = None
    objective: (
        Annotated[
            str, Field(min_length=campaigns.OBJECTIVE_MIN, max_length=campaigns.OBJECTIVE_MAX)
        ]
        | None
    ) = None
    cost_profile: Literal["standard", "raw"] = "standard"
    raw_cost_model_sha256: Annotated[str, Field(pattern=HEX64)] | None = None
    acknowledge_unverified: bool = False
    max_candidates: Annotated[int, Field(ge=1, le=campaigns.MAX_CANDIDATES)] = (
        campaigns.MAX_CANDIDATES
    )
    max_calls: Annotated[int, Field(ge=1, le=campaigns.MAX_CALLS)] = campaigns.MAX_CALLS
    max_usd: Annotated[float, Field(gt=0, le=campaigns.ABSOLUTE_MAX_USD)] = campaigns.MAX_USD
    max_output_tokens: Annotated[int, Field(ge=1000, le=campaigns.ABSOLUTE_MAX_OUTPUT_TOKENS)] = (
        12_000
    )
    override_reason: Annotated[str, Field(min_length=10, max_length=300)] | None = None


# --------------------------------------------------------------------------- the research-model adapter
def research_models() -> list[dict[str, Any]]:
    """The models the laboratory may offer: today the VERIFIED entries of ``research_models.yaml`` (the only
    source the generator accepts). Adapter point: a later release reads the AI-config model registry here, and
    keeps offering only what ``research_models.require_verified`` accepts."""
    out = []
    for m in rm.registry().models:
        if m.status != "verified" or m.pricing is None:
            continue
        caps = m.capabilities
        out.append({"id": m.id, "provider": m.account_provider, "display_name": m.display_name,
                    "effort_levels": list(caps.effort_levels), "default_effort": caps.default_effort,
                    "max_output_tokens": caps.max_output_tokens,
                    # v03.9.5-rc2: the output-token budget per pre-registrable effort (registry policy, thinking included)
                    "output_tokens_by_effort": {lvl: rm.output_limit(m, lvl) for lvl in caps.effort_levels},
                    "input_per_mtok": m.pricing.input_per_mtok, "output_per_mtok": m.pricing.output_per_mtok,
                    "pricing_source": m.pricing.source, "verified_on": m.pricing.verified_on.isoformat(),
                    "requires_30_day_retention": caps.requires_30_day_retention,
                    "transport": "messages.stream" if caps.streaming_recommended else "messages.create",
                    "default": m.id == rm.DEFAULT_MODEL})  # fmt: skip
    return out


def schedule_setting(stored: dict[str, Any] | None) -> dict[str, Any]:
    """Scheduled research: a setting that exists, defaults to disabled and cannot run in this release."""
    return {"key": SCHEDULE_SETTING_KEY, "enabled": False, "released": SCHEDULED_RESEARCH_RELEASED,
            "stored": stored or None, "can_run": False,
            "note": "scheduled research is not released: the setting stays disabled and nothing runs it"}  # fmt: skip


# --------------------------------------------------------------------------- options
def options(session: Session) -> dict[str, Any]:
    """Everything the form may choose from (read only)."""
    templates = []
    for v in session.scalars(
        select(FactoryStrategyVersion).order_by(FactoryStrategyVersion.registered_at)
    ):
        if (v.source_file or "").startswith("generated:"):
            continue  # generated candidates are not templates
        try:
            st = evidence.status(session, v.id)
            spec = evidence._spec(v)
        except evidence.EvidenceError:
            continue
        family, members = campaigns.program_family(v.strategy_id)
        es = spec.costs.execution_spread
        templates.append({"version_id": v.id, "strategy_id": v.strategy_id, "version": v.version_label,
                          "instrument": v.instrument, "timeframe": v.timeframe, "family": family,
                          "family_members": list(members), "ready_servers": st["ready_servers"],
                          "account_type": es.account_type if es is not None else None,
                          "generator_supported": v.timeframe in generator.GENERATOR_TIMEFRAMES_MTF})  # fmt: skip
    snapshots = []
    for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == mr.KIND)
                             .order_by(FactoryTrial.id)):  # fmt: skip
        snap = t.result or {}
        src = snap.get("source") or {}
        snapshots.append({"sha256": (t.settings or {}).get("snapshot_sha256"), "row": t.id,
                          "format": snap.get("format"), "template_version_id": t.strategy_version_id,
                          "dataset_sha256": src.get("dataset_sha256"), "server": src.get("server"),
                          "timeframe": mr.snapshot_timeframe(snap), "derived": mr.derived(snap),
                          "window": snap.get("window"),
                          "usable_by_lab": snap.get("format") == mr.FORMAT_V2})  # fmt: skip
    standard = []
    for tpl in templates:
        for server in tpl["ready_servers"]:
            view = cost_models.standard_view(session, tpl["version_id"], server)
            if view is not None:
                standard.append(view)
    return {"format": LAB_FORMAT, "generator": LAB_GENERATOR, "models": research_models(),
            "efforts": ["low", "medium", "high", "xhigh"], "templates": templates, "snapshots": snapshots,
            "cost_profiles": {"standard": standard, "raw_recorded": cost_models.recorded(session),
                              "default": "standard"},
            "limits": {"max_candidates": campaigns.MAX_CANDIDATES, "max_calls": campaigns.MAX_CALLS,
                       "default_max_usd": campaigns.MAX_USD, "default_max_output_tokens": campaigns.MAX_OUTPUT_TOKENS,
                       "absolute_max_usd": campaigns.ABSOLUTE_MAX_USD,
                       "absolute_max_output_tokens": campaigns.ABSOLUTE_MAX_OUTPUT_TOKENS,
                       "objective_max_chars": campaigns.OBJECTIVE_MAX},
            "paid_generation": {"from_ui": PAID_GENERATION_FROM_UI, "host_command": PAID_CALL_COMMAND},
            "family_dsr": {name: list(members) for name, members in campaigns.PROGRAM_FAMILIES.items()}}  # fmt: skip


# --------------------------------------------------------------------------- composition
def compose(session: Session, form: LabForm) -> dict[str, Any]:
    """The pre-registration of a form (deterministic; nothing written)."""
    template = session.get(FactoryStrategyVersion, form.template_version_id)
    if template is None:
        raise LabError("the template version is not registered")
    try:
        row, snap = mr.load_verified(session, form.research_snapshot_sha256)
    except evidence.EvidenceError as error:
        raise LabError(str(error)) from None
    if row.strategy_version_id != template.id:
        raise LabError("the research snapshot is not of the chosen template")
    spec = evidence._spec(template)
    es = spec.costs.execution_spread
    _family, members = campaigns.program_family(template.strategy_id)
    above = (
        form.max_usd > campaigns.MAX_USD + 1e-9
        or form.max_output_tokens > campaigns.MAX_OUTPUT_TOKENS
    )
    budget: dict[str, Any] = {"max_candidates": form.max_candidates, "max_calls": form.max_calls,
                              "max_usd": form.max_usd, "max_output_tokens": form.max_output_tokens}  # fmt: skip
    if above:
        if form.override_reason is None:
            raise LabError("a budget above the default caps needs an override reason")
        budget["operator_override"] = {"format": "techi-budget-override/1", "max_usd": form.max_usd,
                                       "max_output_tokens": form.max_output_tokens,
                                       "reason": form.override_reason}  # fmt: skip
    elif form.override_reason is not None:
        raise LabError("an override reason is only for a budget above the default caps")
    pre: dict[str, Any] = {
        "name": form.name, "program": template.strategy_id, "instrument": template.instrument,
        "server": form.server, "account_type": es.account_type if es is not None else "standard",
        "template_version_id": template.id, "model": form.model, "budget": budget,
        "research_context": mr.research_context(snap), "research_snapshot": {"sha256": form.research_snapshot_sha256},
        "generator": LAB_GENERATOR,
        "trial_count_method": campaigns.TRIAL_COUNT_FAMILY if len(members) > 1 else campaigns.TRIAL_COUNT_PROGRAM,
    }  # fmt: skip
    if form.effort is not None:
        pre["effort"] = form.effort
    if form.objective is not None:
        pre["objective"] = form.objective
    if form.cost_profile == "raw":
        if form.raw_cost_model_sha256 is None:
            raise LabError(
                "the Raw cost profile needs a recorded techi-cost-profile/2 (its sha256)"
            )
        if not form.acknowledge_unverified:
            raise LabError(
                "the Raw cost profile has unverified assumptions: acknowledge them explicitly"
            )
        pre["cost_model"] = {"format": cost_models.RAW_FORMAT, "kind": cost_models.RAW_KIND,
                             "sha256": form.raw_cost_model_sha256, "unverified_assumptions_acknowledged": True}  # fmt: skip
    elif form.raw_cost_model_sha256 is not None or form.acknowledge_unverified:
        raise LabError("a Raw cost model is chosen only with cost_profile raw")
    return pre


def raw_bytes(pre: dict[str, Any]) -> bytes:
    return json.dumps(pre, sort_keys=True, separators=(",", ":")).encode()


def _later_call_bound(pre: dict[str, Any], pv: dict[str, Any]) -> float:
    """An upper bound of every later call: the first call's characters + the largest FEEDBACK block."""
    chars = int(pv["system_chars"]) + int(pv["prompt_chars"]) + int(pv["schema_chars"])
    extra = (
        generator.MAX_FEEDBACK_BYTES * 2 + 200
    )  # quoted twice (JSON in a JSON string) + the line marker
    return generator.estimate_usd(pre, chars + extra, int(pre["budget"]["max_output_tokens"]))


def _summary(session: Session, row: FactoryCampaign, pv: dict[str, Any]) -> dict[str, Any]:
    from maq_api.factory.campaign_results import program_history

    body = row.preregistration
    budget = body["budget"]
    first = float(pv["estimate_usd"] or 0.0)
    later = _later_call_bound(body, pv) if int(budget["max_calls"]) > 1 else 0.0
    by_calls = first + later * (int(budget["max_calls"]) - 1)
    n_now = int(program_history(session, row.program)["historical_trial_count"])
    planned = int(body["planned_runs_max"])
    request = pv["request"]
    canonical = generator.canonical_request(request)
    cost_model = body.get("cost_model")
    return {
        "format": LAB_FORMAT, "campaign": row.name, "preregistration": body,
        "preregistration_sha256": row.preregistration_sha256,
        "request_sha256": hashlib.sha256(canonical).hexdigest(), "request_bytes": len(canonical),
        "request_canonical": canonical.decode(), "generator_version": pv["generator_version"],
        "model": body["model"], "effort": body.get("effort"), "transport": pv.get("transport") or "messages.create",
        "candidates_this_call": pv.get("candidates_this_call"),
        "cost": {"first_call_worst_case_usd": round(first, 6), "later_call_bound_usd": round(later, 6),
                 "calls_worst_case_usd": round(by_calls, 6), "budget_usd": float(budget["max_usd"]),
                 "campaign_worst_case_usd": round(min(by_calls, float(budget["max_usd"])), 6),
                 "basis": "input ~ characters / chars_per_token + 500 tokens, output = max_tokens, registry price; "
                          "a reservation is refused above the remaining budget"},
        "dsr": {"n_now": n_now, "planned_runs_max": planned, "n_max": n_now + planned,
                "method": body["trial_count_method"],
                "note": "N is cumulative and never reduced; every planned configuration counts once the campaign "
                        "snapshot is taken"},
        "budget_approval": {"approve_usd": float(budget["max_usd"]), "override": budget.get("operator_override"),
                            "default_caps": {"max_usd": campaigns.MAX_USD,
                                             "max_output_tokens": campaigns.MAX_OUTPUT_TOKENS},
                            "absolute_ceilings": {"max_usd": campaigns.ABSOLUTE_MAX_USD,
                                                  "max_output_tokens": campaigns.ABSOLUTE_MAX_OUTPUT_TOKENS}},
        "cost_profile": {"kind": cost_model["kind"] if cost_model else cost_models.STANDARD_KIND,
                         "unverified_assumptions": list((cost_model or {}).get("unverified_assumptions") or []),
                         "verified": cost_model is None},
        "paid_generation": {"from_ui": PAID_GENERATION_FROM_UI,
                            "host_command": PAID_CALL_COMMAND.format(name=row.name)},
        "sent": False,
    }  # fmt: skip


def _form(raw: dict[str, Any]) -> LabForm:
    try:
        return LabForm.model_validate(raw)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(x) for x in first.get("loc", ()))
        raise LabError(f"invalid form field {where}: {first['msg']}") from None


def preview(session: Session, raw_form: dict[str, Any], operator: str | None) -> dict[str, Any]:
    """Compose, create and render the first request inside a transaction the CALLER must roll back (this
    function also rolls back before returning). Nothing is recorded, reserved or sent."""
    form = _form(raw_form)
    try:
        pre = compose(session, form)
        row = campaigns.create(session, raw_bytes(pre), operator, preview=True)
        pv = generator.preview(session, row)
        return _summary(session, row, pv)
    finally:
        session.rollback()


def create(session: Session, raw_form: dict[str, Any], operator: str | None, *, approved_budget_usd: float,
           expected_preregistration_sha256: str, expected_request_sha256: str) -> dict[str, Any]:  # fmt: skip
    """Create the campaign the operator previewed and approved. Raises LabError / CampaignError /
    GenerationError on any difference; the caller then rolls the transaction back (nothing recorded)."""
    form = _form(raw_form)
    pre = compose(session, form)
    if not math.isclose(approved_budget_usd, float(pre["budget"]["max_usd"]), abs_tol=1e-9):
        raise LabError(
            f"approve exactly the campaign budget of {float(pre['budget']['max_usd']):.2f} USD"
        )
    override = "operator_override" in pre["budget"]
    row = campaigns.create(session, raw_bytes(pre), operator,
                           approved_budget_usd=approved_budget_usd if override else None)  # fmt: skip
    if row.preregistration_sha256 != expected_preregistration_sha256:
        raise LabError("the pre-registration differs from the previewed one (something was recorded in "
                       "between): preview again")  # fmt: skip
    pv = generator.preview(session, row)  # its reservation savepoint is always rolled back
    summary = _summary(session, row, pv)
    if summary["request_sha256"] != expected_request_sha256:
        raise LabError("the first request differs from the approved preview: preview again")
    return {"campaign": row.name, "id": row.id, "preregistration_sha256": row.preregistration_sha256,
            "request_sha256": summary["request_sha256"], "approved_budget_usd": approved_budget_usd,
            "prior_runs_at_creation": row.preregistration["prior_runs_at_creation"],
            "dsr": summary["dsr"], "cost": summary["cost"], "cost_profile": summary["cost_profile"],
            "paid_generation": summary["paid_generation"]}  # fmt: skip

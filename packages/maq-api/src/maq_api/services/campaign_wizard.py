"""P2-02: the server side of the campaign creation wizard (``techi-campaign-validation/1``). Read only.

* ``validate`` answers "would ``campaigns.create`` accept this body, and if not, why": it runs the ONE create path
  (``campaigns.create``: objective, allocation / round / hybrid capacity, protected spans, dataset compatibility, style,
  budget limits and the closed validation of the document) inside a savepoint that is ALWAYS rolled back, so the
  problem reported is exactly the one create would report (no rule is copied here). The caller rolls its transaction
  back too: nothing is ever recorded, no key is reserved, no reauth is involved (a validation authorizes nothing).
  The independent, non-raising checks of the same module are listed as ``checks`` so the operator sees more than the
  first refusal.
* ``suggest_robustness``: the robustness datasets that can run the campaign's templates / strategies
  (``campaigns.robustness_datasets``: the same compatibility, span and timeframe rules as creation), an MT5 export
  (broker bar spread) before a third-party feed. This replaces the fixed reserved HistData default as the wizard's
  default, which a template reading the bar spread cannot run.
* ``auto_allocation``: initial / per-round / maximum versions for a requested size, rounds and research mode that the
  creation rules accept (checked with ``campaigns.round_capacity_problem``, ``campaigns.hybrid_capacity`` and, SF2.1,
  ``campaigns.finalist_capacity_problem``): a Hybrid or evolution campaign with the defaults is valid out of the box.
* ``capacity``: ``campaigns.allocation`` of the body with its generation block (SF2.1: an evolution campaign's
  ``finalists`` capacity), the same numbers ``campaigns.create`` checks and the created campaign reports.
* WS-A (additive): ``evaluation`` = the style-aware evaluation resolution (``campaigns.evaluation_resolution``, the
  SAME selection ``campaigns.create`` checks a style campaign against: cost profile, stress scenarios, financing
  assumptions, limitations, staging) and ``effective_allocation`` = the backend-authoritative capacity
  (``campaigns.effective_allocation``: backtests per version from the evaluation, Python room at the first
  opportunity, the minimum and the default ``max_backtests``), so the dashboard never multiplies by a fixed number.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

FORMAT: Final = "techi-campaign-validation/1"
OPTIMIZATION_CAP_DEFAULT: Final = (
    16  # campaigns.hybrid_capacity's default max_optimization_variants
)
#: the longest a validation waits for the audit chain lock (a validation yields to real writers: "busy", never invalid)
LOCK_WAIT: Final = "2s"


def _int(value: Any, default: int) -> int:
    """An integer limit as sent, else ``default`` (a malformed value is the create problem, never a 500 here)."""
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _problem(error: str, message: str, field: str | None = None) -> dict[str, Any]:
    return {"error": error, "field": field, "message": message}


# ---------------------------------------------------------------------------- allocation
def auto_allocation(max_generated: int, max_iterations: int, *, hybrid: bool,
                    max_optimization_variants: int | None = None,
                    generation: Mapping[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """Limits the creation rules accept: every configured AI round gets one reserved version (each round creates at
    least one), a Hybrid campaign keeps about half of the rest for Python exploration (at least one version), an
    evolution campaign (SF2.1, ``generation`` with research_mode local / hybrid_evolution) keeps its requested
    finalists, and the initial generation takes what remains (at least one). The maximum versions is raised to the
    smallest valid size only when the requested one cannot hold initial + rounds (+ exploration, + finalists); never
    above the hard limit (finalists that cannot fit stay a ``finalist_capacity_problem``, reported, never hidden)."""
    from maq_api.research import campaigns

    cap_total = int(campaigns.HARD_LIMITS["max_generated"])
    evo = campaigns._evolution_of(generation)
    finalists = evo[1] if evo is not None else 0
    rounds = max(0, min(_int(max_iterations, 0), int(campaigns.HARD_LIMITS["max_iterations"])))
    total = max(1, min(_int(max_generated, 1), cap_total))
    notes: list[str] = []
    # Local research has no initial AI generation: its versions are the evolution finalists only (the summary
    # allocation records initial 0), so no initial slot is reserved (5 finalists = 5 versions, not 6)
    initial_need = 0 if evo is not None and evo[0] == "local" else 1
    need = max(1, initial_need + rounds + (1 if hybrid else 0) + finalists)
    if total < need:
        raised = min(need, cap_total)
        notes.append(f"maximum versions raised from {total} to {raised}: initial generation + {rounds} round(s)"
                     + (" + Python exploration" if hybrid else "")
                     + (f" + {finalists} evolution finalist(s)" if finalists else ""))  # fmt: skip
        total = raised
    # create's own bound (HARD_LIMITS, 1..24): a suggestion never carries a value create would refuse
    hard_opt = int(campaigns.HARD_LIMITS["max_optimization_variants"])
    requested = _int(max_optimization_variants, OPTIMIZATION_CAP_DEFAULT)
    opt_cap = max(1, min(requested, hard_opt))
    if max_optimization_variants is not None and opt_cap != requested:
        notes.append(
            f"maximum optimization variants {max_optimization_variants!r} is outside 1..{hard_opt}: {opt_cap}"
        )
    python = min(max(1, (total - rounds - finalists) // 2), opt_cap) if hybrid else 0
    limits: dict[str, Any] = {"max_generated": total, "max_iterations": rounds,
                              "initial_generated": max(total - rounds - python - finalists, 1),
                              "max_variants_per_round": 1}  # fmt: skip
    if hybrid:
        limits["max_optimization_variants"] = opt_cap
    problem = campaigns.round_capacity_problem(limits, "generate") or \
        campaigns.finalist_capacity_problem(limits, "generate", generation)  # fmt: skip
    room = campaigns.hybrid_capacity(limits, "generate", generation) if hybrid else None
    out = {"limits": limits, "python_exploration": room, "valid": problem is None and (room is None or room >= 1),
           "notes": notes}  # fmt: skip
    if evo is not None:  # SF2.1: the finalist capacity of the suggestion (evolution campaigns only)
        out["finalists"] = campaigns.allocation(limits, "generate", generation)["finalists"]
    return out


# ---------------------------------------------------------------------------- robustness default
def rank_robustness(offered: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """An MT5 export (it carries the broker bar spread every template can read) before a third-party feed, then the
    dataset key: the order the wizard offers and defaults by."""
    return sorted((dict(d) for d in offered),
                  key=lambda d: (0 if d.get("source_kind") == "mt5_export" else 1, str(d.get("key"))))  # fmt: skip


def suggest_robustness(session: Session, fields: Mapping[str, Any]) -> dict[str, Any]:
    """The registered robustness datasets that can run the body's templates (or strategies), ranked; read only."""
    from maq_api.research import campaigns

    gen = fields.get("generation") if isinstance(fields.get("generation"), Mapping) else {}
    raw = (gen or {}).get("templates") or fields.get("strategies") or []
    versions = [v for v in raw if isinstance(v, str)] if isinstance(raw, list) else []
    dev = (
        (fields.get("development") or {}).get("dataset")
        if isinstance(fields.get("development"), Mapping)
        else None
    )
    current = (
        (fields.get("robustness") or {}).get("dataset")
        if isinstance(fields.get("robustness"), Mapping)
        else None
    )
    if not versions or not isinstance(dev, str) or not dev:  # a malformed body: create says why
        return {"dataset": None, "options": [], "current_compatible": None}
    content = {
        "development": {"dataset": dev},
        "robustness": {"dataset": None},
        "planner": campaigns.PLANNER,
    }
    options = rank_robustness(campaigns.robustness_datasets(session, content, versions))
    return {"dataset": options[0] if options else None, "options": options,
            "current_compatible": None if not current else any(o.get("sha256") == current for o in options)}  # fmt: skip


# ---------------------------------------------------------------------------- validation
def _checks(session: Session, fields: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The independent, non-raising checks ``create`` itself calls (each returns its exact reason or None)."""
    from maq_api.research import campaigns, styles

    out: list[dict[str, Any]] = []
    limits, mode = fields.get("limits"), fields.get("mode")
    calls: list[tuple[str, str, Any]] = []
    if isinstance(limits, Mapping) and mode in campaigns.MODES:
        calls.append(
            (
                "limits",
                "round_capacity",
                lambda: campaigns.round_capacity_problem(limits, str(mode)),
            )
        )
        gen = fields.get("generation") if isinstance(fields.get("generation"), Mapping) else None
        calls.append(  # SF2.1: the evolution finalists' capacity (create refuses the same configuration)
            (
                "limits",
                "finalist_capacity",
                lambda: campaigns.finalist_capacity_problem(limits, str(mode), gen),
            )
        )
    calls.append(
        (
            "development",
            "protected_dataset",
            lambda: campaigns.protected_dataset_problem(session, fields),
        )
    )
    if isinstance(fields.get("development"), Mapping) and isinstance(
        fields.get("robustness"), Mapping
    ):
        calls.append(
            (
                "robustness",
                "dataset_capability",
                lambda: campaigns.capability_problem(session, fields),
            )
        )
        if (
            isinstance(fields.get("generation"), Mapping)
            and fields["generation"].get("style") is not None
        ):
            calls.append(("generation", "style", lambda: styles.campaign_problem(session, fields)))
    for field, check, fn in calls:
        try:
            found = fn()
        except Exception as error:  # a malformed body: the create problem already says why
            log.debug("campaign validation: check %s unreadable (%s)", check, type(error).__name__)
            continue
        if found:
            out.append({"check": check, "field": field, "message": str(found)})
    raw = fields.get("generation")
    asked: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    try:  # what the objective asks against the bounds and the recorded costs (a refusal on every template is create's)
        views = [campaigns.objective_view(session, asked, str(t)) or {} for t in asked.get("templates") or []]
        some = any(not v.get("refusals") for v in views)
        for view in views:
            for x in [*((view.get("refusals") or []) if some else []), *(view.get("warnings") or [])]:
                out.append({"check": f"objective_{x['code']}_{view['timeframe']}", "field": "generation",
                            "message": x["text"], "message_msg": x["text_msg"]})  # fmt: skip
    except Exception as error:
        log.debug("campaign validation: objective check unreadable (%s)", type(error).__name__)
    try:
        out += _recorded(session, fields)
    except Exception as error:
        log.warning("campaign validation: the record of studies is unreadable (%s)", type(error).__name__)
    return out


def _recorded(session: Session, fields: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the platform already knows about this market and idea (OD-64): ended families and earlier studies. Warnings for the operator;
    they never refuse a campaign and never reach a generator."""
    from maq_api.factory import mechanisms
    from maq_api.messages import coded
    from maq_api.research import campaigns, knowledge, styles

    asked = fields.get("generation")
    asked = asked if isinstance(asked, Mapping) else {}
    style = str(asked["style"]) if asked.get("style") else None
    seen: set[tuple[str, str, str]] = set()
    out: list[dict[str, Any]] = []

    def warn(check: str, field: str, code: str, **params: str | int) -> None:
        text, message = coded(code, **params)
        out.append({"check": check, "field": field, "message": text, "message_msg": message})

    for field, versions in (("strategies", fields.get("strategies")), ("generation", asked.get("templates"))):
        for version in versions if isinstance(versions, list) else []:
            spec = campaigns._spec_of(session, str(version))
            if spec is None:
                continue
            instrument, timeframe = str(spec.get("instrument")), str(spec.get("timeframe"))
            # a template's own entry is replaced by the generator: only what holds for every entry idea counts there
            triggers = mechanisms.classify(spec, mechanisms.LATEST)["core"] if field == "strategies" else []
            # the campaign's style binds what is generated; a listed version keeps its own time limit
            of = (style if field == "generation" else None) or ("scalping" if not styles.spec_problems("scalping", spec) else "not scalping")
            for ended in knowledge.ended_for(instrument, timeframe, of, triggers):
                family = ended.family
                if (family.key, instrument, timeframe) not in seen:
                    seen.add((family.key, instrument, timeframe))
                    if ended.open_points:
                        code = "knowledge.family_near" if family.state == "closed" else "knowledge.family_parked_near"
                    else:
                        code = "knowledge.family_closed" if family.state == "closed" else "knowledge.family_parked"
                    warn(f"closed_{family.key}_{instrument}_{timeframe}", field, code, timeframe=timeframe, family=family.title,
                         decision=family.decision.split(":")[0])
            words = [t for t in triggers if t in knowledge.TRIGGER_TERMS]
            try:  # the ended families above need no register
                related = knowledge.related_to(words, instrument, timeframe) if words else []
            except knowledge.KnowledgeError as error:
                log.warning("campaign validation: the register of studies is unreadable (%s)", type(error).__name__)
                related = []
            tested = [r for r in related if r["tested"] and r["same_instrument"] and r["same_timeframe"]]
            if tested and ("studies", instrument, timeframe + ",".join(words)) not in seen:
                seen.add(("studies", instrument, timeframe + ",".join(words)))
                warn(f"studies_{str(version)[:8]}", field, "knowledge.earlier_studies", count=len(tested), timeframe=timeframe, version=str(version)[:8])
    return out


def capacity(fields: Mapping[str, Any]) -> dict[str, Any] | None:
    from maq_api.research import campaigns

    limits, mode = fields.get("limits"), fields.get("mode")
    if not isinstance(limits, Mapping) or mode not in campaigns.MODES:
        return None
    gen = fields.get("generation") if isinstance(fields.get("generation"), Mapping) else None
    try:  # SF2.1: the body's generation (an evolution campaign's finalists), exactly what create checks
        out: dict[str, Any] = dict(campaigns.allocation(limits, str(mode), gen))
        if (gen or {}).get("hybrid") is True:
            out["python_exploration"] = campaigns.hybrid_capacity(limits, str(mode), gen)
    except (KeyError, TypeError, ValueError):
        return None
    return out


def _lock_chain_briefly(session: Session) -> None:
    """PostgreSQL: the audit chain's advisory lock (``audit.AUDIT_CHAIN_LOCK``) BEFORE create inserts anything, the
    order every campaign writer uses (``campaigns.create`` itself takes the chain lock first; the lock is re-entrant),
    so a validation can never form a cycle with a real write (e.g. the worker's linked create of the same rc-N). Here
    it waits at most ``LOCK_WAIT`` and yields ("busy"). Taken inside the validation's savepoint, the lock is released
    by ``savepoint.rollback()`` (verified on PostgreSQL 18.7: an advisory lock acquired in an aborted subtransaction is
    released with it), not only at the caller's transaction end. The local ``lock_timeout`` is restored. SQLite:
    nothing (one writer per process)."""
    from maq_api.security import audit

    if session.get_bind().dialect.name != "postgresql":
        return
    previous = session.execute(text("SELECT current_setting('lock_timeout')")).scalar_one()
    session.execute(text("SELECT set_config('lock_timeout', :v, true)"), {"v": LOCK_WAIT})
    session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": audit.AUDIT_CHAIN_LOCK})
    session.execute(text("SELECT set_config('lock_timeout', :v, true)"), {"v": previous})


def evaluation(
    session: Session, fields: Mapping[str, Any], index: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    """WS-A D-1: the style-aware evaluation resolution of the body's style (None: no generation block or an unreadable
    style; a malformed body is the create problem)."""
    from maq_api.research import campaigns

    gen = fields.get("generation")
    if not isinstance(gen, Mapping):
        return None
    style = gen.get("style")
    if style is not None and not isinstance(style, str):
        return None
    try:
        return campaigns.evaluation_resolution(session, style, index)
    except Exception as error:  # never a 500 from a read-only helper
        log.debug("campaign validation: no evaluation resolution (%s)", type(error).__name__)
        return None


def _result(fields: Mapping[str, Any], *, valid: bool | None, problems: list[dict[str, Any]],
            checks: list[dict[str, Any]], suggestions: dict[str, Any] | None, busy: bool = False,
            resolved: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    from maq_api.research import campaigns

    return {"format": FORMAT, "valid": valid, "busy": busy, "problems": problems, "checks": checks,
            "capacity": capacity(fields), "records": False,
            "suggestions": suggestions or {"robustness": None, "allocation": None},
            "evaluation": resolved, "effective_allocation": campaigns.effective_allocation(fields)}  # fmt: skip


def _suggestions(
    session: Session, fields: Mapping[str, Any], *, robustness_wanted: bool = True
) -> dict[str, Any]:
    """Computed once per validation; a malformed part gives no suggestion, never a 500."""
    raw_gen, raw_limits = fields.get("generation"), fields.get("limits")
    gen: Mapping[str, Any] | None = raw_gen if isinstance(raw_gen, Mapping) else None
    limits: Mapping[str, Any] = raw_limits if isinstance(raw_limits, Mapping) else {}
    allocation = None
    if (
        gen is not None
        and isinstance(limits.get("max_generated"), int)
        and isinstance(limits.get("max_iterations"), int)
    ):
        allocation = auto_allocation(limits["max_generated"], limits["max_iterations"], hybrid=gen.get("hybrid") is True,
                                     max_optimization_variants=limits.get("max_optimization_variants"),
                                     generation=gen)  # fmt: skip
    robustness: dict[str, Any] | None = None
    if (
        not robustness_wanted
    ):  # the client already holds it for these templates / development dataset
        return {"robustness": None, "allocation": allocation}
    try:
        robustness = suggest_robustness(session, fields)
    except Exception as error:  # a body create refuses anyway (its problem says why)
        log.debug("campaign validation: no robustness suggestion (%s)", type(error).__name__)
        robustness = None
    return {"robustness": robustness, "allocation": allocation}


def validate(
    session: Session,
    actor: str,
    fields: Mapping[str, Any],
    *,
    suggest: bool = True,
    index: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Would ``POST /research/campaigns`` accept ``fields``? Exactly its answer: the route's generation refusal (before
    create runs), else create's own refusal, run in a savepoint that is always rolled back (the caller rolls its
    transaction back as well). Never records anything. ``valid: null, busy: true`` when the audit chain lock is not
    free within ``LOCK_WAIT`` (a real writer is working): never reported as invalid."""
    from maq_api.research import campaigns
    from maq_api.services import config_versions as cv

    resolved = evaluation(
        session, fields, index
    )  # WS-A D-1 (read only, before the rolled-back create)
    if (
        fields.get("mode") == "generate"
    ):  # the create route refuses first and alone, before create runs
        available, reason = campaigns.generation_status()
        if not available:
            return _result(fields, valid=False, problems=[_problem("generation_unavailable", reason, "mode")],
                           checks=[], suggestions=_suggestions(session, fields, robustness_wanted=suggest),
                           resolved=resolved)  # fmt: skip
    from maq_api.features import registry as features

    refused = features.creation_problem(fields, index)  # the create route refuses it first and alone, as below
    if refused is not None:
        return _result(fields, valid=False, problems=[_problem("invalid_campaign", refused, "generation")],
                       checks=[], suggestions=_suggestions(session, fields, robustness_wanted=suggest),
                       resolved=resolved)  # fmt: skip
    problems: list[dict[str, Any]] = []
    savepoint = session.begin_nested()
    try:
        _lock_chain_briefly(session)  # the writers' lock order: chain lock first, then the rc-N row
        campaigns.create(session, actor, fields)
    except OperationalError as error:  # lock_timeout (or a database refusal): busy, never "invalid"
        savepoint.rollback()
        log.info(
            "campaign validation: busy",
            extra={"event": "campaign_validate_busy", "error": type(error).__name__},
        )
        return _result(
            fields,
            valid=None,
            problems=[],
            checks=[],
            suggestions=None,
            busy=True,
            resolved=resolved,
        )
    except cv.VersionError as error:
        problems.append(error.body())
    except (
        Exception
    ) as error:  # a malformed body create cannot read: a request problem, never a 500
        log.warning("campaign validation: create raised", extra={"event": "campaign_validate_error",
                                                               "error": type(error).__name__})  # fmt: skip
        problems.append(
            _problem(
                "invalid_request", f"the configuration cannot be read ({type(error).__name__})"
            )
        )
    if savepoint.is_active:
        savepoint.rollback()  # never kept, valid or not
    checks = [
        c
        for c in _checks(session, fields)
        if not any(c["message"] in str(p.get("message")) for p in problems)
    ]
    return _result(
        fields,
        valid=not problems,
        problems=problems,
        checks=checks,
        suggestions=_suggestions(session, fields, robustness_wanted=suggest),
        resolved=resolved,
    )

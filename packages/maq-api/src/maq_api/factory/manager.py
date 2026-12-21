"""Strategy Manager (v03.5.0): list, filter, detail and compare registered versions; clone into a research
DRAFT; archive / restore / disable through the lifecycle; delete ONLY eligible drafts.

Every value comes from a recorded row; nothing here edits a ``factory_*`` record. Registered versions,
trials, campaigns, candidates and therefore the DSR basis N can never be deleted: ``delete_draft``
refuses every id that is not an unregistered draft without evidence or dependents, and the append-only
listeners/triggers refuse a delete of any factory or lifecycle row anyway. Archiving is a lifecycle
transition (hidden from the primary operational list, shown in the archived view); it never changes a
count, a DSR basis or a gate.
"""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api import messages
from maq_api.db.models import (
    FactoryCampaign,
    FactoryCandidate,
    FactoryStrategyVersion,
    FactoryTrial,
    StrategyAssignment,
    StrategyDraft,
    StrategyHoldoutEvaluation,
    StrategyLifecycleEvent,
)
from maq_api.factory import campaign as campaigns
from maq_api.factory import evidence, lifecycle, overview, registry
from maq_api.factory.reads import Reads
from maq_api.factory.spec import load

VIEWS: Final = ("active", "archived", "all")
MAX_COMPARE: Final = 4
MIN_COMPARE: Final = 2
MAX_BULK: Final = 50
#: lifecycle states that count as "qualified" (a recorded campaign PASS, not failed since)
QUALIFIED_STATES: Final = ("qualification_passed", "holdout_pending", "holdout_validated",
                           "qualified_paper_eligible", "paper_active", "paper_paused", "paper_completed",
                           "demo_eligible")  # fmt: skip


class ManagerError(lifecycle.VersionLifecycleError):
    pass


def _refuse(code: str, status: int = 409, **params: messages.Param) -> ManagerError:
    return ManagerError(code.removeprefix("lifecycle."), messages.ref(code, **params), status)


# --------------------------------------------------------------------------- list
def _families(session: Session) -> dict[str, tuple[str | None, str | None]]:
    """version id -> (research family, source campaign) from the accepted candidate it came from."""
    names = {c.id: c.name for c in session.scalars(select(FactoryCampaign))}
    out: dict[str, tuple[str | None, str | None]] = {}
    for cand in session.scalars(
        select(FactoryCandidate).where(FactoryCandidate.spec_sha256.is_not(None))
    ):
        assert cand.spec_sha256 is not None
        fam = (cand.research or {}).get("family")
        out[cand.spec_sha256] = (str(fam) if fam else None, names.get(cand.campaign_id))
    return out


def _program(strategy_id: str) -> str:
    return strategy_id.split("-C")[0]


def rows(session: Session) -> list[dict[str, Any]]:
    """Every registered version with its lifecycle state, latest verdict and research identity."""
    versions = list(
        session.scalars(
            select(FactoryStrategyVersion).order_by(FactoryStrategyVersion.registered_at)
        )
    )
    trials: dict[str, list[Any]] = {}
    for t in session.execute(select(FactoryTrial.id, FactoryTrial.strategy_version_id, FactoryTrial.settings,
                                    FactoryTrial.verdict).where(FactoryTrial.kind == evidence.BACKTEST_KIND)
                             .order_by(FactoryTrial.id)):  # fmt: skip
        trials.setdefault(t.strategy_version_id, []).append(t)
    families = _families(session)
    research = research_results(session)
    out = []
    for v in versions:
        st = lifecycle.version_state(session, v.id)
        mine = trials.get(v.id, [])
        last = mine[-1] if mine else None
        ev = ((last.settings or {}).get("dsr_evidence") or {}) if last else {}
        family, camp = families.get(v.id, (None, None))
        out.append({
            "version_id": v.id, "strategy_id": v.strategy_id, "version": v.version_label,
            "program": _program(v.strategy_id), "program_family": campaigns.program_family(_program(v.strategy_id))[0],
            "family": family, "campaign": camp or ((last.settings or {}).get("campaign") if last else None),
            "instrument": v.instrument, "timeframe": v.timeframe, "engine": v.engine,
            "source": "generated" if (v.source_file or "").startswith("generated:") else "bundled",
            "registered_at": v.registered_at.isoformat(), "state": st.state, "state_source": st.source,
            "archived": st.state == "archived", "trials": len(mine),
            "verdict": last.verdict if last else None, "trial_row": last.id if last else None,
            "dsr_max": max((r["dsr"] for r in ev.get("runs", [])), default=None),
            "research": research.get(v.id),
        })  # fmt: skip
    return out


def paper_paths(session: Session) -> dict[str, dict[str, Any]]:
    """C3 (OD-45): every version's PAPER relationship, read from the existing records: its exploratory research PAPER
    enrollment (``research.exploratory_paper``, research-engine replay, never qualification) and its EA portfolio
    assignments (``ea``: experimental_paper = not qualification; qualified_paper = the formal path; demo stays locked)."""
    from maq_api.db.models import EaAssignment, EaPortfolio
    from maq_api.research import exploratory_paper as xp

    out: dict[str, dict[str, Any]] = {}
    for e in xp.listing(session):
        out.setdefault(str(e["strategy_version"]), {"exploratory": None, "ea": []})[
            "exploratory"
        ] = {"key": e["key"], "status": e["status"], "released": xp.EXPLORATORY_PAPER_RELEASED}
    kinds = {p.id: p.kind for p in session.scalars(select(EaPortfolio))}
    for a in session.scalars(select(EaAssignment).order_by(EaAssignment.id)):
        out.setdefault(str(a.strategy_version_id), {"exploratory": None, "ea": []})["ea"].append(
            {
                "portfolio": a.portfolio_id,
                "kind": kinds.get(a.portfolio_id),
                "mode": a.mode,
                "status": a.status,
            }
        )
    return out


def ea_compatible(session: Session, version: str) -> dict[str, Any]:
    """Can the MT5 EA run this version (``ea.service._version``: readable, engine agent_quant_mt5, techi-strategy/1)?"""
    from maq_api.ea import service as ea

    try:
        ea._version(session, version)
    except ea.EaError as error:
        return {"compatible": False, "reason": str(error)}
    return {"compatible": True, "reason": None}


def research_results(session: Session, only: str | None = None) -> dict[str, dict[str, Any]]:
    """v03.9.4 (OD-45): each version's RESEARCH result for the Strategy Manager, computed on read from the
    authoritative research records: the qualification stage (``research.qualification.assess``, OD-40, with the
    preregistered criteria), the development and robustness screens, the evidence count and the campaigns that
    evaluated it. A research stage never moves the lifecycle: ``qualification_passed``, the hold-out and promotion
    stay with the factory protocol (``lifecycle``, ``promotion``)."""
    from maq_api.db.models import ResearchEvidence
    from maq_api.research import campaigns as research_campaigns
    from maq_api.research import qualification, spans
    from maq_api.services import config_versions as cv
    from maq_api.services import research_experiments as exps

    parents = {t["evidence_id"]: t.get("parent") for x in exps.listing(session) for t in x["content"]["trials"]
               if t.get("kind") == "stress_scenario"}  # fmt: skip
    records: dict[str, list[dict[str, Any]]] = {}
    query = select(ResearchEvidence)
    if only is not None:
        query = query.where(ResearchEvidence.strategy_version == only)
    for row in session.scalars(query):
        try:
            span_ids = list(spans.classify(row.window_start, row.window_end)["spans"])
        except ValueError:
            span_ids = []
        records.setdefault(row.strategy_version, []).append({
            "evidence_id": row.evidence_id, "metrics": row.metrics, "trades": row.trades, "net": row.net,
            "data_authorization": row.data_authorization, "spans": span_ids, "parent": parents.get(row.evidence_id)})  # fmt: skip
    in_campaigns: dict[str, list[str]] = {}
    lineage: dict[str, dict[str, Any]] = {}
    for d in cv.documents(session, research_campaigns.KIND):
        c = cv.get_version(session, research_campaigns.KIND, d["key"], d["latest_version"]).content
        for v in research_campaigns.strategies(c):
            in_campaigns.setdefault(v, []).append(str(d["key"]))
        for g in (
            c.get("generated") or []
        ):  # how a generated / improved version came to be (campaign provenance)
            lineage[str(g["version"])] = {"campaign": str(d["key"]), "parent": g.get("parent"),
                                          "hypothesis": g.get("hypothesis"), "lessons": len(g.get("lessons") or []),
                                          "factory_campaign": g.get("factory_campaign")}  # fmt: skip
    paper = paper_paths(session)
    # v03.22.0 (performance): the hypotheses and the registered stress scenarios are read ONCE per request (AQ #30
    # seam of ``preregistered_results``), not once per version (182 versions x every hypothesis = ~6,600 queries)
    from maq_api.services import research_hypotheses as hyp

    hypotheses = hyp.listing(session)
    stress_once = exps.stress_scenarios(session)
    out = {}
    for version in set(records) | set(in_campaigns) | set(paper):
        if only is not None and version != only:
            continue
        mine = records.get(version, [])
        a = qualification.assess(version, mine, lifecycle_state=None, stress=set(parents), executions=len(mine),
                                 selection_trials=0, dsr=None,
                                 preregistered=qualification.preregistered_results(session, version, hypotheses=hypotheses,
                                                                                   stress=stress_once))  # fmt: skip
        out[version] = {"stage": a["stage"], "next_blocked_by": a["next_blocked_by"],
                        "development": a["screens"]["development"].get("status"),
                        "robustness": a["screens"]["robustness"].get("status"),
                        "preregistered": a["screens"]["development"].get("preregistered") or [],
                        "evidence": len(mine), "campaigns": sorted(in_campaigns.get(version, [])),
                        "lineage": lineage.get(version),
                        "paper": {**paper.get(version, {"exploratory": None, "ea": []}),
                                  "exploratory_eligible": "exploratory_paper_eligible" in a["reached"],
                                  "ea_compatible": ea_compatible(session, version)},
                        "qualification": "development candidate (research): never a formal qualification"
                        if a["stage"] in ("development_candidate", "robustness_candidate", "exploratory_paper_eligible")
                        else None}  # fmt: skip
    return out


def listing(session: Session, *, view: str = "active", q: str | None = None, state: str | None = None,
            family: str | None = None, timeframe: str | None = None, campaign: str | None = None,
            verdict: str | None = None, kept: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """The Strategy Manager list: ``active`` hides archived versions, ``archived`` shows only them. ``kept``: the
    ``every_row`` value of this database state (AQ #38: the route keeps it for display), else read now."""
    kept = every_row(session) if kept is None else kept
    every = kept["rows"]
    found = [r for r in every if view == "all" or (view == "archived") == r["archived"]]
    if q:
        needle = q.strip().lower()
        found = [r for r in found if needle in r["strategy_id"].lower() or r["version_id"].startswith(needle)
                 or needle == r["version"] or needle in (r["family"] or "").lower()]  # fmt: skip
    for key, value in (
        ("state", state),
        ("family", family),
        ("timeframe", timeframe),
        ("campaign", campaign),
    ):
        if value:
            found = [r for r in found if (r[key] or "") == value]
    if verdict:
        found = [r for r in found if (r["verdict"] or "NONE") == verdict]
    return {"view": view, "versions": found, "total": len(every),
            "archived": sum(1 for r in every if r["archived"]),
            "facets": {"state": sorted({r["state"] for r in every}),
                       "family": sorted({r["family"] for r in every if r["family"]}),
                       "timeframe": sorted({r["timeframe"] for r in every}),
                       "campaign": sorted({r["campaign"] for r in every if r["campaign"]}),
                       "verdict": sorted({r["verdict"] or "NONE" for r in every})},
            "drafts": kept["drafts"]}  # fmt: skip


def every_row(session: Session) -> dict[str, Any]:
    """What every filter of ``listing`` starts from: the rows of every registered version and the drafts."""
    return {"rows": rows(session), "drafts": drafts(session)}


# --------------------------------------------------------------------------- detail / compare
def _backtests(session: Session, version_id: str) -> list[dict[str, Any]]:
    versions = {version_id: session.get(FactoryStrategyVersion, version_id)}
    return [overview._backtest(t, {k: v for k, v in versions.items() if v is not None})
            for t in session.scalars(select(FactoryTrial).where(FactoryTrial.strategy_version_id == version_id,
                                                                FactoryTrial.kind == evidence.BACKTEST_KIND)
                                     .order_by(FactoryTrial.id))]  # fmt: skip


def detail(session: Session, version_id: str) -> dict[str, Any] | None:
    found = registry.detail(session, version_id)
    if found is None:
        return None
    families = _families(session)
    family, camp = families.get(version_id, (None, None))
    bts = _backtests(session, version_id)
    for b in bts:
        b.pop("series", None)  # the charts stay on the Backtests tab
    return {**found, "family": family, "campaign": camp, "lifecycle": lifecycle.view(session, version_id),
            "backtests": bts, "research": research_results(session, only=version_id).get(version_id)}  # fmt: skip


def _summary(b: dict[str, Any] | None) -> dict[str, Any] | None:
    if b is None:
        return None
    gm = b["gate_matrix"]
    vals = [g["values"] for g in gm]

    def _pick(key: str, fn: Any) -> Any:
        xs = [v[key] for v in vals if v.get(key) is not None]
        return fn(xs) if xs else None

    return {"row": b["row"], "verdict": b["verdict"], "campaign": b["campaign"], "gate_runs": len(gm),
            "gates_passed": {k: sum(1 for g in gm if g["gates"].get(k)) for k in overview.GATE_KEYS},
            "net_min": _pick("net", min), "net_max": _pick("net", max), "trades_min": _pick("trades", min),
            "max_drawdown_max": _pick("max_drawdown", max), "expectancy_min": _pick("expectancy", min),
            "dsr_corrected_max": b["corrected_dsr_max"], "dsr_n": b["corrected_dsr_n"]}  # fmt: skip


def compare(session: Session, ids: list[str]) -> dict[str, Any]:
    unique = list(dict.fromkeys(ids))
    if not MIN_COMPARE <= len(unique) <= MAX_COMPARE:
        raise _refuse("lifecycle.compare_count", 422, min=MIN_COMPARE, max=MAX_COMPARE)
    out = []
    for vid in unique:
        v = session.get(FactoryStrategyVersion, vid)
        if v is None:
            raise _refuse("lifecycle.unknown_version", 404, id=vid[:16])
        bts = _backtests(session, vid)
        spec = v.spec or {}
        out.append({"version_id": vid, "strategy_id": v.strategy_id, "version": v.version_label,
                    "instrument": v.instrument, "timeframe": v.timeframe,
                    "state": lifecycle.version_state(session, vid).state,
                    "indicators": sorted(f"{k}:{(i or {}).get('kind')}({(i or {}).get('period')})"
                                         for k, i in (spec.get("indicators") or {}).items()),
                    "entries": len(spec.get("entries") or []), "exits": spec.get("exits"), "risk": spec.get("risk"),
                    "latest": _summary(bts[-1] if bts else None), "trials": len(bts)})  # fmt: skip
    return {"versions": out}


# --------------------------------------------------------------------------- drafts
def _draft_view(d: StrategyDraft, registered: set[str]) -> dict[str, Any]:
    return {"id": d.id, "strategy_id": d.strategy_id, "version": d.version_label, "spec_sha256": d.spec_sha256,
            "source_version_id": d.source_version_id, "source_draft_id": d.source_draft_id, "note": d.note,
            "created_by": d.created_by, "created_at": d.created_at.isoformat(), "state": "draft",
            "registered": d.spec_sha256 in registered}  # fmt: skip


def drafts(session: Session) -> list[dict[str, Any]]:
    registered = set(session.scalars(select(FactoryStrategyVersion.id)))
    return [_draft_view(d, registered)
            for d in session.scalars(select(StrategyDraft).order_by(StrategyDraft.created_at.desc()))]  # fmt: skip


def draft(session: Session, draft_id: str) -> dict[str, Any] | None:
    d = session.get(StrategyDraft, draft_id)
    if d is None:
        return None
    registered = set(session.scalars(select(FactoryStrategyVersion.id)))
    return {
        **_draft_view(d, registered),
        "spec": d.spec,
        "deletion": deletion_eligibility(session, draft_id),
    }


def clone(session: Session, source_id: str, new_version: str, *, actor: str | None,
          note: str = "") -> StrategyDraft:  # fmt: skip
    """A new research DRAFT from a registered version or a draft: the same rules with a new version
    label (so a new version id) and status RESEARCH. The source is never changed."""
    src_version = session.get(FactoryStrategyVersion, source_id)
    src_draft = session.get(StrategyDraft, source_id) if src_version is None else None
    if src_version is None and src_draft is None:
        raise _refuse("lifecycle.unknown_version", 404, id=source_id[:16])
    base = dict((src_version.spec if src_version is not None else src_draft.spec) or {})  # type: ignore[union-attr]
    data = {**base, "version": new_version, "status": "RESEARCH"}
    try:
        spec = load(data)
    except ValueError as error:
        raise _refuse(
            "lifecycle.clone_invalid", 422, detail=str(error).splitlines()[0][:200]
        ) from None
    sha = spec.version_id()
    if session.get(FactoryStrategyVersion, sha) is not None:
        raise _refuse("lifecycle.clone_is_registered")
    taken = session.scalars(select(FactoryStrategyVersion).where(
        FactoryStrategyVersion.strategy_id == spec.strategy_id,
        FactoryStrategyVersion.version_label == spec.version)).first()  # fmt: skip
    taken_draft = session.scalars(select(StrategyDraft).where(
        StrategyDraft.strategy_id == spec.strategy_id, StrategyDraft.version_label == spec.version)).first()  # fmt: skip
    if taken is not None or taken_draft is not None:
        raise _refuse(
            "lifecycle.clone_label_taken", strategy=spec.strategy_id, version=spec.version
        )
    row = StrategyDraft(strategy_id=spec.strategy_id, version_label=spec.version, spec=spec.model_dump(mode="json"),
                        spec_sha256=sha, source_version_id=src_version.id if src_version is not None else None,
                        source_draft_id=src_draft.id if src_draft is not None else None,
                        note=(note or "").strip()[:500], created_by=actor)  # fmt: skip
    session.add(row)
    session.flush()
    return row


def deletion_eligibility(session: Session, target_id: str) -> dict[str, Any]:
    """Why ``target_id`` may or may not be deleted. Only an unregistered draft without evidence and
    without dependents is eligible; a registered version (and with it its trials, campaign history and
    DSR contribution) never is."""
    reasons: list[messages.MessageRef] = []
    if session.get(FactoryStrategyVersion, target_id) is not None:
        reasons.append(messages.ref("lifecycle.delete_registered"))
        return {
            "eligible": False,
            "reasons": [messages.render(r) for r in reasons],
            "reasons_msg": reasons,
        }
    d = session.get(StrategyDraft, target_id)
    if d is None:
        reasons.append(messages.ref("lifecycle.unknown_version", id=target_id[:16]))
        return {
            "eligible": False,
            "reasons": [messages.render(r) for r in reasons],
            "reasons_msg": reasons,
        }
    sha = d.spec_sha256
    if session.get(FactoryStrategyVersion, sha) is not None:
        reasons.append(messages.ref("lifecycle.delete_registered"))
    evidence_rows = session.scalars(
        select(FactoryTrial.id).where(FactoryTrial.strategy_version_id == sha)
    ).first()
    candidate = session.scalars(
        select(FactoryCandidate.id).where(FactoryCandidate.spec_sha256 == sha)
    ).first()
    template = session.scalars(
        select(FactoryCampaign.id).where(FactoryCampaign.template_version_id == sha)
    ).first()
    lifecycle_rows = session.scalars(select(StrategyLifecycleEvent.id).where(
        StrategyLifecycleEvent.strategy_version_id == sha)).first()  # fmt: skip
    holdout_rows = session.scalars(select(StrategyHoldoutEvaluation.id).where(
        StrategyHoldoutEvaluation.strategy_version_id == sha)).first()  # fmt: skip
    assigned = session.scalars(
        select(StrategyAssignment.id).where(StrategyAssignment.strategy_version_id == sha)
    ).first()
    if any(
        x is not None
        for x in (evidence_rows, candidate, template, lifecycle_rows, holdout_rows, assigned)
    ):
        reasons.append(messages.ref("lifecycle.delete_has_evidence"))
    children = session.scalars(
        select(StrategyDraft.id).where(StrategyDraft.source_draft_id == d.id)
    ).all()
    if children:
        reasons.append(messages.ref("lifecycle.delete_has_dependents", count=len(children)))
    return {
        "eligible": not reasons,
        "reasons": [messages.render(r) for r in reasons],
        "reasons_msg": reasons,
    }


def delete_draft(session: Session, target_id: str) -> dict[str, Any]:
    """Physically delete an eligible draft (the only deletable Strategy Factory record)."""
    elig = deletion_eligibility(session, target_id)
    if not elig["eligible"]:
        first = elig["reasons_msg"][0]
        code = first["code"].removeprefix("lifecycle.")
        raise ManagerError(code, first, 404 if code == "unknown_version" else 409)
    d = session.get(StrategyDraft, target_id)
    assert d is not None
    gone = _draft_view(d, set())
    session.delete(d)
    session.flush()
    return gone


# --------------------------------------------------------------------------- bulk archive
def bulk(session: Session, ids: list[str], action: str, *, actor: str | None, reason: str,
         ip: str | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """Archive / restore / disable several versions in ONE transaction: all or nothing (any refusal
    raises ``BulkRefused`` with every per-version reason, and nothing is recorded)."""
    unique = list(dict.fromkeys(ids))
    if not 1 <= len(unique) <= MAX_BULK or action not in ("archive", "restore", "disable"):
        raise _refuse("lifecycle.bulk_invalid", 422, max=MAX_BULK)
    refused: list[dict[str, Any]] = []
    done: list[dict[str, Any]] = []
    with session.begin_nested() as nested:
        for vid in unique:
            try:
                ev = lifecycle.transition_version(
                    session, vid, action, actor=actor, reason=reason, ip=ip
                )
                done.append({"version_id": vid, "to": ev.to_state, "event": ev.id})
            except lifecycle.UnknownVersionError:
                msg = messages.ref("lifecycle.unknown_version", id=vid[:16])
                refused.append({"version_id": vid, "error": "unknown_version", "detail": messages.render(msg),
                                "detail_msg": msg})  # fmt: skip
            except lifecycle.VersionLifecycleError as error:
                refused.append({"version_id": vid, "error": error.code, "detail": str(error),
                                "detail_msg": error.message})  # fmt: skip
        if refused:
            nested.rollback()
    if refused:
        raise BulkRefused(refused)
    return done


class BulkRefused(Exception):
    def __init__(self, refused: list[dict[str, Any]]) -> None:
        super().__init__(f"{len(refused)} version(s) refused")
        self.refused = refused


# --------------------------------------------------------------------------- counters
def counters(session: Session, reads: Reads | None = None) -> dict[str, Any]:
    """The Strategy Factory overview counters, each from its record (reconciled with the DB)."""
    from maq_api.factory import campaign_results

    reads = reads or Reads.load(session)
    versions = reads.versions
    states = [lifecycle.version_state(session, v.id, reads).state for v in versions]
    trials = [t.kind for t in reads.trials]
    camps = list(session.scalars(select(FactoryCampaign).order_by(FactoryCampaign.id)))
    families: dict[str, dict[str, Any]] = {}
    for v in versions:
        program = _program(v.strategy_id)
        family, members = campaigns.program_family(program)
        if family in families:
            continue
        acc = campaigns.program_accounting(session, program, reads)  # the family's runs (every member)
        families[family] = {"family": family, "members": list(members), "backtest_trials": acc["backtest_trials"],
                            "backtest_runs": acc["backtest_runs"],
                            "next_campaign_basis": campaign_results.program_history(session, program, reads=reads)["historical_trial_count"]}  # fmt: skip
    return {"versions": len(versions), "chain_rows": len(trials),
            "backtest_trials": sum(1 for k in trials if k == evidence.BACKTEST_KIND),
            "evidence_rows": sum(1 for k in trials if k != evidence.BACKTEST_KIND),
            "campaigns": len(camps), "campaign_names": [c.name for c in camps],
            "dsr_families": sorted(families.values(), key=lambda f: f["family"]),
            "dsr_n": sum(f["backtest_runs"] for f in families.values()),
            "qualified": sum(1 for s in states if s in QUALIFIED_STATES),
            "failed": sum(1 for s in states if s == lifecycle.FAILED),
            "archived": sum(1 for s in states if s == "archived"),
            "drafts": len(list(session.scalars(select(StrategyDraft.id))))}  # fmt: skip

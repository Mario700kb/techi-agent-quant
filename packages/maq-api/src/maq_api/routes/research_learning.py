"""A5 Research Learning Engine (first increment): diagnostics, strategy comparison and hypothesis tracking.

Reads (permission READ):
* ``GET /research/evidence/{id}/diagnostics``  ``techi-strategy-diagnostics/1`` of one accepted evidence record
* ``GET /research/learning``                   the strategy comparison (``techi-strategy-comparison/1``, sources never
                                               pooled, never ranked), the hypotheses and the failure taxonomy
* ``GET /research/knowledge``                  the recorded studies and the ended families (reviewed register in the code)
* ``GET /research/hypotheses/{key}``           one hypothesis with its immutable version history
Writes (CONFIGURE + reauth; audited ``config_versions``):
* ``POST /research/hypotheses``                propose a hypothesis (``techi-hypothesis/1``)
* ``POST /research/hypotheses/{key}/status``   move it along ``EDGES``; supported / rejected need eligible evidence

Diagnostics are computed on read from stored evidence: nothing is re-run, stored, estimated or fetched from a broker,
and nothing here touches a lock, PAPER, DEMO or the promotion chain. Engineering acceptance and financial results are
reported apart; no diagnostic, comparison or hypothesis is ever a qualification.
"""

from __future__ import annotations

import copy
import re
import threading
from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Annotated, Any, Final, NoReturn

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi import Path as PathParam
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from maq_api.db.models import FactoryStrategyVersion, ResearchEvidence, ResearchEvidenceTrade
from maq_api.research import (
    agents,
    diagnostics,
    directional,
    evidence,
    firewall,
    ledger_cache,
    lessons,
    profiles,
    qualification,
    resolution,
    spans,
    trial_ledger,
)
from maq_api.routes.auth import error_response
from maq_api.routes.config_center import Reauth, _reauth
from maq_api.routes.deps import Ctx, Db
from maq_api.security.auth import AuthError
from maq_api.services import ai_costs
from maq_api.services import config_versions as cv
from maq_api.services import research_experiments as exps
from maq_api.services import research_hypotheses as hyp
from maq_api.services import research_validations as vals

router = APIRouter(tags=["research"])

SHA = Annotated[str, PathParam(pattern=r"^[0-9a-f]{64}$")]
KEY = Annotated[str, PathParam(pattern=r"^h-[0-9]{4,6}$")]
MAX_COMPARED: Final = 200  # the newest accepted records in the comparison
#: the newest evidence records the learning monitor reads (trades included). Larger than ``MAX_COMPARED`` on purpose:
#: the attribution, the weaknesses and ``reproduced`` need every record a campaign references (2026-12-08: 228
#: records); a cut is reported (``limits.truncated``), never silent
MAX_MONITORED: Final = 1000


#: AQ #30: the evidence columns the learning reads use, read as column tuples (never ORM instances; the stored
#: ``manifest`` is not needed here)
_EVIDENCE: Final = (
    ResearchEvidence.evidence_id, ResearchEvidence.source, ResearchEvidence.strategy_version,
    ResearchEvidence.instrument, ResearchEvidence.timeframe, ResearchEvidence.dataset_sha256,
    ResearchEvidence.window_start, ResearchEvidence.window_end, ResearchEvidence.data_authorization,
    ResearchEvidence.engineering_verdict, ResearchEvidence.financial_verdict, ResearchEvidence.learning_eligible,
    ResearchEvidence.eligibility, ResearchEvidence.trades, ResearchEvidence.net, ResearchEvidence.metrics,
    ResearchEvidence.cost_model_sha256,
)  # fmt: skip
#: AQ #30: the trade columns, in ``evidence.TRADE_COLUMNS`` order
_TRADE: Final = tuple(getattr(ResearchEvidenceTrade, c) for c in evidence.TRADE_COLUMNS)


def _record(row: Any) -> dict[str, Any]:
    return {
        "evidence_id": row.evidence_id, "source": row.source, "strategy_version": row.strategy_version,
        "instrument": row.instrument, "timeframe": row.timeframe, "dataset_sha256": row.dataset_sha256,
        "window_start": row.window_start.isoformat(), "window_end": row.window_end.isoformat(),
        "data_authorization": row.data_authorization, "engineering_verdict": row.engineering_verdict,
        "financial_verdict": row.financial_verdict, "learning_eligible": row.learning_eligible,
        "eligibility": row.eligibility,
    }  # fmt: skip


def _diagnose(db: Any, row: ResearchEvidence) -> dict[str, Any]:
    return diagnostics.build(_record(row), _rows(db, row.evidence_id))


@router.get("/research/evidence/{evidence_id}/diagnostics")
def evidence_diagnostics(db: Db, response: Response, evidence_id: SHA) -> Any:
    response.headers["Cache-Control"] = "no-store"
    row = db.get(ResearchEvidence, evidence_id)
    if row is None:
        raise HTTPException(404, "evidence not found")
    try:
        return jsonable_encoder(_diagnose(db, row))
    except diagnostics.DiagnosticsError as error:
        return JSONResponse({"error": error.code, "detail": str(error)[:300]}, 422)


def _rows(db: Any, evidence_id: str) -> list[dict[str, Any]]:
    """The stored trade rows of one record, in ``seq`` order (AQ #30: a column query, no ORM instances)."""
    found = db.execute(select(*_TRADE).where(ResearchEvidenceTrade.evidence_id == evidence_id)
                       .order_by(ResearchEvidenceTrade.seq))  # fmt: skip
    return [dict(zip(evidence.TRADE_COLUMNS, t, strict=True)) for t in found]


class _Reads:
    """AQ #30: what one request derives from the stored trades of each evidence record, built ONCE and shared by every
    reader of the same request (``_corpus``, ``_all_returns``, ``campaigns_monitor``). Request-scoped: nothing is kept
    between requests. A refusal (``DiagnosticsError``) is remembered and raised again, as a rebuild would raise it.

    AF21-05 (v03.24.1): the trades themselves are kept for ONE record only, the latest one read. What stays per record is
    small and derived: its diagnostics, its daily returns and its cost breakdown. A reader that needs several of them
    asks for them while the record is at hand, so the history is read once and is never in memory as a whole."""

    def __init__(self, db: Any, assumptions: Mapping[tuple[str, str], dict[str, Any]] | None = None) -> None:
        self.db = db
        self.assumptions = assumptions  # set: the cost breakdown is derived together with the diagnostics
        self._latest: tuple[str, list[dict[str, Any]], list[dict[str, Any]] | None] | None = None
        self._refused: dict[str, diagnostics.DiagnosticsError] = {}
        self._built: dict[str, dict[str, Any]] = {}
        self._returns: dict[str, dict[Any, float]] = {}
        self._costs: dict[str, dict[str, Any]] = {}
        self._market: dict[str, dict[str, Any]] = {}

    def _check(self, key: str) -> None:
        if key in self._refused:
            raise copy.copy(self._refused[key])

    def _refuse(self, key: str, error: diagnostics.DiagnosticsError) -> NoReturn:
        """Remember a refusal. A raised exception holds its frames, and they hold the trades: only copies are raised."""
        self._refused.setdefault(key, copy.copy(error))
        raise copy.copy(self._refused[key]) from None

    def rows(self, evidence_id: str) -> list[dict[str, Any]]:
        if self._latest is None or self._latest[0] != evidence_id:
            self._latest = None  # the earlier record is released before the next one is read
            self._latest = (evidence_id, _rows(self.db, evidence_id), None)
        return self._latest[1]

    def prepared(self, evidence_id: str) -> list[dict[str, Any]]:
        self._check(evidence_id)
        rows = self.rows(evidence_id)
        assert self._latest is not None
        found = self._latest[2]
        if found is None:
            try:
                found = diagnostics._prepare(rows)
            except diagnostics.DiagnosticsError as error:
                self._refuse(evidence_id, error)
            self._latest = (evidence_id, rows, found)
        return found

    def returns(self, row: Any) -> dict[Any, float]:
        """``trial_ledger.daily_returns`` of one record over its own window."""
        key = str(row.evidence_id)
        if key not in self._returns:
            self._returns[key] = trial_ledger.daily_returns(self.prepared(key), window=(row.window_start, row.window_end))
        return self._returns[key]

    def costs(self, row: Any) -> dict[str, Any]:
        """``_breakdown`` of one record under ``assumptions``."""
        key = str(row.evidence_id)
        if key not in self._costs:
            assumption = (self.assumptions or {}).get((str(row.cost_model_sha256 or ""), str(row.dataset_sha256)))
            self._costs[key] = _breakdown(self.rows(key), assumption, row.source)
        return self._costs[key]

    def market(self, row: Any) -> dict[str, Any]:
        """``directional.from_fills`` of one record: its result without the market's own move, beside the recorded
        median of the random strategies with the same trade structure."""
        key = str(row.evidence_id)
        if key not in self._market:
            median = ((row.metrics or {}).get("benchmark") or {}).get("median")
            self._market[key] = directional.from_fills(
                self.rows(key),
                benchmark_median=median,
                bar_minutes=resolution.MINUTES.get(str(row.timeframe), 0),
            )
        return self._market[key]

    def diagnostics(self, row: Any) -> dict[str, Any]:
        """``diagnostics.build(_record(row), rows)`` of one record (the record is the same row in every reader)."""
        key = str(row.evidence_id)
        self._check(key)
        if key not in self._built:
            try:
                self._built[key] = diagnostics.build(_record(row), (), prepared=self.prepared(key))
            except diagnostics.DiagnosticsError as error:
                self._refuse(key, error)
            if row.data_authorization != "synthetic":
                self.returns(row)
            if self.assumptions is not None:
                self.costs(row)
                self.market(row)
        return self._built[key]


def _corpus(
    db: Any, strategy_version: str | None = None, reads: _Reads | None = None
) -> dict[str, Any]:
    """Diagnostics, lessons and daily returns of the newest accepted records (refusals listed, never hidden)."""
    reads = _Reads(db) if reads is None else reads
    query = select(*_EVIDENCE).order_by(ResearchEvidence.imported_at.desc()).limit(MAX_COMPARED)
    if strategy_version:
        query = query.where(ResearchEvidence.strategy_version == strategy_version)
    validations = vals.latest(db)
    built, lesson_list, refused, returns = [], [], [], {}
    for row in db.execute(query):
        try:
            d = reads.diagnostics(row)
            lesson_list += lessons.build(_record(row), (), validations.get(row.evidence_id), diagnosed=d,
                                         prepared=reads.prepared(row.evidence_id))  # fmt: skip
        except diagnostics.DiagnosticsError as error:
            refused.append({"evidence_id": row.evidence_id, "code": error.code})
            continue
        built.append(d)
        if row.data_authorization != "synthetic":
            returns[row.evidence_id] = reads.returns(row)
    return {"diagnostics": built, "lessons": lesson_list, "refused": refused, "returns": returns,
            "validations": validations}  # fmt: skip


def _agent_gates(db: Any, ctx: Any) -> dict[str, Any]:
    analysis = getattr(ctx, "analysis", None)
    ceiling = bool(getattr(analysis, "paid_allowed", False))
    switch = bool(analysis.paid_switch(db)["enabled"]) if analysis is not None else False
    return {"released": agents.PAID_RESEARCH_AGENTS_RELEASED, "server_ceiling": ceiling, "panel_switch": switch,
            "max_run_usd": agents.MAX_RUN_USD, "default_run_usd": agents.DEFAULT_RUN_USD}  # fmt: skip


#: AF21-05: the learning page and a strategy's dossier read the whole research history; overlapping requests take turns
_ONE_AT_A_TIME: Final = threading.Lock()


#: AQ #38 (B15): the research record for display, kept until one of the tables it read changes (``ledger_cache.View``)
# the research record changes with every imported evidence: after a write it is still served stale (40 s and more)
LEARNING_VIEW: Final = ledger_cache.View("learning", long=True, fresh_after_write=False, guard=_ONE_AT_A_TIME)


@router.get("/research/learning")
def learning(db: Db, ctx: Ctx, response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    db.commit()  # a waiting request holds no pooled connection

    body, how = LEARNING_VIEW.get(db, lambda session: _learning(session, ctx), sessions=ctx.database.session)
    response.headers["X-Display-Cache"] = how
    body["agents"] = {**body["agents"], "gates": _agent_gates(db, ctx)}  # the live switches are never kept
    return body


def _learning(db: Any, ctx: Any) -> Any:
    read_at = ledger_cache.inputs(db)
    # AQ #30: every record's rows and diagnostics are built once for this request
    reads = _Reads(db, _cost_assumptions(db))
    corpus = _corpus(db, reads=reads)
    # AQ #30: the hypotheses, the experiments and the stress scenarios are read once and shared within the request
    hypotheses, experiments, stress = hyp.listing(db), exps.listing(db), exps.stress_scenarios(db)
    # D5: the ledger and the qualification DSR basis count every accepted record, not only the comparison window
    all_returns = _all_returns(db, reads)

    def from_this_request(session: Any) -> dict[str, Any]:
        return dict(trial_ledger.accounting(session, all_returns, exps.reruns(session), stress,
                                            exps.reevaluations(session)))  # fmt: skip

    # AQ #38: the ledger of this very snapshot (the learning view is kept as a whole; a stale ledger is never kept in it)
    ledger = {**ledger_cache.shared(db, from_this_request, read_at), "cache": None}
    return jsonable_encoder({
        "comparison": diagnostics.compare(corpus["diagnostics"]), "refused": corpus["refused"],
        "lessons": corpus["lessons"], "hypotheses": hypotheses, "experiments": experiments,
        "validations": corpus["validations"], "trial_accounting": trial_ledger.public(ledger),
        "qualification": {"policy": qualification.POLICY, "stages": list(qualification.STAGES),
                          "format": qualification.FORMAT,
                          "versions": _qualification(db, ledger, all_returns, hypotheses=hypotheses,
                                                     experiments=experiments, stress=stress)},
        "spans": spans.register(), "profiles": {"limits": profiles.PARITY_LIMITS, "notice": profiles.NOTICE},
        "agents": {"roles": list(agents.ROLES)},  # + "gates", read for every request (never kept: they change often)
        "taxonomy": {"format": diagnostics.TAXONOMY, "thresholds": diagnostics.THRESHOLDS},
        "hypothesis_statuses": list(hyp.STATUSES), "hypothesis_edges": {k: sorted(v) for k, v in hyp.EDGES.items()},
        "trial_kinds": list(exps.TRIAL_KINDS),
        "development": campaigns_monitor(db, reads, hypotheses),
        "blocked": {
            "validation_data": "no independent validation span is registered: the 2018-2023 data (A6) are not authorized",
            "validator_production": "the Docker validator is prepared and tested in development; production needs a "
                                    "capacity check and authorization (OD-09)",
            "paid_ai_agents": "PAID_RESEARCH_AGENTS_RELEASED is False: estimates only, no paid call",
            "external_r6_import": "only through the verified evidence contract; nothing else is imported",
            "holdout": "the protected hold-out is never read",
        },
        "notice": diagnostics.QUALIFICATION,
    })  # fmt: skip


def campaigns_monitor(
    db: Any, reads: _Reads | None = None, hypotheses: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """C2: the learning monitor of the campaigns (read only): development lessons (techi-dev-lesson/1, tier D) per
    evidence record with their eligibility, and every improvement round (request, lessons used, hypothesis, versions
    produced, refused proposals, cost). Tier-G / Tier-X observations stay in ``lessons``; nothing is reclassified.
    P1-03 / P1-04 (derived on read, informational, never stored): the per-record execution cost breakdown, the lesson
    -> request -> candidate -> outcome attribution, the recurring weaknesses per timeframe and the firewall-checked
    cross-timeframe mechanism preview (never sent anywhere). ``market`` / ``market_adjusted``
    (``techi-market-adjusted/1``): each record's result without the market's own move and beside the matched random
    strategies; for the operator only, never in a lesson or a generator payload."""
    from maq_api.research import campaigns, dev_lessons

    reads = _Reads(db, _cost_assumptions(db)) if reads is None else reads
    contents = sorted(((d["key"], cv.get_version(db, campaigns.KIND, d["key"], d["latest_version"]).content)
                       for d in cv.documents(db, campaigns.KIND)), key=lambda x: str(x[0]))  # fmt: skip
    pairs = _stress_pairs(contents)
    rows, metrics, current, eligible, costs, values = [], {}, set(), set(), {}, {}
    markets: dict[str, dict[str, Any]] = {}
    total = int(db.scalar(select(func.count()).select_from(ResearchEvidence)) or 0)
    newest = db.execute(select(*_EVIDENCE).order_by(ResearchEvidence.imported_at.desc(),
                                                    ResearchEvidence.evidence_id.desc()).limit(MAX_MONITORED))  # fmt: skip
    for row in reversed(list(newest)):  # oldest first, as before
        try:
            diag = reads.diagnostics(row)
        except diagnostics.DiagnosticsError:
            continue
        record = _record(row)
        found = dev_lessons.eligibility(record, int(row.trades or 0))
        median = ((row.metrics or {}).get("benchmark") or {}).get("median")
        options: list[dict[str, Any] | None] = [*pairs.get(row.evidence_id, [])] or [None]
        built = (
            dev_lessons.build(
                record, diag, random_median_net=median, stress=options[0], market=reads.market(row)
            )
            if found["eligible"]
            else []
        )
        current |= {str(x["lesson_id"]) for x in built}
        # the lessons recorded under policy 2 stay reproducible from the same evidence (never rewritten)
        for option in options if found["eligible"] else []:
            current |= {str(x["lesson_id"]) for x in dev_lessons.build(
                record, diag, random_median_net=median, stress=option, version=2)}  # fmt: skip
        for other in (
            options[1:] if found["eligible"] else []
        ):  # another campaign paired another stress run
            current |= {str(x["lesson_id"]) for x in dev_lessons.build(
                record, diag, random_median_net=median, stress=other, market=reads.market(row)) if x["kind"] == "cost_sensitivity"}  # fmt: skip
        values[row.evidence_id] = dev_lessons.prediction_values(diag, reads.market(row))
        if found["eligible"]:
            eligible.add(row.evidence_id)
        m = row.metrics or {}
        metrics[row.evidence_id] = {"gross": m.get("gross"), "net": row.net, "trades": row.trades,
                                    "expectancy": m.get("expectancy"), "win_rate": m.get("win_rate"),
                                    "commission": m.get("commission"), "timeframe": row.timeframe}  # fmt: skip
        breakdown = reads.costs(row)
        if breakdown.get("status") == "consistent" and breakdown.get("totals"):
            costs[row.evidence_id] = breakdown["totals"]
        markets[row.evidence_id] = reads.market(row)
        rows.append({"evidence_id": row.evidence_id, "strategy_version": row.strategy_version,
                     "timeframe": row.timeframe, "eligible": found["eligible"], "reasons": found["reasons"],
                     "lessons": [{"kind": x["kind"], "observation": x["observation"],
                                  "hypothesis": (x["hypothesis"] or {}).get("title")} for x in built],
                     "costs": {k: breakdown.get(k) for k in ("status", "totals", "fill_check", "value_per_lot", "unavailable")
                               if k in breakdown},
                     # the label and the limitations stand once, in the summary (``market_adjusted``)
                     "market": {k: v for k, v in markets[row.evidence_id].items()
                                if k != "limitations" and k not in directional.LABEL}})  # fmt: skip
    rounds = []
    for key, c in contents:
        for r in c.get("ai") or []:
            rounds.append({"campaign": key, "id": r["id"], "kind": r["kind"], "status": r["status"],
                           "source": r.get("source"), "lessons": len((r.get("improvement") or {}).get("lesson_ids") or []),
                           "versions": r.get("versions") or [], "refused_proposals": r.get("refused_candidates", 0),
                           "cost_usd": r.get("cost_usd"), "error": r.get("error")})  # fmt: skip
        for it in c.get("iterations") or []:
            if it.get("skipped"):
                rounds.append({"campaign": key, "id": None, "kind": "improve", "status": "skipped",
                               "source": it.get("source"), "lessons": 0, "versions": [], "refused_proposals": 0,
                               "cost_usd": 0.0, "error": it.get("result")})  # fmt: skip
    listed = hyp.listing(db) if hypotheses is None else hypotheses
    by_key = {str(h["key"]): h.get("content") or {} for h in listed}
    versions = _version_facts(db, contents, dev_lessons.outcomes(contents, metrics), metrics, costs)
    preview = dev_lessons.cross_timeframe_mechanisms(versions, eligible)
    try:
        check: dict[str, Any] = firewall.check(preview, "generator")
    except firewall.FirewallRefused as error:
        check, preview = {"refused": error.code, "detail": str(error)[:300]}, {}
    return {"policy": dev_lessons.POLICY, "policy_sha256": dev_lessons.POLICY_SHA256, "records": rows,
            "rounds": rounds, "tiers": {"D": "development diagnostics: the improvement loop only (techi-dev-lesson/1)",
                                        "G": "reproduced observations: generator-visible (techi-trial-lesson/2)",
                                        "X": "restricted observations: diagnostics only, never in a generator payload"},
            "limits": {"max_records": MAX_MONITORED, "records_total": total, "truncated": total > MAX_MONITORED},
            "attribution": dev_lessons.attribution(contents, metrics, by_key, current, values),
            "weaknesses": dev_lessons.weaknesses(versions),
            "market_adjusted": directional.market_summary({
                v: (str(x.get("timeframe") or "unknown"), markets[e]) for v, x in versions.items()
                if (e := str(x.get("gating_evidence") or "")) in markets and e in eligible}),
            "cross_timeframe": {"preview": preview, "firewall": check, "sent": False,
                                "notice": dev_lessons.INFORMATIONAL}}  # fmt: skip


def _stress_pairs(contents: Any) -> dict[str, list[dict[str, Any]]]:
    """Gating evidence id -> every distinct stress pair a campaign evaluation gives it, by the rule
    ``campaigns._lessons_of`` applies (per evaluation: its first stress run with a net pairs the gating run), in
    campaign key order: the first one is shown, all of them count for ``reproduced``."""
    out: dict[str, list[dict[str, Any]]] = {}
    for _key, c in contents:
        for e in ((c.get("outcome") or {}).get("evaluations") or {}).values():
            runs = ((e.get("stages") or {}).get("development") or {}).get("runs") or []
            stress = next(
                (r for r in runs if r.get("role") == "stress" and r.get("net") is not None), None
            )
            for r in runs:
                if r.get("role") == "gating" and r.get("evidence") and stress:
                    pair = {"scenario": stress["scenario"], "net": stress["net"]}
                    found = out.setdefault(str(r["evidence"]), [])
                    if pair not in found:
                        found.append(pair)
    return out


def _cost_assumptions(db: Any) -> dict[tuple[str, str], dict[str, Any]]:
    """P1-04: (cost model sha256, dataset sha256) -> the execution costs its runs paid (``diagnostics.cost_assumption``)
    for research-engine evidence only: the run's recorded cost summary (``research_jobs.result.costs`` only, read by
    JSON path: profile key, version, sha256 and scenario; one query per distinct cost model, failures memoized, the
    oldest run first), the registered cost profile (its content must hash to the recorded sha256) and the dataset's
    recorded point. A pair that cannot be resolved maps to ``{"unavailable": reason}`` (never estimated)."""
    from maq_api.db.models import ResearchJob
    from maq_api.services import research_costs, research_datasets

    points: dict[str, float] = {}
    for d in cv.documents(db, research_datasets.KIND):
        content = cv.get_version(db, research_datasets.KIND, d["key"], d["latest_version"]).content
        value = (content.get("symbol_spec_at_export") or {}).get("point")
        try:
            points[str(content.get("sha256"))] = float(value) if value is not None else float("nan")
        except (TypeError, ValueError):
            continue
    pairs = sorted(db.execute(
        select(ResearchEvidence.cost_model_sha256, ResearchEvidence.dataset_sha256)
        .where(ResearchEvidence.source == "docker_engine", ResearchEvidence.cost_model_sha256.is_not(None))
        .distinct()).all())  # fmt: skip
    models: dict[
        str, dict[str, Any]
    ] = {}  # cost model sha256 -> profile row + summary, or {"unavailable": ...}
    for sha in sorted({str(p[0]) for p in pairs}):
        found = db.execute(
            select(ResearchJob.result["costs"])
            .join(ResearchEvidence, ResearchEvidence.job_spec_sha256 == ResearchJob.spec_sha256)
            .where(ResearchEvidence.cost_model_sha256 == sha, ResearchEvidence.source == "docker_engine")
            .order_by(ResearchEvidence.imported_at, ResearchEvidence.evidence_id).limit(1)).scalar()  # fmt: skip
        summary = found if isinstance(found, Mapping) else {}
        profile_ref = summary.get("cost_profile") or {}
        if summary.get("format") != "techi-research-costs/2" or summary.get("sha256") != sha:
            models[sha] = {
                "unavailable": "the run recorded no techi-research-costs/2 summary of this cost model"
            }
            continue
        try:
            row = cv.get_version(
                db, research_costs.KIND, str(profile_ref.get("key")), int(profile_ref["version"])
            )
        except (cv.VersionError, KeyError, TypeError, ValueError):
            models[sha] = {"unavailable": "the recorded cost profile is not registered"}
            continue
        if row.content_sha256 != profile_ref.get("sha256"):
            models[sha] = {
                "unavailable": "the registered cost profile does not hash to the recorded sha256"
            }
            continue
        models[sha] = {"profile": row.content, "summary": summary, "ref": profile_ref}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for sha, dataset in ((str(a), str(b)) for a, b in pairs):
        model = models[sha]
        if "unavailable" in model:
            out[(sha, dataset)] = model
        elif (
            not points.get(dataset, 0.0) > 0
        ):  # NaN (no point recorded) and an unregistered dataset both refuse
            out[(sha, dataset)] = {"unavailable": "the dataset records no instrument point"}
        else:
            ref = model["ref"]
            try:
                out[(sha, dataset)] = diagnostics.cost_assumption(
                    model["profile"], model["summary"].get("scenario") or {}, points[dataset],
                    reference={"cost_model_sha256": sha, "cost_profile": ref.get("key"),
                               "cost_profile_version": ref.get("version"), "cost_profile_sha256": ref.get("sha256"),
                               "point_source": "dataset symbol spec"})  # fmt: skip
            except diagnostics.DiagnosticsError as error:
                out[(sha, dataset)] = {"unavailable": str(error)[:200]}
    return out


def _breakdown(
    trades: list[dict[str, Any]], assumption: dict[str, Any] | None, source: str
) -> dict[str, Any]:
    if source != "docker_engine":
        return {
            "status": "not_applicable",
            "unavailable": "only research-engine fills embed the modeled costs",
        }
    if not assumption or "unavailable" in assumption:
        return {"status": "unavailable",
                "unavailable": (assumption or {}).get("unavailable", "no recorded cost model")}  # fmt: skip
    try:
        return diagnostics.cost_breakdown(trades, assumption)
    except diagnostics.DiagnosticsError as error:
        return {"status": "unavailable", "unavailable": error.code}


def _version_facts(db: Any, contents: Any, found: dict[str, dict[str, Any]], metrics: dict[str, Any],
                   costs: dict[str, Any]) -> dict[str, dict[str, Any]]:  # fmt: skip
    """Per evaluated version: timeframe (its gating evidence), mechanism (read from its rules by ONE classifier: the names
    recorded at generation come from several, and a tally over them would split one mechanism or join two), outcome, gating
    evidence id and its consistent cost breakdown totals."""
    from maq_api.factory import mechanisms

    gating: dict[str, str] = {}
    specs = dict(db.execute(select(FactoryStrategyVersion.id, FactoryStrategyVersion.spec)
                            .where(FactoryStrategyVersion.id.in_(sorted(found)))).tuples().all())  # fmt: skip
    for _key, c in contents:
        for v, e in ((c.get("outcome") or {}).get("evaluations") or {}).items():
            for r in ((e.get("stages") or {}).get("development") or {}).get("runs") or []:
                if r.get("role") == "gating" and r.get("evidence"):
                    gating.setdefault(str(v), str(r["evidence"]))
    out: dict[str, dict[str, Any]] = {}
    for v, outcome in found.items():
        try:
            mechanism = str(mechanisms.classify(specs[v], mechanisms.LATEST)["key"]) if specs.get(v) else "unknown"
        except (AttributeError, KeyError, TypeError, ValueError):  # an unreadable specification is never guessed
            mechanism = "unknown"
        ev = gating.get(v)
        out[v] = {
            "timeframe": (metrics.get(ev or "") or {}).get("timeframe"),
            "mechanism": mechanism,
            "outcome": outcome,
            "gating_evidence": ev,
            "costs": costs.get(ev or ""),
        }
    return out


@router.get("/research/strategies/{strategy_version}")
def dossier(db: Db, ctx: Ctx, response: Response, strategy_version: SHA) -> Any:
    """OD-19: one strategy version's research dossier: lineage, evidence, lessons, experiments, hypotheses, validation,
    trial accounting and the firewall-checked generator context preview (never sent anywhere)."""
    response.headers["Cache-Control"] = "no-store"
    db.commit()  # a waiting request holds no pooled connection
    with _ONE_AT_A_TIME:
        return _dossier(db, ctx, strategy_version)


def _dossier(db: Any, ctx: Any, strategy_version: str) -> Any:
    from maq_api.factory import lifecycle

    corpus = _corpus(db, strategy_version)
    if not corpus["diagnostics"] and not corpus["refused"]:
        raise HTTPException(404, "no accepted evidence for this strategy version")
    try:
        state: str | None = lifecycle.lifecycle_state(strategy_version, db)
    except Exception:  # not a registered factory version (fail closed: unknown, never "eligible")
        state = None
    from maq_api.research import ledger_cache  # v03.22.0: display only (stale-while-revalidate)

    ledger = ledger_cache.get(db, sessions=ctx.database.session)
    dsr = {eid: trial_ledger.dsr_at_bases(r, ledger) for eid, r in corpus["returns"].items()}
    tier_g = lessons.tier_g(corpus["lessons"])
    hyps = [h for h in hyp.listing(db) if strategy_version in h["content"].get("applies_to", [])]
    generator_context: dict[str, Any] = {"lessons": tier_g,
                                         "hypotheses": [{"key": h["key"], "title": h["content"]["title"],
                                                         "status": h["content"]["status"],
                                                         "prediction": h["content"]["prediction"]} for h in hyps]}  # fmt: skip
    try:
        check: dict[str, Any] = firewall.check(generator_context, "generator")
    except firewall.FirewallRefused as error:
        check, generator_context = {"refused": error.code, "detail": str(error)[:300]}, {}
    ids = {d["evidence_id"] for d in corpus["diagnostics"]}
    return jsonable_encoder({
        "strategy_version": strategy_version, "lifecycle_state": state,
        "promotion": "only through factory/promotion (approval, every gate, the sealed hold-out); never automatic",
        "comparison": diagnostics.compare(corpus["diagnostics"]), "lessons": corpus["lessons"],
        "experiments": [x for x in exps.listing(db) if any(t["evidence_id"] in ids for t in x["content"]["trials"])],
        "hypotheses": hyps, "validations": {k: v for k, v in corpus["validations"].items() if k in ids},
        "dsr": dsr, "trial_accounting": trial_ledger.public(ledger),
        "qualification": next(iter(_qualification(db, ledger, _all_returns(db), only=strategy_version)), None),
        "generator_context": {"preview": generator_context, "firewall": check, "sent": False},
        "refused": corpus["refused"],
        "lifecycle_trace": _trace(db, strategy_version),
    })  # fmt: skip


def _trace(db: Any, version: str) -> dict[str, Any] | None:
    """Priority G: the read-only lifecycle trace; a failure of the trace never hides the dossier."""
    from maq_api.research import lifecycle_trace

    try:
        return lifecycle_trace.trace(db, version)
    except Exception:
        return None


def _qualification(db: Any, ledger: Mapping[str, Any], returns: Mapping[str, Any],
                   only: str | None = None, *, hypotheses: list[dict[str, Any]] | None = None,
                   experiments: list[dict[str, Any]] | None = None,
                   stress: set[str] | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """OD-40: the stage of every strategy version with evidence or a factory trial (computed on read).

    ``hypotheses`` / ``experiments`` / ``stress``: ``hyp.listing`` / ``exps.listing`` / ``exps.stress_scenarios`` of
    the same request (AQ #30: read once, only read here); absent, they are read here."""
    from maq_api.factory import lifecycle

    listed = exps.listing(db) if experiments is None else experiments
    parents = {t["evidence_id"]: t.get("parent") for x in listed for t in x["content"]["trials"]
               if t.get("kind") == "stress_scenario"}  # fmt: skip
    records: dict[str, list[dict[str, Any]]] = defaultdict(list)
    # AQ #30: a deterministic order, equal to the physical (insertion) order of the append-only table the query relied on
    for row in db.execute(
        select(*_EVIDENCE).order_by(ResearchEvidence.imported_at, ResearchEvidence.evidence_id)
    ):
        try:
            span_ids = list(spans.classify(row.window_start, row.window_end)["spans"])
        except ValueError:
            span_ids = []
        records[row.strategy_version].append({
            "evidence_id": row.evidence_id, "metrics": row.metrics, "trades": row.trades, "net": row.net,
            "data_authorization": row.data_authorization, "spans": span_ids, "parent": parents.get(row.evidence_id)})  # fmt: skip
    units = ledger["selection"]["units"]
    selection = Counter(str(u.get("strategy_version")) for u in units)
    factory_runs: Counter[str] = Counter()
    for u in units:
        if u["kind"] == "factory_trial":
            factory_runs[str(u["strategy_version"])] += int(u["runs"])
    versions = sorted(
        set(records) | {str(u.get("strategy_version")) for u in units if u.get("strategy_version")}
    )
    from maq_api.db.models import FactoryStrategyVersion

    names = {r.id: (r.strategy_id, r.version_label) for r in db.scalars(
        select(FactoryStrategyVersion).where(FactoryStrategyVersion.id.in_(versions)))}  # fmt: skip
    out = []
    for version in versions:
        if only is not None and version != only:
            continue
        try:
            state: str | None = lifecycle.lifecycle_state(version, db)
        except Exception:  # an unknown id is never eligible (fail closed)
            state = None
        gating = [
            r["evidence_id"] for r in records.get(version, []) if r["evidence_id"] not in parents
        ]
        dsr = next(
            (trial_ledger.dsr_at_bases(returns[e], ledger) for e in gating if e in returns), None
        )
        assessed = qualification.assess(version, records.get(version, []), lifecycle_state=state,
                                        stress=set(parents), executions=len(records.get(version, []))
                                        + factory_runs.get(version, 0), selection_trials=selection.get(version, 0),
                                        dsr=dsr, preregistered=qualification.preregistered_results(
                                            db, version, hypotheses=hypotheses, stress=stress))  # fmt: skip
        strategy_id, label = names.get(version, (None, None))
        out.append({**assessed, "strategy_id": strategy_id, "version_label": label})
    return out


def _all_returns(db: Any, reads: _Reads | None = None) -> dict[str, Any]:
    """Daily returns of EVERY accepted non-synthetic record: the trial ledger's N_raw / N_sel and the DSR basis must
    count all of them (D5, 2026-12-09: the learning page used the newest MAX_COMPARED records only). With ``reads``
    the request's already prepared trades are reused (AQ #30); the values are the same either way."""
    reads = _Reads(db) if reads is None else reads
    out = {}
    for row in db.execute(select(*_EVIDENCE).where(ResearchEvidence.data_authorization != "synthetic")):
        try:
            out[row.evidence_id] = reads.returns(row)
            if reads.assumptions is not None:  # the monitor of the same request needs the rest: while the trades are at hand
                reads.diagnostics(row)
        except diagnostics.DiagnosticsError:
            continue
    return out


@router.get("/research/spans")
def span_register(response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    return {**spans.register(), "visibility": firewall.__doc__}


@router.get("/research/knowledge")
def recorded_studies(response: Response) -> Any:
    """OD-64: what was already tested, with its verdict and reason, from the reviewed register in the code. No database, no computation."""
    from maq_api.research import knowledge

    response.headers["Cache-Control"] = "no-store"
    try:
        return knowledge.page()
    except knowledge.KnowledgeError as error:
        raise HTTPException(503, "the register of studies cannot be read") from error


@router.get("/research/hypotheses/{key}")
def hypothesis(db: Db, response: Response, key: KEY) -> Any:
    response.headers["Cache-Control"] = "no-store"
    latest = cv.latest_version(db, hyp.KIND, key)
    if latest == 0:
        raise HTTPException(404, "hypothesis not found")
    return jsonable_encoder({"hypothesis": cv.view(cv.get_version(db, hyp.KIND, key, latest)),
                             "history": cv.history(db, hyp.KIND, key)})  # fmt: skip


class Prediction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: str = Field(pattern=r"^[a-z][a-z0-9_.]{1,63}$")
    direction: str
    size: float


class StudyBody(BaseModel):
    """How an idea will be judged, written before the test (OD-64)."""

    model_config = ConfigDict(extra="forbid")
    information: str | None = Field(default=None, min_length=1, max_length=500)
    baseline: str | None = Field(default=None, min_length=1, max_length=500)
    dataset: str | None = Field(default=None, min_length=1, max_length=200)
    criteria: str | None = Field(default=None, min_length=1, max_length=1000)
    trial_budget: int | None = Field(default=None, ge=1, le=100)
    stop_rule: str | None = Field(default=None, min_length=1, max_length=500)


class HypothesisBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    family: str | None = Field(default=None, max_length=64)
    mechanism: str = Field(min_length=1, max_length=2000)
    prediction: Prediction
    falsification: str = Field(min_length=1, max_length=1000)
    applies_to: list[str] = Field(default_factory=list, max_length=20)
    study: StudyBody | None = None
    source: str
    evidence_refs: list[str] = Field(default_factory=list, max_length=50)


class StatusBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    status: str
    reason: str = Field(min_length=3, max_length=1000)
    evidence_refs: list[str] = Field(default_factory=list, max_length=50)
    applies_to: list[str] = Field(default_factory=list, max_length=20)
    base_version: int = Field(ge=1)


def _write(ctx: Ctx, request: Request, body: Reauth, work: Any) -> JSONResponse:
    with ctx.database.session() as db:
        try:
            operator = _reauth(ctx, request, db, body)
        except AuthError as error:
            return error_response(error)
        try:
            with db.begin_nested():
                result = work(db, operator.id)
        except cv.VersionError as error:
            return JSONResponse(error.body(), error.status)
    ctx.bump()
    return JSONResponse(jsonable_encoder(result), 201)


@router.post("/research/hypotheses")
def propose_hypothesis(body: HypothesisBody, request: Request, ctx: Ctx) -> JSONResponse:
    fields = body.model_dump(exclude={"password", "code"}, exclude_none=True)
    return _write(ctx, request, body, lambda db, actor: hyp.create(db, actor, fields))


@router.post("/research/hypotheses/{key}/status")
def hypothesis_status(key: KEY, body: StatusBody, request: Request, ctx: Ctx) -> JSONResponse:
    if not all(re.fullmatch(r"[0-9a-f]{64}", r) for r in body.evidence_refs):
        return JSONResponse({"error": "invalid_hypothesis", "field": "evidence_refs",
                             "message": "evidence ids (sha256)"}, 422)  # fmt: skip
    return _write(ctx, request, body, lambda db, actor: hyp.change_status(
        db, actor, key, status=body.status, reason=body.reason, evidence_refs=body.evidence_refs,
        base_version=body.base_version, applies_to=body.applies_to))  # fmt: skip


class TrialBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    kind: str
    parent: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    note: str | None = Field(default=None, max_length=300)


class ExperimentBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    purpose: str
    profile: str
    hypotheses: list[str] = Field(default_factory=list, max_length=20)
    trials: list[TrialBody] = Field(default_factory=list, max_length=200)
    selection_informed_by: list[str] = Field(default_factory=list, max_length=20)
    note: str | None = Field(default=None, max_length=500)


class AppendBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    trials: list[TrialBody] = Field(min_length=1, max_length=200)
    base_version: int = Field(ge=1)
    note: str = Field(min_length=3, max_length=500)


XKEY = Annotated[str, PathParam(pattern=r"^x-[0-9]{4,6}$")]


@router.post("/research/experiments")
def register_experiment(body: ExperimentBody, request: Request, ctx: Ctx) -> JSONResponse:
    fields = body.model_dump(exclude={"password", "code"})
    return _write(ctx, request, body, lambda db, actor: exps.create(db, actor, fields))


@router.post("/research/experiments/{key}/trials")
def append_trials(key: XKEY, body: AppendBody, request: Request, ctx: Ctx) -> JSONResponse:
    trials = [t.model_dump() for t in body.trials]
    return _write(ctx, request, body, lambda db, actor: exps.append_trials(
        db, actor, key, trials, base_version=body.base_version, note=body.note))  # fmt: skip


class ValidationBody(Reauth):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    result: dict[str, Any]


@router.post("/research/validations")
def record_validation(body: ValidationBody, request: Request, ctx: Ctx) -> JSONResponse:
    """Record a validator result (OD-09) bound to its evidence; immutable, a re-validation is a new version."""
    return _write(
        ctx, request, body, lambda db, actor: vals.record(db, actor, body.evidence_id, body.result)
    )


class EstimateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str
    evidence_ids: list[str] = Field(min_length=1, max_length=10)
    model: str = Field(min_length=1, max_length=64)
    budget_usd: float = Field(default=agents.DEFAULT_RUN_USD, gt=0, le=agents.MAX_RUN_USD)


def _request_for(db: Any, body: EstimateBody) -> dict[str, Any]:
    if not all(re.fullmatch(r"[0-9a-f]{64}", e) for e in body.evidence_ids):
        raise agents.AgentRefused("invalid_evidence", "evidence ids (sha256)")
    validations = vals.latest(db)
    built, diag = [], []
    for eid in body.evidence_ids:
        row = db.get(ResearchEvidence, eid)
        if row is None:
            raise agents.AgentRefused("unknown_evidence", eid[:12])
        rows = _rows(db, eid)
        built += lessons.build(_record(row), rows, validations.get(eid))
        diag.append(diagnostics.build(_record(row), rows))
    return agents.build_request(body.role, built, diag)


@router.get("/research/agents")
def agent_overview(db: Db, ctx: Ctx, response: Response) -> Any:
    response.headers["Cache-Control"] = "no-store"
    priced = sorted(ai_costs.prices(db))
    return {"roles": agents.ROLES, "gates": _agent_gates(db, ctx), "priced_models": priced,
            "notice": "estimates only in this release: no paid research call can run"}  # fmt: skip


@router.post("/research/agents/estimate")
def agent_estimate(body: EstimateBody, ctx: Ctx) -> JSONResponse:
    """The exact payload's size, its firewall result and a cost estimate. NO call is made."""
    with ctx.database.session() as db:
        try:
            req = _request_for(db, body)
        except (
            agents.AgentRefused,
            firewall.FirewallRefused,
            diagnostics.DiagnosticsError,
        ) as error:
            return JSONResponse(
                {"error": getattr(error, "code", "refused"), "detail": str(error)[:300]}, 422
            )
        price = ai_costs.prices(db).get(body.model)
        est = agents.estimate(req, price, budget_usd=body.budget_usd)
        g = _agent_gates(db, ctx)
        gate = agents.gates(server_ceiling=g["server_ceiling"], panel_switch=g["panel_switch"], priced=price is not None,
                            within_budget=est["within_budget"], authorized=False)  # fmt: skip
    return JSONResponse(jsonable_encoder({"role": body.role, "model": body.model, "request_sha256": req["request_sha256"],
                                          "firewall": req["firewall"], "generator_visible_output": req["generator_visible_output"],
                                          "estimate": est, "gates": gate, "called": False}))  # fmt: skip


@router.post("/research/agents/run")
def agent_run(body: EstimateBody) -> JSONResponse:
    """A paid research call: refused in this release (``PAID_RESEARCH_AGENTS_RELEASED`` is False)."""
    return JSONResponse({"error": "paid_research_disabled", "field": None,
                         "message": "paid AI research agents are not released; estimates only"}, 403)  # fmt: skip

"""G11: the recording path of an independent V evaluation (``config_versions`` kind ``validation_evaluation``; local,
NOT activated: ``validation_protocol.VALIDATION_ACTIVATED`` is False and the V span is ``reserved``).

One document per strategy version (key ``ve-<version[:40]>``, library mode: immutable versions, nothing edited or
deleted). Its versions are, in this order:

1. the ONE-TIME CLAIM (``record: claim``, version 1): the frozen protocol and its sha256, committed in its own
   transaction BEFORE any window is run (like ``factory.holdout``). Only a DEVELOPMENT CANDIDATE is claimed: the
   existing formal evaluation (``research.qualification`` stage ``development_candidate`` as the Strategy Manager
   computes it, ``factory.manager.research_results``: G1, G2, G3 and G5 on the development gating record and on each
   of its registered stress scenarios) must pass, else ``not_development_candidate`` (fail closed; a version without
   evidence, with G2 failing or not evaluated, never reaches V). A second claim for the same version, or any later
   protocol for a version already claimed, is refused (``validation_already_claimed``): repeated adaptive validation is
   impossible. The claim is one selection unit of the trial accounting (``trial_ledger``: N_sel + 1);
2. one ``window_run`` per (window, scenario): bound to the export's dataset sha256, the cost file sha256, the job
   specification sha256 and the result sha256 of the research engine run (``research_engine.runner``, purpose
   ``validation``), or a technical failure with its code. Every run is an execution (N_raw);
3. the ``verdict`` (once): PASS / FAIL / INCONCLUSIVE of the proposed aggregation rule with full provenance (the
   protocol, every run record, the trial accounting read after the claim).

Every stored content carries the key ``validation`` (and ``verdict`` / ``gates``): ``research.firewall`` refuses all
of them for generator-facing payloads. Nothing here writes ``research_evidence``: validation results never reach
generation, learning, lessons or the lifecycle. Promotion reads only an aggregated PASS (``passed``).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.db.models import FactoryStrategyVersion
from maq_api.permissions import Permission
from maq_api.research import spans
from maq_api.research import validation_protocol as vp
from maq_api.services import config_versions as cv

KIND: Final = "validation_evaluation"
FORMAT: Final = "techi-validation-evaluation/1"
RECORDS: Final = ("claim", "window_run", "verdict")


class ValidationRefused(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def key_for(version: str) -> str:
    return f"ve-{version[:40]}"


def _bad(message: str, field: str = "validation") -> cv.VersionError:
    return cv.VersionError(422, "invalid_validation_evaluation", message, field)


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if set(content) != {"format", "record", "validation"} or content.get("format") != FORMAT:
        raise _bad("{format, record, validation} of techi-validation-evaluation/1", "content")
    if content["record"] not in RECORDS or not isinstance(content["validation"], dict):
        raise _bad("unknown record")
    body = content["validation"]
    if content["record"] == "claim":
        try:
            sha = vp.verify(body.get("protocol") or {})
        except vp.ProtocolError as error:
            raise _bad(str(error), "protocol") from error
        if (
            body.get("protocol_sha256") != sha
            or body.get("strategy_version") != body["protocol"]["strategy_version"]
        ):
            raise _bad("the claim names another protocol or version")
    elif not isinstance(body.get("protocol_sha256"), str):
        raise _bad("a run or verdict names its protocol")
    if content["record"] == "verdict" and body.get("verdict") not in vp.VERDICTS:
        raise _bad("unknown verdict")
    return content


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Validation evaluations",
                               permission=Permission.CONFIGURE))  # fmt: skip


# ---------------------------------------------------------------------------- reads
def records(session: Session, version: str) -> list[dict[str, Any]]:
    """Every recorded version of the version's document (oldest first): ``{version, record, validation}``."""
    key = key_for(version)
    out = []
    for n in range(1, cv.latest_version(session, KIND, key) + 1):
        c = cv.get_version(session, KIND, key, n).content
        out.append({"version": n, "record": c["record"], "validation": c["validation"]})
    return out


def _claim(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    return rows[0]["validation"] if rows and rows[0]["record"] == "claim" else None


def verdict_of(session: Session, version: str) -> dict[str, Any] | None:
    rows = records(session, version)
    claim = _claim(rows)
    found = [r["validation"] for r in rows if r["record"] == "verdict"]
    if (
        claim is None
        or len(found) != 1
        or found[0].get("protocol_sha256") != claim["protocol_sha256"]
    ):
        return None
    return dict(found[0])


def passed(session: Session, version: str) -> bool:
    """Promotion's ONLY validation input: an aggregated PASS of this workflow for ``version`` (fail closed)."""
    found = verdict_of(session, version)
    return (
        found is not None
        and found.get("verdict") == "PASS"
        and found.get("strategy_version") == version
    )


# ---------------------------------------------------------------------------- writes (each in the caller's session)
def claim(session: Session, actor: str | None, protocol: Mapping[str, Any]) -> dict[str, Any]:
    """The one-time claim: refused unless activated, the protocol is frozen and the version registered and unclaimed.
    The caller COMMITS it before any window is run."""
    problem = vp.activation_problem()
    if problem is not None:
        raise ValidationRefused(problem, "VALIDATION_ACTIVATED is False (a reviewed code constant)")
    try:
        sha = vp.verify(protocol)
    except vp.ProtocolError as error:
        raise ValidationRefused(error.code, str(error)) from error
    version = str(protocol["strategy_version"])
    if session.get(FactoryStrategyVersion, version) is None:
        raise ValidationRefused(
            "unknown_strategy_version", "only a registered, immutable version is validated"
        )
    if cv.latest_version(session, KIND, key_for(version)) != 0:
        raise ValidationRefused(
            "validation_already_claimed", "one validation look per strategy version, ever"
        )
    development = development_candidate(session, version)
    if development["status"] != "pass":
        raise ValidationRefused("not_development_candidate", f"the development screen is {development['status']} "
                                                             "(G1, G2, G3, G5 required per scenario)")  # fmt: skip
    content = {"format": FORMAT, "record": "claim",
               "validation": {"strategy_version": version, "protocol_sha256": sha, "protocol": dict(protocol),
                              "development": development}}  # fmt: skip
    try:
        row = cv.propose(session, actor, KIND, key_for(version), content, base_version=0,
                         note="validation claimed (one-time)")  # fmt: skip
    except cv.VersionError as error:
        if error.code == "version_conflict":
            raise ValidationRefused("validation_already_claimed", "claimed concurrently") from None
        raise
    return cv.view(row)


def development_candidate(session: Session, version: str) -> dict[str, Any]:
    """The version's development screen of the EXISTING formal evaluation (``manager.research_results``, OD-40
    ``qualification.assess`` with the preregistered criteria): ``{status, stage, policy}``; no record = ``no_evidence``."""
    from maq_api.factory import manager
    from maq_api.research import qualification

    found = manager.research_results(session, only=version).get(version) or {}
    return {"status": str(found.get("development") or "no_evidence"), "stage": found.get("stage"),
            "policy": qualification.FORMAT}  # fmt: skip


def register_problem(protocol: Mapping[str, Any]) -> str | None:
    """A run is evaluated only under the register version the protocol names (the prepared stage-2 body)."""
    want = protocol.get("evaluation_register_sha256")
    active = spans.active_register_sha256()
    return (
        None
        if want == active
        else f"the active span register {active[:16]} is not the protocol's {str(want)[:16]}"
    )


def _append(
    session: Session, actor: str | None, version: str, record: str, body: dict[str, Any]
) -> dict[str, Any]:
    rows = records(session, version)
    claim_body = _claim(rows)
    if claim_body is None:
        raise ValidationRefused(
            "validation_not_claimed", "nothing is run or decided before the claim"
        )
    if any(r["record"] == "verdict" for r in rows):
        raise ValidationRefused("validation_already_decided", "the verdict is final")
    if body.get("protocol_sha256") != claim_body["protocol_sha256"]:
        raise ValidationRefused(
            "protocol_mismatch", "a run or verdict belongs to the claimed protocol only"
        )
    if record == "window_run" and any(r["record"] == "window_run" and
                                      (r["validation"]["window"], r["validation"]["scenario"]) ==
                                      (body["window"], body["scenario"]) for r in rows):  # fmt: skip
        raise ValidationRefused("run_already_recorded", f"{body['window']} {body['scenario']}")
    try:
        row = cv.propose(session, actor, KIND, key_for(version), {"format": FORMAT, "record": record,
                         "validation": body}, base_version=len(rows), note=f"validation {record}")  # fmt: skip
    except cv.VersionError as error:
        if error.code == "version_conflict":
            raise ValidationRefused(
                "concurrent_write", "the validation record changed meanwhile"
            ) from None
        raise
    return cv.view(row)


def record_run(
    session: Session, actor: str | None, version: str, run: dict[str, Any]
) -> dict[str, Any]:
    if vp.activation_problem() is not None:
        raise ValidationRefused("validation_not_activated")
    return _append(session, actor, version, "window_run", run)


def record_verdict(
    session: Session, actor: str | None, version: str, body: dict[str, Any]
) -> dict[str, Any]:
    return _append(session, actor, version, "verdict", body)


# ---------------------------------------------------------------------------- one window run
def preflight(protocol: Mapping[str, Any], *, strategy_raw: bytes, datasets: Mapping[str, bytes],
              costs: Mapping[str, bytes]) -> str:  # fmt: skip
    """Before the claim, without reading a bar: the inputs are exactly the protocol's (hashes only)."""
    from research_engine import runner

    try:
        sha = vp.verify(protocol)
    except vp.ProtocolError as error:
        raise ValidationRefused(error.code, str(error)) from error
    try:
        strategy = runner.load_strategy_bytes(strategy_raw)
    except runner.RunError as error:
        raise ValidationRefused(error.code, str(error)) from error
    if strategy.version_id() != protocol["strategy_version"]:
        raise ValidationRefused("strategy_mismatch", "the strategy is not the protocol's version")
    if (problem := register_problem(protocol)) is not None:
        raise ValidationRefused("register_mismatch", problem)
    for window_id, _, _ in vp.WINDOWS:
        if (
            window_id not in datasets
            or runner.sha256(datasets[window_id]) != vp.window_bounds(protocol, window_id)[2]
        ):
            raise ValidationRefused(
                "dataset_mismatch", f"{window_id}: the export is not the protocol's dataset"
            )
    for scenario in vp.SCENARIOS:
        if scenario not in costs or runner.sha256(costs[scenario]) != protocol["costs"][scenario]:
            raise ValidationRefused(
                "cost_model_mismatch", f"{scenario}: not the protocol's cost file"
            )
    return sha


def run_window(protocol: Mapping[str, Any], window_id: str, scenario: str, *, strategy_raw: bytes,
               dataset_raw: bytes, costs_raw: bytes) -> dict[str, Any]:  # fmt: skip
    """One SEPARATE engine run of one window and scenario (its own export, its own warm-up, purpose ``validation``):
    a ``window_run`` body. A refusal of the engine is a technical failure (never a pass)."""
    from maq_api.research import jobs
    from research_engine import backtest, runner

    if vp.activation_problem() is not None:
        raise ValidationRefused("validation_not_activated")
    sha = vp.verify(protocol)
    start, end, dataset = vp.window_bounds(protocol, window_id)
    warmup = int(protocol["evaluation"]["warmup_bars"])
    base = {"strategy_version": protocol["strategy_version"], "protocol_sha256": sha, "window": window_id,
            "scenario": scenario, "dataset_sha256": runner.sha256(dataset_raw),
            "cost_model_sha256": runner.sha256(costs_raw)}  # fmt: skip
    if base["dataset_sha256"] != dataset:
        raise ValidationRefused(
            "dataset_mismatch", f"{window_id}: the export is not the protocol's dataset"
        )
    if base["cost_model_sha256"] != protocol["costs"].get(scenario):
        raise ValidationRefused("cost_model_mismatch", f"{scenario}: not the protocol's cost file")
    if (problem := register_problem(protocol)) is not None:
        return {**base, "status": "technical_failure", "error": "register_mismatch", "detail": problem,
                "summary": None}  # fmt: skip
    try:
        strategy = runner.load_strategy_bytes(strategy_raw)
        gap_policy = protocol["evaluation"]["gap_policy"]
        costing = runner.load_costing(costs_raw, gap_policy)
        third_party, provenance = runner.check_header(dataset_raw, costing)
        runner.check_strategy_source(strategy, third_party, provenance)
        source = runner.parse_source(dataset_raw, costing, third_party, provenance, "validation")
        # the export lies inside its own window: its warm-up never reads another span
        if source.bars[0].time < start or source.bars[-1].time + source.data_step > end:
            raise runner.RunError(
                "dataset_outside_window", f"{window_id}: the export leaves [{start}, {end})"
            )
        frame = runner.derive_frame(source, costing, strategy, gap_policy)
        if len(frame.bars) <= warmup:
            raise runner.RunError(
                "empty_window", f"{window_id}: no bar after the {warmup} warm-up bars"
            )
        first = frame.bars[
            warmup
        ].time  # the first evaluated bar: right after the explicit warm-up count
        # the pooled daily calendar ends where the export's data end (never a session without data)
        data_end = min(end, source.bars[-1].time + source.data_step)
        job = {"format": jobs.FORMAT, "kind": "backtest", "strategy_version": protocol["strategy_version"],
               "dataset": dataset, "cost_model": base["cost_model_sha256"],
               "window": {"start": first.isoformat(), "end": end.isoformat()},
               "seed": int(protocol["evaluation"]["seed"]), "gap_policy": gap_policy}  # fmt: skip
        spec = jobs.parse_spec(job)
        result = runner.run_backtest(
            job, strategy_raw, dataset_raw, costs_raw, purpose="validation"
        )
    except (runner.RunError, jobs.JobError, backtest.BacktestError, ValueError) as error:
        return {**base, "status": "technical_failure", "error": getattr(error, "code", "invalid_input"),
                "detail": str(error)[:300], "summary": None}  # fmt: skip
    if result["bars"]["warmup"] != warmup:
        return {**base, "status": "technical_failure", "error": "warmup_mismatch",
                "detail": f"warm-up {result['bars']['warmup']} != {warmup}", "summary": None}  # fmt: skip
    return {**base, "status": "complete", "error": None, "job_spec_sha256": jobs.spec_sha256(spec),
            "job": json.loads(jobs.canonical(spec)), "result_sha256": runner.result_sha256(result),
            "result_format": result["format"], "engine_sha256": result["engine_sha256"],
            "bars": result["bars"], "span": result.get("span"),
            "evaluated": {"start": first.isoformat(), "end": end.isoformat(), "warmup_bars": warmup,
                          "data_end": data_end.isoformat()},
            "summary": vp.run_summary(result, window_start=first, window_end=data_end)}  # fmt: skip


# ---------------------------------------------------------------------------- the whole evaluation
def _ledger(session: Session) -> dict[str, Any]:
    from maq_api.research import trial_ledger
    from maq_api.routes.research_learning import _all_returns
    from maq_api.services import research_experiments as exps

    return trial_ledger.accounting(session, _all_returns(session), exps.reruns(session),
                                   exps.stress_scenarios(session), exps.reevaluations(session))  # fmt: skip


def decide(session: Session, actor: str | None, version: str) -> dict[str, Any]:
    """Aggregate the recorded runs of the claimed protocol and record the verdict (once)."""
    from maq_api.research import trial_ledger

    rows = records(session, version)
    claim_body = _claim(rows)
    if claim_body is None:
        raise ValidationRefused("validation_not_claimed")
    protocol = claim_body["protocol"]
    runs = [r["validation"] for r in rows if r["record"] == "window_run"]
    ledger = _ledger(session)  # read AFTER the claim: N_sel already counts this look
    looks = (ledger.get("selection") or {}).get("validation_looks") or 0
    pooled = vp.pooled_returns(runs)
    g4 = trial_ledger.dsr_at_bases(pooled, ledger) if pooled else None
    if looks < 1:  # never evaluate G4 at a basis that does not count this look
        g4 = {"available": False, "reason": "the trial accounting does not count this look"}
    result = vp.aggregate(protocol, runs, g4)
    body = {"strategy_version": version, "protocol_sha256": claim_body["protocol_sha256"],
            "verdict": result["verdict"], "aggregation": result,
            "runs": [{"version": r["version"], "window": r["validation"]["window"],
                      "scenario": r["validation"]["scenario"], "status": r["validation"]["status"],
                      "dataset_sha256": r["validation"]["dataset_sha256"],
                      "cost_model_sha256": r["validation"]["cost_model_sha256"],
                      "job_spec_sha256": r["validation"].get("job_spec_sha256"),
                      "result_sha256": r["validation"].get("result_sha256")}
                     for r in rows if r["record"] == "window_run"],
            "trial_accounting": {"format": ledger["format"], "n_sel": ledger["n_sel"], "n_raw": ledger["n_raw"],
                                 "validation_looks": looks, "n_sel_includes_this_look": looks >= 1},
            "activated": vp.VALIDATION_ACTIVATED}  # fmt: skip
    record_verdict(session, actor, version, body)
    return body


def evaluate(database: Any, protocol: Mapping[str, Any], *, strategy_raw: bytes, datasets: Mapping[str, bytes],
             costs: Mapping[str, bytes], actor: str | None) -> dict[str, Any]:  # fmt: skip
    """Claim (committed first), run every window x scenario SEPARATELY (each recorded in its own transaction), then
    aggregate. ``database``: a ``db.session.Database``. A crash after the claim never allows a second look."""
    version = str(protocol["strategy_version"])
    preflight(protocol, strategy_raw=strategy_raw, datasets=datasets, costs=costs)
    with database.session() as session:
        claim(session, actor, protocol)
    for window_id, _, _ in vp.WINDOWS:
        for scenario in vp.SCENARIOS:
            run = run_window(protocol, window_id, scenario, strategy_raw=strategy_raw,
                             dataset_raw=datasets[window_id], costs_raw=costs[scenario])  # fmt: skip
            with database.session() as session:
                record_run(session, actor, version, run)
    with database.session() as session:
        return decide(session, actor, version)


def development_frequency(session: Session, version: str) -> dict[str, Any]:
    """The development trade frequency of ``version`` for the ex-ante power diagnostics: its non-synthetic research
    evidence on the released development span (``xauusd-factory-is``), registered stress scenarios excluded."""
    import statistics

    from sqlalchemy import select

    from maq_api.db.models import ResearchEvidence, ResearchEvidenceTrade
    from maq_api.research import qualification, spans
    from maq_api.services import research_experiments as exps

    stress = exps.stress_scenarios(session)
    trades = days = 0
    nets: list[float] = []
    used: list[str] = []
    for row in session.scalars(select(ResearchEvidence).where(ResearchEvidence.strategy_version == version)
                               .order_by(ResearchEvidence.evidence_id)):  # fmt: skip
        if row.data_authorization == "synthetic" or row.evidence_id in stress:
            continue
        if (
            qualification.DEVELOPMENT_SPAN
            not in spans.classify(row.window_start, row.window_end)["spans"]
        ):
            continue
        trades += int(row.trades or 0)
        days += vp.open_market_days(spans._aware(row.window_start), spans._aware(row.window_end))
        nets += [float(t.net_value) for t in session.scalars(select(ResearchEvidenceTrade).where(
            ResearchEvidenceTrade.evidence_id == row.evidence_id)) if t.net_value is not None]  # fmt: skip
        used.append(row.evidence_id)
    return {"trades": trades, "open_market_days": days,
            "net_sd": round(statistics.stdev(nets), 6) if len(nets) > 1 else None, "evidence": used}  # fmt: skip

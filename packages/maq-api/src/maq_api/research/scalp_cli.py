"""Host command ``maq-api research-scalp grid|plan|submit|evaluate`` of the preregistered scalping study (R1-R4).

* ``grid`` / ``plan`` (offline): the frozen variant grid, and the backtest jobs of one stage (no database, no file).
* ``submit`` (database + research input store): writes each variant document once as ``strategies/<version>.json``
  (the research worker stages it like any strategy file) and queues the stage's jobs with ``jobs.submit`` (idempotent per
  specification hash). DRY RUN unless ``--execute``. The dataset and cost files must already be in the store (registered
  through the existing host commands). Robustness jobs are queued ONLY for the development candidates of the recorded
  development results (and B0), with the same documents: no re-tuning.
  Robustness is refused until EVERY development job of the grid has succeeded.
* ``evaluate`` (database, read only): the report of ``research.scalp_stats`` from the succeeded jobs of the plan (and,
  for robustness, the development report it depends on), with G4 against a freshly computed trial ledger.
* ``register-evidence`` (database; DRY RUN unless ``--execute --operator NAME``): links the imported evidence of the
  study's jobs to ONE ``techi-experiment/1`` (``services.research_experiments``, profile RESEARCH, purpose development)
  with the trial kinds of ``scalp_study.experiment_trials``, so N_sel / N_raw count as designed. Idempotent: the
  experiment is found by its title and only trials it does not hold yet are appended (versions only ever append). A
  record whose parent is not imported yet waits (``pending``); nothing is linked without its parent.

Nothing here runs a backtest, calls an AI, reaches a broker or reads the protected hold-out (every job window passes
``jobs.parse_spec`` and ``jobs.submit``; the research engine enforces the boundary again).
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from maq_api.research import scalp_stats, scalp_study
from maq_api.services import config_versions as cv


def _costs(pairs: Sequence[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in pairs or []:
        scenario, _, sha = pair.partition("=")
        out[scenario.strip()] = sha.strip()
    return out


def _emit(body: Any) -> None:
    print(json.dumps(body, indent=2, sort_keys=True, default=str))


def _results(session: Any, planned: Sequence[scalp_study.PlannedJob]) -> tuple[dict[str, dict[str, Any]], dict[str, int]]:
    from sqlalchemy import select

    from maq_api.db.models import ResearchJob

    rows = {j.spec_sha256: j for j in session.scalars(
        select(ResearchJob).where(ResearchJob.spec_sha256.in_([p.spec_sha256 for p in planned])))}  # fmt: skip
    found: dict[str, dict[str, Any]] = {}
    states: dict[str, int] = {}
    for p in planned:
        row = rows.get(p.spec_sha256)
        state = row.state if row is not None else "not_submitted"
        states[state] = states.get(state, 0) + 1
        if row is not None and row.state == "succeeded" and isinstance(row.result, Mapping):
            found.setdefault(p.variant, {})[p.scenario] = dict(row.result)
    return found, states


EXPERIMENT_TITLE = f"{scalp_study.STUDY_FORMAT} prereg {scalp_study.PREREG_SHA256[:12]}"


def _evidence(session: Any, planned: Sequence[scalp_study.PlannedJob]) -> list[dict[str, str]]:
    """The imported evidence of the planned jobs: ``{evidence_id, variant, scenario, stage}``; the first import of a
    job when it was imported more than once."""
    from sqlalchemy import select

    from maq_api.db.models import ResearchEvidence

    by_spec = {p.spec_sha256: p for p in planned}
    rows = session.execute(select(ResearchEvidence.evidence_id, ResearchEvidence.job_spec_sha256,
                                  ResearchEvidence.imported_at)
                           .where(ResearchEvidence.job_spec_sha256.in_(list(by_spec)))
                           .order_by(ResearchEvidence.imported_at, ResearchEvidence.evidence_id)).all()  # fmt: skip
    out: dict[str, dict[str, str]] = {}
    for evidence_id, spec, _ in rows:
        p = by_spec[spec]
        out.setdefault(spec, {"evidence_id": evidence_id, "variant": p.variant, "scenario": p.scenario,
                              "stage": p.stage})  # fmt: skip
    return list(out.values())


def linkable(records: Sequence[Mapping[str, str]]) -> tuple[list[dict[str, Any]], list[str]]:
    """(trials whose parents are available, pending records): nothing is linked before B0's development base; a stress
    run waits for its base; a robustness base waits for the development base of the same variant."""
    base = {(r["stage"], r["variant"]) for r in records if r["scenario"] == "base"}
    ready: list[Mapping[str, str]] = []
    pending: list[Mapping[str, str]] = []
    for r in records:
        dev_b0 = ("development", scalp_study.BASELINE_ID) in base
        need = (dev_b0 and (r["scenario"] == "base" or (r["stage"], r["variant"]) in base)
                and (r["stage"] == "development" or ("development", r["variant"]) in base))  # fmt: skip
        (ready if need else pending).append(r)
    return scalp_study.experiment_trials(ready), sorted(f"{r['variant']} {r['scenario']} {r['stage']}" for r in pending)


def _register(session: Any, records: Sequence[Mapping[str, str]], *, operator: str | None,
              execute: bool) -> dict[str, Any]:  # fmt: skip
    from sqlalchemy import select

    from maq_api.db.models import Operator
    from maq_api.services import config_versions as cv
    from maq_api.services import research_experiments as exps

    trials, pending = linkable(records)
    found = None
    for d in cv.documents(session, exps.KIND):
        content = cv.get_version(session, exps.KIND, d["key"], d["latest_version"]).content
        if content.get("title") == EXPERIMENT_TITLE:
            found = (d["key"], d["latest_version"], content)
    held = {t["evidence_id"] for t in (found[2].get("trials") or [])} if found else set()
    new = [t for t in trials if t["evidence_id"] not in held]
    view: dict[str, Any] = {"experiment": found[0] if found else None, "title": EXPERIMENT_TITLE,
                            "already_linked": len(held), "to_link": new, "pending": pending, "execute": execute}  # fmt: skip
    if not execute or not new:
        return view
    if not operator:
        raise ValueError("register-evidence --execute needs --operator NAME (the experiment is written in their name)")
    actor = session.scalar(select(Operator.id).where(Operator.username == operator))
    if actor is None:
        raise ValueError(f"unknown operator {operator}")
    if found is None:
        row = exps.create(session, str(actor), {
            "title": EXPERIMENT_TITLE, "purpose": "development", "profile": "RESEARCH", "hypotheses": [],
            "trials": new, "selection_informed_by": [],
            "note": f"{scalp_study.PREREG_PATH} sha256 {scalp_study.PREREG_SHA256}; B0 independent_hypothesis, "
                    "variants variant, stress runs stress_scenario, robustness runs correlated"})  # fmt: skip
    else:
        row = exps.append_trials(session, str(actor), found[0], new, base_version=found[1],
                                 note=f"{len(new)} {scalp_study.STUDY_FORMAT} trials linked")  # fmt: skip
    return {**view, "experiment": row.get("key") if isinstance(row, Mapping) else view["experiment"],
            "linked": len(new)}


def _write_variants(store: Path, variants: Sequence[str]) -> list[str]:
    folder = store / "strategies"
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for vid in variants:
        target = folder / f"{scalp_study.VERSION_IDS[vid]}.json"
        raw = scalp_study.canonical(scalp_study.BY_ID[vid])
        if target.exists():
            if scalp_study.load_variant(target.read_bytes())[0] != scalp_study.BY_ID[vid]:
                raise ValueError(f"{target.name}: the stored file is not the variant {vid}")
            continue
        tmp = target.with_name(f".{target.name}.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, target)
        written.append(vid)
    return written


def run(args: Any, database_url: str | None, store: Path | None) -> int:
    """0 done (or dry run), 2 refused / cannot run."""
    try:
        if args.action == "grid":
            _emit(scalp_study.describe())
            return 0
        costs = _costs(args.costs)
        if not args.dataset:
            raise ValueError("--dataset is required")
        planned = scalp_study.plan(args.stage, args.dataset, costs)
        if args.action == "plan":
            _emit([{"variant": p.variant, "scenario": p.scenario, "spec_sha256": p.spec_sha256, "spec": p.spec}
                   for p in planned])  # fmt: skip
            return 0
        if database_url is None:
            raise ValueError("a database is required")
        from maq_api.db.session import Database

        database = Database(database_url)
        try:
            with database.session() as session:
                development = None
                dev_plan = scalp_study.plan("development", args.development_dataset or args.dataset, costs)
                if args.action == "register-evidence":
                    records = _evidence(session, dev_plan if args.stage == "development" else [*dev_plan, *planned])
                    body = _register(session, records, operator=getattr(args, "operator", None),
                                     execute=bool(args.execute))  # fmt: skip
                    if args.execute and body.get("linked"):
                        session.commit()
                    else:
                        session.rollback()
                    _emit(body)
                    return 0
                if args.stage == "robustness":
                    dev_results, dev_states = _results(session, dev_plan)
                    if args.action == "submit" and dev_states != {"succeeded": len(dev_plan)}:
                        raise ValueError(f"robustness waits until every development job of the grid succeeded "
                                         f"({dev_states})")  # fmt: skip
                    development = scalp_stats.evaluate("development", dev_results)
                if args.action == "evaluate":
                    from maq_api.research import ledger_cache

                    results, states = _results(session, planned)
                    ledger = ledger_cache.compute(session)
                    if development is None:
                        report = scalp_stats.evaluate("development", results, ledger=ledger)
                        body = {"jobs": states, "report": report,
                                "recommendation": scalp_stats.recommendation(report, None)}  # fmt: skip
                    else:
                        robust = scalp_stats.evaluate_robustness(development, results)
                        body = {"jobs": states, "development_candidates": development["development_candidates"],
                                "robustness": robust,
                                "recommendation": scalp_stats.recommendation(development, robust)}  # fmt: skip
                    session.rollback()
                    _emit(body)
                    return 0
                # submit
                if store is None:
                    raise ValueError("--store or MAQ_RESEARCH_STORE_DIR is required")
                chosen = [scalp_study.BASELINE_ID, *development["development_candidates"]] if development else None
                planned = scalp_study.plan(args.stage, args.dataset, costs, chosen)
                needed = {f"datasets/{args.dataset}", *(f"costs/{sha}" for sha in costs.values())}
                missing = sorted(n for n in needed if not (store / n).is_file())
                if missing:
                    raise ValueError(f"not in the research input store: {', '.join(missing)}")
                plan_view = {"stage": args.stage, "jobs": len(planned), "variants": sorted({p.variant for p in planned}),
                             "execute": bool(args.execute)}  # fmt: skip
                if not args.execute:
                    session.rollback()
                    _emit({"dry_run": True, **plan_view})
                    return 0
                from maq_api.research import jobs

                written = _write_variants(store, sorted({p.variant for p in planned}))
                queued = [jobs.submit(session, p.spec, operator_id=None).spec_sha256 for p in planned]
                session.commit()
                _emit({**plan_view, "variant_files_written": written, "queued": len(queued)})
                return 0
        finally:
            database.dispose()
    except (ValueError, scalp_study.VariantError, cv.VersionError) as error:
        print(f"maq-api research-scalp: refused: {error}", file=sys.stderr)
        return 2

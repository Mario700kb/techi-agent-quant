"""The step between an AI answer and its first backtest (techi-generator/9 campaigns): the rule screen of the accepted
candidates (``rule_screen``), judged here.

``run`` reads what it needs in one short transaction, computes outside any transaction in a child process, and returns the
record ``campaigns._ai_finish`` stores on the request. A candidate is ``refused`` (left unregistered, so never backtested
and never a trial) only for a proven reason:

* ``too_few_signals``: fewer signal bars than the development sample of trades, so no scenario can reach the sample;
* ``same_trades``: signals and every other rule equal to a version whose development runs on the same dataset, with the same
  costs, scenarios and gap policy, all left evidence, or to a version of this campaign (tested under those conditions by
  definition). Never for a candidate a hybrid campaign would explore: its variants may trade differently.

Everything else is a warning next to the version. When the screen cannot run, every candidate goes on, with the reason
recorded. Trial accounting is untouched: a version counts when it is evaluated, as before."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.factory import mechanisms
from maq_api.messages import coded
from maq_api.research import objective_check, rule_screen
from maq_api.services import config_versions as cv

log = logging.getLogger(__name__)

FORMAT: Final = "techi-candidate-screen/1"


def _conditions(content: Mapping[str, Any]) -> str:
    """Everything besides the rules that decides a development result: dataset, costs, scenarios, planner, gap policy."""
    from maq_api.research import campaigns as rc

    return json.dumps([content.get("development"), int(content.get("planner") or 1), rc.gap_policy(content)],
                      sort_keys=True, default=str)  # fmt: skip


def _evaluated(entry: Mapping[str, Any]) -> bool:
    """Every planned development run of a recorded evaluation left evidence (a technical failure proves nothing)."""
    runs = ((entry.get("stages") or {}).get("development") or {}).get("runs") or []
    return bool(runs) and all(r.get("evidence") for r in runs)


def stopped_candidates(session: Session) -> frozenset[int]:
    """The candidates a screen stopped: never registered, never tested, so never a reason to refuse the same rule later
    (another dataset may hold enough signals; on the same one the screen stops it again)."""
    from maq_api.research import campaigns as rc

    out: set[int] = set()
    for d in cv.documents(session, rc.KIND):
        for r in cv.get_version(session, rc.KIND, d["key"], d["latest_version"]).content.get("ai") or []:
            out.update(int(x["candidate"]) for x in (r.get("screen") or {}).get("candidates") or [] if x.get("refused"))
    return frozenset(out)


def _request(session: Session, key: str, content: Mapping[str, Any], child: str) -> dict[str, Any] | None:
    """The accepted candidates and every version of their timeframe already evaluated or in this campaign (None: nothing
    to screen)."""
    from maq_api.db.models import FactoryCampaign, FactoryCandidate
    from maq_api.research import campaigns as rc
    from maq_api.research import qualification

    camp = session.scalars(select(FactoryCampaign).where(FactoryCampaign.name == child)).first()
    rows = [] if camp is None else session.scalars(select(FactoryCandidate).where(
        FactoryCandidate.campaign_id == camp.id, FactoryCandidate.status == "accepted").order_by(FactoryCandidate.id)).all()  # fmt: skip
    specs = {r.id: dict(r.spec) for r in rows if r.spec}
    if camp is None or not specs:
        return None
    first = next(iter(specs.values()))
    dataset = str((content.get("development") or {}).get("dataset"))
    span, manifest = rc.dataset_range(session, dataset), rc.dataset_manifest(session, dataset) or {}
    timeframe = str(first["timeframe"])
    planner = int(content.get("planner") or 1)

    def item(name: str, spec: Mapping[str, Any]) -> dict[str, Any] | None:
        found = rc.window(*span, spec, planner) if span else None
        return {"id": name, "spec": dict(spec), "window": [t.isoformat() for t in found]} if found else None

    earlier: dict[str, dict[str, Any]] = {}
    proven: set[str] = set()

    def add(version: str, tested_alike: bool) -> None:
        spec = rc._spec_of(session, version)
        if not spec or spec.get("timeframe") != timeframe or spec.get("instrument") != first.get("instrument"):
            return
        if tested_alike:
            proven.add(version)
        made = earlier.get(version) or item(version, spec)
        if made:
            earlier[version] = made

    here = _conditions(content)
    for d in cv.documents(session, rc.KIND):
        if d["key"] == key:
            continue
        doc = cv.get_version(session, rc.KIND, d["key"], d["latest_version"]).content
        alike = _conditions(doc) == here
        for version, entry in ((doc.get("outcome") or {}).get("evaluations") or {}).items():
            add(version, alike and _evaluated(entry))
    for version in rc.strategies(content):  # a parent and its siblings: their outcome is written when the campaign ends
        add(version, True)
    explored = bool((content.get("generation") or {}).get("hybrid"))
    research = {r.id: r.research or {} for r in rows if r.id in specs}
    return {"dataset": dataset, "rule": (manifest.get("time") or {}).get("rule"), "timeframe": timeframe,
            "min_trades": qualification.min_trades("development_candidate"),
            "candidates": [x for k, spec in specs.items() if (x := item(str(k), spec))], "earlier": list(earlier.values()),
            "specs": {str(k): spec for k, spec in specs.items()},
            "proven": sorted(proven),
            "explored": sorted(str(k) for k, v in research.items() if explored and v.get("parameter_space")),
            "warnings": {str(k): v.get("warnings") or [] for k, v in research.items()},
            "costs": costs_of(session, camp.preregistration["research_snapshot"]["sha256"])}  # fmt: skip


def costs_of(session: Session, snapshot: str | None) -> dict[str, Any] | None:
    """``cost_by_horizon`` of a recorded market-research snapshot (the typical move against the round trip)."""
    from maq_api.factory import evidence
    from maq_api.factory import market_research as mr

    try:
        snap = mr.load_verified(session, str(snapshot))[1]
    except (mr.ResearchError, evidence.EvidenceError):
        return None
    return dict(((snap["sections"].get("directional_balance") or {}).get("cost_by_horizon")) or {}) or None


def judge(found: Mapping[str, Any], spec: Mapping[str, Any], *, minutes: int, proven: set[str],
          noted: list[str], costs: Mapping[str, Any] | None) -> dict[str, Any]:  # fmt: skip
    """One candidate's proven refusals and its warnings, each with a code, a text and the numbers. ``proven``: the versions
    whose equal trades would be the same result (empty for a candidate whose variants are explored)."""
    refused: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = [{"code": "failed_mechanism_variant", "text": t[:400]} for t in noted]

    def add(where: list[dict[str, Any]], code: str, version: str | None = None, **facts: Any) -> None:
        text, message = coded(code, **facts, **({"version": version[:12]} if version else {}))
        where.append({"code": code.removeprefix("screen."), "text": text, "text_msg": message, **({"version": version} if version else {})})

    if not found.get("checked"):
        add(warnings, "screen.not_checked", reason=str(found.get("reason")))
    else:
        need, bound, spread = int(found["needed"]), int(found["signals"]), found.get("without_overlap")
        if bound < need:
            add(refused, "screen.too_few_signals", signals=bound, needed=need)
        elif spread is not None and int(spread) < need:
            add(warnings, "screen.few_trades_likely", signals=bound, without_overlap=int(spread), needed=need)
        near = found.get("nearest") or []
        top = near[0] if near else None
        twin = next((str(i) for i in found.get("same_as") or [] if i in proven), None)
        if twin:
            add(refused, "screen.same_trades", version=twin)
        elif top and found.get("repeat"):
            add(warnings, "screen.repeats_signals", version=str(top["id"]), share=round(top["share"] * 100),
                chance=round(float(top["chance"] or 0) * 100))  # fmt: skip
    hold = (spec.get("exits") or {}).get("max_bars")
    row = objective_check._horizon(costs, float(hold) * minutes) if costs and hold else None
    share = float((row[1].get("round_trip_to_median_abs_move") if row else None) or 0)
    if row and share > objective_check.HEAVY_COST:
        add(warnings, "screen.cost_heavy", minutes=row[0], share=round(share * 100))
    return {"refused": refused, "warnings": warnings}


def run(open_session: Callable[[], Any], key: str, child: str, store: Path | None) -> dict[str, Any] | None:
    """The screen of one answered request; None when it proposed nothing to screen."""
    from maq_api.research import campaigns as rc
    from maq_api.research.styles import MINUTES

    with open_session() as s:
        content = rc.latest(s, key)[1]
        request = _request(s, key, content, child)
    if request is None:
        return None
    specs = request.pop("specs")  # every accepted candidate: one the screen cannot place goes on with the reason
    proven, noted, costs = set(request.pop("proven")), request.pop("warnings"), request.pop("costs")
    explored = set(request.pop("explored"))
    problem: str | None = None
    answer: dict[str, Any] = {}
    try:
        if store is None:
            raise rule_screen.ScreenError("no research input store is configured")
        if not request["rule"]:
            raise rule_screen.ScreenError("the dataset has no recorded time-zone rule")
        answer = rule_screen.run({**request, "rest": 1.0}, dataset_path(store, request["dataset"]))
    except (rule_screen.ScreenError, OSError, ValueError, KeyError) as error:  # never a reason to stop a candidate
        problem = str(error)[:200]
        log.warning("campaign %s: the rule screen did not run: %s", key, problem)
    found = {x["id"]: x for x in answer.get("candidates") or []}
    out = []
    for name, spec in specs.items():
        mine = found.get(name) or {"checked": False, "reason": problem or "no development window"}
        out.append({"candidate": int(name), "strategy_id": spec.get("strategy_id"), "timeframe": request["timeframe"],
                    "rules": mechanisms.canonical_rules(spec),
                    **{k: v for k, v in mine.items() if k not in ("id", "enough_possible", "repeat", "needed")},
                    **judge(mine, spec, minutes=MINUTES[request["timeframe"]], proven=set() if name in explored else proven,
                            noted=noted.get(name) or [], costs=costs)})  # fmt: skip
    return {"format": FORMAT, "screen": rule_screen.FORMAT, "status": "not_checked" if problem else "checked",
            **({"reason": problem} if problem else {}), "compared": answer.get("compared"),
            "not_compared": answer.get("not_compared"), "candidates": out,
            "note": "rules and development bars only, before any backtest; a refused candidate is never a trial"}  # fmt: skip


def dataset_path(store: Path, sha: str) -> Path:
    """The dataset's file in the read-only research input store (named by its sha256; the screen hashes the bytes)."""
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise rule_screen.ScreenError("not a dataset sha256")
    found = store / "datasets" / sha
    if found.is_file():
        return found
    raise rule_screen.ScreenError("the dataset is not in the research input store")

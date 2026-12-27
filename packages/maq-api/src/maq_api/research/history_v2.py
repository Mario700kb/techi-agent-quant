"""``techi-history/2`` (techi-generator/9): what earlier campaigns tested, written so that a reader can tell what is new.

``techi-history/1`` names tested mechanisms by labels, lists ten lesson ids for each and covers one timeframe. This block
gives, from the same eligible development evidence and the same lesson policy:

* ``tested_mechanisms`` of the template's timeframe: the mechanism read from the rules (the campaign's classifier), counts, and up to
  ``RULES_PER_MECHANISM`` tested rules with trades, net, stress net and the net without the market's own move;
* ``other_timeframes``: the same mechanisms on the other timeframes, one line each, always with their timeframe: a hint,
  never a result for this one;
* ``untried_triggers``: the trigger kinds an answer can express and no evaluated version of this timeframe used;
* ``not_tested``: ideas of earlier campaigns the rule screen stopped before a backtest, with the proven reason.

The version ids, the hash of every group's lesson ids, signatures and the policy hash stay in the block (the record); the prompt leaves them out (``generator_v9.history_view``).
Firewall-checked."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.factory import mechanisms
from maq_api.research import firewall
from maq_api.services import config_versions as cv

FORMAT: Final = "techi-history/2"
RULES_PER_MECHANISM: Final = 3
MAX_MECHANISMS: Final = 30
MAX_OTHER: Final = 40
MAX_NOT_TESTED: Final = 20
#: the tested mechanisms and other timeframes as JSON; above it the third, then the second rule of a mechanism goes
MAX_BYTES: Final = 40_960


def _number(value: Any) -> float | None:
    return round(float(value), 2) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _size(value: Any) -> int:
    return len(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def collect(session: Session, key: str, instrument: str | None, classifier: int = mechanisms.CLASSIFIER) -> list[dict[str, Any]]:
    """Every evaluated version of the instrument in earlier campaigns with eligible development lessons, newest campaign
    first: its rules, its projected lessons and its development facts."""
    from maq_api.research import campaigns as rc
    from maq_api.research import dev_lessons

    out: dict[str, dict[str, Any]] = {}
    for d in sorted(cv.documents(session, rc.KIND), key=lambda x: str(x["key"]), reverse=True):
        if d["key"] == key:
            continue
        content = cv.get_version(session, rc.KIND, d["key"], d["latest_version"]).content
        evals = (content.get("outcome") or {}).get("evaluations") or {}
        for version in sorted(evals):
            if version in out:
                continue
            spec = rc._spec_of(session, version)
            if not spec or spec.get("instrument") != instrument:
                continue
            items = dev_lessons.project(rc._lessons_of(session, evals, version)[1])
            if items:
                out[version] = {"version": version, "campaign": str(d["key"]), "spec": spec, "lessons": items,
                                "facts": rc._facts(session, evals[version]) or {},
                                "mechanism": mechanisms.classify(spec, classifier)}  # fmt: skip
    return list(out.values())


def _metric(row: Mapping[str, Any], kind: str, name: str) -> Any:
    return next((x["metrics"].get(name) for x in row["lessons"] if x["kind"] == kind), None)


def _rule(row: Mapping[str, Any]) -> dict[str, Any]:
    rules, facts = row["mechanism"]["rules"], row["facts"]
    out = {"version": row["version"], "entries": rules["entries"], "exit": rules["exit"],
           "trades": facts.get("trades_min"), "net": _number((facts.get("net") or {}).get("base")),
           "stress_net": _number((facts.get("net") or {}).get("stress")),
           "net_without_market": _number(_metric(row, "market_adjusted_result", "net_without_market"))}  # fmt: skip
    return {**out, **({"entry_hours": rules["window"]} if rules["window"] else {})}


def _best(row: Mapping[str, Any]) -> float:
    found = _metric(row, "market_adjusted_result", "net_without_market")
    return float(found) if found is not None else -1e18


def _positive_gross(row: Mapping[str, Any]) -> bool:
    kinds = {x["kind"] for x in row["lessons"]}
    return not kinds & {"negative_execution_adjusted_gross", "negative_expectancy_before_costs"}


def _groups(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(str(row["mechanism"]["signature"]), []).append(row)
    return sorted(out.values(), key=lambda g: (-len(g), g[0]["mechanism"]["key"]))


def _examples(group: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The best version of each distinct variant first, so the examples show different rules rather than numbers."""
    ranked = sorted(group, key=lambda r: (-_best(r), r["version"]))
    seen: set[str] = set()
    first: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    for row in ranked:
        variant = str(row["mechanism"]["variant_signature"])
        (rest if variant in seen else first).append(row)
        seen.add(variant)
    return [_rule(r) for r in [*first, *rest][:RULES_PER_MECHANISM]]


def tested(rows: list[dict[str, Any]], *, diversity: bool) -> list[dict[str, Any]]:
    from maq_api.factory import candidates as cands

    out = []
    for group in _groups(rows)[:MAX_MECHANISMS]:
        m = group[0]["mechanism"]
        positive = sum(_positive_gross(r) for r in group)
        ids = sorted({str(x["lesson_id"]) for r in group for x in r["lessons"]})
        item = {"mechanism": m["key"], "signature": m["signature"], "versions": len(group),
                "variants": len({r["mechanism"]["variant_signature"] for r in group}),
                "positive_execution_adjusted_gross": positive,
                "positive_without_market": sum(_best(r) > 0 for r in group),
                "above_random_median": sum(bool(_metric(r, "random_entry_comparison", "above_random_median")) for r in group),
                "survives_stress": sum(bool(_metric(r, "cost_sensitivity", "survives_stress")) for r in group),
                "rules": _examples(group),
                "version_ids": sorted(r["version"] for r in group),
                "lessons": len(ids), "lessons_sha256": hashlib.sha256("\n".join(ids).encode()).hexdigest()}  # fmt: skip
        if diversity:
            item.update(cands.diversity_facts(len(group), positive, [r["mechanism"]["variant_signature"] for r in group]))
        out.append(item)
    return out


def elsewhere(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for timeframe in sorted({str(r["spec"].get("timeframe")) for r in rows}):
        for group in _groups([r for r in rows if r["spec"].get("timeframe") == timeframe]):
            best = max(group, key=lambda r: (_best(r), r["version"]))
            rule = _rule(best)
            out.append({"timeframe": timeframe, "mechanism": group[0]["mechanism"]["key"], "versions": len(group),
                        "positive_without_market": sum(_best(r) > 0 for r in group),
                        "best_rule": {k: rule[k] for k in ("entries", "exit", "trades", "net_without_market")}})  # fmt: skip
    out.sort(key=lambda x: (-x["versions"], x["timeframe"], x["mechanism"]))
    return out[:MAX_OTHER]


def untried(rows: list[dict[str, Any]], timeframe: str | None, classifier: int = mechanisms.CLASSIFIER) -> list[dict[str, Any]]:
    """Trigger kinds without an evaluated version on ``timeframe`` (with the timeframes that did test them)."""
    where: dict[str, set[str]] = {}
    for r in rows:
        for tag in r["mechanism"]["core"]:
            where.setdefault(tag, set()).add(str(r["spec"].get("timeframe")))
    here = {t for t, found in where.items() if timeframe in found}
    return [{"trigger": t, "means": mechanisms.MEANING[t], "tested_on": sorted(where.get(t, set()))}
            for t in mechanisms.untried(here, classifier)]  # fmt: skip


def not_tested(session: Session, key: str, timeframe: str | None) -> list[dict[str, Any]]:
    """The ideas the rule screen stopped in earlier campaigns of this timeframe and dataset (never evaluated, never a
    trial). On another dataset the reason does not hold, so the idea is not named there."""
    from maq_api.research import campaigns as rc

    documents = {str(d["key"]): d["latest_version"] for d in cv.documents(session, rc.KIND)}

    def dataset(content: Mapping[str, Any]) -> Any:
        return (content.get("development") or {}).get("dataset")

    mine = dataset(cv.get_version(session, rc.KIND, key, documents[key]).content) if key in documents else None
    out: list[dict[str, Any]] = []
    for name in sorted(documents, reverse=True):
        content = cv.get_version(session, rc.KIND, name, documents[name]).content if name != key else {}
        if mine is not None and dataset(content) != mine:
            continue
        for r in content.get("ai") or []:
            for x in (r.get("screen") or {}).get("candidates") or []:
                if x.get("refused") and x.get("timeframe") == timeframe:
                    out.append({"entries": x["rules"]["entries"], "exit": x["rules"]["exit"],
                                "stopped": x["refused"][0]["text"]})  # fmt: skip
    return out[:MAX_NOT_TESTED]


def build(session: Session, key: str, template_id: str, *, diversity: bool = False,
          classifier: int = mechanisms.CLASSIFIER) -> dict[str, Any] | None:  # fmt: skip
    """The block of one initial generation (None: nothing tested before), named by the campaign's ``classifier``."""
    from maq_api.factory import candidates as cands
    from maq_api.research import campaigns as rc
    from maq_api.research import dev_lessons

    template = rc._spec_of(session, template_id) or {}
    instrument, timeframe = template.get("instrument"), template.get("timeframe")
    every = collect(session, key, instrument, classifier)
    if not every:
        return None
    rows = [r for r in every if r["spec"].get("timeframe") == timeframe]
    mine, other = tested(rows, diversity=diversity), elsewhere([r for r in every if r not in rows])
    for keep in range(RULES_PER_MECHANISM - 1, 0, -1):  # fewer examples before a mechanism is left out
        if _size([[{**m, "version_ids": []} for m in mine], other]) <= MAX_BYTES:
            break
        for m in mine:
            m["rules"] = m["rules"][:keep]
    picked = rc._trim(rc._round_robin([r["lessons"] for r in rows], rc.HISTORY_LESSONS, rc.HISTORY_PER_VERSION, set(),
                                      rotate=True), rc.MAX_HISTORY_BYTES)  # fmt: skip
    picked, shared = rc.compact_lessons(picked, rc.MAX_HISTORY_LESSON_BYTES)
    block: dict[str, Any] = {
        "format": FORMAT, "lessons": picked, "lesson_ids": [str(x["lesson_id"]) for x in picked],
        **({"shared": shared} if shared else {}),
        "tested_mechanisms": mine, "other_timeframes": other,
        "untried_triggers": untried(every, timeframe, classifier), "not_tested": not_tested(session, key, timeframe),
        "policy_sha256": dev_lessons.POLICY_SHA256,
        "retrieval": {"instrument": instrument, "timeframe": timeframe, "versions": len(rows),
                      "versions_other_timeframes": len(every) - len(rows), "classifier": classifier,
                      "campaigns": sorted({r["campaign"] for r in every}),
                      "rule": "every evaluated version of the instrument with eligible development evidence "
                              "(techi-dev-lesson/1 policy); mechanisms read from the rules"},
    }  # fmt: skip
    if diversity:
        block["retrieval"]["structural_diversity"] = {**cands.DIVERSITY, "effect": "reported, never a refusal"}
    firewall.check(block, "generator")
    return block

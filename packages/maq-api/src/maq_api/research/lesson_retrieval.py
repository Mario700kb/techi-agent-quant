"""Lesson retrieval scoring ``techi-lesson-retrieval/1`` (WS-D1, 2026-12-11): which lessons a request carries.

One pure, deterministic function, ``select_lessons(candidates, query, budget) -> (selected, stats)``, over the two
development learning tiers (``dev_lessons.learning_tier``): statistical ``techi-dev-lesson/1`` and diagnostic
``techi-dev-diagnostic/1``. Anything else, and anything not development-visible (``span_class`` "D",
``generator_visible`` true), is excluded with a coded reason (fail closed). Selected lessons are emitted in their
generator-facing projection (``dev_lessons.project`` fields / ``dev_lessons.project_diagnostic``), unchanged
otherwise, so a lesson id still names the bytes it was built from.

Score (``POLICY``, frozen; every component is reported in ``stats["scores"]``):

* scope relevance: a weighted match over the scope keys the QUERY names (instrument, timeframe, style, family,
  mechanism similarity, exit style, dataset, regime, cost profile, lineage); an unknown lesson value matches 0; a
  different value of a ``required`` key (instrument) excludes the lesson;
* confidence: the sample share (trades / development sample, capped at 1) times the tier weight;
* recency: ``scope["sequence"]`` (a caller-supplied, increasing order, e.g. the campaign number) over the largest one;
* provenance: the share of evidence id, strategy version, dataset sha256 and diagnostics id the lesson carries.

Then: exact (same id) and near duplicates (same tier, kind and strategy version, or same tier, kind, mechanism and
facts) keep the best-scored one; contradictory lessons (same kind and mechanism, a different stance) keep only the
winner's stance (the parent's own lessons first, then newest, then highest confidence) and at most
``max_per_conflict_key`` per key; finally the budget (lessons, bytes, approximate tokens, diagnostic share) is filled
in score order. Never a gate, a ranking of strategies or a qualification.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

from maq_api.research import dev_lessons, mechanism_memory

FORMAT: Final = "techi-lesson-retrieval/1"
POLICY: Final[dict[str, Any]] = {
    "format": "techi-retrieval-policy/1",
    "weights": {"scope": 0.6, "confidence": 0.2, "recency": 0.1, "provenance": 0.1},
    "scope_weights": {"instrument": 0.15, "timeframe": 0.1, "style": 0.05, "family": 0.05, "mechanism": 0.2,
                      "exit": 0.05, "dataset": 0.05, "regime": 0.05, "cost_profile": 0.05, "lineage": 0.25},
    "required": ["instrument"],
    "tier_weight": {"statistical": 1.0, "diagnostic": 0.8},
    "lineage": {"self": 1.0, "ancestor": 0.75},
    "development_sample_trades": 100,
    "max_per_conflict_key": 2,
    "bytes_per_token": 4,
    "default_budget": {"max_lessons": 30, "max_bytes": 20480},
}  # fmt: skip
POLICY_SHA256: Final = hashlib.sha256(json.dumps(POLICY, sort_keys=True).encode()).hexdigest()
PROVENANCE_FIELDS: Final = ("evidence_id", "strategy_version", "dataset_sha256", "diagnostics_id")
BUDGET_KEYS: Final = ("max_lessons", "max_bytes", "max_tokens", "max_diagnostic", "min_score")


class RetrievalError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def size(value: Any) -> int:
    """The compact JSON bytes of a value (the same measure as ``campaigns._size``)."""
    return len(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def _projected(lesson: Mapping[str, Any], tier: str) -> dict[str, Any] | None:
    if tier == dev_lessons.STATISTICAL_TIER:
        if lesson.get("kind") not in dev_lessons.KINDS:
            return None
        return {k: lesson[k] for k in dev_lessons.PROJECTED if k in lesson}
    found = dev_lessons.project_diagnostic([lesson])
    return found[0] if found else None


def _version(lesson: Mapping[str, Any]) -> str | None:
    v = (lesson.get("provenance") or {}).get("strategy_version")
    return None if v is None else str(v)


def _scope(lesson: Mapping[str, Any], scopes: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The lesson's own scope (diagnostic tier) over the caller's scope of its strategy version (both tiers)."""
    return {**dict(scopes.get(_version(lesson) or "", {})), **dict(lesson.get("scope") or {})}


def _key_parts(key: Any) -> tuple[set[str], str | None]:
    """The trigger tags and exit style of a mechanism key ``core+core|exit``."""
    if not isinstance(key, str) or "|" not in key:
        return set(), None
    core, _sep, exit_style = key.partition("|")
    return {t for t in core.split("+") if t and t != "no_trigger"}, exit_style


def _mechanism_match(scope: Mapping[str, Any], query: Mapping[str, Any]) -> float:
    sig = query.get("signature") or (query.get("identity") or {}).get("signature")
    if sig is not None and scope.get("signature") == sig:
        return 1.0
    if isinstance(query.get("identity"), Mapping) and isinstance(scope.get("identity"), Mapping):
        return float(mechanism_memory.similarity(query["identity"], scope["identity"])["score"])
    q_key = query.get("mechanism") or (query.get("identity") or {}).get("key")
    if q_key is None or scope.get("mechanism") is None:
        return 0.0
    (qc, qe), (lc, le) = _key_parts(q_key), _key_parts(scope.get("mechanism"))
    jac = 1.0 if not qc and not lc else len(qc & lc) / len(qc | lc)
    return round(0.8 * jac + 0.2 * (1.0 if qe == le else 0.0), 6)


def _wants(query: Mapping[str, Any], key: str) -> bool:
    if key == "mechanism":
        return any(query.get(k) is not None for k in ("mechanism", "signature", "identity"))
    if key == "lineage":
        return query.get("version") is not None or bool(query.get("lineage"))
    return query.get(key) is not None


def _scope_components(lesson: Mapping[str, Any], scope: Mapping[str, Any], query: Mapping[str, Any]
                      ) -> dict[str, float]:  # fmt: skip
    out: dict[str, float] = {}
    for key in POLICY["scope_weights"]:
        if not _wants(query, key):
            continue
        if key == "mechanism":
            out[key] = _mechanism_match(scope, query)
        elif key == "lineage":
            v = _version(lesson)
            out[key] = (float(POLICY["lineage"]["self"]) if v is not None and v == query.get("version")
                        else float(POLICY["lineage"]["ancestor"]) if v is not None
                        and v in {str(x) for x in query.get("lineage") or []} else 0.0)  # fmt: skip
        else:
            out[key] = (
                1.0 if scope.get(key) is not None and str(scope[key]) == str(query[key]) else 0.0
            )
    return out


def _confidence(lesson: Mapping[str, Any], tier: str) -> float:
    if tier == dev_lessons.DIAGNOSTIC_TIER:
        score = float((lesson.get("confidence") or {}).get("score") or 0.0)
    else:
        trades = int((lesson.get("sample") or {}).get("trades") or 0)
        score = min(trades / float(POLICY["development_sample_trades"]), 1.0)
    return round(score * float(POLICY["tier_weight"][tier]), 6)


def _stance(lesson: Mapping[str, Any], tier: str) -> str:
    """What a lesson recommends (two lessons of one conflict key with different stances contradict each other)."""
    if tier == dev_lessons.DIAGNOSTIC_TIER:
        facts = lesson.get("facts") or {}
        return json.dumps(
            [lesson.get("direction"), facts.get("dominant_side"), facts.get("best_regime")]
        )
    hyp = lesson.get("hypothesis") or {}
    pred = hyp.get("prediction") or {}
    return json.dumps([hyp.get("change"), pred.get("metric"), pred.get("direction")])


def _budget(budget: Mapping[str, Any] | None) -> dict[str, Any]:
    found = dict(POLICY["default_budget"]) if budget is None else {}
    for key, value in (budget or {}).items():
        if key not in BUDGET_KEYS:
            raise RetrievalError("budget_invalid", f"unknown key {key}")
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int | float) or value < 0
        ):
            raise RetrievalError("budget_invalid", f"{key} must be a non-negative number")
        found[key] = value
    return found


def select_lessons(candidates: Sequence[Mapping[str, Any]], query: Mapping[str, Any],
                   budget: Mapping[str, Any] | None = None, *,
                   scopes: Mapping[str, Mapping[str, Any]] | None = None
                   ) -> tuple[list[dict[str, Any]], dict[str, Any]]:  # fmt: skip
    """The lessons a request carries and the statistics of the choice (``techi-lesson-retrieval/1``).

    ``candidates``: statistical and diagnostic lessons (full or projected); ``query``: the request's scope
    (``instrument``, ``timeframe``, ``style``, ``family``, ``mechanism`` key / ``signature`` / ``identity``
    (``mechanism_memory.identity``), ``exit``, ``dataset``, ``regime``, ``cost_profile``, ``version`` (the parent)
    and ``lineage`` (its ancestors)); ``budget``: ``max_lessons``, ``max_bytes``, ``max_tokens``, ``max_diagnostic``,
    ``min_score`` (None: ``POLICY["default_budget"]``); ``scopes``: strategy version -> scope for lessons that carry
    none (the statistical tier). Deterministic: the same inputs give the same output."""
    limits = _budget(budget)
    scopes = scopes or {}
    excluded: dict[str, int] = {}

    def drop(reason: str) -> None:
        excluded[reason] = excluded.get(reason, 0) + 1

    rows: list[dict[str, Any]] = []
    for lesson in candidates:
        tier = dev_lessons.learning_tier(lesson)
        if tier is None:
            drop("not_learning_material")
            continue
        if lesson.get("span_class") != "D" or lesson.get("generator_visible") is not True:
            drop("not_development_visible")
            continue
        out = _projected(lesson, tier)
        if out is None:
            drop("unknown_kind")
            continue
        scope = _scope(lesson, scopes)
        if any(query.get(k) is not None and scope.get(k) is not None and str(scope[k]) != str(query[k])
               for k in POLICY["required"]):  # fmt: skip
            drop(f"{'_'.join(POLICY['required'])}_mismatch")
            continue
        rows.append({"lesson": out, "tier": tier, "scope": scope,
                     "sequence": scope.get("sequence") if isinstance(scope.get("sequence"), int) else None})  # fmt: skip
    newest = max((int(r["sequence"]) for r in rows if r["sequence"] is not None), default=0)
    weights, sw = POLICY["weights"], POLICY["scope_weights"]
    for r in rows:
        lesson, prov = r["lesson"], r["lesson"].get("provenance") or {}
        parts = _scope_components(lesson, r["scope"], query)
        total = sum(float(sw[k]) for k in parts)
        scope_score = (
            round(sum(float(sw[k]) * v for k, v in parts.items()) / total, 6) if total else 0.0
        )
        comp = {"scope": scope_score, "confidence": _confidence(lesson, r["tier"]),
                "recency": round(int(r["sequence"]) / newest, 6) if newest and r["sequence"] is not None else 0.0,
                "provenance": round(sum(1 for f in PROVENANCE_FIELDS if prov.get(f)) / len(PROVENANCE_FIELDS), 6)}  # fmt: skip
        r["components"], r["scope_components"] = comp, parts
        r["score"] = round(sum(float(weights[k]) * v for k, v in comp.items()), 6)
        r["self"] = query.get("version") is not None and _version(lesson) == query.get("version")
    rows.sort(key=lambda r: (-float(r["score"]), str(r["lesson"].get("lesson_id"))))
    # duplicates: the best-scored copy stays
    seen_ids: set[str] = set()
    seen_near: set[str] = set()
    exact = near = 0
    unique = []
    for r in rows:
        lesson = r["lesson"]
        lid = str(lesson.get("lesson_id"))
        fingerprints = {json.dumps([r["tier"], lesson.get("kind"), _version(lesson)])}
        if r["tier"] == dev_lessons.DIAGNOSTIC_TIER and r["scope"].get("signature"):
            fingerprints.add(json.dumps([r["tier"], lesson.get("kind"), r["scope"]["signature"],
                                         lesson.get("facts")], sort_keys=True, default=str))  # fmt: skip
        if lid in seen_ids:
            exact += 1
            continue
        if fingerprints & seen_near:
            near += 1
            continue
        seen_ids.add(lid)
        seen_near |= fingerprints
        unique.append(r)
    # contradictions: per (kind, mechanism or version) only the winner's stance, at most max_per_conflict_key
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in unique:
        mech = (
            r["scope"].get("signature")
            or r["scope"].get("mechanism")
            or f"version:{_version(r['lesson'])}"
        )
        groups.setdefault(json.dumps([r["lesson"].get("kind"), mech]), []).append(r)
    resolved: list[dict[str, Any]] = []
    contradictions: list[dict[str, Any]] = []
    capped = 0
    cap = int(POLICY["max_per_conflict_key"])
    for key in sorted(groups):
        group = sorted(groups[key], key=lambda r: (not r["self"], -(r["sequence"] or 0),
                                                   -float(r["components"]["confidence"]), -float(r["score"]),
                                                   str(r["lesson"].get("lesson_id"))))  # fmt: skip
        winner = _stance(group[0]["lesson"], group[0]["tier"])
        agree = [r for r in group if _stance(r["lesson"], r["tier"]) == winner]
        if len(agree) < len(group):
            contradictions.append({"key": json.loads(key), "kept": str(group[0]["lesson"].get("lesson_id")),
                                   "dropped": sorted(str(r["lesson"].get("lesson_id")) for r in group
                                                     if r not in agree)})  # fmt: skip
        capped += max(len(agree) - cap, 0)
        resolved += agree[:cap]
    resolved.sort(key=lambda r: (-float(r["score"]), str(r["lesson"].get("lesson_id"))))
    # budget, in score order (a lesson that does not fit is skipped; smaller ones may still fit)
    selected: list[dict[str, Any]] = []
    picked: list[dict[str, Any]] = []
    diagnostic = 0
    over: dict[str, int] = {}
    per_token = int(POLICY["bytes_per_token"])
    for r in resolved:
        reason = None
        if limits.get("min_score") is not None and float(r["score"]) < float(limits["min_score"]):
            reason = "below_min_score"
        elif limits.get("max_lessons") is not None and len(selected) >= int(limits["max_lessons"]):
            reason = "max_lessons"
        elif (limits.get("max_diagnostic") is not None and r["tier"] == dev_lessons.DIAGNOSTIC_TIER
              and diagnostic >= int(limits["max_diagnostic"])):  # fmt: skip
            reason = "max_diagnostic"
        elif limits.get("max_bytes") is not None and size([*selected, r["lesson"]]) > int(
            limits["max_bytes"]
        ):
            reason = "max_bytes"
        elif limits.get("max_tokens") is not None and math.ceil(
                size([*selected, r["lesson"]]) / per_token) > int(limits["max_tokens"]):  # fmt: skip
            reason = "max_tokens"
        if reason is not None:
            over[reason] = over.get(reason, 0) + 1
            continue
        selected.append(r["lesson"])
        picked.append(r)
        diagnostic += int(r["tier"] == dev_lessons.DIAGNOSTIC_TIER)
    total_bytes = size(selected)
    by_tier: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for r in picked:
        by_tier[r["tier"]] = by_tier.get(r["tier"], 0) + 1
        k = str(r["lesson"].get("kind"))
        by_kind[k] = by_kind.get(k, 0) + 1
    stats = {
        "format": FORMAT, "policy_sha256": POLICY_SHA256, "candidates": len(candidates), "eligible": len(rows),
        "excluded": dict(sorted(excluded.items())),
        "duplicates": {"exact": exact, "near": near},
        "contradictions": {"keys": len(contradictions),
                           "dropped": sum(len(c["dropped"]) for c in contradictions),
                           "capped": capped, "resolved": contradictions},
        "budget": {**limits, "used_bytes": total_bytes, "approx_tokens": math.ceil(total_bytes / per_token),
                   "skipped": dict(sorted(over.items()))},
        "selected": len(selected), "by_tier": dict(sorted(by_tier.items())), "by_kind": dict(sorted(by_kind.items())),
        "scores": [{"lesson_id": r["lesson"].get("lesson_id"), "tier": r["tier"], "kind": r["lesson"].get("kind"),
                    "score": r["score"], "components": r["components"], "scope_components": r["scope_components"]}
                   for r in picked],
    }  # fmt: skip
    return selected, stats

"""Mechanism memory ``techi-mechanism-memory/1`` (WS-D1, 2026-12-11): what the research loop has already tried.

Pure, deterministic and explainable functions over DEVELOPMENT observations of evaluated versions (one per version):

* identity: ``factory.candidates.mechanism_signature`` (signature / key / context, never re-derived here) plus the
  indicator set of the specification (``identity``);
* structural similarity: a weighted Jaccard over trigger tags, context tags, indicator set, exit style and sides
  (``similarity``; frozen weights ``SIMILARITY_WEIGHTS``);
* per-mechanism outcome aggregation across campaigns (``aggregate``): tries, campaigns, contexts, trade counts, best /
  median execution-adjusted gross, net and stress net, and failure reasons as NEUTRAL observation codes;
* repeated-mechanism detection (``repeated``);
* evidence-aware diversity guidance (``guidance``, ``candidate_guidance``) under a frozen, configurable exploration
  policy (``EXPLORATION``): a penalty / priority with every input it was computed from. NEVER a blacklist: the penalty
  is capped below 1 (``max_penalty`` < 1 is enforced), and tries in another dataset, timeframe, style or regime count
  only partially, so a mechanism can always be retried in a context it was not tried in.

Observations must be development data (``span_class`` "D"); anything else is excluded with a coded reason (fail
closed). Nothing here reads a gate, a verdict, a DSR, a benchmark percentile or validation data, stores anything or
changes a ranking, a gate or a qualification; ``generator_view`` is the firewall-checked projection a generator may see.
"""

from __future__ import annotations

import hashlib
import json
import statistics
from collections.abc import Mapping, Sequence
from typing import Any, Final

from maq_api.research import firewall

FORMAT: Final = "techi-mechanism-memory/1"
GUIDANCE_FORMAT: Final = "techi-mechanism-guidance/1"
SIMILARITY_WEIGHTS: Final = {
    "trigger": 0.4,
    "context": 0.2,
    "indicators": 0.2,
    "exit": 0.1,
    "sides": 0.1,
}
CONTEXT_KEYS: Final = ("dataset", "timeframe", "style", "regime")
EXPLORATION: Final[dict[str, Any]] = {
    "format": "techi-exploration-policy/1",
    # tries of one mechanism in the SAME context at which it counts as repeated
    "repeat_after": 3,
    # penalty per unsuccessful same-context try (net of successful ones)
    "penalty_per_try": 0.15,
    # an unsuccessful try in another context (dataset, timeframe, style or regime) counts this much
    "other_context_weight": 0.25,
    # the penalty never reaches 1: a mechanism is never blacklisted
    "max_penalty": 0.75,
    # a tried mechanism this similar (or more) to a candidate passes its penalty on, scaled by the similarity
    "similar_threshold": 0.8,
    "development_sample_trades": 100,
    "rule": "guidance only: a penalty lowers a mechanism's exploration priority, never below 1 - max_penalty; tries "
            "in another dataset, timeframe, style or regime count partially, so a mechanism can always be retried "
            "in a context it was not tried in; never a gate, a blacklist or a qualification",
}  # fmt: skip
EXPLORATION_SHA256: Final = hashlib.sha256(
    json.dumps(EXPLORATION, sort_keys=True).encode()
).hexdigest()
#: neutral failure observations derived from the outcome facts (the caller may add diagnostic lesson kinds)
FAILURE_CODES: Final = ("non_positive_execution_adjusted_gross", "non_positive_net", "non_positive_stress_net",
                        "net_not_above_random_median", "trades_below_development_sample")  # fmt: skip
_NUMERIC_POLICY: Final = ("repeat_after", "penalty_per_try", "other_context_weight", "max_penalty",
                          "similar_threshold", "development_sample_trades")  # fmt: skip


class MechanismMemoryError(ValueError):
    """A refused input (``code``: ``exploration_policy_invalid``)."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def policy(overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The exploration policy: ``EXPLORATION`` with validated numeric ``overrides`` (unknown key, non-number,
    negative value, a weight above 1 or ``max_penalty`` >= 1 refuse: a configuration can never blacklist)."""
    out = dict(EXPLORATION)
    for key, value in (overrides or {}).items():
        if key not in _NUMERIC_POLICY:
            raise MechanismMemoryError("exploration_policy_invalid", f"unknown key {key}")
        if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
            raise MechanismMemoryError(
                "exploration_policy_invalid", f"{key} must be a non-negative number"
            )
        out[key] = value
    if not 0 <= float(out["max_penalty"]) < 1:
        raise MechanismMemoryError(
            "exploration_policy_invalid", "max_penalty must be below 1 (never a blacklist)"
        )
    if float(out["other_context_weight"]) > 1 or float(out["similar_threshold"]) > 1:
        raise MechanismMemoryError(
            "exploration_policy_invalid", "weights and thresholds are shares (<= 1)"
        )
    if int(out["repeat_after"]) < 1:
        raise MechanismMemoryError("exploration_policy_invalid", "repeat_after must be at least 1")
    return out


def identity(spec: Mapping[str, Any], classifier: int = 1) -> dict[str, Any]:
    """The deterministic identity of a specification: ``candidates.mechanism_signature`` (signature, key, core
    trigger tags, context tags, exit style, sides, variant) and its indicator set."""
    from maq_api.factory import candidates

    m = candidates.mechanism_signature(spec, classifier)
    return {"signature": m["signature"], "key": m["key"], "core": list(m["core"]), "context": list(m["context"]),
            "exit": m["exit"], "sides": m["sides"], "variant_signature": m["variant_signature"],
            "variant_key": m["variant_key"], "indicators": sorted(str(k) for k in spec.get("indicators") or {})}  # fmt: skip


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    return round(len(a & b) / len(a | b), 6)


def _as_set(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        return {value}
    return {str(x) for x in value}


def similarity(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    """Structural similarity of two identities (``identity`` or an aggregated mechanism): the Jaccard index of each
    component (trigger = core tags, context tags, indicators, exit style, sides; two empty sets are identical) and
    their ``SIMILARITY_WEIGHTS`` weighted mean."""
    parts = {"trigger": _jaccard(_as_set(a.get("core")), _as_set(b.get("core"))),
             "context": _jaccard(_as_set(a.get("context")), _as_set(b.get("context"))),
             "indicators": _jaccard(_as_set(a.get("indicators")), _as_set(b.get("indicators"))),
             "exit": _jaccard(_as_set(a.get("exit")), _as_set(b.get("exit"))),
             "sides": _jaccard(_as_set(a.get("sides")), _as_set(b.get("sides")))}  # fmt: skip
    score = round(sum(SIMILARITY_WEIGHTS[k] * v for k, v in parts.items()), 6)
    return {"score": score, "components": parts, "weights": dict(SIMILARITY_WEIGHTS)}


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _median(values: Sequence[float]) -> float | None:
    return round(float(statistics.median(values)), 6) if values else None


def _stats(values: Sequence[float]) -> dict[str, float | None]:
    return {"best": round(max(values), 6) if values else None, "median": _median(values),
            "worst": round(min(values), 6) if values else None}  # fmt: skip


def _codes(item: Mapping[str, Any], sample: int) -> list[str]:
    gross, net, stress = (
        _num(item.get("gross")),
        _num(item.get("net")),
        _num(item.get("stress_net")),
    )
    median, trades = _num(item.get("random_median_net")), item.get("trades")
    found = []
    if gross is not None and gross <= 0:
        found.append("non_positive_execution_adjusted_gross")
    if net is not None and net <= 0:
        found.append("non_positive_net")
    if stress is not None and stress <= 0:
        found.append("non_positive_stress_net")
    if net is not None and median is not None and net <= median:
        found.append("net_not_above_random_median")
    if trades is not None and int(trades) < sample:
        found.append("trades_below_development_sample")
    found += [str(x) for x in item.get("observations") or []]
    return sorted(set(found))


def _successful(item: Mapping[str, Any]) -> bool:
    """A try with positive net (and, when known, a positive stress net and a net above the random median)."""
    net, stress, median = (
        _num(item.get("net")),
        _num(item.get("stress_net")),
        _num(item.get("random_median_net")),
    )
    return bool(
        net is not None
        and net > 0
        and (stress is None or stress > 0)
        and (median is None or net > median)
    )


def normalize(observations: Sequence[Mapping[str, Any]], *, overrides: Mapping[str, Any] | None = None
              ) -> tuple[list[dict[str, Any]], dict[str, int]]:  # fmt: skip
    """The usable tries (one per version; a version seen in several campaigns, e.g. a continuation reusing its
    evidence, is ONE try listing every campaign) and the excluded inputs by coded reason."""
    p = policy(overrides)
    excluded: dict[str, int] = {}
    tries: dict[str, dict[str, Any]] = {}
    ordered = sorted(
        observations, key=lambda o: (str(o.get("campaign") or ""), str(o.get("version") or ""))
    )
    for o in ordered:
        reason = None
        if o.get("span_class") != "D" or o.get("generator_visible") is False:
            reason = "not_development"
        elif not o.get("version"):
            reason = "no_version"
        ident = None
        if reason is None:
            if isinstance(o.get("identity"), Mapping):
                ident = dict(o["identity"])
            elif isinstance(o.get("spec"), Mapping):
                ident = identity(o["spec"])
            if not ident or not ident.get("signature"):
                reason = "no_mechanism"
        if reason is not None:
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        assert ident is not None
        version = str(o["version"])
        if version in tries:
            if o.get("campaign") and o["campaign"] not in tries[version]["campaigns"]:
                tries[version]["campaigns"].append(str(o["campaign"]))
            continue
        tries[version] = {
            "version": version, "campaigns": [str(o["campaign"])] if o.get("campaign") else [], "identity": ident,
            "context": {k: o.get(k) for k in CONTEXT_KEYS if o.get(k) is not None},
            "trades": None if o.get("trades") is None else int(o["trades"]),
            **{k: _num(o.get(k)) for k in ("gross", "net", "stress_net", "random_median_net")},
            "codes": _codes(o, int(p["development_sample_trades"])), "successful": _successful(o),
        }  # fmt: skip
    return [tries[v] for v in sorted(tries)], dict(sorted(excluded.items()))


def aggregate(tries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Per mechanism signature (``normalize`` output): tries, versions, campaigns, variants, sides, contexts, trade
    counts, best / median / worst gross, net and stress net, positive counts and the neutral failure observations."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for t in tries:
        groups.setdefault(str(t["identity"]["signature"]), []).append(t)
    out = []
    for sig, items in sorted(groups.items()):
        first = items[0]["identity"]
        campaigns = sorted({c for t in items for c in t["campaigns"]})
        codes: dict[str, int] = {}
        for t in items:
            for c in t["codes"]:
                codes[c] = codes.get(c, 0) + 1
        sides: dict[str, int] = {}
        for t in items:
            s = str(t["identity"].get("sides"))
            sides[s] = sides.get(s, 0) + 1

        def vals(key: str, rows: Sequence[Mapping[str, Any]] = items) -> list[float]:
            return [float(t[key]) for t in rows if t.get(key) is not None]

        out.append({
            "signature": sig, "key": first.get("key"), "core": sorted(_as_set(first.get("core"))),
            "exit": first.get("exit"),
            "context": sorted({c for t in items for c in _as_set(t["identity"].get("context"))}),
            "indicators": sorted({c for t in items for c in _as_set(t["identity"].get("indicators"))}),
            "sides": sorted(sides), "sides_count": dict(sorted(sides.items())),
            "tries": len(items), "versions": [str(t["version"]) for t in items], "campaigns": campaigns,
            "distinct_campaigns": len(campaigns),
            "variants": len({str(t["identity"].get("variant_signature")) for t in items}),
            "contexts": {k: sorted({str(t["context"][k]) for t in items if k in t["context"]}) for k in CONTEXT_KEYS},
            "trades": {"min": min(vals("trades")) if vals("trades") else None, "median": _median(vals("trades")),
                       "max": max(vals("trades")) if vals("trades") else None},
            "gross": _stats(vals("gross")), "net": _stats(vals("net")), "stress_net": _stats(vals("stress_net")),
            "positive_gross": sum(1 for t in items if (t.get("gross") or 0) > 0),
            "positive_net": sum(1 for t in items if (t.get("net") or 0) > 0),
            "successful": sum(1 for t in items if t["successful"]),
            "failure_observations": dict(sorted(codes.items())),
        })  # fmt: skip
    return out


def repeated(mechanisms: Sequence[Mapping[str, Any]], *, overrides: Mapping[str, Any] | None = None
             ) -> list[dict[str, Any]]:  # fmt: skip
    """The mechanisms tried at least ``repeat_after`` times (any context), most tried first."""
    p = policy(overrides)
    rows = [{"signature": m["signature"], "key": m["key"], "tries": m["tries"], "campaigns": m["campaigns"],
             "distinct_campaigns": m["distinct_campaigns"], "successful": m["successful"],
             "repeat_after": int(p["repeat_after"])}
            for m in mechanisms if int(m["tries"]) >= int(p["repeat_after"])]  # fmt: skip
    return sorted(rows, key=lambda r: (-int(r["tries"]), str(r["key"]), str(r["signature"])))


def _same_context(ctx: Mapping[str, Any], query: Mapping[str, Any]) -> bool:
    """A try is in the query's context when every context key both name has the same value."""
    return all(
        str(ctx[k]) == str(query[k]) for k in CONTEXT_KEYS if k in ctx and query.get(k) is not None
    )


def _penalty(
    items: Sequence[Mapping[str, Any]], query: Mapping[str, Any], p: Mapping[str, Any]
) -> dict[str, Any]:
    same = [t for t in items if _same_context(t["context"], query)]
    other = [t for t in items if not _same_context(t["context"], query)]
    w = float(p["other_context_weight"])
    failed = sum(1 for t in same if not t["successful"]) + w * sum(
        1 for t in other if not t["successful"]
    )
    succeeded = sum(1 for t in same if t["successful"]) + w * sum(
        1 for t in other if t["successful"]
    )
    effective = round(max(failed - succeeded, 0.0), 6)
    penalty = round(min(float(p["max_penalty"]), float(p["penalty_per_try"]) * effective), 6)
    untried = sorted(k for k in CONTEXT_KEYS
                     if query.get(k) is not None and all(str(t["context"].get(k)) != str(query[k]) for t in items))  # fmt: skip
    return {"penalty": penalty, "priority": round(1 - penalty, 6),
            "repeated": len(same) >= int(p["repeat_after"]),
            "inputs": {"tries_same_context": len(same), "tries_other_context": len(other),
                       "unsuccessful_same_context": sum(1 for t in same if not t["successful"]),
                       "unsuccessful_other_context": sum(1 for t in other if not t["successful"]),
                       "successful_same_context": sum(1 for t in same if t["successful"]),
                       "successful_other_context": sum(1 for t in other if t["successful"]),
                       "effective_unsuccessful_tries": effective, "penalty_per_try": p["penalty_per_try"],
                       "other_context_weight": w, "max_penalty": p["max_penalty"]},
            "untried_contexts": untried}  # fmt: skip


def guidance(tries: Sequence[Mapping[str, Any]], query: Mapping[str, Any] | None = None, *,
             overrides: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:  # fmt: skip
    """Per tried mechanism: its exploration penalty / priority in the ``query`` context (dataset, timeframe, style,
    regime; absent keys match everything), whether it is repeated there, the contexts it was never tried in (a
    retry there is unpenalized by same-context tries) and every input of the score. Highest priority first."""
    p = policy(overrides)
    q = dict(query or {})
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for t in tries:
        groups.setdefault(str(t["identity"]["signature"]), []).append(t)
    rows = []
    for sig, items in sorted(groups.items()):
        found = _penalty(items, q, p)
        status = (
            "repeated" if found["repeated"] else "deprioritized" if found["penalty"] > 0 else "open"
        )
        rows.append({"signature": sig, "key": items[0]["identity"].get("key"), "status": status,
                     "retry_allowed": True, **found})  # fmt: skip
    return sorted(rows, key=lambda r: (-float(r["priority"]), str(r["key"]), str(r["signature"])))


def build(observations: Sequence[Mapping[str, Any]], query: Mapping[str, Any] | None = None, *,
          overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """``techi-mechanism-memory/1``: the aggregated mechanisms, the repeated ones and the diversity guidance of the
    ``query`` context, with the policy (and its sha256) and the excluded inputs. ``memory_id`` = sha256 of the rest.

    ``observations``: one per evaluated version: ``version``, ``campaign``, ``span_class`` ("D" required),
    ``spec`` (or a precomputed ``identity``), context keys (``dataset``, ``timeframe``, ``style``, ``regime``), and
    outcome facts ``trades``, ``gross`` (execution-adjusted), ``net``, ``stress_net``, ``random_median_net``,
    optional ``observations`` (neutral codes, e.g. diagnostic lesson kinds)."""
    p = policy(overrides)
    tries, excluded = normalize(observations, overrides=overrides)
    mechanisms = aggregate(tries)
    q = dict(query or {})
    body: dict[str, Any] = {
        "format": FORMAT, "policy": p, "policy_sha256": _sha(p),
        "query": {k: q[k] for k in CONTEXT_KEYS if q.get(k) is not None},
        "tries": len(tries), "excluded": excluded, "mechanisms": mechanisms,
        "repeated": repeated(mechanisms, overrides=overrides),
        "guidance": guidance(tries, q, overrides=overrides),
        "similarity_weights": dict(SIMILARITY_WEIGHTS),
    }  # fmt: skip
    body["memory_id"] = _sha(body)
    return body


def candidate_guidance(memory: Mapping[str, Any], candidate: Mapping[str, Any], *,
                       overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """``techi-mechanism-guidance/1`` for ONE candidate identity (``identity(spec)``): the most similar tried
    mechanisms (similarity >= ``similar_threshold``) and the penalty passed on (the mechanism's penalty scaled by
    the similarity; the whole penalty for the same signature, whose variants are the same mechanism; the maximum
    over them). An untried, dissimilar candidate has penalty 0 and priority 1."""
    p = policy(overrides)
    by_sig = {str(g["signature"]): g for g in memory.get("guidance") or []}
    near = []
    for m in memory.get("mechanisms") or []:
        sim = similarity(candidate, m)
        factor = 1.0 if m["signature"] == candidate.get("signature") else float(sim["score"])
        if sim["score"] >= float(p["similar_threshold"]) or m["signature"] == candidate.get(
            "signature"
        ):
            g = by_sig.get(str(m["signature"])) or {"penalty": 0.0}
            near.append({"signature": m["signature"], "key": m["key"], "similarity": sim,
                         "mechanism_penalty": g["penalty"],
                         # the same signature is the same mechanism (its variants included): the whole penalty
                "passed_penalty": round(float(g["penalty"]) * factor, 6),
                         "untried_contexts": g.get("untried_contexts", [])})  # fmt: skip
    near.sort(key=lambda x: (-float(x["passed_penalty"]), str(x["key"]), str(x["signature"])))
    penalty = round(max((float(x["passed_penalty"]) for x in near), default=0.0), 6)
    return {"format": GUIDANCE_FORMAT, "signature": candidate.get("signature"), "key": candidate.get("key"),
            "penalty": penalty, "priority": round(1 - penalty, 6), "retry_allowed": True,
            "similar_threshold": p["similar_threshold"], "nearest": near[:5],
            "memory_id": memory.get("memory_id")}  # fmt: skip


GENERATOR_MECHANISM_FIELDS: Final = ("key", "core", "exit", "context", "sides", "tries", "distinct_campaigns",
                                     "variants", "contexts", "trades", "gross", "net", "stress_net", "positive_gross",
                                     "positive_net", "successful", "failure_observations")  # fmt: skip


def generator_view(memory: Mapping[str, Any], *, max_mechanisms: int = 20) -> dict[str, Any]:
    """The generator-facing projection (firewall-checked: development facts only, no gate, verdict, DSR, percentile
    or validation key): per mechanism its key, structure, tries, contexts, outcome statistics and neutral failure
    observations, and the guidance (penalty, priority, untried contexts, inputs). Repeated / most-tried first."""
    order = {str(g["signature"]): g for g in memory.get("guidance") or []}
    mechanisms = sorted(memory.get("mechanisms") or [],
                        key=lambda m: (-int(m["tries"]), str(m["key"]), str(m["signature"])))[:max_mechanisms]  # fmt: skip
    view = {
        "format": FORMAT, "policy_sha256": memory.get("policy_sha256"), "memory_id": memory.get("memory_id"),
        "rule": EXPLORATION["rule"],
        "mechanisms": [{**{k: m[k] for k in GENERATOR_MECHANISM_FIELDS},
                        "guidance": {k: order[str(m["signature"])][k]
                                     for k in ("status", "penalty", "priority", "retry_allowed", "untried_contexts",
                                               "inputs")}}
                       for m in mechanisms],
    }  # fmt: skip
    firewall.check(view, "generator")
    return view

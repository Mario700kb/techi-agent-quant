"""SF2-09: NSGA-II population selection (plan §7 "Selection").

Pure, deterministic, standard library only. Every objective is maximised (see
:mod:`maq_api.evolution.fitness`). A *member* is a dict with at least:

* ``id`` (str, unique in one call): the only tie-breaker, never random or dict order;
* ``feasible`` (bool; absent = False, the conservative reading);
* the objective values, either under ``member["objectives"]`` (the shape :func:`fitness.objectives` returns) or as
  top-level keys;
* optionally the niche key (default ``"niche"`` = ``mechanism_signature(spec)["key"]``).

A missing, non-numeric or non-finite objective counts as :data:`fitness.WORST`. Results never depend on the input
order: members are put in ``id`` order before any index-based step.

Ranking is exploratory search on the search partition only: no result here is a gate, a verdict or evidence.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Mapping, Sequence
from random import Random
from typing import Any, Final

from maq_api.evolution.fitness import OBJECTIVE_KEYS, WORST

#: Absolute maximum number of finalists per campaign handed to formal evaluation (plan §1 / §6.2).
MAX_FINALISTS: Final = 10
#: Default share of the population one mechanism niche may hold (plan §7: 25 %).
NICHE_CAP: Final = 0.25

_HISTORY_KEYS: Final = ("best_stress_net", "best_expectancy_r", "front_size")


def _value(point: Mapping[str, Any], key: str) -> float:
    nested = point.get("objectives")
    source = nested if isinstance(nested, Mapping) else point
    raw = source.get(key)
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return WORST
    number = float(raw)
    return number if math.isfinite(number) else WORST


def _vector(point: Mapping[str, Any], keys: Sequence[str]) -> tuple[float, ...]:
    return tuple(_value(point, key) for key in keys)


def dominates(a: Sequence[float], b: Sequence[float]) -> bool:
    """``a`` is at least as good as ``b`` everywhere and strictly better somewhere (maximisation)."""
    return all(x >= y for x, y in zip(a, b, strict=True)) and any(
        x > y for x, y in zip(a, b, strict=True)
    )


def non_dominated_sort(points: Sequence[Mapping[str, Any]],
                       keys: Sequence[str] = OBJECTIVE_KEYS) -> list[list[int]]:  # fmt: skip
    """Fronts of point indices (front 0 = non-dominated), each front in ascending index order (Deb et al. fast
    non-dominated sort, O(M N^2)). Equal points share a front."""
    vectors = [_vector(p, keys) for p in points]
    n = len(vectors)
    dominated_by: list[list[int]] = [[] for _ in range(n)]  # i dominates these
    counts = [0] * n  # how many dominate i
    for i in range(n):
        for j in range(i + 1, n):
            if dominates(vectors[i], vectors[j]):
                dominated_by[i].append(j)
                counts[j] += 1
            elif dominates(vectors[j], vectors[i]):
                dominated_by[j].append(i)
                counts[i] += 1
    fronts: list[list[int]] = []
    current = [i for i in range(n) if counts[i] == 0]
    while current:
        fronts.append(sorted(current))
        following: list[int] = []
        for i in current:
            for j in dominated_by[i]:
                counts[j] -= 1
                if counts[j] == 0:
                    following.append(j)
        current = following
    return fronts


def crowding_distance(points: Sequence[Mapping[str, Any]], front: Sequence[int],
                      keys: Sequence[str] = OBJECTIVE_KEYS) -> dict[int, float]:  # fmt: skip
    """NSGA-II crowding distance of the members of one front: the boundary members of every objective get
    ``math.inf``; interior members sum the normalised gap of their neighbours. Ties in an objective are ordered by
    index, so the result is deterministic for a given index order."""
    distance = dict.fromkeys(front, 0.0)
    if len(front) <= 2:
        return dict.fromkeys(front, math.inf)
    for key in keys:
        ordered = sorted(front, key=lambda i: (_value(points[i], key), i))
        low, high = _value(points[ordered[0]], key), _value(points[ordered[-1]], key)
        distance[ordered[0]] = distance[ordered[-1]] = math.inf
        span = high - low
        if span <= 0.0:
            continue
        for pos in range(1, len(ordered) - 1):
            i = ordered[pos]
            if distance[i] != math.inf:
                gap = _value(points[ordered[pos + 1]], key) - _value(points[ordered[pos - 1]], key)
                distance[i] += gap / span
    return distance


def _member_id(member: Mapping[str, Any]) -> str:
    ident = member.get("id")
    if not isinstance(ident, str) or not ident:
        raise ValueError("every member needs a non-empty string id")
    return ident


def _canonical(members: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    ordered = sorted(members, key=_member_id)
    for a, b in itertools.pairwise(ordered):
        if a["id"] == b["id"]:
            raise ValueError(f"duplicate member id {a['id']!r}")
    return ordered


def _order(member: Mapping[str, Any]) -> tuple[int, float, str]:
    return int(member["front"]), -float(member["crowding"]), str(member["id"])


def rank(
    members: Sequence[Mapping[str, Any]], keys: Sequence[str] = OBJECTIVE_KEYS
) -> list[dict[str, Any]]:
    """Copies of the members with ``front`` (0 = best) and ``crowding``, sorted by (front, larger crowding, id).

    Feasible and infeasible members are sorted separately; every infeasible front number comes after the last
    feasible front, so an infeasible member never outranks a feasible one. The input is not modified."""
    canonical = _canonical(members)
    out: list[dict[str, Any]] = []
    offset = 0
    for group in ([m for m in canonical if m.get("feasible") is True],
                  [m for m in canonical if m.get("feasible") is not True]):  # fmt: skip
        fronts = non_dominated_sort(group, keys)
        for number, front in enumerate(fronts):
            crowd = crowding_distance(group, front, keys)
            for i in front:
                out.append({**group[i], "front": offset + number, "crowding": crowd[i]})
        offset += len(fronts)
    out.sort(key=_order)
    return out


def _niche(member: Mapping[str, Any], niche_key: str) -> str:
    value = member.get(niche_key)
    # A member without a niche is its own niche (never pooled with other unknown members).
    return str(value) if isinstance(value, str) and value else f"id:{member['id']}"


def _capped(
    ranked: Sequence[dict[str, Any]], size: int, niche_key: str, niche_cap: float
) -> list[dict[str, Any]]:
    cap = max(1, math.ceil(niche_cap * size))
    chosen: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    # Feasibility outranks diversity: the niche cap never lets an infeasible member displace a feasible one.
    for tier in ([m for m in ranked if m.get("feasible") is True],
                 [m for m in ranked if m.get("feasible") is not True]):  # fmt: skip
        deferred: list[dict[str, Any]] = []
        for member in tier:
            if len(chosen) >= size:
                return chosen
            niche = _niche(member, niche_key)
            if counts.get(niche, 0) < cap:
                counts[niche] = counts.get(niche, 0) + 1
                chosen.append(member)
            else:
                deferred.append(member)
        # Not enough members of other niches in this tier: fill with the best capped ones, in rank order.
        for member in deferred:
            if len(chosen) >= size:
                return chosen
            chosen.append(member)
    return chosen


def _check_cap(niche_cap: float) -> None:
    if not 0.0 < niche_cap <= 1.0:
        raise ValueError("niche_cap must be in (0, 1]")


def select_survivors(members: Sequence[Mapping[str, Any]], size: int, *, niche_key: str = "niche",
                     niche_cap: float = NICHE_CAP,
                     keys: Sequence[str] = OBJECTIVE_KEYS) -> list[dict[str, Any]]:  # fmt: skip
    """Elitist NSGA-II truncation to ``size`` members (fronts in order; the last admitted front by larger crowding,
    then id) honouring a niche cap: one niche holds at most ``ceil(niche_cap * size)`` survivors unless not enough
    members of other niches exist (then the best capped members fill the rest in rank order). Survivors are returned
    in rank order (with ``front`` and ``crowding``)."""
    _check_cap(niche_cap)
    if size <= 0:
        return []
    return _capped(rank(members, keys), size, niche_key, niche_cap)


def tournament(rng: Random, ranked: Sequence[Mapping[str, Any]], k: int = 3) -> dict[str, Any]:
    """Tournament of ``k`` members drawn with replacement from ``ranked`` (output of :func:`rank`) by ``rng`` (a
    seeded :class:`random.Random`): the lower front wins, then the larger crowding, then the smaller id."""
    if not ranked:
        raise ValueError("tournament needs at least one ranked member")
    if k < 1:
        raise ValueError("k must be >= 1")
    picks: list[Mapping[str, Any]] = [ranked[rng.randrange(len(ranked))] for _ in range(k)]
    best = min(picks, key=_order)
    return dict(best)


def finalists(members: Sequence[Mapping[str, Any]], limit: int = MAX_FINALISTS, *, niche_key: str = "niche",
              niche_cap: float = NICHE_CAP, keys: Sequence[str] = OBJECTIVE_KEYS) -> list[dict[str, Any]]:  # fmt: skip
    """At most ``limit`` (hard maximum :data:`MAX_FINALISTS`) FEASIBLE members, best front first, niche diverse
    (same cap rule as :func:`select_survivors`). A larger ``limit`` is refused with ``ValueError``; infeasible members
    are never finalists."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit > MAX_FINALISTS:
        raise ValueError(f"limit must be an int <= {MAX_FINALISTS}")
    _check_cap(niche_cap)
    if limit <= 0:
        return []
    feasible = [m for m in members if m.get("feasible") is True]
    return _capped(rank(feasible, keys), limit, niche_key, niche_cap)


def generation_summary(ranked: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The first-front hypervolume proxy of one generation (an entry of the :func:`stagnated` history): best stress
    net and best expectancy over the feasible first front, and that front's size (0 without a feasible member)."""
    front = [m for m in ranked if m.get("feasible") is True and m.get("front") == 0]
    return {
        "best_stress_net": max((_value(m, "stress_net") for m in front), default=WORST),
        "best_expectancy_r": max((_value(m, "expectancy_r") for m in front), default=WORST),
        "front_size": len(front),
    }


def stagnated(
    history: Sequence[Mapping[str, Any]], patience: int, *, tolerance: float = 1e-12
) -> bool:
    """True when none of the last ``patience`` generations improved the first-front proxy, i.e. no entry raised the
    best-so-far ``best_stress_net``, ``best_expectancy_r`` or ``front_size`` by more than ``tolerance``. Fewer than
    ``patience + 1`` generations are never stagnation. Missing values count as :data:`fitness.WORST`."""
    if isinstance(patience, bool) or not isinstance(patience, int) or patience < 1:
        raise ValueError("patience must be an int >= 1")
    if len(history) <= patience:
        return False
    best = [_value(history[0], key) for key in _HISTORY_KEYS]
    last_improvement = 0
    for index in range(1, len(history)):
        values = [_value(history[index], key) for key in _HISTORY_KEYS]
        if any(v > b + tolerance for v, b in zip(values, best, strict=True)):
            last_improvement = index
        best = [max(v, b) for v, b in zip(values, best, strict=True)]
    return len(history) - 1 - last_improvement >= patience

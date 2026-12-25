"""SF2-10: the research director of a Strategy Factory 2.0 evolution (optional, bounded).

Every ``every`` generations (``generation.evolution.director``) the director analyses the AGGREGATED screening
results of the population on the SEARCH partition only (``evolution_members`` objectives of the campaign): per
mechanism family its members, feasible members and best screening objectives, the niche concentration and the
first-front history. It diagnoses stagnation and insufficient mechanism diversity and names at most
``MAX_DIRECTIONS`` under-explored families of the campaign's own grammar (the authorized search space) as the
directions of the next generations:

* deterministic guidance (local and hybrid evolution, never an AI call): immigrants and random members are drawn
  from the directed families with a bounded preference (``FAMILY_BOOST``); every family stays possible;
* an optional AI round (hybrid evolution with techi-generator/8 or /9 only; ``ai_rounds`` > 0): a ``direct`` request in the
  campaign's AI queue, answered by the api through the EXISTING paid pipeline (campaign budget, reservation, one
  call, no retry beyond the existing truncation recovery) with the firewall-checked ``evolution_direction`` block;
  its accepted candidates seed the next generation (screened like any member, counted in the trial ledger) and are
  never registered or evaluated formally by themselves.

The director never reads the selection partition, the frozen finalists, a selection look, a robustness, validation
or hold-out datum, a gate, a DSR or a verdict, and it changes no qualification rule: it runs only while the
evolution is screening (before any finalist exists), and its block passes the generator firewall."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

DIRECTION_FORMAT: Final = "techi-sf2-direction/1"
DEFAULTS: Final[dict[str, int]] = {"every": 2, "ai_rounds": 0, "candidates": 6}
BOUNDS: Final[dict[str, tuple[int, int]]] = {
    "every": (1, 10),
    "ai_rounds": (0, 4),
    "candidates": (1, 10),
}
#: at most this many directed families per round
MAX_DIRECTIONS: Final = 3
#: the relative sampling weight of a directed family (others 1): a preference, never an exclusion
FAMILY_BOOST: Final = 2.0
#: generations without a first-front improvement that the director calls stagnation
STAGNATION_GENERATIONS: Final = 2
#: a family holding more than this share of the last generation's screened members dominates it
DOMINANT_SHARE: Final = 0.5
MAX_NICHES: Final = 12
GENERATOR: Final = "techi-generator/8"
GENERATORS: Final = (GENERATOR, "techi-generator/9")


class DirectorRefused(ValueError):
    """A director configuration problem (fail closed)."""


def validate(raw: Any, mode: str, generator: str | None) -> dict[str, int] | None:
    """The normalized director settings (None: no director). AI rounds need hybrid evolution and techi-generator/8;
    local algorithmic research never asks an AI."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise DirectorRefused("generation.evolution.director: an object")
    unknown = set(raw) - set(DEFAULTS)
    if unknown:
        raise DirectorRefused(f"generation.evolution.director: unknown field {sorted(unknown)[0]}")
    out = {**DEFAULTS, **raw}
    for key, (lo, hi) in BOUNDS.items():
        value = out[key]
        if isinstance(value, bool) or not isinstance(value, int | float) or not float(value).is_integer() \
                or not lo <= value <= hi:  # fmt: skip
            raise DirectorRefused(f"generation.evolution.director.{key}: an integer {lo}..{hi}")
        out[key] = int(value)
    if out["ai_rounds"] and mode != "hybrid_evolution":
        raise DirectorRefused("generation.evolution.director.ai_rounds: only hybrid evolution may ask an AI "
                              "(local algorithmic research makes no AI call)")  # fmt: skip
    if out["ai_rounds"] and generator not in (None, *GENERATORS):
        raise DirectorRefused(
            f"generation.evolution.director.ai_rounds: needs generation.generator {' or '.join(GENERATORS)}"
        )
    return out


def due(generation: int, config: Mapping[str, Any]) -> bool:
    """A round is due after every ``every``-th closed generation (``generation`` = the next generation number)."""
    return generation > 0 and generation % int(config["every"]) == 0


def _num(value: Any) -> float | None:
    """A finite metric (the fitness clamp of a missing value, |x| >= 1e17, is no metric)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    v = float(value)
    return v if math.isfinite(v) and abs(v) < 1e17 else None


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def analyse(members: Sequence[Mapping[str, Any]], history: Sequence[Mapping[str, Any]], families: Sequence[str],
            last_generation: int, history_keys: Sequence[str] | None = None) -> dict[str, Any]:  # fmt: skip
    """The deterministic diagnosis of the population. ``members``: screened members of the SEARCH partition
    (``family``, ``niche``, ``generation``, ``feasible``, ``objectives``); ``families``: the grammar's families."""
    per: dict[str, dict[str, Any]] = {f: {"members": 0, "feasible": 0, "best_stress_net": None,
                                          "best_expectancy_r": None, "best_trades": None} for f in families}  # fmt: skip
    niches: dict[str, int] = {}
    last: dict[str, int] = {}
    for m in members:
        fam = str(m.get("family") or "unknown")
        entry = per.setdefault(fam, {"members": 0, "feasible": 0, "best_stress_net": None, "best_expectancy_r": None,
                                     "best_trades": None})  # fmt: skip
        entry["members"] += 1
        niches[str(m.get("niche"))] = niches.get(str(m.get("niche")), 0) + 1
        if int(m.get("generation") or 0) == last_generation:
            last[fam] = last.get(fam, 0) + 1
        if not m.get("feasible"):
            continue
        entry["feasible"] += 1
        obj = m.get("objectives") or {}
        for key, name in (("best_stress_net", "stress_net"), ("best_expectancy_r", "expectancy_r")):
            v = _num(obj.get(name))
            if v is not None and (entry[key] is None or v > entry[key]):
                entry[key] = v
        trades = _num((m.get("diagnostics") or {}).get("trades"))
        if trades is not None and (entry["best_trades"] is None or trades > entry["best_trades"]):
            entry["best_trades"] = trades
    from maq_api.evolution import selection as sel

    # SF2.1: a fitness /2 campaign's history carries its own stagnation keys (best edge, best expectancy)
    stagnant = len(history) > STAGNATION_GENERATIONS and sel.stagnated(
        history, STAGNATION_GENERATIONS, keys=tuple(history_keys or sel.HISTORY_KEYS)
    )
    total_last = sum(last.values())
    dominant = max(last.items(), key=lambda kv: (kv[1], kv[0]))[0] if last else None
    share = (last[dominant] / total_last) if dominant and total_last else 0.0
    explored = [f for f in families if per[f]["members"] > 0]
    low_diversity = bool(families) and (
        share > DOMINANT_SHARE or len(explored) < math.ceil(len(families) / 2)
    )
    directions: list[dict[str, Any]] = []
    if stagnant or low_diversity:
        order = sorted(families, key=lambda f: (per[f]["members"], -per[f]["feasible"], f))
        for f in order:
            if f == dominant and len(families) > 1:
                continue
            reason = "untried" if per[f]["members"] == 0 else "under_explored"
            directions.append({"family": f, "reason": reason, "members": per[f]["members"]})
            if len(directions) >= MAX_DIRECTIONS:
                break
    return {
        "format": DIRECTION_FORMAT, "partition": "search", "generation": last_generation,
        "population": {"members": len(members), "feasible": sum(1 for m in members if m.get("feasible")),
                       "niches": len(niches)},
        "diagnosis": {"stagnation": stagnant, "low_diversity": low_diversity, "dominant_family": dominant,
                      "dominant_share": round(share, 4)},
        "families": {f: {**v, **{k: _round(v[k]) for k in ("best_stress_net", "best_expectancy_r", "best_trades")}}
                     for f, v in sorted(per.items())},
        "niches": [{"mechanism": n, "members": c}
                   for n, c in sorted(niches.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_NICHES]],
        "directions": directions,
    }  # fmt: skip


def family_weights(
    directions: Sequence[Mapping[str, Any]], families: Sequence[str]
) -> dict[str, float]:
    """The bounded sampling preference of the directed families (``FAMILY_BOOST``; every other family 1)."""
    directed = {str(d["family"]) for d in directions}
    return {f: (FAMILY_BOOST if f in directed else 1.0) for f in families}


def block(analysis: Mapping[str, Any], candidates: int) -> dict[str, Any]:
    """The generator-facing ``evolution_direction`` block (checked by the caller with the generator firewall)."""
    return {
        **{k: analysis[k] for k in ("format", "partition", "generation", "population", "diagnosis", "families",
                                    "niches", "directions")},
        "request": {"candidates": int(candidates),
                    "families": [str(d["family"]) for d in analysis["directions"]],
                    "rule": "screening statistics of the search partition only (aggregated, never evidence, never a "
                            "result); propose structurally different candidates of the directed families inside "
                            "the allowed values and bounds; every other family stays allowed"},
    }  # fmt: skip


def sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()

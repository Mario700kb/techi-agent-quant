"""SF2-06 / SF2-08: the evolution controller of a research campaign (runs in the worker's campaign tick).

A campaign with ``generation.research_mode`` ``local`` or ``hybrid_evolution`` searches with a seeded population on
the SEARCH partition (2024 of the development span, OD-SF2-03) by batched screening jobs (``research.jobs``
``ScreenJob``): grammar sampling (``evolution.grammar``), structural mutation and crossover
(``evolution.operators``), multi-objective NSGA-II selection with niche caps (``evolution.selection`` /
``evolution.fitness``) and a conservative trial ledger (``evolution.accounting``). When it stops it FREEZES at most
ten finalists (recorded before any look), evaluates them ONCE on the SELECTION partition (2025 of the development
span: already used by earlier campaigns, never presented as out-of-sample validation, never fed back into the
search), keeps those that pass the pre-registered selection rule and registers them as the campaign's generated
versions (origin ``local_evolution``): from there the EXISTING formal path evaluates them (full jobs with the random
benchmark, stress, robustness, G1-G5, DSR, lessons). Screening results are never evidence and never a gate verdict.

State: ``content["population"]`` (small: phase, generation, pending jobs, ledger, finalists) plus the append-only
``evolution_members`` / ``evolution_generations`` rows. Every step is idempotent: a re-run after a crash collects
finished jobs and never duplicates a member (UNIQUE campaign + fingerprint). Pause / cancel: the campaign status
(the tick runs only for ``running`` campaigns); ``withdraw`` fails the campaign's queued screening jobs on cancel.
No AI call is ever made here (hybrid seeds come from the campaign's existing AI generation, answered by the api).

SF2-10 (optional, ``generation.evolution``): ``director`` runs ``evolution.director`` after every ``every``-th closed
generation on the search-partition screening aggregates (deterministic family preference; in hybrid evolution at most
``ai_rounds`` queued ``direct`` requests whose accepted candidates seed the next generation); ``learning`` freezes
bounded mechanism-memory priors at initialisation (family sampling weights, structural-versus-parametric operator
weights). Both only steer the draws: no count, rule, partition or gate changes."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.evolution import LOCAL_EVOLUTION_RELEASED
from maq_api.evolution import accounting as acc
from maq_api.evolution import director as dr
from maq_api.evolution import fitness as fit
from maq_api.evolution import selection as sel

EVOLUTION_FORMAT: Final = "techi-sf2-evolution/1"
RESEARCH_MODES: Final = ("ai", "local", "hybrid_evolution")
EVOLUTION_MODES: Final = ("local", "hybrid_evolution")
ORIGIN: Final = "local_evolution"
#: OD-SF2-03: the search partition ends here; the selection partition starts here (development span only)
SEARCH_END: Final = datetime(2025, 1, 1, tzinfo=UTC)
SEARCH_SPAN: Final = "xauusd-factory-is"
WARMUP_DAYS: Final = 14
#: the operator's evolution settings (validated, defaults filled, frozen in the campaign document)
DEFAULTS: Final[dict[str, Any]] = {"population": 60, "generations": 8, "max_evaluations": 1000, "max_hours": 6,
                                   "finalists": 5, "mutation_rate": 0.6, "crossover_rate": 0.3, "immigrants": 0.15,
                                   "niche_cap": 0.25, "batch_size": 100, "min_trades": 40, "patience": 3}  # fmt: skip
BOUNDS: Final[dict[str, tuple[float, float]]] = {
    "population": (10, 400), "generations": (1, 50), "max_evaluations": (20, 20000), "max_hours": (1, 12),
    "finalists": (1, sel.MAX_FINALISTS), "mutation_rate": (0.0, 1.0), "crossover_rate": (0.0, 1.0),
    "immigrants": (0.0, 0.5), "niche_cap": (0.1, 0.5), "batch_size": (10, 300), "min_trades": (1, 1000),
    "patience": (1, 20)}  # fmt: skip
INTEGERS: Final = ("population", "generations", "max_evaluations", "max_hours", "finalists", "batch_size",
                   "min_trades", "patience")  # fmt: skip
#: the pre-registered selection rule on the selection partition (frozen; OD-SF2-03): positive stressed net and
#: expectancy, and a trade count proportional to the search floor
SELECTION_RULE: Final = "techi-sf2-selection-rule/1: stress net > 0, stress expectancy_r > 0, stress trades >= " \
                        "ceil(min_trades * selection_days / search_days)"
SCREEN_SECONDS: Final = 840
MAX_ATTEMPTS_FACTOR: Final = 20  # offspring construction attempts per wanted offspring (bounded)
#: optional settings beside ``DEFAULTS`` (absent = off; a campaign without them keeps the earlier behaviour)
OPTIONAL: Final = ("director", "learning", "fitness", "research_schema", "mechanisms", "information", "selection_policy",
                   "eligibility_floor", "pairing_seed", "protocol")
#: Research 012 integrity (v03.19.3): ``pairing_seed`` makes every random stream of a campaign (population draws,
#: screening benchmark bank, screening job seeds) a function of the seed and the configuration COMMON to the arms
#: (everything except the information level and its feature sets), never of the campaign key; absent = the earlier
#: key-derived streams (historical semantics unchanged)
PAIRING_FORMAT: Final = "techi-pairing/1"
PAIRING_EXCLUDED: Final = ("information", "feature_sets")
#: Market Intelligence P1: the information level of an SF2.2 campaign (absent = price only, byte-identical config).
#: ``price_regimes`` adds the causal regime contexts (feature set techi-features-regime/1, techi-strategy/4) to the
#: grammar; ``price_regimes_external`` needs an accepted external feature set (``features.registry``): refused while
#: none is accepted (fail closed).
INFORMATION_LEVELS: Final = ("price_only", "price_regimes", "price_regimes_external")
REGIME_FEATURE_SET: Final = "techi-features-regime/1"
#: Market Intelligence: the versioned selection policy of an SF2.2 campaign (absent = techi-sf22-selection/1, the
#: parsimony objective as a full Pareto axis, exactly as before). /2: parsimony leaves the Pareto objectives and
#: becomes a secondary criterion (after front rank and crowding, before the id).
SELECTION_POLICIES: Final = ("techi-sf22-selection/1", "techi-sf22-selection/2")
#: Strategy Factory 2.2 (master remediation of the 2026-12-13 independent audit). ``research_schema`` selects, for a
#: NEW campaign, every SF2.2 rule at once; absent = Strategy Factory 2.0 / 2.1 exactly as recorded before:
#: * structured mechanism controls (``mechanisms``; audit F07): a HARD allow-list of grammar families applied to the
#:   initial population, mutation, crossover, immigrants, director / AI seeds and learning (an offspring outside it is
#:   refused with its reason), soft family preferences and a direction policy; the free-text objective stays
#:   descriptive (it never steers local generation);
#: * canonical classification (F04 / F05): the family and niche of every member are derived from its rules
#:   (``evolution.classify``) after every operator; the ancestry is kept separately;
#: * operator policy (F06): an immigrant with probability ``immigrants``; otherwise crossover with probability
#:   ``crossover_rate`` (two ranked parents needed), THEN mutation with probability ``mutation_rate``; neither =
#:   reproduction (the parent already survives: no new hypothesis, not counted as generated);
#: * simultaneous signals (F02): every specification carries ``entry_conflict: abstain``; identical buy / sell rules
#:   are refused;
#: * flat objectives never decide crowding (F20); behavioural duplicates keep a bounded structural archive (F13);
#:   search-window learning reads only aligned cohorts (F19); the London / New York session ranges (F14).
RESEARCH_SCHEMA_V22: Final = "techi-sf22-research/1"
OPERATOR_POLICY_V22: Final = (
    "techi-sf22-operators/1: immigrant with probability immigrants; else a tournament parent, crossover with "
    "probability crossover_rate (two ranked parents), then mutation with probability mutation_rate; neither = "
    "reproduction (the parent survives; no new hypothesis)"
)
MECHANISM_FAMILIES: Final = ("trend_following", "momentum", "mean_reversion", "pullback", "breakout",
                             "volatility_filtered")  # fmt: skip
DIRECTIONS: Final = ("any", "two_sided", "long_only", "short_only")
PREFERENCE_BOUNDS: Final = (0.1, 10.0)
#: F13: the structurally different members kept per behaviour signature (recoverable alternatives; never selected
#: on the search window they are identical on, never counted twice)
ARCHIVE_PER_SIGNATURE: Final = 3
#: the random-null financing of the engine that screens SF2.2 campaigns (``research_engine.protocol.FINANCING``; the
#: api image has no research engine: pinned by a test)
BENCHMARK_FINANCING: Final = "techi-benchmark-financing/1"
#: Strategy Factory 2.1: the accepted ``generation.evolution.fitness`` values (absent = /1, Strategy Factory 2.0)
FITNESS_ENGINES: Final = (fit.FITNESS_FORMAT, fit.FITNESS_FORMAT_V2)
#: Strategy Factory 2.1 progressive screening settings (frozen in the campaign at initialisation, with the campaign's
#: seed bank). l2: 64 screening seeds (the median's Monte-Carlo standard error is ~0.16 z, small against the
#: between-candidate spread); l3: 200 confirmation seeds (the official G2 count, different seeds) for candidates whose
#: worst-scenario level-2 edge reaches 0.5 z, and for the finalists' one selection look; a calendar quarter needs 10
#: strategy trades to count as evidence. Justification and measurements: tasks/strategy-factory-v2.1.
EDGE_SETTINGS: Final[dict[str, Any]] = {"l2_seeds": 64, "l3_seeds": 200, "l3_threshold": 0.5,
                                        "quarter_min_trades": 10}  # fmt: skip
#: SF2.1 selection rule: rule /1 plus a positive worst-scenario edge against the confirmation-bank random null on the
#: selection partition (the finalist must beat its own random median there too). Pre-registered at initialisation.
SELECTION_RULE_V2: Final = SELECTION_RULE.replace("techi-sf2-selection-rule/1", "techi-sf2-selection-rule/2") + \
    ", worst-scenario edge_z > 0 against the confirmation-bank random null (techi-sf21-edge/1)"
#: SF2.1.1 (F2): finalist ADMISSION rule of campaigns initialised from v03.17.1 on (recorded in the campaign; absent =
#: the earlier admission, every feasible member). Search-partition evidence only; the 2025 selection look, the
#: selection rule and every formal gate are unchanged. Parent selection and survivors are not restricted (exploration
#: keeps its intermediate diversity); unused finalist slots stay empty, zero finalists is a valid outcome.
FINALIST_RULE: Final = ("techi-sf21-finalist-rule/1: feasible (status ok, >= min_trades in both scenarios, usable "
                        "random null), search-partition combined_stress net > 0, stress expectancy_r > 0, worst "
                        "confirmation-bank edge_z > 0 (level 3), not a behavioural duplicate")  # fmt: skip
#: SF2.1.1 (F3): behavioural deduplication of campaigns initialised from v03.17.1 on (absent = none). A member whose
#: base AND combined_stress trade-by-trade fingerprints (``research_engine.screening.behaviour_fingerprint``) equal
#: an earlier member's is kept, counted (N_sel / N_raw / ledger unchanged) and marked ``duplicate_of``; it never
#: survives, parents or becomes a finalist. Representative: the FIRST screened member (earlier generation, then the
#: batch order). A member without a trade in a scenario has no behaviour and is never a duplicate.
BEHAVIOUR_FORMAT: Final = "techi-sf21-behaviour/1"
BEHAVIOUR_REPRESENTATIVE: Final = "first screened member (earlier generation, then batch order)"
LEARNING_FORMAT: Final = "techi-sf2-learning/1"
#: learning-guided sampling: a family's weight is 1 - its mechanism-memory penalty, never below this floor
LEARNING_FLOOR: Final = 0.25
LEARNING_PROBES: Final = 3  # probe candidates per family (seeded) to read the family's mechanism-memory penalty
#: SF2.1 search-window learning: priors ONLY from earlier /2 campaigns' screening members of the same template (the
#: 2024 search partition by construction; never a selection look, formal, robustness, validation or hold-out datum)
SEARCH_LEARNING: Final = "search_window"
SEARCH_LEARNING_FORMAT: Final = "techi-sf21-search-learning/1"
#: a family's penalty is shrunk towards 0 below this many feasible observations (small samples steer little)
SEARCH_LEARNING_FULL_WEIGHT: Final = 20


class EvolutionRefused(ValueError):
    """A configuration or partition problem: the campaign cannot run an evolution (fail closed)."""


# --------------------------------------------------------------------------- configuration
def research_mode(content: Mapping[str, Any]) -> str:
    return str((content.get("generation") or {}).get("research_mode") or "ai")


def is_evolution(content: Mapping[str, Any]) -> bool:
    return research_mode(content) in EVOLUTION_MODES


def validate_config(generation: Mapping[str, Any]) -> dict[str, Any] | None:
    """The normalized evolution settings of a ``generation`` block (None for AI research). Refuses unknown keys,
    out-of-bound values, more than one template and a disabled release (``LOCAL_EVOLUTION_RELEASED``)."""
    mode = generation.get("research_mode", "ai")
    if mode not in RESEARCH_MODES:
        raise EvolutionRefused(f"generation.research_mode: one of {', '.join(RESEARCH_MODES)}")
    raw = generation.get("evolution")
    if mode == "ai":
        if raw is not None:
            raise EvolutionRefused("generation.evolution: only with research_mode local or hybrid_evolution")
        return None
    if not released():
        raise EvolutionRefused("Strategy Factory 2.0 (local / hybrid evolution) is not released "
                               "(LOCAL_EVOLUTION_RELEASED is False)")  # fmt: skip
    if len(generation.get("templates") or []) != 1:
        raise EvolutionRefused("generation.templates: an evolution campaign evolves exactly one template")
    raw = dict(raw or {})
    unknown = set(raw) - set(DEFAULTS) - set(OPTIONAL)
    if unknown:
        raise EvolutionRefused(f"generation.evolution: unknown field {sorted(unknown)[0]}")
    optional = {k: raw.pop(k) for k in OPTIONAL if k in raw}
    out = {**DEFAULTS, **raw}
    for key, (lo, hi) in BOUNDS.items():
        value = out[key]
        if isinstance(value, bool) or not isinstance(value, int | float) or not lo <= value <= hi or (
                key in INTEGERS and not float(value).is_integer()):  # fmt: skip
            raise EvolutionRefused(f"generation.evolution.{key}: {'an integer ' if key in INTEGERS else ''}"
                                   f"{lo:g}..{hi:g}")  # fmt: skip
        out[key] = int(value) if key in INTEGERS else float(value)
    if out["mutation_rate"] + out["crossover_rate"] > 1.0:
        raise EvolutionRefused("generation.evolution: mutation_rate + crossover_rate <= 1")
    if "director" in optional:
        try:
            directed = dr.validate(optional["director"], str(mode), generation.get("generator"))
        except dr.DirectorRefused as error:
            raise EvolutionRefused(str(error)) from None
        if directed is not None:
            out["director"] = directed
    if "learning" in optional:
        value = optional["learning"]
        if not isinstance(value, bool) and value != SEARCH_LEARNING:
            raise EvolutionRefused(f"generation.evolution.learning: true, false or {SEARCH_LEARNING!r}")
        if value == SEARCH_LEARNING:
            if out.get("fitness") != fit.FITNESS_FORMAT_V2 and optional.get("fitness") != fit.FITNESS_FORMAT_V2:
                raise EvolutionRefused("generation.evolution.learning: search_window needs fitness "
                                       f"{fit.FITNESS_FORMAT_V2}")  # fmt: skip
            out["learning"] = SEARCH_LEARNING
        elif value:
            out["learning"] = True
    if "research_schema" in optional or "mechanisms" in optional:
        _validate_sf22(optional, out)
    if any(k in optional for k in ("information", "selection_policy", "eligibility_floor", "pairing_seed", "protocol")):
        _validate_mi(optional, out)
    if "fitness" in optional:
        if optional["fitness"] not in FITNESS_ENGINES:
            raise EvolutionRefused(f"generation.evolution.fitness: one of {', '.join(FITNESS_ENGINES)}")
        if optional["fitness"] == fit.FITNESS_FORMAT_V2:  # /1 stays the absent default (byte-identical config)
            out["fitness"] = fit.FITNESS_FORMAT_V2
    if out.get("protocol"):  # Research 012: the frozen evolution settings, refused on any mismatch (never repaired)
        from maq_api.research import protocols

        problems = protocols.evolution_problems(str(out["protocol"]), out, optional)
        if problems:
            raise EvolutionRefused(f"generation.evolution.protocol {out['protocol']}: " + "; ".join(problems))
    return out


def _validate_mi(optional: Mapping[str, Any], out: dict[str, Any]) -> None:
    """Market Intelligence: ``information`` and ``selection_policy`` (SF2.2 campaigns only; absent = the earlier
    config, byte for byte)."""
    if out.get("research_schema") != RESEARCH_SCHEMA_V22:
        raise EvolutionRefused("generation.evolution.information / selection_policy need research_schema "
                               f"{RESEARCH_SCHEMA_V22}")  # fmt: skip
    if "information" in optional:
        level = optional["information"]
        if level not in INFORMATION_LEVELS:
            raise EvolutionRefused(f"generation.evolution.information: one of {', '.join(INFORMATION_LEVELS)}")
        from maq_api.features import registry

        option = registry.option(str(level))
        if not option["available"]:
            raise EvolutionRefused(f"generation.evolution.information: {level} is not available "
                                   f"({option['reason']})")  # fmt: skip
        if level != "price_only":
            out["information"] = str(level)
            out["feature_sets"] = list(option["feature_sets"])
    if "eligibility_floor" in optional:  # MI-02: one first-eligible bar for every arm of a comparison
        floor = optional["eligibility_floor"]
        if isinstance(floor, bool) or not isinstance(floor, int) or not 1 <= floor <= 5000:
            raise EvolutionRefused("generation.evolution.eligibility_floor: an integer 1..5000 (bars of the loaded "
                                   "series before the first signal; the regime warm-up is 780)")  # fmt: skip
        out["min_history_bars"] = int(floor)
    if "pairing_seed" in optional:
        ps = optional["pairing_seed"]
        if isinstance(ps, bool) or not isinstance(ps, int) or not 1 <= ps <= 2**31 - 1:
            raise EvolutionRefused("generation.evolution.pairing_seed: an integer 1..2147483647 (never substituted)")
        out["pairing_seed"] = int(ps)
    if "protocol" in optional:
        from maq_api.research import protocols

        if optional["protocol"] not in protocols.PROTOCOLS:
            raise EvolutionRefused(f"generation.evolution.protocol: one of {', '.join(protocols.PROTOCOLS)}")
        out["protocol"] = str(optional["protocol"])
    if "selection_policy" in optional:
        policy = optional["selection_policy"]
        if policy not in SELECTION_POLICIES:
            raise EvolutionRefused(f"generation.evolution.selection_policy: one of {', '.join(SELECTION_POLICIES)}")
        if policy != SELECTION_POLICIES[0]:
            out["selection_policy"] = str(policy)


def information(evo_or_cfg: Mapping[str, Any]) -> str:
    """The campaign's information level (``price_only`` when absent)."""
    cfg = evo_or_cfg.get("config") if isinstance(evo_or_cfg.get("config"), Mapping) else evo_or_cfg
    return str((cfg or {}).get("information") or "price_only")


def selection_policy(evo: Mapping[str, Any]) -> str:
    return str(((evo.get("config") or {}).get("selection_policy")) or SELECTION_POLICIES[0])


def _validate_sf22(optional: Mapping[str, Any], out: dict[str, Any]) -> None:
    """SF2.2: ``research_schema`` (exactly ``RESEARCH_SCHEMA_V22``; needs fitness /2) and its ``mechanisms``."""
    if optional.get("research_schema") != RESEARCH_SCHEMA_V22:
        raise EvolutionRefused(f"generation.evolution.research_schema: {RESEARCH_SCHEMA_V22} (mechanisms need it)")
    if optional.get("fitness") != fit.FITNESS_FORMAT_V2:
        raise EvolutionRefused(f"generation.evolution.research_schema: Strategy Factory 2.2 needs fitness "
                               f"{fit.FITNESS_FORMAT_V2}")  # fmt: skip
    if out["mutation_rate"] + out["crossover_rate"] + out["immigrants"] <= 0:
        raise EvolutionRefused("generation.evolution: mutation_rate, crossover_rate and immigrants are all 0: no "
                               "offspring can be produced after the first generation")  # fmt: skip
    if optional.get("learning") is True:
        raise EvolutionRefused("generation.evolution.learning: Strategy Factory 2.2 learns from the search window only "
                               f"({SEARCH_LEARNING!r}) or not at all (the development memory overlaps the reused "
                               "selection period)")  # fmt: skip
    raw = optional.get("mechanisms") or {}
    if not isinstance(raw, Mapping):
        raise EvolutionRefused("generation.evolution.mechanisms: an object")
    unknown = set(raw) - {"families", "preferences", "direction", "session_ranges"}
    if unknown:
        raise EvolutionRefused(f"generation.evolution.mechanisms: unknown field {sorted(unknown)[0]}")
    families = raw.get("families", list(MECHANISM_FAMILIES))
    if (not isinstance(families, list) or not families or len(set(families)) != len(families)
            or any(f not in MECHANISM_FAMILIES for f in families)):  # fmt: skip
        raise EvolutionRefused(f"generation.evolution.mechanisms.families: a non-empty list of distinct values of "
                               f"{', '.join(MECHANISM_FAMILIES)}")  # fmt: skip
    prefs = raw.get("preferences") or {}
    lo, hi = PREFERENCE_BOUNDS
    if not isinstance(prefs, Mapping) or any(
            k not in families or isinstance(v, bool) or not isinstance(v, int | float) or not lo <= v <= hi
            for k, v in prefs.items()):  # fmt: skip
        raise EvolutionRefused(f"generation.evolution.mechanisms.preferences: selected families only, each "
                               f"{lo:g}..{hi:g} (a soft sampling preference)")  # fmt: skip
    direction = raw.get("direction", "any")
    if direction not in DIRECTIONS:
        raise EvolutionRefused(f"generation.evolution.mechanisms.direction: one of {', '.join(DIRECTIONS)}")
    ranges = raw.get("session_ranges", True)
    if not isinstance(ranges, bool):
        raise EvolutionRefused("generation.evolution.mechanisms.session_ranges: true or false")
    out["research_schema"] = RESEARCH_SCHEMA_V22
    out["mechanisms"] = {"families": [f for f in MECHANISM_FAMILIES if f in families],
                         "preferences": {k: float(prefs[k]) for k in sorted(prefs)}, "direction": direction,
                         "session_ranges": ranges}  # fmt: skip


def is_sf22(evo: Mapping[str, Any]) -> bool:
    return ((evo.get("config") or {}).get("research_schema")) == RESEARCH_SCHEMA_V22


def _information(content: Mapping[str, Any]) -> str:
    """The validated information level of a campaign (frozen evolution config, else its generation)."""
    cfg = ((content.get("population") or {}).get("config")) or None
    if cfg is None:
        try:
            cfg = validate_config(content.get("generation") or {})
        except EvolutionRefused:
            return "price_only"
    return information(cfg or {})


def _floor(content: Mapping[str, Any]) -> int | None:
    """MI-02: the campaign's common eligibility floor (absent = None)."""
    cfg = ((content.get("population") or {}).get("config")) or None
    if cfg is None:
        try:
            cfg = validate_config(content.get("generation") or {})
        except EvolutionRefused:
            return None
    value = (cfg or {}).get("min_history_bars")
    return int(value) if value else None


def _mechanisms(content: Mapping[str, Any]) -> dict[str, Any] | None:
    """The validated SF2.2 mechanisms of a campaign (from its frozen evolution config, else its generation)."""
    cfg = ((content.get("population") or {}).get("config")) or None
    if cfg is None:
        try:
            cfg = validate_config(content.get("generation") or {})
        except EvolutionRefused:
            return None
    if not cfg or cfg.get("research_schema") != RESEARCH_SCHEMA_V22:
        return None
    return dict(cfg["mechanisms"])


def check_structure(session: Session, generation: Mapping[str, Any]) -> None:
    """SF2.2: refuse, BEFORE creation, a mechanism selection the campaign template's grammar cannot produce (an
    actionable message naming the available families). No-op for every earlier configuration."""
    cfg = validate_config(generation)
    if not cfg or cfg.get("research_schema") != RESEARCH_SCHEMA_V22:
        return
    from maq_api.db.models import FactoryStrategyVersion

    templates = list(generation.get("templates") or [])
    row = session.get(FactoryStrategyVersion, str(templates[0])) if templates else None
    if row is None:
        return  # the template check reports it
    _grammar({"generation": generation}, dict(row.spec))


def fitness_format(evo: Mapping[str, Any]) -> str:
    """The campaign's frozen fitness format (absent = /1)."""
    return str(((evo.get("config") or {}).get("fitness")) or fit.FITNESS_FORMAT)


def is_v2(evo: Mapping[str, Any]) -> bool:
    return fitness_format(evo) == fit.FITNESS_FORMAT_V2


def _robust(evo: Mapping[str, Any]) -> int:
    """The crowding rule level: 0 = /1, 1 = SF2.1 (sentinels left out), 2 = SF2.2 (and flat objectives skipped)."""
    return 2 if is_sf22(evo) else int(is_v2(evo))


def _keys(evo: Mapping[str, Any]) -> tuple[str, ...]:
    """The Pareto objectives: the fitness format's, without parsimony under selection policy /2 (its secondary)."""
    keys = fit.objective_keys(fitness_format(evo))
    if _secondary(evo) is not None:
        return tuple(k for k in keys if k != sel.SECONDARY_KEY_V2)
    return keys


def _secondary(evo: Mapping[str, Any]) -> str | None:
    """Selection policy /2: parsimony is the secondary criterion (needs a fitness that defines it)."""
    if selection_policy(evo) == sel.SELECTION_POLICY_V2 and sel.SECONDARY_KEY_V2 in fit.objective_keys(
            fitness_format(evo)):  # fmt: skip
        return sel.SECONDARY_KEY_V2
    return None


def _screen_fitness(evo: Mapping[str, Any]) -> dict[str, Any]:
    """The ``fitness`` block of a /2 campaign's screening job (``research.jobs.ScreenFitness``); {} for /1."""
    edge = evo.get("edge")
    if not is_v2(evo) or not edge:
        return {}
    return {"fitness": {"engine": fit.EDGE_ENGINE, "bank": int(edge["bank"]),
                        "min_trades": int(evo["config"]["min_trades"]),
                        **{k: edge[k] for k in ("l2_seeds", "l3_seeds", "l3_threshold", "quarter_min_trades")}}}


def released() -> bool:
    """The release flag, read at call time (tests patch the package constant)."""
    import maq_api.evolution as package

    return bool(getattr(package, "LOCAL_EVOLUTION_RELEASED", LOCAL_EVOLUTION_RELEASED))


# --------------------------------------------------------------------------- helpers
def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def pairing_stream_seed(config: Mapping[str, Any]) -> str | None:
    """The population seed of a paired campaign (``techi-pairing/1``): sha256 of the pairing seed and the canonical
    configuration WITHOUT the information level and its feature sets, so arms A, B and C of one seed share it; None
    for an unpaired campaign (the earlier key-derived seed applies)."""
    ps = config.get("pairing_seed")
    if not ps:
        return None
    common = {k: v for k, v in config.items() if k not in PAIRING_EXCLUDED}
    body = json.dumps(common, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{PAIRING_FORMAT}|{int(ps)}|{body}".encode()).hexdigest()[:16]


def _stream_key(key: str, evo: Mapping[str, Any]) -> str:
    """The identity the derived random streams are keyed by: the campaign key, or for a paired campaign its shared
    population seed (independent of the campaign key, creation time, worker, job and order)."""
    cfg = evo.get("config") if isinstance(evo.get("config"), Mapping) else evo
    return f"paired:{evo['seed']}" if (cfg or {}).get("pairing_seed") and evo.get("seed") else key


def _seed(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16) & 0x7FFFFFFF


def _template(session: Session, content: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    from maq_api.db.models import FactoryStrategyVersion

    tpl = str(content["generation"]["templates"][0])
    row = session.get(FactoryStrategyVersion, tpl)
    if row is None:
        raise EvolutionRefused(f"template {tpl[:12]} is not registered")
    return tpl, dict(row.spec)


def _exit_bounds(content: Mapping[str, Any], timeframe: str) -> dict[str, Any]:
    from maq_api.factory import campaign as fc
    from maq_api.research import styles

    bounds: dict[str, Any] = fc.day_exit_bounds(timeframe).model_dump(mode="json")
    style = (content.get("generation") or {}).get("style")
    if style:
        bounds.update(styles.exit_bounds(str(style), timeframe) or {})
    return {k: list(v) for k, v in bounds.items()}


def partition(session: Session, content: Mapping[str, Any], index: Mapping[str, Any],
              template_spec: Mapping[str, Any]) -> dict[str, Any]:  # fmt: skip
    """OD-SF2-03: the search and selection windows on the campaign's development dataset, which must belong to the
    development span ``xauusd-factory-is`` ONLY (the reserved ``xauusd-histdata-d``, V, C and H never qualify)."""
    from maq_api.research import campaigns

    sha = str(content["development"]["dataset"])
    entry = (index.get("datasets") or {}).get(sha) or {}
    if list(entry.get("spans") or []) != [SEARCH_SPAN]:
        raise EvolutionRefused(f"partition: the development dataset must lie in {SEARCH_SPAN} only "
                               f"(found {entry.get('spans')})")  # fmt: skip
    found = campaigns.dataset_range(session, sha)
    if found is None:
        raise EvolutionRefused("partition: the development dataset range is unknown")
    first, last = found
    win = campaigns.window(first, last, template_spec)
    if win is None:
        raise EvolutionRefused("partition: the development dataset is too short")
    start = max(win[0], datetime(first.year, first.month, first.day, tzinfo=UTC) + timedelta(days=WARMUP_DAYS))
    if not start < SEARCH_END < win[1]:
        raise EvolutionRefused("partition: the development dataset must cover both 2024 and 2025")
    return {"dataset": sha, "search": {"start": _iso(start), "end": _iso(SEARCH_END)},
            "selection": {"start": _iso(SEARCH_END), "end": _iso(win[1])},
            "rule": "OD-SF2-03: 2024 search / 2025 one-time finalist selection (already-used development data, "
                    "never out-of-sample validation)"}  # fmt: skip


def _costs(index: Mapping[str, Any], content: Mapping[str, Any]) -> dict[str, str]:
    from maq_api.research import campaigns

    dev = content["development"]
    base = campaigns.cost_sha(index, str(dev["cost_profile"]), str(dev["gating_scenario"]))
    stress = campaigns.cost_sha(index, str(dev["cost_profile"]), "combined_stress")
    if base is None or stress is None:
        raise EvolutionRefused("costs: the development cost profile needs staged base and combined_stress costs")
    return {"base": base, "combined_stress": stress}


def _grammar(content: Mapping[str, Any], template_spec: Mapping[str, Any]) -> Any:
    import dataclasses

    from maq_api.evolution import grammar

    style = (content.get("generation") or {}).get("style")
    mech = _mechanisms(content)
    g = grammar.build_grammar(template_spec, _exit_bounds(content, str(template_spec["timeframe"])),
                              style=str(style) if style else None,
                              session_ranges=bool(mech and mech["session_ranges"]),
                              regimes=_information(content) in ("price_regimes", "price_regimes_external"),
                              external=_information(content) == "price_regimes_external",
                              min_history_bars=_floor(content))  # fmt: skip
    if mech is None:
        return g
    allowed = set(mech["families"])
    kept = tuple(a for a in g.archetypes if grammar.family_of(a) in allowed)
    if not kept:
        available = sorted({grammar.family_of(a) for a in g.archetypes})
        raise EvolutionRefused(f"mechanisms.families: none of {', '.join(sorted(allowed))} can be generated on "
                               f"{g.timeframe} with this template (available: {', '.join(available)})")  # fmt: skip
    return dataclasses.replace(g, archetypes=kept)


def _gap_policy(content: Mapping[str, Any]) -> str | None:
    """The evaluation gap policy recorded by the campaign (``evaluation.gap_policy``; new campaigns record
    ``source_minutes/1``); None = the legacy ``techi-aggregate/1`` semantics of a campaign recorded before."""
    from maq_api.research import campaigns

    return campaigns.gap_policy(content)


def _complexity(cand: Mapping[str, Any]) -> int:
    conds = sum(len(e.get("all") or []) for e in cand.get("entries") or [])
    man = ((cand.get("exits") or {}).get("management")) or {}
    extra = sum(1 for k in ("trailing_atr", "breakeven_trigger_atr") if man.get(k)) + len(man.get("exit_when") or [])
    return conds + len(cand.get("indicators") or []) + extra + len(cand.get("time_windows") or [])


# --------------------------------------------------------------------------- the step
def withdraw(session: Session, content: Mapping[str, Any], now: datetime) -> int:
    """On cancel: fail the campaign's still-queued screening jobs (never a leased one; results are ignored)."""
    from maq_api.db.models import ResearchJob

    n = 0
    for p in ((content.get("population") or {}).get("pending") or []):
        job = session.scalars(select(ResearchJob).where(ResearchJob.spec_sha256 == p["job"])).first()
        if job is not None and job.state == "queued":
            job.state, job.error, job.finished_at = "failed", "cancelled_by_campaign", now
            n += 1
    return n


def step(session: Session, key: str, content: dict[str, Any], *, store: Any, now: datetime,
         actor: str | None, ai_available: bool = True) -> dict[str, Any]:  # fmt: skip
    """Advance the evolution of a RUNNING campaign by one idempotent step. Returns ``{"changed", "pending",
    "events"}``: ``pending`` keeps the campaign from completing; ``changed`` asks the caller to write ``content``.
    ``ai_available``: whether the campaign's AI generation is open (a director AI round is skipped, never waited
    for, when it is not)."""
    if not is_evolution(content):
        return {"changed": False, "pending": False, "events": []}
    evo = content.get("population")
    if evo is not None and evo.get("phase") in ("complete", "stopped"):
        return {"changed": False, "pending": False, "events": []}
    try:
        if evo is None:
            if not released():
                raise EvolutionRefused("Strategy Factory 2.0 is not released (LOCAL_EVOLUTION_RELEASED is False)")
            if research_mode(content) == "hybrid_evolution" and any(
                    r.get("status") not in ("done", "failed", "refused", "interrupted")
                    for r in content.get("ai") or []):  # fmt: skip
                return {"changed": False, "pending": True, "events": []}  # the AI seeds are being generated
            content["population"] = _initialise(session, key, content, store, now)
            return {"changed": True, "pending": True, "events": ["evolution:initialised"]}
        return _advance(session, key, content, store, now, actor, ai_available)
    except EvolutionRefused as error:
        content["population"] = {**(content.get("population") or {"format": EVOLUTION_FORMAT}), "phase": "stopped",
                                "stop": {"reason": "refused", "detail": str(error)[:400], "at": _iso(now)},
                                "pending": []}  # fmt: skip
        return {"changed": True, "pending": False, "events": ["evolution:stopped"]}


def _initialise(session: Session, key: str, content: dict[str, Any], store: Any, now: datetime) -> dict[str, Any]:
    from maq_api.evolution import grammar

    config = validate_config(content["generation"])
    assert config is not None
    tpl, spec = _template(session, content)
    index = store.index()
    part = partition(session, content, index, spec)
    costs = _costs(index, content)
    g = _grammar(content, spec)
    seed = pairing_stream_seed(config) or hashlib.sha256(f"{key}|{config}".encode()).hexdigest()[:16]
    out = {"format": EVOLUTION_FORMAT, "phase": "screening", "generation": 0, "config": config, "template": tpl,
           "grammar_sha256": grammar.grammar_sha256(g), "partition": part, "costs": costs,
           # the campaign's recorded evaluation gap policy (WA-1 design R; ``campaigns.gap_policy``), so that screening
           # and the formal evaluation of the finalists share one methodology (absent = the legacy semantics)
           "gap_policy": _gap_policy(content), "started_at": _iso(now),
           "seed": seed, "pending": [], "offspring": None,
           "survivors": [], "ledger": acc.Ledger().to_dict(), "history": [], "finalists": None, "stop": None,
           "selection_rule": SELECTION_RULE_V2 if config.get("fitness") == fit.FITNESS_FORMAT_V2 else SELECTION_RULE}  # fmt: skip
    if config.get("pairing_seed"):  # v03.19.3: the sealed randomness record of a paired campaign
        out["randomness"] = {"format": PAIRING_FORMAT, "pairing_seed": config["pairing_seed"],
                             "protocol": config.get("protocol"), "stream_seed": seed,
                             "excluded_from_projection": list(PAIRING_EXCLUDED)}  # fmt: skip
    if information(config) == "price_regimes_external":  # Market Intelligence: the accepted feature file of the store
        from maq_api.features import registry

        found = registry.feature_file_for(index, part)
        if found is None:
            raise EvolutionRefused("information price_regimes_external: no accepted feature file in the research store "
                                   "covers the development dataset's search and selection windows")  # fmt: skip
        out["features"] = found
    if config.get("fitness") == fit.FITNESS_FORMAT_V2:
        if config.get("research_schema") == RESEARCH_SCHEMA_V22:
            from maq_api.evolution import classify

            out["sf22"] = {"schema": RESEARCH_SCHEMA_V22, "classifier": classify.CLASSIFIER_FORMAT,
                           "operators": OPERATOR_POLICY_V22, "entry_conflict": "abstain",
                           "crowding": "techi-sf22-crowding/1: flat objectives skipped",
                           "archive_per_signature": ARCHIVE_PER_SIGNATURE,
                           "benchmark_financing": BENCHMARK_FINANCING}  # fmt: skip
        # SF2.1.1: finalist admission (F2) and behavioural deduplication (F3), pre-registered here
        out["finalist_rule"] = FINALIST_RULE
        out["behaviour"] = {"format": BEHAVIOUR_FORMAT, "representative": BEHAVIOUR_REPRESENTATIVE,
                            "duplicates": 0, "groups": 0, "no_trade": 0}  # fmt: skip
        # the campaign's predeclared screening / confirmation seed bank (never the official G2 seeds 0..199)
        out["edge"] = {"format": fit.EDGE_ENGINE, "bank": _seed(_stream_key(key, out), "sf21-bank", seed), **EDGE_SETTINGS,
                       "telemetry": {"jobs": 0, "level1_only": 0, "level2": 0, "level3": 0,
                                     "benchmark_simulations": 0, "benchmark_seconds": 0.0}}  # fmt: skip
    if config.get("learning") == SEARCH_LEARNING:  # frozen once (search-window provenance only)
        cohort = learning_cohort(out, content) if config.get("research_schema") == RESEARCH_SCHEMA_V22 else None
        out["learning"] = search_learning_priors(session, key, tpl, g, cohort=cohort)
    elif config.get("learning"):  # frozen once, so a restart or a resume never changes the priors
        out["learning"] = learning_priors(session, key, content, tpl, spec, g, seed)
    if config.get("director"):
        out["director"] = {"format": dr.DIRECTION_FORMAT, "rounds": [], "weights": None}
    return out


def _members(session: Session, key: str) -> list[Any]:
    from maq_api.db.models import EvolutionMember

    return list(session.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key)
                                .order_by(EvolutionMember.id)))  # fmt: skip


def behaviour_signature(scenarios: Mapping[str, Any] | None) -> str | None:
    """SF2.1.1 (F3): one member's behaviour = the fingerprints of BOTH screened scenarios (None when either is
    missing, i.e. a run without a trade or a result written before v03.17.1)."""
    prints = [((scenarios or {}).get(name) or {}).get("fingerprint") for name in ("base", "combined_stress")]
    if not all(isinstance(p, str) and len(p) == 64 for p in prints):
        return None
    return hashlib.sha256("|".join(str(p) for p in prints).encode()).hexdigest()


def duplicate_of(row: Any) -> str | None:
    value = (row.objectives or {}).get("duplicate_of") if row is not None else None
    return str(value) if value else None


def finalist_eligible(row: Any) -> bool:
    """SF2.1.1 (F2): ``FINALIST_RULE`` on one screened member's SEARCH-partition evidence."""
    obj = row.objectives or {}
    if row.status != "screened" or not obj.get("feasible") or duplicate_of(row):
        return False
    if obj.get("format") != fit.FITNESS_FORMAT_V2 or (obj.get("diagnostics") or {}).get("edge_level") != 3:
        return False
    stress = ((row.metrics or {}).get("combined_stress")) or {}
    net, exp_r = _finite(stress.get("net")), _finite(stress.get("expectancy_r"))
    edge = _finite((obj.get("objectives") or {}).get("edge"))  # bounded worst edge_z: same sign as the raw value
    return net is not None and net > 0 and exp_r is not None and exp_r > 0 and edge is not None and edge > 0


def _member_view(row: Any) -> dict[str, Any]:
    return {"id": row.member_key, "row": row.id, "niche": row.niche, "origin": row.origin,
            "feasible": bool((row.objectives or {}).get("feasible")),
            "objectives": (row.objectives or {}).get("objectives") or {}, "generation": row.generation,
            "version_id": row.version_id}  # fmt: skip


def _advance(session: Session, key: str, content: dict[str, Any], store: Any, now: datetime,
             actor: str | None, ai_available: bool = True) -> dict[str, Any]:  # fmt: skip
    from maq_api.db.models import ResearchJob

    evo = content["population"]
    events: list[str] = []
    changed = False
    # 1. pending screening jobs: wait, or collect when every one finished
    if evo["pending"]:
        rows = {p["job"]: session.scalars(select(ResearchJob).where(ResearchJob.spec_sha256 == p["job"])).first()
                for p in evo["pending"]}  # fmt: skip
        if any(r is None or r.state in ("queued", "leased") for r in rows.values()):
            return {"changed": False, "pending": True, "events": []}
        if evo["phase"] == "selection":
            return _finish_selection(session, key, content, store, rows, now, actor)
        _collect(session, key, evo, store, rows, now)
        evo["pending"], evo["offspring"] = [], None
        events.append(f"evolution:collected:{evo['generation']}")
        _close_generation(session, key, evo, now)
        if evo["phase"] == "finalists":
            _start_selection(session, key, content, store, now, actor)
            return {"changed": True, "pending": True, "events": [*events, "evolution:finalists_frozen"]}
        changed = True
        if evo.get("director") is not None:  # SF2-10: the research director after a closed generation
            events.extend(_direct(session, key, content, now, ai_available))
    # 2. no pending job: build and submit the next generation's offspring (after an open director request)
    if evo["phase"] == "screening":
        waiting, released_ = _director_wait(content, ai_available, now)
        changed = changed or released_
        if waiting:
            return {"changed": changed, "pending": True, "events": events}
        made = _submit_generation(session, key, content, store, now, actor)
        if not made:  # nothing new could be built (budget / duplicates): close with what exists
            _close_generation(session, key, evo, now, force_stop="no_new_candidates")
            if evo["phase"] == "finalists":
                _start_selection(session, key, content, store, now, actor)
                return {"changed": True, "pending": True, "events": [*events, "evolution:finalists_frozen"]}
        else:
            events.append(f"evolution:submitted:{evo['generation']}:{made}")
    return {"changed": True, "pending": evo["phase"] not in ("complete", "stopped"), "events": events}


def _known(session: Session, key: str) -> set[str]:
    from maq_api.db.models import EvolutionMember

    return set(session.scalars(select(EvolutionMember.member_key).where(EvolutionMember.campaign_key == key)))


def child_proposals(session: Session, child: str) -> list[dict[str, Any]]:
    """The canonical candidates a child factory campaign accepted (the wire contract translated by the same function
    the generator uses). Never an AI call here."""
    from maq_api.db.models import FactoryCampaign, FactoryCandidate
    from maq_api.factory import generator, wire_v8

    out: list[dict[str, Any]] = []
    camp = session.scalar(select(FactoryCampaign).where(FactoryCampaign.name == child))
    if camp is None:
        return out
    for row in session.scalars(select(FactoryCandidate).where(FactoryCandidate.campaign_id == camp.id,
                                                              FactoryCandidate.status == "accepted")
                               .order_by(FactoryCandidate.id)):  # fmt: skip
        proposal = (row.research or {}).get("proposal")
        if not isinstance(proposal, dict):
            continue
        try:
            if generator.response_contract_of(camp.preregistration) is not None:  # techi-wire-v8 / -v9: one candidate form
                proposal = wire_v8.to_canonical(proposal, wire_v8.operands_of(generator.allowed_of(
                    camp.preregistration)))  # fmt: skip
        except (wire_v8.WireError, generator.GenerationError):
            continue
        out.append(proposal)
    return out


def _hybrid_seeds(session: Session, content: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Hybrid evolution: the canonical candidates of the campaign's own initial AI generation (accepted ones)."""
    out: list[dict[str, Any]] = []
    for req in content.get("ai") or []:
        if req.get("child") and req.get("kind") == "generate":
            out.extend(child_proposals(session, str(req["child"])))
    return out


# --------------------------------------------------------------------------- SF2-10: director and learning
def _families(g: Any) -> list[str]:
    from maq_api.evolution import grammar

    return sorted({grammar.family_of(a) for a in g.archetypes})


def learning_priors(session: Session, key: str, content: Mapping[str, Any], tpl: str, tpl_spec: Mapping[str, Any],
                    g: Any, seed: str) -> dict[str, Any]:  # fmt: skip
    """Learning-guided mutation (frozen at initialisation): the mechanism memory and the development lessons of
    EARLIER campaigns of the template's instrument and timeframe (``campaigns.earlier_memory``, development
    observations only, the generator firewall applied) turned into bounded preferences: per grammar family a sampling
    weight ``max(1 - penalty, LEARNING_FLOOR)`` (the family's mean ``candidate_guidance`` penalty over seeded probe
    candidates) and, per parent, structural-versus-parametric operator weights (``operators.learned_weights``). A
    preference only: every family and operator stays possible, nothing is excluded, no count changes. Historical
    profitability is never treated as evidence of an edge."""
    from maq_api.evolution import grammar, operators
    from maq_api.research import campaigns, firewall, mechanism_memory

    base = {"format": LEARNING_FORMAT, "floor": LEARNING_FLOOR,
            "operator_bounds": [operators.MIN_SHARE, operators.MAX_SHARE],
            "note": "a bounded sampling preference from earlier campaigns' development observations (the development "
                    "span, which includes the selection partition's period); never evidence, never a gate, never a "
                    "change of the trial count"}  # fmt: skip
    try:
        _, _, memory, _ = campaigns.earlier_memory(session, key, tpl, content)
        mechanism_memory.generator_view(memory)  # the generator firewall: development facts only (fail closed)
    except firewall.FirewallRefused as error:
        return {**base, "status": "refused", "detail": error.code, "family_weights": None}
    if not memory.get("mechanisms"):
        return {**base, "status": "no_memory", "memory_id": memory.get("memory_id"), "family_weights": None}
    weights: dict[str, float] = {}
    inputs: dict[str, Any] = {}
    # the probes depend on the grammar only: equal memory and grammar give equal priors in any campaign
    probe_seed = grammar.grammar_sha256(g)
    for fam in _families(g):
        penalties = []
        for i in range(LEARNING_PROBES):
            cand = grammar.sample(grammar.rng_for(probe_seed, "learning", fam, i), g, family=fam)
            spec, problems = grammar.to_spec(tpl_spec, cand, g, strategy_id="SF-EVO-PROBE")
            if spec is None or problems:
                continue
            ident = mechanism_memory.identity(spec)
            penalties.append(float(mechanism_memory.candidate_guidance(memory, ident)["penalty"]))
        penalty = sum(penalties) / len(penalties) if penalties else 0.0
        weights[fam] = round(max(1.0 - penalty, LEARNING_FLOOR), 6)
        inputs[fam] = {"probes": len(penalties), "penalty": round(penalty, 6)}
    return {**base, "status": "applied", "memory_id": memory["memory_id"], "policy_sha256": memory["policy_sha256"],
            "tries": memory["tries"], "family_weights": weights, "inputs": inputs,
            "probe_seed": probe_seed}  # fmt: skip


def learning_cohort(evo: Mapping[str, Any], content: Mapping[str, Any]) -> dict[str, Any]:
    """SF2.2 (audit F19): what must be EQUAL for one campaign's search evidence to inform another's priors: the
    research schema, fitness and screening settings, template, staged cost documents (base + stressed), style, gap
    policy, grammar extensions and the search partition (engine and benchmark semantics follow the schema)."""
    cfg = evo.get("config") or {}
    edge = evo.get("edge") or {}
    return {"schema": cfg.get("research_schema"), "fitness": cfg.get("fitness"), "template": evo.get("template"),
            "costs": dict(evo.get("costs") or {}), "style": (content.get("generation") or {}).get("style"),
            "gap_policy": evo.get("gap_policy"), "session_ranges": bool((cfg.get("mechanisms") or {}).get(
                "session_ranges")),
            "edge": {k: edge.get(k) for k in ("format", "l2_seeds", "l3_seeds", "l3_threshold", "quarter_min_trades")},
            "search": dict((evo.get("partition") or {}).get("search") or {}),
            "min_trades": cfg.get("min_trades"),
            # Market Intelligence: price-only and regime campaigns never inform each other (absent = price only)
            **({"information": cfg["information"], "feature_sets": list(cfg.get("feature_sets") or [])}
               if cfg.get("information") else {}),
            **({"selection_policy": cfg["selection_policy"]} if cfg.get("selection_policy") else {}),
            **({"min_history_bars": cfg["min_history_bars"]} if cfg.get("min_history_bars") else {})}  # fmt: skip


def search_learning_priors(session: Session, key: str, tpl: str, g: Any,
                           cohort: Mapping[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """SF2.1 search-window learning (frozen at initialisation): structured signals per grammar family from the
    screening members of EARLIER campaigns that evolved the same template with fitness /2. Every input is a
    search-partition screening entry (``EvolutionMember`` rows; the selection look lives in ``EvolutionGeneration``
    and is never read). Signals: benchmark underperformance (feasible members with ``edge <= 0``), insufficient sample
    (infeasible members), weak sub-period stability (insufficient or negative ``period_edge``), directional
    concentration (``drift_dependent``) and cost sensitivity (positive base net, negative stressed expectancy). Only the
    benchmark-underperformance share steers the draws: weight = max(1 - share x min(1, n / FULL_WEIGHT), floor). A
    preference only: nothing is excluded, no count, rule, partition or gate changes."""
    from maq_api.db.models import EvolutionMember
    from maq_api.research import campaigns

    base: dict[str, Any] = {
        "format": SEARCH_LEARNING_FORMAT, "source": SEARCH_LEARNING, "floor": LEARNING_FLOOR,
        **({"cohort": dict(cohort), "cohort_rule": "techi-sf22-learning-cohort/1: only campaigns with an equal "
            "cohort contribute; any other history contributes 0"} if cohort is not None else {}),
        "provenance": "search-partition screening entries [2024-01-15, 2025-01-01) of earlier fitness /2 campaigns of "
                      "the same template; no selection look, formal, robustness, validation or hold-out datum"}  # fmt: skip
    rows = list(session.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key != key,
                                                              EvolutionMember.status == "screened")))  # fmt: skip
    keys = sorted({r.campaign_key for r in rows})
    eligible: set[str] = set()
    for ck in keys:
        try:
            pop = campaigns.latest(session, ck)[1].get("population") or {}
        except Exception:  # noqa: S112 - an unreadable campaign contributes nothing (fail closed)
            continue
        part = pop.get("partition") or {}
        if (pop.get("template") == tpl and fitness_format(pop) == fit.FITNESS_FORMAT_V2
                and str((part.get("search") or {}).get("end") or "9") <= _iso(SEARCH_END)):  # fmt: skip
            if cohort is not None:  # SF2.2 (F19): only an aligned cohort informs the priors (else it contributes 0)
                try:
                    other = learning_cohort(pop, campaigns.latest(session, ck)[1])
                except Exception:  # noqa: S112 - an unreadable campaign contributes nothing (fail closed)
                    continue
                if other != dict(cohort):
                    continue
            elif is_sf22(pop):
                continue  # an SF2.1 campaign never learns from SF2.2 evidence (other semantics)
            eligible.add(ck)
    stats: dict[str, dict[str, int]] = {}
    for r in rows:
        obj = r.objectives or {}
        if r.campaign_key not in eligible or obj.get("format") != fit.FITNESS_FORMAT_V2 or obj.get("duplicate_of"):
            continue  # a behavioural duplicate (F3) repeats its representative's observation: counted once
        fam = _family_of_row(r) if cohort is not None else str((r.candidate or {}).get("family") or "unknown")
        st = stats.setdefault(fam, {"members": 0, "feasible": 0, "benchmark_underperformance": 0,
                                    "insufficient_sample": 0, "weak_period_stability": 0,
                                    "directional_concentration": 0, "cost_sensitivity": 0})  # fmt: skip
        diag, values = obj.get("diagnostics") or {}, obj.get("objectives") or {}
        st["members"] += 1
        if not obj.get("feasible"):
            st["insufficient_sample"] += 1
            continue
        st["feasible"] += 1
        st["benchmark_underperformance"] += int(float(values.get("edge", -8.0)) <= 0.0)
        st["weak_period_stability"] += int(diag.get("period_evidence") != "sufficient"
                                           or float(values.get("period_edge", -8.0)) < 0.0)  # fmt: skip
        st["directional_concentration"] += int(bool(diag.get("drift_dependent")))
        st["cost_sensitivity"] += int((diag.get("base_net") or 0) > 0 > float(values.get("expectancy_r", 0.0)))
    if not stats:
        return {**base, "status": "no_memory", "campaigns": sorted(eligible), "family_weights": None}
    weights: dict[str, float] = {}
    for fam in _families(g):
        found = stats.get(fam)
        if not found or not found["feasible"]:
            weights[fam] = 1.0
            continue
        share = found["benchmark_underperformance"] / found["feasible"]
        shrink = min(1.0, found["feasible"] / SEARCH_LEARNING_FULL_WEIGHT)
        weights[fam] = round(max(1.0 - share * shrink, LEARNING_FLOOR), 6)
    return {**base, "status": "applied", "campaigns": sorted(eligible), "signals": stats, "family_weights": weights,
            "memory_id": hashlib.sha256(_canonical({"c": sorted(eligible), "s": stats})).hexdigest()[:16]}  # fmt: skip


def _sampling_weights(evo: Mapping[str, Any], families: Sequence[str]) -> dict[str, float] | None:
    """The family preference of random and immigrant draws: learning weights x the latest director weights (None:
    the uniform archetype draw of the grammar). SF2.2: always a family draw (uniform over the selected families x
    the operator's soft preferences), so that turning learning on or off changes only the learned factor (audit:
    learning used to switch the draw from archetype-uniform to family-uniform)."""
    learned = ((evo.get("learning") or {}).get("family_weights")) or None
    directed = ((evo.get("director") or {}).get("weights")) or None
    if is_sf22(evo):
        prefs = (evo["config"]["mechanisms"].get("preferences")) or {}
        return {f: float(prefs.get(f, 1.0)) * float((learned or {}).get(f, 1.0)) * float((directed or {}).get(f, 1.0))
                for f in families}  # fmt: skip
    if learned is None and directed is None:
        return None
    return {f: float((learned or {}).get(f, 1.0)) * float((directed or {}).get(f, 1.0)) for f in families}


def _draw(rng: Any, g: Any, weights: Mapping[str, float] | None) -> tuple[str | None, dict[str, Any]]:
    from maq_api.evolution import grammar

    if weights is None:
        return None, grammar.sample(rng, g)
    fams = sorted(weights)
    fam = rng.choices(fams, weights=[weights[f] for f in fams])[0]
    return fam, grammar.sample(rng, g, family=fam)


def _operator_weights(evo: Mapping[str, Any], parent: Mapping[str, Any] | None) -> dict[str, float] | None:
    from maq_api.evolution import operators

    learned = ((evo.get("learning") or {}).get("family_weights")) or None
    if learned is None or parent is None:
        return None
    return operators.learned_weights(1.0 - float(learned.get(str(parent.get("family")), 1.0)))


def _director_wait(content: dict[str, Any], ai_available: bool, now: datetime) -> tuple[bool, bool]:
    """(waiting, changed): the next generation waits for an open director request; a request still pending while the
    AI generation is closed is withdrawn (refused, never paid) so the evolution never stalls on it."""
    evo = content["population"]
    rounds = ((evo.get("director") or {}).get("rounds")) or []
    rid = rounds[-1].get("request") if rounds else None
    if not rid:
        return False, False
    req = next((r for r in content.get("ai") or [] if r.get("id") == rid), None)
    if req is None or req.get("status") not in ("pending", "running"):
        return False, False
    if req["status"] == "pending" and not ai_available:
        req.update(status="refused", error="the AI generation is unavailable: the director round continues without "
                                           "AI seeds", finished_at=_iso(now))  # fmt: skip
        rounds[-1]["ai"] = "unavailable"
        return False, True
    return True, False


def _direct(session: Session, key: str, content: dict[str, Any], now: datetime, ai_available: bool) -> list[str]:
    """SF2-10: one director round after a closed generation (search-partition screening aggregates only)."""
    from maq_api.research import campaigns, firewall

    evo = content["population"]
    state = evo["director"]
    cfg = evo["config"]["director"]
    nxt = int(evo["generation"])
    if not dr.due(nxt, cfg) or any(r["after_generation"] == nxt - 1 for r in state["rounds"]):
        return []
    _, spec = _template(session, content)
    families = _families(_grammar(content, spec))
    members = [{"family": _family_of_row(m) if is_sf22(evo) else (m.candidate or {}).get("family"),
                "niche": m.niche, "generation": m.generation,
                "feasible": bool((m.objectives or {}).get("feasible")),
                "objectives": (m.objectives or {}).get("objectives") or {},
                "diagnostics": (m.objectives or {}).get("diagnostics") or {}}
               for m in _members(session, key) if m.status == "screened" and not duplicate_of(m)]  # fmt: skip
    analysis = dr.analyse(members, evo["history"], families, nxt - 1,
                          history_keys=fit.HISTORY_KEYS_V2 if is_v2(evo) else None)
    rnd: dict[str, Any] = {"round": len(state["rounds"]) + 1, "after_generation": nxt - 1,
                           "analysis_sha256": dr.sha256(analysis), "diagnosis": analysis["diagnosis"],
                           "directions": analysis["directions"], "population": analysis["population"],
                           "at": _iso(now), "ai": "not_configured" if not cfg["ai_rounds"] else None}  # fmt: skip
    state["weights"] = dr.family_weights(analysis["directions"], families) if analysis["directions"] else None
    asked = sum(1 for r in state["rounds"] if r.get("request"))
    if cfg["ai_rounds"]:
        if not analysis["directions"]:
            rnd["ai"] = "not_needed"
        elif asked >= int(cfg["ai_rounds"]):
            rnd["ai"] = "round_limit"
        elif not ai_available:
            rnd["ai"] = "unavailable"
        elif not campaigns.is_v8(content):  # the direction block travels only in a techi-generator/8 or /9 request
            rnd["ai"] = "generator_not_v8"
        else:
            intel = {"format": campaigns.INTELLIGENCE_FORMAT,
                     "evolution_direction": dr.block(analysis, int(cfg["candidates"]))}  # fmt: skip
            try:
                firewall.check({"intelligence": intel}, "generator")
            except firewall.FirewallRefused as error:
                rnd["ai"] = f"refused_by_firewall:{error.code}"
            else:
                req = campaigns._ai_request(key, campaigns.DIRECTOR_KIND, str(evo["template"]), int(cfg["candidates"]),
                                            now, source=f"direction:{rnd['round']}")  # fmt: skip
                req["intelligence"] = intel
                content.setdefault("ai", []).append(req)
                rnd.update(ai="queued", request=req["id"])
    state["rounds"].append(rnd)
    return [f"evolution:direction:{rnd['round']}"]


def _director_seeds(session: Session, content: dict[str, Any]) -> list[dict[str, Any]]:
    """The accepted candidates of answered director requests not yet used (marked, so each seeds once)."""
    evo = content["population"]
    out: list[dict[str, Any]] = []
    for rnd in ((evo.get("director") or {}).get("rounds")) or []:
        if not rnd.get("request") or "seeded" in rnd:
            continue
        req = next((r for r in content.get("ai") or [] if r.get("id") == rnd["request"]), None)
        if req is None or req.get("status") in ("pending", "running"):
            continue
        found = child_proposals(session, str(req["child"])) if req.get("status") == "done" and req.get("child") else []
        rnd["seeded"] = len(found)
        out.extend(found)
    return out


def _submit_generation(session: Session, key: str, content: dict[str, Any], store: Any, now: datetime,
                       actor: str | None) -> int:  # fmt: skip
    """Build the generation's offspring (generation 0: seeds + random samples), dedup against every member of the
    campaign, write the batch files to the store and submit the screening jobs. Returns the number submitted."""
    from maq_api.evolution import grammar, operators
    from maq_api.research import jobs

    evo = content["population"]
    cfg = evo["config"]
    gen = int(evo["generation"])
    ledger = acc.Ledger.from_dict(evo["ledger"])
    _, tpl_spec = _template(session, content)
    g = _grammar(content, tpl_spec)
    screened = ledger.screened + ledger.screen_errors
    room = min(int(cfg["population"]), int(cfg["max_evaluations"]) - screened)
    if room <= 0:
        return 0
    known = _known(session, key)
    survivors = [m for m in _members(session, key) if m.member_key in set(evo["survivors"])]
    ranked = sel.rank([_member_view(m) for m in survivors], _keys(evo), robust=_robust(evo),
                      secondary=_secondary(evo)) if survivors else []  # fmt: skip
    by_key = {m.member_key: m for m in survivors}
    offspring: list[dict[str, Any]] = []
    keys: set[str] = set()
    counts = {"generated": 0, "invalid": 0, "duplicate": 0, "mutations": 0, "crossovers": 0, "immigrants": 0,
              "ai_generated": 0}  # fmt: skip
    seeds: list[tuple[str, dict[str, Any]]] = []
    if gen == 0 and research_mode(content) == "hybrid_evolution":
        seeds = [("ai_seed", c) for c in _hybrid_seeds(session, content)]
    if evo.get("director") is not None:  # SF2-10: the answered director round's candidates (screened like any member)
        seeds += [("director_seed", c) for c in _director_seeds(session, content)]
    weights = _sampling_weights(evo, _families(g))
    sf22 = is_sf22(evo)
    mech = evo["config"].get("mechanisms") if sf22 else None
    lineage = {m.member_key: _family_of_row(m) for m in survivors}
    draws: dict[str, Any] = {"operators": {}, "families": {}, "weights": weights, "refused": {},
                             **({"policy": OPERATOR_POLICY_V22} if sf22 else {}),
                             "learning": (evo.get("learning") or {}).get("memory_id"),
                             "director_round": len(((evo.get("director") or {}).get("rounds")) or []) or None}  # fmt: skip
    attempt = 0
    cand: dict[str, Any] | None
    while len(offspring) < room and attempt < MAX_ATTEMPTS_FACTOR * room:
        rng = grammar.rng_for(evo["seed"], gen, attempt)
        attempt += 1
        parents: list[str] = []
        if seeds:
            origin, cand = seeds.pop(0)
            counts["ai_generated"] += 1
        elif gen == 0 or not ranked or rng.random() < float(cfg["immigrants"]):
            fam, cand = _draw(rng, g, weights)
            origin = "random" if gen == 0 else "immigrant"
            if fam is not None:
                draws["families"][fam] = draws["families"].get(fam, 0) + 1
        elif sf22:  # F06: crossover with its probability, then mutation with its probability; neither = reproduction
            a = sel.tournament(rng, ranked)
            parents = [str(a["id"])]
            pa = by_key[str(a["id"])].candidate
            crossed = len(ranked) > 1 and rng.random() < float(cfg["crossover_rate"])
            mutated = rng.random() < float(cfg["mutation_rate"])
            if not crossed and not mutated:
                draws["operators"]["reproduction"] = draws["operators"].get("reproduction", 0) + 1
                continue
            cand = dict(pa) if pa is not None else None
            if crossed:
                b = sel.tournament(rng, ranked)
                parents.append(str(b["id"]))
                cand = operators.crossover(rng, pa, by_key[str(b["id"])].candidate, g)
                counts["crossovers"] += 1
                draws["operators"]["crossover"] = draws["operators"].get("crossover", 0) + 1
            if mutated and cand is not None:
                op, cand = operators.mutate_with_name(rng, cand, g, _operator_weights(evo, cand))
                draws["operators"][op] = draws["operators"].get(op, 0) + 1
            if mutated:
                counts["mutations"] += 1
            origin = "crossover" if crossed else "mutation"
        else:
            draw = rng.random()
            a = sel.tournament(rng, ranked)
            parents = [str(a["id"])]
            pa = by_key[str(a["id"])].candidate
            if draw < float(cfg["crossover_rate"]) and len(ranked) > 1:
                b = sel.tournament(rng, ranked)
                parents.append(str(b["id"]))
                origin, cand = "crossover", operators.crossover(rng, pa, by_key[str(b["id"])].candidate, g)
                counts["crossovers"] += 1
            else:
                op, cand = operators.mutate_with_name(rng, pa, g, _operator_weights(evo, pa))
                origin = "mutation"
                counts["mutations"] += 1
                draws["operators"][op] = draws["operators"].get(op, 0) + 1
        counts["generated"] += 1
        if origin == "immigrant":
            counts["immigrants"] += 1
        if cand is None or grammar.validate(cand, g):
            counts["invalid"] += 1
            continue
        cls: dict[str, Any] | None = None
        if sf22:  # F04 / F05 / F07: classify from the rules, then the hard structural constraints
            from maq_api.evolution import classify

            cls = classify.classify(cand, g)
            refusal = structure_problem(cls, mech or {})
            if refusal is not None:
                counts["invalid"] += 1
                draws["refused"][refusal] = draws["refused"].get(refusal, 0) + 1
                continue
            cand = {**cand, "family": cls["primary"]}
        spec, problems = grammar.to_spec(tpl_spec, cand, g, strategy_id=f"SF-EVO-{key.upper().replace('RC-', 'RC')}")
        if spec is None or problems:
            counts["invalid"] += 1
            continue
        if sf22:  # F02: simultaneous opposite signals abstain (a techi-strategy/2 element; refused natively)
            spec = conflict_spec(spec)
            if spec is None:
                counts["invalid"] += 1
                draws["refused"]["conflict_spec"] = draws["refused"].get("conflict_spec", 0) + 1
                continue
        ident = grammar.identity(spec)
        fp = str(ident["fingerprint"])
        if fp in known or fp in keys:
            counts["duplicate"] += 1
            continue
        keys.add(fp)
        item = {"key": fp, "version_id": ident["version_id"], "origin": origin, "parents": parents,
                "niche": str(ident["mechanism"])[:200], "spec": spec, "candidate": cand}
        if cls is not None:
            from maq_api.evolution import classify

            item["niche"] = classify.niche(cls)
            item["classification"] = {**compact_classification(cls),
                                      "ancestry": sorted({lineage.get(p_, "seed") for p_ in parents}) or ["seed"]}
        offspring.append(item)
    evo["ledger"] = ledger.add(**counts).to_dict()
    evo["draws"] = draws  # provenance of this generation's draws (recorded with the generation when it closes)
    if not offspring:
        return 0
    pending: list[dict[str, Any]] = []
    meta: list[dict[str, Any]] = []
    size = int(cfg["batch_size"])
    for i in range(0, len(offspring), size):
        chunk = offspring[i:i + size]
        raw = _canonical({"format": "techi-screen-batch/1", "specs": [o["spec"] for o in chunk]})
        sha = hashlib.sha256(raw).hexdigest()
        store.ensure_screen_batch(sha, raw)
        job = jobs.submit(session, {"format": "techi-research-job/1", "kind": "screen", "batch": sha,
                                    "dataset": evo["partition"]["dataset"], "costs": evo["costs"],
                                    "window": evo["partition"]["search"], "purpose": "search",
                                    "seed": _seed(_stream_key(key, evo), gen, i), "limits": {"max_specs": len(chunk),
                                                                           "max_seconds": SCREEN_SECONDS},
                                    **({"gap_policy": evo["gap_policy"]} if evo.get("gap_policy") else {}),
                                    **({"features": evo["features"]} if evo.get("features") else {}), **_screen_fitness(evo)},
                          operator_id=actor if actor and len(actor) == 32 else None)  # fmt: skip
        pending.append({"job": job.spec_sha256, "batch": sha, "generation": gen, "purpose": "search"})
        # the canonical candidates travel with the pending generation only (cleared once collected) so that the
        # members keep them for mutation and crossover
        meta.extend({k: o[k] for k in ("key", "version_id", "origin", "parents", "niche", "candidate",
                                       "classification") if k in o} for o in chunk)
    evo["pending"], evo["offspring"] = pending, meta
    return len(offspring)


def structure_problem(cls: Mapping[str, Any], mech: Mapping[str, Any]) -> str | None:
    """SF2.2 (F07): why a classified candidate violates the campaign's hard structure (None: it does not)."""
    from maq_api.evolution import classify

    if cls.get("identical_sides"):
        return "identical_buy_sell_rules"
    per_side = cls.get("per_side") or {}
    if any(v.get("primary") == classify.UNCLASSIFIED for v in per_side.values()) or not per_side:
        return "no_recognised_entry_trigger"
    allowed = set(mech.get("families") or MECHANISM_FAMILIES)
    if any(v.get("primary") not in allowed for v in per_side.values()):
        return "family_outside_selection"
    sides = sorted(per_side)
    direction = mech.get("direction", "any")
    if (direction == "long_only" and sides != ["buy"]) or (direction == "short_only" and sides != ["sell"]) or (
            direction == "two_sided" and sides != ["buy", "sell"]):  # fmt: skip
        return "direction_policy"
    return None


def compact_classification(cls: Mapping[str, Any]) -> dict[str, Any]:
    return {k: cls[k] for k in ("format", "primary", "families", "triggers", "contexts", "sides", "exit_style",
                                "ambiguous")}  # fmt: skip


def conflict_spec(spec: Mapping[str, Any]) -> dict[str, Any] | None:
    """F02: the specification with ``entry_conflict: abstain`` (a techi-strategy/2 element: a /1 version becomes /2;
    /3 keeps its format). None when the result does not load."""
    from maq_api.factory import spec as strategy_spec

    out = dict(spec)
    out["entry_conflict"] = "abstain"
    if out.get("format") == strategy_spec.FORMAT:
        out["format"] = strategy_spec.FORMAT_V2
    try:
        return strategy_spec.load(out).model_dump(mode="json", exclude_none=True)
    except ValueError:
        return None


def _family_of_row(row: Any) -> str:
    """A member's family: its SF2.2 classification when present (derived from the rules), else the stored label."""
    cls = ((row.objectives or {}).get("classification")) if row is not None else None
    if isinstance(cls, Mapping) and cls.get("primary"):
        return str(cls["primary"])
    return str(((row.candidate or {}) if row is not None else {}).get("family") or "unknown")


def _collect(session: Session, key: str, evo: dict[str, Any], store: Any, rows: Mapping[str, Any],
             now: datetime) -> None:  # fmt: skip
    """Insert the screened members of the finished jobs (idempotent; a failed job's specs count as screen errors)."""
    from maq_api.db.models import EvolutionMember
    from maq_api.evolution import grammar

    cfg = evo["config"]
    known = _known(session, key)
    meta = {m["version_id"]: m for m in evo.get("offspring") or []}
    ledger = acc.Ledger.from_dict(evo["ledger"])
    screened = errors = 0
    behaviour = dict(evo["behaviour"]) if evo.get("behaviour") else None
    seen: dict[str, str] = {}  # behaviour signature -> representative member key
    grouped: set[str] = set()
    niches: dict[str, set[str]] = {}  # F13: behaviour signature -> the niches already represented or archived
    sf22 = is_sf22(evo)
    if behaviour is not None:
        for row in _members(session, key):  # in insertion order: the first one is the representative
            sig = behaviour_signature(row.metrics) if row.status == "screened" else None
            if sig is None:
                continue
            if sig in seen:
                grouped.add(sig)
                if (row.objectives or {}).get("archived"):
                    niches.setdefault(sig, set()).add(row.niche)
            else:
                seen[sig] = row.member_key
                niches.setdefault(sig, set()).add(row.niche)
    for p in evo["pending"]:
        job = rows[p["job"]]
        raw = store.screen_batch(p["batch"])
        specs = json.loads(raw)["specs"] if raw else []
        results = {str(r.get("spec_sha256")): r for r in ((job.result or {}).get("results") or [])} \
            if job.state == "succeeded" else {}  # fmt: skip
        for spec in specs:
            ident = grammar.identity(spec)
            m = meta.get(str(ident["version_id"]))
            if m is None or m["key"] in known:
                continue
            entry = results.get(str(ident["version_id"]))
            status = "screened" if entry and entry.get("status") == "ok" else "error"
            scorer = fit.objectives_v2 if is_v2(evo) else fit.objectives
            objectives = scorer(entry or {"status": "error"}, complexity=_complexity(spec_candidate(spec)),
                                min_trades=int(cfg["min_trades"])) if status == "screened" else None  # fmt: skip
            if behaviour is not None and objectives is not None:
                sig = behaviour_signature((entry or {}).get("scenarios"))
                if sig is None:
                    behaviour["no_trade"] = int(behaviour["no_trade"]) + 1
                elif sig in seen:
                    objectives = {**objectives, "duplicate_of": seen[sig]}
                    behaviour["duplicates"] = int(behaviour["duplicates"]) + 1
                    if sig not in grouped:
                        grouped.add(sig)
                        behaviour["groups"] = int(behaviour["groups"]) + 1
                    kept = niches.setdefault(sig, set())
                    # F13: a structurally different twin (another niche) is ARCHIVED (recoverable for a later,
                    # predeclared window), bounded per signature; never selected on the window it is identical on
                    if sf22 and m["niche"] not in kept and len(kept) < ARCHIVE_PER_SIGNATURE:
                        kept.add(m["niche"])
                        objectives = {**objectives, "archived": True}
                        behaviour["archived"] = int(behaviour.get("archived", 0)) + 1
                else:
                    seen[sig] = m["key"]
                    niches.setdefault(sig, set()).add(m["niche"])
            if objectives is not None and m.get("classification"):
                objectives = {**objectives, "classification": m["classification"]}
            session.add(EvolutionMember(campaign_key=key, member_key=m["key"], version_id=m["version_id"],
                                        generation=int(p["generation"]), origin=m["origin"], niche=m["niche"],
                                        parents=list(m["parents"]), spec=spec, candidate=m.get("candidate"),
                                        screen_job_id=job.id, status=status,
                                        metrics=(entry or {}).get("scenarios") if status == "screened" else
                                        {"error": (entry or {}).get("error") or job.error or job.state},
                                        objectives=objectives, created_at=now))  # fmt: skip
            known.add(m["key"])
            screened += status == "screened"
            errors += status == "error"
    session.flush()
    evo["ledger"] = ledger.add(screened=screened, screen_errors=errors).to_dict()
    if behaviour is not None:
        evo["behaviour"] = behaviour
    _edge_telemetry(evo, rows)


def _edge_telemetry(evo: dict[str, Any], rows: Mapping[str, Any]) -> None:
    """SF2.1: add the finished jobs' benchmark telemetry (random-strategy simulations are NOT hypotheses: they never
    enter the trial ledger; recorded separately so their cost stays visible)."""
    if not is_v2(evo) or not evo.get("edge"):
        return
    tele = dict(evo["edge"].get("telemetry") or {})
    for job in rows.values():
        block = (job.result or {}).get("fitness") if job is not None and job.state == "succeeded" else None
        if not isinstance(block, Mapping):
            continue
        tele["jobs"] = int(tele.get("jobs", 0)) + 1
        for name in ("level1_only", "level2", "level3", "benchmark_simulations"):
            tele[name] = int(tele.get(name, 0)) + int(block.get(name) or 0)
        tele["benchmark_seconds"] = round(float(tele.get("benchmark_seconds", 0.0))
                                          + float(block.get("benchmark_seconds") or 0.0), 3)  # fmt: skip
    evo["edge"] = {**evo["edge"], "telemetry": tele}


def spec_candidate(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The complexity view of a full spec (entries, indicators, exits) for the parsimony objective."""
    exits = dict(spec.get("exits") or {})
    man = {"trailing_atr": exits.get("trailing_atr"), "breakeven_trigger_atr": exits.get("breakeven"),
           "exit_when": list((exits.get("exit_when") or {}).values())}  # fmt: skip
    windows = ((spec.get("filters") or {}).get("time_window")) or []
    return {"entries": spec.get("entries") or [], "indicators": list(spec.get("indicators") or {}),
            "exits": {"management": man}, "time_windows": windows if isinstance(windows, list) else [windows]}


def _close_generation(session: Session, key: str, evo: dict[str, Any], now: datetime,
                      force_stop: str | None = None) -> None:  # fmt: skip
    """Select the survivors (NSGA-II + niche cap over survivors and the new members), record the generation, decide
    whether to stop; on a stop, freeze the finalists BEFORE any selection look."""
    from maq_api.db.models import EvolutionGeneration

    cfg = evo["config"]
    gen = int(evo["generation"])
    rows = _members(session, key)
    current = [m for m in rows if m.status == "screened" and not duplicate_of(m)
               and (m.generation == gen or m.member_key in set(evo["survivors"]))]  # fmt: skip
    v2 = is_v2(evo)
    survivors = sel.select_survivors([_member_view(m) for m in current], int(cfg["population"]),
                                     niche_cap=float(cfg["niche_cap"]), keys=_keys(evo), robust=_robust(evo),
                                     secondary=_secondary(evo))  # fmt: skip
    if v2:
        summary = sel.generation_summary_v2(survivors, int(cfg["population"])) if survivors else {}
    else:
        summary = sel.generation_summary(survivors) if survivors else {}
    draws = evo.pop("draws", None)
    exists = session.scalar(select(func.count()).select_from(EvolutionGeneration).where(
        EvolutionGeneration.campaign_key == key, EvolutionGeneration.generation == gen,
        EvolutionGeneration.kind == "generation"))  # fmt: skip
    if not exists and (current or force_stop is None):
        session.add(EvolutionGeneration(campaign_key=key, generation=gen, kind="generation", seed=str(evo["seed"]),
                                        population=[{"id": s["id"], "front": s.get("front"),
                                                     "crowding": _finite(s.get("crowding"))} for s in survivors],
                                        ledger=dict(evo["ledger"]),
                                        stats={**summary, **({"draws": draws} if draws else {})},
                                        created_at=now))  # fmt: skip
        session.flush()
        evo["history"] = [*evo["history"], {"generation": gen, **summary, **({"draws": draws} if draws else {})}]
    evo["survivors"] = [str(s["id"]) for s in survivors]
    ledger = acc.Ledger.from_dict(evo["ledger"])
    hours = (now - _at(evo["started_at"])).total_seconds() / 3600.0
    stop = force_stop
    if stop is None:
        if gen + 1 >= int(cfg["generations"]):
            stop = "generation_limit"
        elif ledger.screened + ledger.screen_errors >= int(cfg["max_evaluations"]):
            stop = "evaluation_limit"
        elif hours >= float(cfg["max_hours"]):
            stop = "time_limit"
        elif sel.stagnated(evo["history"], int(cfg["patience"]),
                           keys=fit.HISTORY_KEYS_V2 if v2 else sel.HISTORY_KEYS):  # fmt: skip
            stop = "stagnation"
    if stop is None:
        evo["generation"] = gen + 1
        return
    evo["stop"] = {"reason": stop, "at": _iso(now), "generation": gen}
    feasible = [_member_view(m) for m in rows if m.status == "screened" and not duplicate_of(m)]
    admission = evo.get("finalist_rule")
    if admission:  # F2: only search-positive members are admitted (never filled with ineligible ones)
        eligible = {m.member_key for m in rows if finalist_eligible(m)}
        feasible = [{**f, "feasible": f["id"] in eligible} for f in feasible]
    chosen = sel.finalists(feasible, int(cfg["finalists"]), niche_cap=float(cfg["niche_cap"]), keys=_keys(evo),
                           robust=_robust(evo), secondary=_secondary(evo))  # fmt: skip
    frozen = [{"id": c["id"], "version_id": c["version_id"], "niche": c["niche"], "origin": c["origin"],
               "front": c.get("front"), "objectives": c["objectives"]} for c in chosen]  # fmt: skip
    digest = hashlib.sha256(_canonical(frozen)).hexdigest()
    admitted = sum(1 for f in feasible if f["feasible"]) if admission else None
    session.add(EvolutionGeneration(campaign_key=key, generation=gen, kind="finalists", seed=digest,
                                    population=frozen, ledger=dict(evo["ledger"]),
                                    stats={"stop": stop, "frozen_sha256": digest,
                                           **({"finalist_rule": admission, "eligible": admitted}
                                              if admission else {})},
                                    created_at=now))  # fmt: skip
    session.flush()
    evo["finalists"] = {"frozen_sha256": digest, "members": frozen, "at": _iso(now),
                        **({"eligible": admitted} if admission else {})}
    evo["ledger"] = ledger.add(finalists=len(frozen)).to_dict()
    evo["phase"] = "finalists" if frozen else "complete"
    if not frozen and admission:
        evo["outcome"] = {"result": "no_eligible_finalist", "ineligible": sum(1 for m in rows if m.status ==
                                                                              "screened" and not duplicate_of(m)),
                          "detail": "no screened candidate met the finalist admission rule on the search partition "
                                    "(positive stressed net, expectancy and confirmation edge)"}  # fmt: skip
    elif not frozen:
        evo["outcome"] = {"result": "no_feasible_finalist", "detail": "no screened candidate met the feasibility floor"}


def _finite(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and math.isfinite(float(value)) else None


def _start_selection(session: Session, key: str, content: dict[str, Any], store: Any, now: datetime,
                     actor: str | None) -> None:  # fmt: skip
    """The ONE recorded look at the selection partition, for the frozen finalists only."""
    from maq_api.db.models import EvolutionMember
    from maq_api.research import jobs

    evo = content["population"]
    keys = [f["id"] for f in evo["finalists"]["members"]]
    rows = {m.member_key: m for m in session.scalars(select(EvolutionMember).where(
        EvolutionMember.campaign_key == key, EvolutionMember.member_key.in_(keys)))}  # fmt: skip
    specs = [rows[k].spec for k in keys]
    raw = _canonical({"format": "techi-screen-batch/1", "specs": specs})
    sha = hashlib.sha256(raw).hexdigest()
    store.ensure_screen_batch(sha, raw)
    job = jobs.submit(session, {"format": "techi-research-job/1", "kind": "screen", "batch": sha,
                                "dataset": evo["partition"]["dataset"], "costs": evo["costs"],
                                "window": evo["partition"]["selection"], "purpose": "selection",
                                "seed": _seed(_stream_key(key, evo), "selection"), "limits": {"max_specs": len(specs),
                                                                            "max_seconds": SCREEN_SECONDS},
                                **({"gap_policy": evo["gap_policy"]} if evo.get("gap_policy") else {}),
                                **({"features": evo["features"]} if evo.get("features") else {}), **_screen_fitness(evo)},
                      operator_id=actor if actor and len(actor) == 32 else None)  # fmt: skip
    evo["pending"] = [{"job": job.spec_sha256, "batch": sha, "generation": evo["generation"], "purpose": "selection"}]
    evo["phase"] = "selection"


def selection_passes(entry: Mapping[str, Any], floor: int, *, rule: str = SELECTION_RULE) -> bool:
    """The campaign's pre-registered selection rule on one selection-partition screening entry (never tuned after the
    look): ``SELECTION_RULE`` (/1) or ``SELECTION_RULE_V2`` (/1 plus a positive worst-scenario confirmation edge)."""
    stress = ((entry.get("scenarios") or {}).get("combined_stress")) or {}
    ok = bool(entry.get("status") == "ok" and (stress.get("net") or 0) > 0 and (stress.get("expectancy_r") or 0) > 0
              and int(stress.get("trades") or 0) >= floor)  # fmt: skip
    if rule == SELECTION_RULE_V2:
        worst = _finite((entry.get("edge") or {}).get("worst_edge_z"))
        ok = ok and worst is not None and worst > 0.0
    return ok


def _finish_selection(session: Session, key: str, content: dict[str, Any], store: Any, rows: Mapping[str, Any],
                      now: datetime, actor: str | None) -> dict[str, Any]:  # fmt: skip
    """Apply the pre-registered selection rule, record the look, register the selected finalists as the campaign's
    generated versions (existing registry and formal evaluation). Selection outcomes never reach the population."""
    from maq_api.db.models import EvolutionGeneration, EvolutionMember
    from maq_api.factory import candidates as cands
    from maq_api.factory import registry

    evo = content["population"]
    cfg = evo["config"]
    [p] = evo["pending"]
    job = rows[p["job"]]
    results = {str(r.get("spec_sha256")): r for r in ((job.result or {}).get("results") or [])} \
        if job.state == "succeeded" else {}  # fmt: skip
    part = evo["partition"]
    search_days = (_at(part["search"]["end"]) - _at(part["search"]["start"])).days or 1
    sel_days = (_at(part["selection"]["end"]) - _at(part["selection"]["start"])).days or 1
    floor = math.ceil(int(cfg["min_trades"]) * sel_days / search_days)
    looks, selected = [], []
    rule = str(evo.get("selection_rule") or SELECTION_RULE)
    for f in evo["finalists"]["members"]:
        entry = results.get(str(f["version_id"])) or {}
        stress = ((entry.get("scenarios") or {}).get("combined_stress")) or {}
        ok = selection_passes(entry, floor, rule=rule) if rule == SELECTION_RULE_V2 else selection_passes(entry, floor)
        look = {"id": f["id"], "version_id": f["version_id"], "status": entry.get("status") or job.state,
                "selected": ok, "stress": {k: stress.get(k) for k in ("trades", "net", "expectancy_r",
                                                                      "profit_factor", "max_drawdown")}}  # fmt: skip
        if rule == SELECTION_RULE_V2:
            block = entry.get("edge") or {}
            look["edge"] = {"worst_edge_z": block.get("worst_edge_z"), "period_edge_z": block.get("period_edge_z"),
                            "level": block.get("level"), "status": block.get("status")}  # fmt: skip
        looks.append(look)
        if ok:
            selected.append(f)
    _edge_telemetry(evo, rows)
    session.add(EvolutionGeneration(campaign_key=key, generation=int(evo["generation"]), kind="selection",
                                    seed=str(evo["finalists"]["frozen_sha256"]), population=looks,
                                    ledger=dict(evo["ledger"]), stats={"rule": rule,
                                                                       "floor": floor,
                                                                       "job": job.id, "selected": len(selected)},
                                    created_at=now))  # fmt: skip
    ledger = acc.Ledger.from_dict(evo["ledger"]).add(selection_evaluated=len(looks))
    already = {g["version"] for g in content.get("generated") or []} | set(content.get("strategies") or [])
    registered = []
    from maq_api.research import campaigns as research_campaigns

    for f in selected:
        # SF2.1 (SF21-F1, RC-0042 "11 of 10"): a selected finalist is registered only while the campaign's version
        # allocation has room for finalists (``campaigns.finalist_capacity``, read again for every finalist inside
        # this transaction); a refusal is recorded on its look, never silently dropped
        if research_campaigns.finalist_capacity(content) <= 0:
            for look in looks:
                if look.get("id") == f["id"]:
                    look["capacity_refused"] = True
            continue
        row = session.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key,
                                                            EvolutionMember.member_key == f["id"])).first()  # fmt: skip
        assert row is not None
        data = dict(row.spec)
        data["strategy_id"] = f"SF-EVO-{key.upper().replace('-', '')}-{str(f['id'])[:6].upper()}"
        try:
            version, _ = registry.register_spec(session, data, f"evolution:{key}",
                                                actor if actor and len(actor) == 32 else None)  # fmt: skip
        except registry.RegistryError as error:
            looks.append({"id": f["id"], "registration_error": str(error)[:200]})
            continue
        if version.id in already:
            continue
        already.add(version.id)
        mech = cands.mechanism_signature(data, research_campaigns.classifier_of(content))
        content.setdefault("generated", []).append({
            "version": version.id, "parent": None, "origin": ORIGIN, "hypothesis": None, "cost_usd": 0.0,
            "mechanism": {"signature": mech["signature"], "key": mech["key"], "context": mech["context"]},
            "lineage": "new_mechanism", "execution": cands.mql5_parity(data, {})["capability"],
            "evolution": {"member": f["id"], "origin": f["origin"], "front": f.get("front"),
                          "frozen_sha256": evo["finalists"]["frozen_sha256"]},
            **({"style": content["generation"]["style"]} if content["generation"].get("style") else {})})  # fmt: skip
        registered.append(version.id)
    evo["ledger"] = ledger.add(formally_evaluated=len(registered)).to_dict()
    evo["selection"] = {"looks": looks, "selected": len(selected), "registered": registered, "floor": floor,
                        "at": _iso(now), "job": job.id,
                        # the search was steered by historical learning (earlier campaigns' development observations)
                        "historical_learning": (evo.get("learning") or {}).get("status") == "applied"}  # fmt: skip
    evo["pending"] = []
    evo["phase"] = "complete"
    evo["outcome"] = {"result": "finalists_registered" if registered else "no_finalist_selected",
                      "registered": len(registered)}  # fmt: skip
    session.flush()
    return {"changed": True, "pending": False, "events": [f"evolution:selection:{len(registered)}"]}


def global_burden(session: Session) -> int:
    """OD-SF2-02: the number of DISTINCT hypotheses ever evaluated by any evolution campaign (screened or errored).
    Splitting a search over campaigns or repeating a hypothesis never reduces it; it only grows."""
    from maq_api.db.models import EvolutionMember

    return int(session.scalar(select(func.count(func.distinct(EvolutionMember.member_key)))) or 0)


def view(session: Session, key: str, content: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read-only population view for the API / dashboard."""
    evo = content.get("population")
    if not is_evolution(content):
        return None
    if evo is None:
        return {"format": EVOLUTION_FORMAT, "phase": "waiting", "mode": research_mode(content),
                "randomness": _randomness(None, content)}
    rows = _members(session, key)
    niches: dict[str, int] = {}
    for r in rows:
        niches[r.niche] = niches.get(r.niche, 0) + 1
    ledger = acc.Ledger.from_dict(evo["ledger"])
    return {"format": EVOLUTION_FORMAT, "mode": research_mode(content), "phase": evo.get("phase"),
            "generation": evo.get("generation"), "config": evo.get("config"), "partition": evo.get("partition"),
            "pending_jobs": len(evo.get("pending") or []), "members": len(rows),
            "feasible": sum(1 for r in rows if (r.objectives or {}).get("feasible")),
            "niches": dict(sorted(niches.items(), key=lambda kv: (-kv[1], kv[0]))[:20]), "niche_count": len(niches),
            "history": evo.get("history"), "ledger": {"format": acc.LEDGER_FORMAT, **ledger.to_dict()["counters"]},
            "burden": acc.ledger_burden(ledger),
            "finalists": evo.get("finalists"), "selection": evo.get("selection"), "stop": evo.get("stop"),
            "outcome": evo.get("outcome"), "selection_rule": evo.get("selection_rule"),
            "director": evo.get("director"), "learning": evo.get("learning"),
            "fitness": fitness_format(evo), "objective_keys": list(_keys(evo)), "edge": evo.get("edge"),
            "finalist_rule": evo.get("finalist_rule"), "behaviour": evo.get("behaviour"),
            "sf22": evo.get("sf22"), "mechanisms": (evo.get("config") or {}).get("mechanisms"),
            "classified_families": _classified_families(rows) if is_sf22(evo) else None,
            # Market Intelligence: the information level, its feature sets and the selection policy (absent = price
            # only, techi-sf22-selection/1)
            "information": information(evo), "feature_sets": list((evo.get("config") or {}).get("feature_sets") or []),
            "selection_policy": selection_policy(evo), "secondary_objective": _secondary(evo),
            "eligibility_floor": (evo.get("config") or {}).get("min_history_bars"),
            "randomness": _randomness(evo, content)}  # fmt: skip


def _randomness(evo: Mapping[str, Any] | None, content: Mapping[str, Any]) -> dict[str, Any]:
    """v03.19.3: the effective randomness contract of a campaign (read only). ``paired``: every random stream derives
    from the explicit pairing seed and the common configuration (``techi-pairing/1``; never the campaign key or the
    information arm); ``campaign_key``: the earlier key-derived streams. Before initialisation the requested settings."""
    cfg = (evo or {}).get("config") if evo else None
    if cfg is None:
        gen = content.get("generation") if isinstance(content.get("generation"), Mapping) else {}
        cfg = (gen or {}).get("evolution") if isinstance((gen or {}).get("evolution"), Mapping) else {}
        floor = (cfg or {}).get("eligibility_floor")
    else:
        floor = cfg.get("min_history_bars")
    ps = (cfg or {}).get("pairing_seed")
    return {"semantics": "paired" if ps else "campaign_key", "format": PAIRING_FORMAT if ps else None,
            "pairing_seed": ps, "protocol": (cfg or {}).get("protocol"), "stream_seed": (evo or {}).get("seed"),
            "eligibility_floor": floor}  # fmt: skip


def _classified_families(rows: Sequence[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in rows:
        if r.status == "screened":
            fam = _family_of_row(r)
            out[fam] = out.get(fam, 0) + 1
    return dict(sorted(out.items()))


def members_view(session: Session, key: str, generation: int | None = None,
                 limit: int = 200) -> list[dict[str, Any]]:  # fmt: skip
    rows = [r for r in _members(session, key) if generation is None or r.generation == generation]
    return [{"id": r.member_key, "version_id": r.version_id, "generation": r.generation, "origin": r.origin,
             "parents": r.parents, "niche": r.niche, "status": r.status,
             "feasible": bool((r.objectives or {}).get("feasible")),
             "duplicate_of": (r.objectives or {}).get("duplicate_of"),
             "objectives": (r.objectives or {}).get("objectives"),
             "diagnostics": (r.objectives or {}).get("diagnostics")} for r in rows[-limit:]]  # fmt: skip


def all_ledgers(session: Session, keys: Sequence[str]) -> list[acc.Ledger]:  # pragma: no cover - API helper
    from maq_api.research import campaigns

    out = []
    for k in keys:
        _, content = campaigns.latest(session, k)
        if content.get("population"):
            out.append(acc.Ledger.from_dict(content["population"]["ledger"]))
    return out

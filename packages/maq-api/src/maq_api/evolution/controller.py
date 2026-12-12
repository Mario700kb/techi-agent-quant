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
No AI call is ever made here (hybrid seeds come from the campaign's existing AI generation, answered by the api)."""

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
    unknown = set(raw) - set(DEFAULTS)
    if unknown:
        raise EvolutionRefused(f"generation.evolution: unknown field {sorted(unknown)[0]}")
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
    return out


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
    from maq_api.evolution import grammar

    style = (content.get("generation") or {}).get("style")
    return grammar.build_grammar(template_spec, _exit_bounds(content, str(template_spec["timeframe"])),
                                 style=str(style) if style else None)  # fmt: skip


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
         actor: str | None) -> dict[str, Any]:  # fmt: skip
    """Advance the evolution of a RUNNING campaign by one idempotent step. Returns ``{"changed", "pending",
    "events"}``: ``pending`` keeps the campaign from completing; ``changed`` asks the caller to write ``content``."""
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
        return _advance(session, key, content, store, now, actor)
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
    return {"format": EVOLUTION_FORMAT, "phase": "screening", "generation": 0, "config": config, "template": tpl,
            "grammar_sha256": grammar.grammar_sha256(g), "partition": part, "costs": costs,
            "gap_policy": content["development"].get("gap_policy"), "started_at": _iso(now),
            "seed": hashlib.sha256(f"{key}|{config}".encode()).hexdigest()[:16], "pending": [], "offspring": None,
            "survivors": [], "ledger": acc.Ledger().to_dict(), "history": [], "finalists": None, "stop": None,
            "selection_rule": SELECTION_RULE}  # fmt: skip


def _members(session: Session, key: str) -> list[Any]:
    from maq_api.db.models import EvolutionMember

    return list(session.scalars(select(EvolutionMember).where(EvolutionMember.campaign_key == key)
                                .order_by(EvolutionMember.id)))  # fmt: skip


def _member_view(row: Any) -> dict[str, Any]:
    return {"id": row.member_key, "row": row.id, "niche": row.niche, "origin": row.origin,
            "feasible": bool((row.objectives or {}).get("feasible")),
            "objectives": (row.objectives or {}).get("objectives") or {}, "generation": row.generation,
            "version_id": row.version_id}  # fmt: skip


def _advance(session: Session, key: str, content: dict[str, Any], store: Any, now: datetime,
             actor: str | None) -> dict[str, Any]:  # fmt: skip
    from maq_api.db.models import ResearchJob

    evo = content["population"]
    events: list[str] = []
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
    # 2. no pending job: build and submit the next generation's offspring
    if evo["phase"] == "screening":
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


def _hybrid_seeds(session: Session, content: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Hybrid evolution: the canonical candidates of the campaign's own AI generation (accepted ones; the wire
    contract translated by the same function the generator uses). Never an AI call here."""
    from maq_api.db.models import FactoryCampaign, FactoryCandidate
    from maq_api.factory import generator, wire_v8

    out: list[dict[str, Any]] = []
    for req in content.get("ai") or []:
        child = req.get("child")
        if not child:
            continue
        camp = session.scalar(select(FactoryCampaign).where(FactoryCampaign.name == child))
        if camp is None:
            continue
        for row in session.scalars(select(FactoryCandidate).where(FactoryCandidate.campaign_id == camp.id,
                                                                  FactoryCandidate.status == "accepted")):  # fmt: skip
            proposal = (row.research or {}).get("proposal")
            if not isinstance(proposal, dict):
                continue
            try:
                if generator.response_contract_of(camp.preregistration) == wire_v8.WIRE_FORMAT:
                    proposal = wire_v8.to_canonical(proposal, wire_v8.operands_of(generator.allowed_of(
                        camp.preregistration)))  # fmt: skip
            except (wire_v8.WireError, generator.GenerationError):
                continue
            out.append(proposal)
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
    ranked = sel.rank([_member_view(m) for m in survivors]) if survivors else []
    by_key = {m.member_key: m for m in survivors}
    offspring: list[dict[str, Any]] = []
    keys: set[str] = set()
    counts = {"generated": 0, "invalid": 0, "duplicate": 0, "mutations": 0, "crossovers": 0, "immigrants": 0,
              "ai_generated": 0}  # fmt: skip
    seeds: list[tuple[str, dict[str, Any]]] = []
    if gen == 0 and research_mode(content) == "hybrid_evolution":
        seeds = [("ai_seed", c) for c in _hybrid_seeds(session, content)]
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
            origin, cand = ("random" if gen == 0 else "immigrant"), grammar.sample(rng, g)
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
                origin, made = "mutation", operators.mutate_with_name(rng, pa, g)
                cand = made[1]
                counts["mutations"] += 1
        counts["generated"] += 1
        if origin == "immigrant":
            counts["immigrants"] += 1
        if cand is None or grammar.validate(cand, g):
            counts["invalid"] += 1
            continue
        spec, problems = grammar.to_spec(tpl_spec, cand, g, strategy_id=f"SF-EVO-{key.upper().replace('RC-', 'RC')}")
        if spec is None or problems:
            counts["invalid"] += 1
            continue
        ident = grammar.identity(spec)
        fp = str(ident["fingerprint"])
        if fp in known or fp in keys:
            counts["duplicate"] += 1
            continue
        keys.add(fp)
        offspring.append({"key": fp, "version_id": ident["version_id"], "origin": origin, "parents": parents,
                          "niche": str(ident["mechanism"])[:200], "spec": spec, "candidate": cand})  # fmt: skip
    evo["ledger"] = ledger.add(**counts).to_dict()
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
                                    "seed": _seed(key, gen, i), "limits": {"max_specs": len(chunk),
                                                                           "max_seconds": SCREEN_SECONDS},
                                    **({"gap_policy": evo["gap_policy"]} if evo.get("gap_policy") else {})},
                          operator_id=actor if actor and len(actor) == 32 else None)  # fmt: skip
        pending.append({"job": job.spec_sha256, "batch": sha, "generation": gen, "purpose": "search"})
        # the canonical candidates travel with the pending generation only (cleared once collected) so that the
        # members keep them for mutation and crossover
        meta.extend({k: o[k] for k in ("key", "version_id", "origin", "parents", "niche", "candidate")} for o in chunk)
    evo["pending"], evo["offspring"] = pending, meta
    return len(offspring)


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
            objectives = fit.objectives(entry or {"status": "error"}, complexity=_complexity(spec_candidate(spec)),
                                        min_trades=int(cfg["min_trades"])) if status == "screened" else None  # fmt: skip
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
    current = [m for m in rows if m.status == "screened" and (m.generation == gen or m.member_key in
                                                             set(evo["survivors"]))]  # fmt: skip
    survivors = sel.select_survivors([_member_view(m) for m in current], int(cfg["population"]),
                                     niche_cap=float(cfg["niche_cap"]))  # fmt: skip
    summary = sel.generation_summary(survivors) if survivors else {}
    exists = session.scalar(select(func.count()).select_from(EvolutionGeneration).where(
        EvolutionGeneration.campaign_key == key, EvolutionGeneration.generation == gen,
        EvolutionGeneration.kind == "generation"))  # fmt: skip
    if not exists and (current or force_stop is None):
        session.add(EvolutionGeneration(campaign_key=key, generation=gen, kind="generation", seed=str(evo["seed"]),
                                        population=[{"id": s["id"], "front": s.get("front"),
                                                     "crowding": _finite(s.get("crowding"))} for s in survivors],
                                        ledger=dict(evo["ledger"]), stats=summary, created_at=now))  # fmt: skip
        session.flush()
        evo["history"] = [*evo["history"], {"generation": gen, **summary}]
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
        elif sel.stagnated(evo["history"], int(cfg["patience"])):
            stop = "stagnation"
    if stop is None:
        evo["generation"] = gen + 1
        return
    evo["stop"] = {"reason": stop, "at": _iso(now), "generation": gen}
    feasible = [_member_view(m) for m in rows if m.status == "screened"]
    chosen = sel.finalists(feasible, int(cfg["finalists"]), niche_cap=float(cfg["niche_cap"]))
    frozen = [{"id": c["id"], "version_id": c["version_id"], "niche": c["niche"], "origin": c["origin"],
               "front": c.get("front"), "objectives": c["objectives"]} for c in chosen]  # fmt: skip
    digest = hashlib.sha256(_canonical(frozen)).hexdigest()
    session.add(EvolutionGeneration(campaign_key=key, generation=gen, kind="finalists", seed=digest,
                                    population=frozen, ledger=dict(evo["ledger"]),
                                    stats={"stop": stop, "frozen_sha256": digest}, created_at=now))  # fmt: skip
    session.flush()
    evo["finalists"] = {"frozen_sha256": digest, "members": frozen, "at": _iso(now)}
    evo["ledger"] = ledger.add(finalists=len(frozen)).to_dict()
    evo["phase"] = "finalists" if frozen else "complete"
    if not frozen:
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
                                "seed": _seed(key, "selection"), "limits": {"max_specs": len(specs),
                                                                            "max_seconds": SCREEN_SECONDS},
                                **({"gap_policy": evo["gap_policy"]} if evo.get("gap_policy") else {})},
                      operator_id=actor if actor and len(actor) == 32 else None)  # fmt: skip
    evo["pending"] = [{"job": job.spec_sha256, "batch": sha, "generation": evo["generation"], "purpose": "selection"}]
    evo["phase"] = "selection"


def selection_passes(entry: Mapping[str, Any], floor: int) -> bool:
    """``SELECTION_RULE`` on one selection-partition screening entry (pre-registered; never tuned after the look)."""
    stress = ((entry.get("scenarios") or {}).get("combined_stress")) or {}
    return bool(entry.get("status") == "ok" and (stress.get("net") or 0) > 0 and (stress.get("expectancy_r") or 0) > 0
                and int(stress.get("trades") or 0) >= floor)  # fmt: skip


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
    for f in evo["finalists"]["members"]:
        entry = results.get(str(f["version_id"])) or {}
        stress = ((entry.get("scenarios") or {}).get("combined_stress")) or {}
        ok = selection_passes(entry, floor)
        looks.append({"id": f["id"], "version_id": f["version_id"], "status": entry.get("status") or job.state,
                      "selected": ok, "stress": {k: stress.get(k) for k in ("trades", "net", "expectancy_r",
                                                                            "profit_factor", "max_drawdown")}})  # fmt: skip
        if ok:
            selected.append(f)
    session.add(EvolutionGeneration(campaign_key=key, generation=int(evo["generation"]), kind="selection",
                                    seed=str(evo["finalists"]["frozen_sha256"]), population=looks,
                                    ledger=dict(evo["ledger"]), stats={"rule": SELECTION_RULE, "floor": floor,
                                                                       "job": job.id, "selected": len(selected)},
                                    created_at=now))  # fmt: skip
    ledger = acc.Ledger.from_dict(evo["ledger"]).add(selection_evaluated=len(looks))
    already = {g["version"] for g in content.get("generated") or []} | set(content.get("strategies") or [])
    registered = []
    for f in selected:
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
        mech = cands.mechanism_signature(data)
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
                        "at": _iso(now), "job": job.id}  # fmt: skip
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
        return {"format": EVOLUTION_FORMAT, "phase": "waiting", "mode": research_mode(content)}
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
            "outcome": evo.get("outcome"), "selection_rule": evo.get("selection_rule")}  # fmt: skip


def members_view(session: Session, key: str, generation: int | None = None,
                 limit: int = 200) -> list[dict[str, Any]]:  # fmt: skip
    rows = [r for r in _members(session, key) if generation is None or r.generation == generation]
    return [{"id": r.member_key, "version_id": r.version_id, "generation": r.generation, "origin": r.origin,
             "parents": r.parents, "niche": r.niche, "status": r.status,
             "feasible": bool((r.objectives or {}).get("feasible")),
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

"""H7 trading style profiles (``techi-style-profile/1``): declarative capabilities and constraints, never recipes.

A style (scalping, intraday, swing) states which strategy timeframes it covers, how long a position may be held, which
cost-model and engine capabilities it needs and which diagnostics it watches. It is an OPTIONAL ``generation.style``
of a research campaign; absent = the earlier behaviour, byte for byte.

* A profile may only ADD requirements: it never touches G1-G5, the benchmarks, trial accounting (N_sel / N_raw), the
  firewall, the spans or the qualification eligibility. Its trade-frequency expectation is a diagnostic only.
* Availability is COMPUTED, never declared: the registered datasets (``research.resolution``), the generator-ready
  templates of the timeframe, the registered cost profiles (``campaigns.cost_facts``) and the engine's recorded
  features (``ENGINE``). A missing capability makes the profile ``unavailable`` with the exact missing capability; nothing
  is estimated or assumed. A timeframe also needs a registered dataset that can RUN one of its templates (the one
  compatibility rule, ``resolution.compatibility``: a template that reads the bar spread needs a broker MT5 export).
  Swing needs a cost profile whose swap is modeled from a documented broker specification (``financing``,
  ``services.research_financing``: one captured current specification applied to the whole history, historical rates
  unavailable; that limitation is listed in the record) or observed, and its ``swap_stress`` scenario.
* Integration points reuse existing mechanisms: the style narrows the campaign's ``exit_bounds`` (so the generator's
  ALLOWED_VALUES, schema and validator all follow), a style block in the stable part of the research prompt, the
  candidate validation (``spec_problems``) and the deterministic optimizer's explorable points
  (``campaigns.variant_problems``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

from sqlalchemy.orm import Session

FORMAT: Final = "techi-style-profile/1"
BLOCK_FORMAT: Final = "techi-style-block/1"
LISTING_FORMAT: Final = "techi-style-availability/1"
MINUTES: Final = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
#: timeframes the research generator writes strategies for (``factory.generator.GENERATOR_TIMEFRAMES_MTF``)
GENERATOR_TIMEFRAMES: Final = ("M5", "M15", "H1")

#: What the research engine provides (``research_engine/engine.py``, read 2026-12): never edited from here. Swap is
#: charged at the broker rollover by the recorded time-zone rule ONLY when the cost profile models it; a stop that a gap
#: jumps over fills at the reopening bar's open (``stop_gap``); a position open across an undocumented data gap rejects
#: the simulation (never an invented price).
ENGINE: Final = {"swap_financing": True, "gap_fills_at_open": True, "unsupported_gap_rejection": True,
                 "session_spread_model": True, "latency_simulated": False}  # fmt: skip

PROFILES: Final[dict[str, dict[str, Any]]] = {
    "scalping": {
        "format": FORMAT, "id": "scalping", "label": "Scalping",
        "description": "Short holding on M1 / M5 bars; the edge is small, so the execution cost decides.",
        "timeframes": ["M1", "M5"],
        "holding": {"min_minutes": 5, "max_minutes": 120},
        "time_exit": "max_bars",
        "requires": {"cost": ["session_spread_model"], "stress_scenarios": ["combined_stress"],
                     "engine": ["session_spread_model"]},
        "diagnostics": {"trades_per_day": {"expected_min": 3.0,
                                           "note": "a diagnostic expectation (never a gate): a scalping strategy "
                                                   "trades often; fewer is reported, not refused"}},
    },
    "intraday": {
        "format": FORMAT, "id": "intraday", "label": "Intraday",
        "description": "Positions held within a trading day on M5 / M15 / H1 bars, session aware.",
        "timeframes": ["M5", "M15", "H1"],
        "holding": {"min_minutes": 30, "max_minutes": 720},
        "time_exit": "max_bars_or_at_time",
        "requires": {"cost": ["session_spread_model"], "stress_scenarios": [], "engine": ["session_spread_model"]},
        "day_exit": "an explicit time exit (exits.max_bars, or exits.at_time) bounds every trade inside the day; the "
                    "template's rollover and weekend windows are inherited and may only be lengthened",
        "diagnostics": {},
    },
    "swing": {
        "format": FORMAT, "id": "swing", "label": "Swing",
        "description": "Multi-session holding on H1 / H4 bars: financing (swap) and gap risk are part of the result.",
        "timeframes": ["H1", "H4"],
        "holding": {"min_minutes": 1440, "max_minutes": 10080},
        "time_exit": "max_bars",
        "requires": {"cost": ["swap_financing"], "stress_scenarios": ["swap_stress"],
                     "engine": ["swap_financing", "gap_fills_at_open"]},
        "diagnostics": {},
    },
}  # fmt: skip

#: how each required capability reads in a record ({code, capability, detail})
_CAPABILITY_TEXT: Final = {
    "session_spread_model": "a registered cost profile with a modeled or observed spread for every session bucket",
    "swap_financing": "a registered cost profile whose swap (financing) long and short are observed or modeled from a "
                      "documented broker symbol specification (techi-financing-model/2); never estimated",
    "gap_fills_at_open": "the engine fills a stop that a gap jumps over at the reopening bar's open",
}  # fmt: skip


class StyleError(ValueError):
    code = "invalid_style"


def profile(style_id: str) -> dict[str, Any]:
    try:
        return PROFILES[style_id]
    except (KeyError, TypeError):
        raise StyleError(f"unknown trading style {style_id!r} (one of {', '.join(PROFILES)})") from None


def max_bars_range(style_id: str, timeframe: str) -> tuple[int, int] | None:
    """The ``exits.max_bars`` range of a style on ``timeframe`` (whole bars covering its holding bounds), or None when
    the timeframe is not one of the style's."""
    p = profile(style_id)
    if timeframe not in p["timeframes"] or timeframe not in MINUTES:
        return None
    step, hold = MINUTES[timeframe], p["holding"]
    low = max(1, math.ceil(hold["min_minutes"] / step))
    high = max(low, hold["max_minutes"] // step)
    return low, high


def exit_bounds(style_id: str, timeframe: str) -> dict[str, list[int]] | None:
    """The campaign ``exit_bounds`` override of the style (only ``max_bars``; the ATR bounds stay the campaign's)."""
    found = max_bars_range(style_id, timeframe)
    return None if found is None else {"max_bars": [found[0], found[1]]}


def block(style_id: str, timeframe: str) -> dict[str, Any]:
    """The generator-facing block (firewall-safe: no scores, no dates): the style's intent, holding bounds in minutes and in
    bars of ``timeframe`` and what its cost requirements mean. Quoted data, never an instruction that changes the
    contract (the bounds are already in the exit bounds the generator is validated against)."""
    p = profile(style_id)
    rng = max_bars_range(style_id, timeframe)
    if rng is None:
        raise StyleError(f"the {style_id} style does not cover {timeframe} strategies ({', '.join(p['timeframes'])})")
    out: dict[str, Any] = {"format": BLOCK_FORMAT, "id": style_id, "label": p["label"],
                           "description": p["description"], "timeframe": timeframe, "timeframes": p["timeframes"],
                           "holding": {**p["holding"], "max_bars": [rng[0], rng[1]]}, "time_exit": p["time_exit"],
                           "evaluated_with": {"stress_scenarios": p["requires"]["stress_scenarios"],
                                              "cost": p["requires"]["cost"]}}  # fmt: skip
    if p.get("day_exit"):
        out["day_exit"] = p["day_exit"]
    if p["diagnostics"]:
        out["diagnostics"] = {"trades_per_day_min": p["diagnostics"]["trades_per_day"]["expected_min"]}
    return out


def spec_problems(style_id: str, spec: Mapping[str, Any]) -> list[str]:
    """Why a strategy specification is outside the style (empty = inside): the timeframe, and the time exit that bounds
    the holding (``exits.max_bars`` inside the style's range, or ``exits.at_time`` where the style allows it). Used for
    generated candidates and for the optimizer's variants; never changes the specification."""
    try:
        p = profile(style_id)
    except StyleError as error:
        return [str(error)]
    timeframe = str(spec.get("timeframe"))
    rng = max_bars_range(style_id, timeframe)
    if rng is None:
        return [f"the {style_id} style covers {', '.join(p['timeframes'])} strategies, not {timeframe}"]
    exits = spec.get("exits") or {}
    bars, at_time = exits.get("max_bars"), exits.get("at_time")
    if bars is None:
        if p["time_exit"] == "max_bars_or_at_time" and at_time is not None:
            return []
        return [f"the {style_id} style needs a time exit: exits.max_bars {rng[0]}..{rng[1]} bars of {timeframe}"]
    if not rng[0] <= int(bars) <= rng[1]:
        return [f"exits.max_bars {bars} is outside the {style_id} holding bounds {rng[0]}..{rng[1]} bars of {timeframe}"]
    return []


# ------------------------------------------------------------------ availability (computed from the registers)
def _missing(capability: str, detail: str) -> dict[str, Any]:
    return {"code": f"missing_{capability}", "capability": capability, "detail": detail}


def cost_problems(style_id: str, facts: Mapping[str, Any] | None, stress: Sequence[str] | None = None, *, recorded: bool = False
                  ) -> list[dict[str, Any]]:  # fmt: skip
    """What the style needs from ONE cost profile (``campaigns.cost_facts``) and does not find. ``stress`` = the
    campaign's stress scenarios (None: only the profile's registered scenarios are checked). ``recorded``: a campaign that
    exists keeps the financing model it was created with."""
    p = profile(style_id)
    out: list[dict[str, Any]] = []
    if facts is None or not facts.get("registered"):
        return [_missing("cost_profile", f"cost profile {(facts or {}).get('profile')!s} is not registered")]
    need = p["requires"]["cost"]
    if "session_spread_model" in need and facts.get("spread_model") != "session_buckets":
        out.append(_missing("session_spread_model", f"{facts['profile']}: no spread for every session bucket"))
    if "swap_financing" in need and not facts.get("swap_modelled"):
        out.append(_missing("swap_financing", f"{facts['profile']}: swap is {facts.get('swap_basis')} (long and short "
                            "are neither observed nor modeled from a documented broker symbol specification): financing "
                            "would be invented"))
    elif "swap_financing" in need and facts.get("swap_superseded") and not recorded:
        out.append(_missing("swap_financing", f"{facts['profile']}: its financing model charges 9 nights a week, not 7; a new "
                            "campaign needs a profile of the current model"))
    for scenario in p["requires"]["stress_scenarios"]:
        have = list(stress) if stress is not None else list(facts.get("scenarios") or [])
        if scenario not in have:
            out.append({"code": "missing_stress_scenario", "capability": scenario,
                        "detail": f"the {style_id} style needs the {scenario} scenario"
                                  f"{' among the campaign stress scenarios' if stress is not None else ''}"})
    return out


def engine_problems(style_id: str) -> list[dict[str, Any]]:
    return [_missing(f, _CAPABILITY_TEXT.get(f, f)) for f in profile(style_id)["requires"]["engine"]
            if not ENGINE.get(f)]  # fmt: skip


def availability(session: Session, *, templates: Sequence[Mapping[str, Any]] | None = None,
                 index: Mapping[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """Every profile with its computed availability: ``status`` available / unavailable, the timeframes that can run
    (a registered dataset resolves them, the generator writes them, a generator-ready template exists), the exit bounds
    per timeframe and the exact reasons otherwise. Read only. ``templates`` = the generator-ready templates (the
    campaign list route already computes them); None computes them here."""
    from sqlalchemy import select

    from maq_api.db.models import FactoryStrategyVersion
    from maq_api.research import campaigns, resolution
    from maq_api.services import config_versions as cv
    from maq_api.services import research_costs, research_datasets

    if templates is None:
        templates = [t for v in session.scalars(select(FactoryStrategyVersion).order_by(
            FactoryStrategyVersion.registered_at)) if (t := campaigns.ai_template(session, v.id)) is not None]
    reachable: dict[str, list[str]] = {}
    kinds: dict[str, str] = {}
    for d in cv.documents(session, research_datasets.KIND):
        manifest = cv.get_version(session, research_datasets.KIND, d["key"], d["latest_version"]).content
        kind = str(manifest.get("source_kind") or "mt5_export")
        kinds[str(d["key"])] = kind
        for tf in resolution.supported_timeframes(kind, manifest.get("timeframe")):
            reachable.setdefault(tf, []).append(str(d["key"]))
    by_tf: dict[str, list[str]] = {}
    for tpl in templates:
        by_tf.setdefault(str(tpl.get("timeframe")), []).append(str(tpl.get("template")))
    costs = [campaigns.cost_facts(session, d["key"], index) for d in cv.documents(session, research_costs.KIND)]
    out = []
    for style_id, p in PROFILES.items():
        reasons: list[dict[str, Any]] = []
        timeframes: dict[str, Any] = {}
        for tf in p["timeframes"]:
            why: list[dict[str, Any]] = []
            if tf not in GENERATOR_TIMEFRAMES:
                why.append({"code": "generator_timeframe", "capability": f"generator_{tf}",
                            "detail": f"the research generator writes {', '.join(GENERATOR_TIMEFRAMES)} strategies"})
            if tf not in reachable:
                why.append({"code": "no_dataset", "capability": f"dataset_{tf}",
                            "detail": f"no registered dataset provides {tf} bars (natively or by a supported aggregation "
                                      f"in resolution.AGGREGATIONS)"})
            if tf not in by_tf:
                why.append({"code": "no_template", "capability": f"template_{tf}",
                            "detail": f"no generator-ready template of timeframe {tf}"})
            elif tf in reachable:
                found = _incompatible(session, by_tf[tf], [kinds[k] for k in reachable[tf]])
                if found is not None:
                    why.append({"code": "dataset_incompatible", "capability": str(found["capability"]),
                                "detail": f"no registered dataset that provides {tf} bars can run a generator-ready {tf} "
                                          f"template: {found['detail']}"})
            timeframes[tf] = {"available": not why, "reasons": why, "datasets": reachable.get(tf, []),
                              "templates": by_tf.get(tf, []), "exit_bounds": exit_bounds(style_id, tf)}
        cost_ok = [c for c in costs if not cost_problems(style_id, c)]
        if not cost_ok:
            seen = {(r["code"], r["capability"]): r for c in costs for r in cost_problems(style_id, c)}
            reasons += list(seen.values()) or cost_problems(style_id, None)
        reasons += engine_problems(style_id)
        if not any(t["available"] for t in timeframes.values()):
            reasons += [r for t in timeframes.values() for r in t["reasons"]]
        status = "available" if not reasons else "unavailable"
        out.append({**{k: p[k] for k in ("format", "id", "label", "description", "timeframes", "holding",
                                          "time_exit", "requires", "diagnostics")},
                    **({"day_exit": p["day_exit"]} if p.get("day_exit") else {}),
                    "status": status, "reasons": reasons, "timeframe_status": timeframes,
                    "cost_profiles": [c["profile"] for c in cost_ok], "limitations": limitations(cost_ok)})  # fmt: skip
    return {"format": LISTING_FORMAT, "engine": ENGINE, "profiles": out,
            "rule": "a profile only adds requirements: gates, benchmarks, trial accounting, the firewall and the "
                    "qualification eligibility are unchanged"}  # fmt: skip


def _incompatible(session: Session, templates: Sequence[str], source_kinds: Sequence[str]) -> dict[str, Any] | None:
    """None when at least one (template, dataset kind) pair can run, else the first missing capability (the ONE
    compatibility rule, ``resolution.compatibility``; an unreadable template counts as not runnable)."""
    from maq_api.factory import spec as spec_mod
    from maq_api.research import campaigns, resolution

    first: dict[str, Any] | None = None
    for tpl in templates:
        try:
            spec = spec_mod.load(dict(campaigns._spec_of(session, tpl) or {}))
        except ValueError:
            continue
        for kind in source_kinds:
            why = resolution.compatibility(kind, spec)
            if why is None:
                return None
            first = first or why
    return first or {"capability": "template_spec", "detail": "no readable template specification"}


def limitations(facts: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The stated limitations of the cost profiles a record relies on (today: a swap modeled from one current broker
    specification, applied to the whole history; historical swap rates unavailable). Empty without one."""
    return [{"code": "swap_constant_current_specification", "cost_profile": f["profile"],
             "detail": f["swap_limitation"], "historical_rates": f.get("swap_historical_rates"),
             "spec": f.get("swap_spec")} for f in facts if f.get("swap_limitation")]  # fmt: skip


def campaign_problem(session: Session, spec: Mapping[str, Any]) -> str | None:
    """At creation of a NEW campaign with ``generation.style``: why the campaign cannot run in that style (the style
    unknown, a template of another timeframe, a planned dataset that cannot supply the timeframe, the cost profile
    or the stress scenarios missing a required capability, the engine missing a feature), or None. Exact reasons."""
    from maq_api.research import campaigns, resolution

    gen = spec.get("generation") or {}
    style_id = gen.get("style")
    if style_id is None:
        return None
    if not isinstance(style_id, str) or style_id not in PROFILES:
        return f"generation.style: one of {', '.join(PROFILES)}"
    p = PROFILES[style_id]
    templates = [str(t) for t in gen.get("templates") or []]
    problems: list[str] = []
    for tpl in templates:
        tspec = campaigns._spec_of(session, tpl) or {}
        tf = str(tspec.get("timeframe"))
        if max_bars_range(style_id, tf) is None:
            problems.append(f"template {tpl[:12]} is {tf}: the {style_id} style covers {', '.join(p['timeframes'])}")
        elif tf not in GENERATOR_TIMEFRAMES:
            problems.append(f"template {tpl[:12]} is {tf}: the research generator writes {', '.join(GENERATOR_TIMEFRAMES)}")
        else:
            for stage, sha in campaigns.planned_stages(spec):
                manifest = campaigns.dataset_manifest(session, sha)
                if manifest is None:
                    continue
                try:
                    resolution.resolve(str(manifest.get("source_kind") or "mt5_export"), manifest.get("timeframe"), tf)
                except resolution.ResolutionError as error:
                    problems.append(f"{stage} dataset: {error}")
    dev = spec.get("development") or {}
    facts = campaigns.cost_facts(session, str(dev.get("cost_profile")))
    problems += [f"{r['capability']}: {r['detail']}"
                 for r in cost_problems(style_id, facts, [str(dev.get("gating_scenario")), *(dev.get("stress_scenarios") or [])])]  # fmt: skip
    problems += [f"{r['capability']}: {r['detail']}" for r in engine_problems(style_id)]
    if not problems:
        return None
    return f"generation.style {style_id} is unavailable for this campaign: " + "; ".join(dict.fromkeys(problems))


def campaign_view(session: Session, content: Mapping[str, Any]) -> dict[str, Any] | None:
    """``summary()["style"]``: the campaign's profile, the requirements it was created with and, per generated version,
    whether its specification is inside the style (recomputed, read only). None without a style."""
    from maq_api.research import campaigns

    style_id = (content.get("generation") or {}).get("style")
    if not isinstance(style_id, str) or style_id not in PROFILES:
        return None
    p = PROFILES[style_id]
    dev = content["development"]
    facts = campaigns.cost_facts(session, dev["cost_profile"])
    unmet = cost_problems(style_id, facts, [dev["gating_scenario"], *dev["stress_scenarios"]], recorded=True) + engine_problems(style_id)
    versions = {}
    for g in content.get("generated") or []:
        spec = campaigns._spec_of(session, g["version"])
        versions[g["version"]] = {"style": g.get("style"), "problems": spec_problems(style_id, spec) if spec else ["unreadable"]}
    return {"format": FORMAT, "id": style_id, "label": p["label"], "holding": p["holding"], "timeframes": p["timeframes"],
            "requires": p["requires"], "diagnostics": p["diagnostics"], "unmet": unmet, "versions": versions,
            "limitations": limitations([facts]) if facts.get("registered") else []}  # fmt: skip

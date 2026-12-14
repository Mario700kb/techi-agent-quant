"""Research 012 integrity (v03.19.3): frozen research protocols enforced by the server (never repaired, never
substituted). A campaign naming ``generation.evolution.protocol`` must match the protocol's evolution settings,
campaign body and data identities exactly, carry an allowed ``pairing_seed`` and the common eligibility floor, and fit
the protocol's experiment-level trial budget (counted from every campaign that ever named the protocol, whatever its
status, plus the recorded prior consumption). Anything else is refused at creation (fail closed).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

R012_V4: Final = "techi-mi-r012/4"
SIX_FAMILIES: Final = (
    "trend_following",
    "momentum",
    "mean_reversion",
    "pullback",
    "breakout",
    "volatility_filtered",
)

PROTOCOLS: Final[dict[str, dict[str, Any]]] = {
    R012_V4: {
        "seeds": (12001, 12002, 12003),
        "information": ("price_only", "price_regimes", "price_regimes_external"),
        "eligibility_floor": 780,
        "evolution": {
            "population": 25,
            "generations": 5,
            "max_evaluations": 125,
            "finalists": 5,
            "mutation_rate": 0.6,
            "crossover_rate": 0.3,
            "immigrants": 0.15,
            "niche_cap": 0.25,
            "batch_size": 100,
            "min_trades": 40,
            "patience": 3,
            "max_hours": 2,
            "fitness": "techi-sf2-fitness/2",
            "research_schema": "techi-sf22-research/1",
        },
        "mechanisms": {
            "families": list(SIX_FAMILIES),
            "direction": "any",
            "preferences": {},
            "session_ranges": False,
        },
        "forbidden": ("learning", "director", "selection_policy"),
        "campaign": {
            "mode": "generate",
            "research_mode": "local",
            "style": "swing",
            "formal_seed": 1,
            "templates": ["638d3b80bb19d129a12216a1ca6ca0530cdd153c29c3fee21126c26990af07a8"],
            "development": {
                "dataset": "1a6e3a55e5c10bfa7a275162d5a04dbdb30cd35e234da793def0b76ae6f17ead",
                "cost_profile": "cp-0003",
                "gating_scenario": "base",
                "stress_scenarios": ["combined_stress", "swap_stress"],
            },
            "robustness": {
                "enabled": True,
                "dataset": "0722d296b781cbefa9012dacefb2dd3c2c0096e29bfd2c4eacc996045b07bdd3",
            },
            "limits": {
                "max_generated": 5,
                "max_backtests": 30,
                "max_ai_usd": 0.0,
                "max_iterations": 0,
            },
        },
        # hard cap of incremental N_sel for the whole experiment, the prior consumption recorded against it (RC-0046,
        # a standalone price-only run excluded from the paired comparison) and the per-campaign reservation
        # (max_evaluations screened hypotheses + at most `finalists` formally evaluated versions)
        "budget": {"cap": 1300, "prior": {"rc-0046": 130}, "per_campaign": 125 + 5},
    },
}


def evolution_problems(
    protocol: str, out: Mapping[str, Any], optional: Mapping[str, Any]
) -> list[str]:
    p = PROTOCOLS[protocol]
    problems = []
    if out.get("pairing_seed") not in p["seeds"]:
        problems.append(f"pairing_seed must be one of {list(p['seeds'])} (got {out.get('pairing_seed')!r}; never "
                        "substituted)")  # fmt: skip
    if out.get("min_history_bars") != p["eligibility_floor"]:
        problems.append(
            f"eligibility_floor must be {p['eligibility_floor']} (got {out.get('min_history_bars')!r})"
        )
    level = str(out.get("information") or "price_only")
    if level not in p["information"]:
        problems.append(f"information must be one of {list(p['information'])}")
    for k, v in p["evolution"].items():
        if out.get(k) != v:
            problems.append(f"{k} must be {v!r} (got {out.get(k)!r})")
    mech = out.get("mechanisms") or {}
    for k, v in p["mechanisms"].items():
        if mech.get(k) != v:
            problems.append(f"mechanisms.{k} must be {v!r}")
    for k in p["forbidden"]:
        if out.get(k) not in (None, False):
            problems.append(f"{k} is not allowed")
    return problems


def campaign_problems(body: Mapping[str, Any]) -> list[str]:
    """The campaign-body part of a protocol campaign (data identities, cost scenarios, limits)."""
    gen = body.get("generation") if isinstance(body.get("generation"), Mapping) else {}
    evo = (gen or {}).get("evolution") if isinstance((gen or {}).get("evolution"), Mapping) else {}
    protocol = (evo or {}).get("protocol")
    if protocol is None:
        return []
    if protocol not in PROTOCOLS:
        return [f"unknown protocol {protocol!r}"]
    c = PROTOCOLS[protocol]["campaign"]
    problems = []
    # the formal evaluation seed (the official G2 random-strategy realisation) is the one every earlier campaign used:
    # common to every arm, never chosen per arm and never replaced by the pairing seed
    if body.get("seed") != c["formal_seed"]:
        problems.append(f"seed (the formal evaluation seed) must be {c['formal_seed']}")
    if body.get("mode") != c["mode"]:
        problems.append(f"mode must be {c['mode']}")
    for k in ("research_mode", "style", "templates"):
        if (gen or {}).get(k) != c[k]:
            problems.append(f"generation.{k} must be {c[k]!r}")
    for section in ("development", "robustness"):
        got = body.get(section) if isinstance(body.get(section), Mapping) else {}
        for k, v in c[section].items():
            if (got or {}).get(k) != v:
                problems.append(f"{section}.{k} must be {v!r}")
    limits = body.get("limits") if isinstance(body.get("limits"), Mapping) else {}
    for k, v in c["limits"].items():
        got = (limits or {}).get(k)
        if (float(got) if isinstance(got, int | float) and not isinstance(got, bool) else got) != v:
            problems.append(f"limits.{k} must be {v!r}")
    return problems


def budget_problem(
    protocol: str, existing: Sequence[Mapping[str, Any]], new_evolution: Mapping[str, Any]
) -> str | None:
    """Fail-closed experiment budget: every campaign that ever named the protocol reserves the per-campaign maximum;
    the recorded prior consumption counts too. Also refuses a second campaign of the same (pairing seed, arm)."""
    b = PROTOCOLS[protocol]["budget"]
    used = sum(b["prior"].values()) + b["per_campaign"] * len(existing)
    if used + b["per_campaign"] > b["cap"]:
        return (f"trial budget: {used} of {b['cap']} incremental N_sel already reserved; another campaign "
                f"({b['per_campaign']}) would exceed the cap")  # fmt: skip
    arm = (
        int(new_evolution.get("pairing_seed") or 0),
        str(new_evolution.get("information") or "price_only"),
    )
    for e in existing:
        if (int(e.get("pairing_seed") or 0), str(e.get("information") or "price_only")) == arm:
            return f"protocol {protocol}: arm {arm[1]} of pairing seed {arm[0]} already exists"
    return None


def budget_view(protocol: str, existing_count: int) -> dict[str, Any]:
    b = PROTOCOLS[protocol]["budget"]
    used = sum(b["prior"].values()) + b["per_campaign"] * existing_count
    return {
        "protocol": protocol,
        "cap": b["cap"],
        "prior": dict(b["prior"]),
        "per_campaign": b["per_campaign"],
        "reserved": used,
        "remaining": b["cap"] - used,
        "campaigns_left": (b["cap"] - used) // b["per_campaign"],
    }

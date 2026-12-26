"""Does COMEX order flow add anything to the present system after costs? The method, fixed before any real data
(``techi-comex-value/1``). Offline: imported by no live, research or Learning module.

The question is never "is the flow right" but "is the SYSTEM better with it". Every decision of the system is taken as it was (its
side, its moment, its bid and ask) and compared with what a rule would have made of it:

* ``veto``: the system's trade is left out when the flow stands clearly against it;
* ``confirm``: the system trades only when the flow stands with it.

Neither rule opens a trade, turns a side or changes a size. ``own`` measures the flow's own calls against the same hour of other
sessions; it is a new hypothesis for the Strategy Factory, never proof that the system gets better.

The figure of a decision is (system with the rule) - (system as it is), net of costs, in ATR: 0 where the rule changes nothing. That
alone proves nothing: a system that loses its costs gains by leaving out ANY trade. So the trades the rule keeps must also be better
than those it leaves out (``kept_minus_dropped``): only knowledge does that, whatever share is left out.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from maq_api.intelligence.scorecard import SIDES, Decision, Market
from maq_api.research.scalp_stats import block_bootstrap, holm

SCHEMA: Final = "techi-comex-value/1"
SYSTEM: Final = "system"
FLOW: Final = "flow"
PROTOCOL: Final[dict[str, Any]] = {
    "schema": SCHEMA,
    "horizons_minutes": {"scalping": [1, 5, 15], "intraday": [15, 60]},
    "rules": ["veto", "confirm"],
    "unit": "ATR14 of the system's own timeframe; the costs are the bid and ask of the decision, slippage and commission",
    "costs": {"scalping": {"slippage_per_side": 0.05, "commission": 0.07}, "intraday": {"slippage_per_side": 0.05, "commission": 0.0}},
    "costs_note": "price units an ounce beside the decision's own spread; the Raw account pays 7 USD a lot and round trip",
    "statistics": {"resampling": "whole sessions", "resamples": 10000, "alpha_one_sided": 0.025, "correction": "Holm over every rule and "
                   "horizon of one engine", "min_changed": 100, "min_sessions": 40},
    "adds_value": "the mean difference > 0 AND kept trades better than dropped ones: the larger of both p-values, adjusted, is at most "
                  "alpha; AND kept are better than dropped in both halves of the period",
    "after": "adds_value permits a proposal for a shadow test in PAPER, never a change of an engine",
    "delay": "the flow is read with research.comex.ASSUMED_DELAY; the result must also hold at twice that delay",
}  # fmt: skip


def protocol_sha256() -> str:
    return hashlib.sha256(json.dumps(PROTOCOL, sort_keys=True).encode()).hexdigest()


def _side(d: Decision, name: str) -> int:
    vote = d.votes.get(name)
    return SIDES.get(str(vote.action), 0) if vote is not None and vote.status == "ok" else 0


def keeps(rule: str, system: int, flow: int) -> bool:
    return flow != -system if rule == "veto" else flow == system


def _boot(rows: Sequence[tuple[str, float]], seed: str, resamples: int, other: Sequence[tuple[str, float]] | None = None) -> dict[str, Any]:
    return block_bootstrap(list(rows), None if other is None else list(other), resamples=resamples, seed=f"comex:{seed}")


def evaluate(decisions: Sequence[Decision], engine: str, *, resamples: int = PROTOCOL["statistics"]["resamples"]) -> dict[str, Any]:
    """``decisions``: votes ``system`` and ``flow``, exits at the horizons of ``engine``; synthetic or authorized data only
    (the caller passes ``research.comex.check_window`` first)."""
    horizons, rule_book = PROTOCOL["horizons_minutes"][engine], PROTOCOL["statistics"]
    decisions = sorted(decisions, key=lambda d: (d.t0, d.run_id))
    if len({d.run_id for d in decisions}) != len(decisions):
        raise ValueError("a decision is listed twice")
    market = Market(decisions, horizons=horizons, costs=PROTOCOL["costs"][engine])
    middle = sorted({d.session for d in decisions})[len({d.session for d in decisions}) // 2] if decisions else ""
    tests: dict[str, dict[str, Any]] = {}
    p: dict[str, float] = {}
    for rule in PROTOCOL["rules"]:
        for h in horizons:
            name = f"{rule}:{h}"
            real: list[tuple[str, float]] = []
            base: list[tuple[str, float]] = []
            kept: list[tuple[str, float]] = []
            dropped: list[tuple[str, float]] = []
            for d in market.decisions:
                system = _side(d, SYSTEM)
                found = market.outcome(d, system, h)
                if found is None:
                    continue
                net = found[0] - found[1]
                base.append((d.session, net))
                keep = keeps(rule, system, _side(d, FLOW))
                real.append((d.session, 0.0 if keep else -net))
                (kept if keep else dropped).append((d.session, net))
            days = {s for s, _ in dropped}
            enough = min(len(kept), len(dropped)) >= rule_book["min_changed"] and len(days) >= rule_book["min_sessions"]
            gain, better = _boot(real, name, resamples), _boot(kept, f"{name}:kept", resamples, dropped) if enough else {}
            halves = [[[v for s, v in part if (s < middle) == first] for part in (kept, dropped)] for first in (True, False)]
            p[name] = max(gain["p_le_zero"], better.get("p_le_zero", 1.0)) if enough else 1.0
            tests[name] = {
                "system_trades": len(base), "changed": len(dropped), "sessions_changed": len(days),
                "system_net_atr": round(sum(v for _, v in base) / len(base), 6) if base else None,
                "gain_per_trade_atr": {k: gain.get(k) for k in ("estimate", "ci_low", "ci_high")},
                "kept_net_atr": round(sum(v for _, v in kept) / len(kept), 6) if kept else None,
                "kept_minus_dropped_atr": {k: better.get(k) for k in ("estimate", "ci_low", "ci_high")},
                "both_halves_positive": all(a and b and sum(a) / len(a) > sum(b) / len(b) for a, b in halves), "enough": enough,
            }  # fmt: skip
    adjusted = holm(p)
    for name, t in tests.items():
        t["p_adjusted"] = adjusted[name]
        t["verdict"] = ("not_enough_changes" if not t["enough"] else "adds_value" if adjusted[name] <= rule_book["alpha_one_sided"]
                        and t["both_halves_positive"] else "no_added_value_shown")  # fmt: skip
    own = {}
    for h in horizons:
        rows = [(r.decision.session, r.edge_net) for r in market.rows(lambda d: _side(d, FLOW), h)]
        shown = _boot(rows, f"own:{h}", resamples) if rows else {}
        own[str(h)] = {"calls": len(rows), "edge_net_atr": {k: shown.get(k) for k in ("estimate", "ci_low", "ci_high")} if rows else None}
    return {"schema": SCHEMA, "protocol_sha256": protocol_sha256(), "engine": engine, "decisions": len(market.decisions), "tests": tests,
            "own": own, "restrictions": {"engine_change": False, "fusion_change": False, "learning": False}}  # fmt: skip


def with_flow(decisions: Sequence[Decision], sides: Mapping[str, int]) -> list[Decision]:
    """The system's decisions with the flow known at each of them (``orderflow.side`` of ``orderflow.view`` at ``t0``)."""
    from maq_api.intelligence.scorecard import Vote

    names = {1: "BUY", -1: "SELL", 0: "HOLD"}
    return [replace(d, votes={**d.votes, FLOW: Vote("ok", names[sides[d.run_id]]) if d.run_id in sides else Vote("not_asked")})
            for d in decisions]  # fmt: skip

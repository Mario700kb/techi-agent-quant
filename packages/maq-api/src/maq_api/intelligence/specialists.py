"""Agents by function instead of five equal analysts: how alike they are today, what each function would read, and when it pays.

Offline (LAB): nothing on the live path imports this module, it calls no model and changes no weight.

``agreement`` reads recorded votes only (no price, no result). ``view_for`` cuts the existing decision snapshot into what a function
needs. ``compare`` is a SIMULATION on synthetic numbers: it says under which conditions specialists would do better at the same number
of decisions. It is no evidence about real agents; that needs a paid Shadow and OD-07.

Two of the four functions are facts and not opinions: scheduled events and trading costs. The code knows both exactly (``market_context``,
``signal_paper.stated_rules`` and the entry checks), so no paid agent is given them.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Any, Final

VERSION: Final = "techi-agent-functions/1"
SIDE: Final = {"BUY": 1, "SELL": -1, "HOLD": 0}
#: what every function gets: the price now, the units and the entry limits its plan must keep
COMMON: Final = ("tick", "quote", "timeframe", "timestamp", "symbol", "broker_symbol", "symbol_info", "stop_units", "entry_rules")
FUNCTIONS: Final[dict[str, dict[str, Any]]] = {
    "structure": {"by": "agent", "keys": ("rates", "levels", "recent_m5", "forming_bar"), "context": ("trend", "sessions")},
    "cross_market": {"by": "agent", "keys": ("levels",), "context": ("dollar", "silver", "trend")},
    "events": {"by": "code", "keys": (), "context": ("events", "sessions")},
    "costs": {"by": "code", "keys": ("quote", "stop_units", "entry_rules"), "context": ()},
}


def view_for(function: str, snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """The part of a decision snapshot one agent function reads. Nothing is added or computed."""
    f = FUNCTIONS[function]
    if f["by"] != "agent":
        raise ValueError(f"{function} is decided by code, no agent is asked")
    out = {k: snapshot[k] for k in (*COMMON, *f["keys"]) if k in snapshot}
    context = snapshot.get("market_context")
    if isinstance(context, Mapping):
        out["market_context"] = {k: context[k] for k in ("schema", "as_of", *f["context"]) if k in context}
    return out


def agreement(runs: Sequence[Mapping[str, str | None]]) -> dict[str, Any]:
    """Recorded votes, one mapping agent -> action per run (None = no valid answer)."""
    agents = sorted({a for r in runs for a in r})
    each = {}
    for a in agents:
        votes = [r[a] for r in runs if a in r]
        valid = [v for v in votes if v is not None]
        calls = sum(v != "HOLD" for v in valid)
        each[a] = {"asked": len(votes), "valid": len(valid), "calls": calls, "call_share": round(calls / len(valid), 4) if valid else None}
    pairs = []
    for a, b in combinations(agents, 2):
        both = [(r[a], r[b]) for r in runs if r.get(a) and r.get(b)]
        pairs.append({"agents": [a, b], "runs": len(both), **_alike([(str(x), str(y)) for x, y in both])})
    sides = [[{a for a, v in r.items() if v == side} for side in ("BUY", "SELL")] for r in runs]
    together = [max(buy, sell, key=len) for buy, sell in sides if (len(buy) >= 2) != (len(sell) >= 2)]  # two against two is no majority
    return {
        "version": VERSION, "runs": len(runs), "agents": each, "pairs": pairs,
        "two_or_more_on_one_side": {"runs": len(together), "with": {a: sum(a in who for who in together) for a in agents},
                                    "would_be_lost_without": {a: sum(a in who and len(who) == 2 for who in together) for a in agents}},
    }  # fmt: skip


def _alike(both: Sequence[tuple[str, str]]) -> dict[str, float | None]:
    n = len(both)
    if n < 20:
        return {"agree": None, "kappa": None, "direction_correlation": None}
    left, right = Counter(x for x, _ in both), Counter(y for _, y in both)
    seen = sum(x == y for x, y in both) / n
    chance = sum(left[k] * right[k] for k in left) / n**2
    return {"agree": round(seen, 4), "kappa": round((seen - chance) / (1 - chance), 4) if chance < 1 else None,
            "direction_correlation": _correlation([(SIDE[x], SIDE[y]) for x, y in both])}  # fmt: skip


def _correlation(rows: Sequence[tuple[float, float]]) -> float | None:
    n = len(rows)
    mx, my = sum(x for x, _ in rows) / n, sum(y for _, y in rows) / n
    sx, sy = sum((x - mx) ** 2 for x, _ in rows), sum((y - my) ** 2 for _, y in rows)
    return round(sum((x - mx) * (y - my) for x, y in rows) / (sx * sy) ** 0.5, 4) if sx > 0 and sy > 0 else None


# --------------------------------------------------------------------------- simulation
#: the panels compared: what each agent reads. ``together``: how many must call one side; nobody may call the other
PANELS: Final[dict[str, dict[str, Any]]] = {
    "five_equal": {"reads": ("all",) * 5, "together": 2},
    "two_functions": {"reads": ("structure", "cross_market"), "together": 1},
    "five_by_function": {"reads": ("structure", "structure", "structure", "cross_market", "cross_market"), "together": 2},
}
#: move after a decision, in ATR, that one standard deviation of a source explains (assumptions, not measurements)
WORTH: Final = {"structure": 0.08, "cross_market": 0.05}
READING_ERROR: Final = 1.5
CALL_SHARE: Final = 0.10
COST: Final = 0.03


def _votes(rng: random.Random, reads: Sequence[str], facts: Mapping[str, float], shared: float, dilution: float) -> list[float]:
    """What each agent makes of the facts. ``shared``: part of the error all make together; ``dilution``: extra error of reading all."""
    common = rng.gauss(0, 1)
    out = []
    for r in reads:
        error = READING_ERROR * (shared**0.5 * common + (1 - shared) ** 0.5 * rng.gauss(0, 1))
        out.append(sum(facts.values()) / len(facts) ** 0.5 + error * (1 + dilution) if r == "all" else facts[r] + error)
    return out


def _side(votes: Sequence[float], limit: float, together: int) -> int:
    up, down = sum(v > limit for v in votes), sum(v < -limit for v in votes)
    return 1 if up >= together and not down else -1 if down >= together and not up else 0


def _limit(cases: Sequence[Sequence[float]], together: int) -> float:
    """The vote threshold with which a panel decides as often as the others: more decisions are no advantage here."""
    low, high = 0.0, 12.0
    for _ in range(22):
        mid = (low + high) / 2
        # above the peak, a higher threshold means fewer decisions; below it, votes cancel each other
        many = sum(_side(v, mid, together) != 0 for v in cases) / len(cases) > CALL_SHARE
        low, high = (mid, high) if many or mid < 1.0 else (low, mid)
    return (low + high) / 2


def simulate(shared: float, dilution: float, worth: Mapping[str, float] = WORTH, *, cases: int = 12_000, seed: int = 1) -> dict[str, Any]:
    """Net result of a decision (ATR, after cost) per panel; every panel decides on ``CALL_SHARE`` of the cases."""
    out: dict[str, Any] = {}
    for name, panel in PANELS.items():
        rng = random.Random(f"{seed}|{name}|{shared}|{dilution}")  # noqa: S311 -- a simulation
        facts = [{k: rng.gauss(0, 1) for k in worth} for _ in range(2 * cases)]
        votes = [_votes(rng, panel["reads"], f, shared, dilution) for f in facts]
        limit = _limit(votes[:cases], panel["together"])
        # the expected move is used, not a drawn one: the market's noise would only hide the difference between panels
        results = [s * sum(worth[k] * f[k] for k in worth) for f, v in zip(facts[cases:], votes[cases:], strict=True)
                   if (s := _side(v, limit, panel["together"]))]  # fmt: skip
        n = len(results)
        mean = sum(results) / n
        error = (sum((r - mean) ** 2 for r in results) / (n - 1) / n) ** 0.5
        out[name] = {"decisions": n, "share": round(n / cases, 4), "net_atr": round(mean - COST, 4), "standard_error": round(error, 4),
                     "paid_calls": len(panel["reads"])}  # fmt: skip
    return out


def compare(*, cases: int = 12_000) -> dict[str, Any]:
    """The conditions side by side. Which of them holds for the real agents is not known from a simulation."""
    rows = []
    for source, worth in (("both sources inform", dict(WORTH)), ("cross-market is noise", {**WORTH, "cross_market": 0.0})):
        for shared in (0.1, 0.4, 0.7):
            for dilution in (0.0, 0.5, 1.0):
                rows.append({"market": source, "shared_error": shared, "dilution": dilution, "panels": simulate(shared, dilution, worth, cases=cases)})
    return {"version": VERSION, "synthetic": True, "call_share": CALL_SHARE, "cost_atr": COST, "rows": rows}

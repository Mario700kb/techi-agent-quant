"""What a planned study says about a mechanism ACROSS markets (LAB, ``techi-cross-market/1``). Learning v2 is untouched.

Five answers are kept apart, because each asks for something else:

* ``works_in_several``  shown on at least two markets that do not move together (EURUSD and USDJPY are one bet);
* ``works_in_one``      shown on one market (or one group); ``untested_elsewhere`` says when the others had too few trades;
* ``regime_dependent``  not shown overall, shown inside a trend state named before the run;
* ``trend_only``        it earned, but not once the market's own move is taken out: the instrument rose or fell, no more;
* ``not_shown`` / ``insufficient``.

"Shown" = enough trades and days, a positive result in every window without the market's own move, still positive net of
every cost scenario, better than random trades of the same hours, and significant after Holm's correction over EVERY unit
of the plan and of every plan before it. A plan is judged whole: a missing or extra result refuses it, so nobody reads only the good half. All of it is
development data: a class is an observation to test again, never a validation.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.research import instrument_spans, instruments, multi_asset, portfolio
from maq_api.research.scalp_stats import holm

FORMAT: Final = "techi-cross-market/1"
LESSONS: Final = "techi-cross-market-lessons/1"
MIN_TRADES: Final = 30
MIN_DAYS: Final = 20
ALPHA: Final = 0.05
#: the generator reads no cross-market lesson: opening it needs a new generator version and the operator's approval
GENERATOR_RELEASED: Final = False


class StudyIncomplete(ValueError):
    pass


def pooled(parts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Several disjoint windows as one sample (each window's days are its own)."""
    parts = [p for p in parts if p["n"]]
    n = sum(p["n"] for p in parts)
    if not n:
        return {"n": 0, "days": 0, "mean": None, "p": 1.0}
    mean = sum(p["n"] * p["mean"] for p in parts) / n
    known = all(p["se"] is not None for p in parts)
    se = math.sqrt(sum((p["n"] * p["se"]) ** 2 for p in parts)) / n if known else 0.0
    # a normal approximation: MIN_DAYS keeps it from being read on a handful of days
    p = 0.5 * math.erfc(mean / se / math.sqrt(2)) if se > 0 else 1.0
    return {"n": n, "days": sum(q["days"] for q in parts), "mean": round(mean, 6), "p": p}


def _enough(s: Mapping[str, Any]) -> bool:
    return bool(s["n"] >= MIN_TRADES and s["days"] >= MIN_DAYS)


def check_returns(returns: portfolio.Returns, end: datetime) -> str:
    """Daily returns obey the periods too: development days of their own instrument, none after the study. Their sha256."""
    for symbol, days in returns.items():
        for day in days:
            start = datetime(day.year, day.month, day.day, tzinfo=UTC)
            instrument_spans.assert_window(start, start + timedelta(days=1), instrument=instruments.symbol_of(symbol))
            if start >= end:
                raise StudyIncomplete(f"a daily return of {symbol} after the study's last window")
    body = {s: {d.isoformat(): v for d, v in sorted(days.items())} for s, days in sorted(returns.items())}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def study(plan: Mapping[str, Any], results: Sequence[Mapping[str, Any]], returns: portfolio.Returns, marks: Path) -> dict[str, Any]:
    """``returns``: daily returns of the instruments (``market_run.daily_returns``): which markets move together. ``marks``: the
    folder of started plans: their recorded results, and how many units were tried before."""
    counted = multi_asset.validate(plan, marks=marks)
    end = max(multi_asset.instant(b) for _, b in plan["windows"].values())
    returns_sha, before = check_returns(returns, end), end.date()
    sha = multi_asset.plan_sha256(plan)
    windows = {name: "|".join(multi_asset.instant(x).isoformat() for x in w) for name, w in plan["windows"].items()}
    found = {multi_asset.result_key(r): r for r in results}
    wanted = {(u["instrument"], u["strategy_version"], w, s) for u in plan["units"] for w in windows.values() for s in plan["scenarios"]}
    if any(r["plan_sha256"] != sha for r in results) or len(found) != len(results) or set(found) != wanted:
        raise StudyIncomplete(f"{len(wanted - set(found))} planned runs missing, {len(set(found) - wanted)} not planned, or one twice")
    if not all(multi_asset.recorded(r, marks) for r in results):
        raise StudyIncomplete("a result is not the one its run recorded")

    cells = []
    for u in plan["units"]:
        name = (u["instrument"], u["strategy_version"])
        base = [found[(*name, w, "base")] for w in windows.values()]
        every = [found[(*name, w, s)] for w in windows.values() for s in plan["scenarios"]]
        cells.append({
            "mechanism": u["mechanism"], "instrument": u["instrument"], "timeframe": u["timeframe"], "strategy_version": u["strategy_version"],
            "own": pooled([r["without_market_r"] for r in base]), "net": pooled([r["net_r"] for r in base]),
            "every_window": all((r["without_market_r"]["mean"] or 0) > 0 for r in base),
            "every_cost": all((r["net_r"]["mean"] or 0) > 0 for r in every),
            "above_random": all(_above_random(r) for r in base),
            "regimes": {k: pooled([r["by_regime"][k] for r in base if k in r["by_regime"]]) for k in plan["regimes"]},
        })  # fmt: skip
    # a unit of an EARLIER plan was a chance to look good as well: splitting one study into small plans buys nothing
    earlier = {f"earlier-{k}": 1.0 for k in range(counted["earlier_multi_asset_units"])}
    own = holm({**{str(i): c["own"]["p"] for i, c in enumerate(cells)}, **earlier})
    net = holm({**{str(i): c["net"]["p"] for i, c in enumerate(cells)}, **earlier})
    # every state with enough trades is one more look, on every unit
    looks = holm({f"{i}:{k}": s["p"] for i, c in enumerate(cells) for k, s in c["regimes"].items() if _enough(s)} | earlier)
    for i, c in enumerate(cells):
        c["own"]["p_corrected"], c["net"]["p_corrected"] = own[str(i)], net[str(i)]
        good = [k for k in c["regimes"] if looks.get(f"{i}:{k}", 1.0) <= ALPHA and c["regimes"][k]["mean"] > 0]
        c["class"] = _cell_class(c, good)
        c["regimes_shown"] = good if c["class"] == "regime_dependent" else []
    return {"format": FORMAT, "plan_sha256": sha, "standing": "development data: an observation, never a validation",
            "units": len(cells), "regime_looks": len(looks) - len(earlier), "corrected_for": len(cells) + len(earlier),
            "programme_units": counted["programme_units"], "returns_sha256": returns_sha, "cells": cells,
            "mechanisms": [_mechanism(m, [c for c in cells if c["mechanism"] == m["id"]], returns, before) for m in plan["mechanisms"]]}  # fmt: skip


def _above_random(r: Mapping[str, Any]) -> bool:
    """Beaten by few random sets, and compared on nearly all of its trades."""
    c = r["control"]
    return bool(c["p"] is not None and c["p"] <= ALPHA and c["trades"] >= 0.8 * r["net_r"]["n"])


def _cell_class(c: Mapping[str, Any], regimes: Sequence[str]) -> str:
    if not _enough(c["own"]):
        return "insufficient"
    if c["own"]["p_corrected"] <= ALPHA and c["every_window"] and c["every_cost"] and c["above_random"]:
        return "shown"
    if regimes and c["every_cost"]:
        return "regime_dependent"
    if c["net"]["p_corrected"] <= ALPHA and c["own"]["p_corrected"] > ALPHA:
        return "trend_only"
    return "not_shown"


def _mechanism(m: Mapping[str, str], cells: Sequence[Mapping[str, Any]], returns: portfolio.Returns, before: date) -> dict[str, Any]:
    by = {k: sorted({c["instrument"] for c in cells if c["class"] == k})
          for k in ("shown", "regime_dependent", "trend_only", "not_shown", "insufficient")}  # fmt: skip
    independent = portfolio.groups(by["shown"], returns, before)
    if len(independent) >= 2:
        verdict = "works_in_several"
    elif by["shown"]:
        verdict = "works_in_one"
    else:
        verdict = next((k for k in ("regime_dependent", "trend_only", "not_shown") if by[k]), "insufficient")
    return {"id": m["id"], "kind": m["kind"], "class": verdict, "independent_markets": len(independent), "groups": independent,
            "markets": by, "untested_elsewhere": by["insufficient"]}  # fmt: skip


def lessons(result: Mapping[str, Any]) -> dict[str, Any]:
    """The study in words a person reads: no price, no p-value, no gate. Not a Learning v2 lesson and not in its record."""
    advice = {
        "works_in_several": "test again on data nobody has seen, on the same markets, without a change",
        "works_in_one": "explain why only this market, before anything else; one market of several can be luck",
        "regime_dependent": "write the state as a condition of a NEW plan; this result does not count for it",
        "trend_only": "nothing to keep: holding the instrument did the same",
        "not_shown": "do not repeat it with other parameters",
        "insufficient": "no statement: too few trades",
    }
    return {"format": LESSONS, "plan_sha256": result["plan_sha256"],
            "items": [{"mechanism": m["id"], "kind": m["kind"], "class": m["class"], "markets": m["markets"],
                       "independent_markets": m["independent_markets"], "next": advice[m["class"]]} for m in result["mechanisms"]]}  # fmt: skip


def for_generator(result: Mapping[str, Any]) -> dict[str, Any]:
    if not GENERATOR_RELEASED:
        raise PermissionError("cross-market lessons are not released to a generator")
    return lessons(result)  # pragma: no cover - closed by the constant above

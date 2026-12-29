"""What a planned study says about a mechanism ACROSS markets (LAB, ``techi-cross-market/2``). Learning v2 is untouched.

Six answers are kept apart, because each asks for something else:

* ``works_together``    shown when the trades of all its markets are read as ONE sample by day, without resting on one market;
* ``works_in_several``  shown on at least two markets that do not move together (EURUSD and USDJPY are one bet);
* ``works_in_one``      shown on one market (or one group); ``untested_elsewhere`` says when the others had too few trades;
* ``regime_dependent``  not shown overall, shown inside a trend state named before the run;
* ``trend_only``        it earned, but not once the market's own move is taken out: the instrument rose or fell, no more;
* ``not_shown`` / ``insufficient``.

"Shown" = enough trades and days, a positive result in every window without the market's own move, still positive net of
every cost scenario, better than random trades of the same hours (a rule that IS an hour: of the other hours, ``multi_asset.CLOCK_KINDS``), and significant after Holm's correction over EVERY unit
of the plan and of every plan before it. Together (``together``) = the same, with a DAY as one draw whatever the number of markets that
traded on it (markets that move together are not several proofs), above the average random double, and still positive without its best
group of markets. The two questions share one error: each is corrected at ``ALPHA / 2``. A plan is judged whole: a missing or extra result refuses it, so nobody reads only the good half. All of it is
development data: a class is an observation to test again, never a validation.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from maq_api.research import instrument_spans, instruments, multi_asset, portfolio
from maq_api.research.scalp_stats import holm

FORMAT: Final = "techi-cross-market/2"
LESSONS: Final = "techi-cross-market-lessons/1"
MIN_TRADES: Final = 30
MIN_DAYS: Final = 20
ALPHA: Final = 0.05
SHARE: Final = ALPHA / 2  # the markets one by one, and the markets together: two families, one error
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
    wanted = {(u["instrument"], u["strategy_version"], windows[w], s) for u in plan["units"] for w in u["windows"] for s in plan["scenarios"]}
    if any(r["plan_sha256"] != sha for r in results) or len(found) != len(results) or set(found) != wanted:
        raise StudyIncomplete(f"{len(wanted - set(found))} planned runs missing, {len(set(found) - wanted)} not planned, or one twice")
    if not all(multi_asset.recorded(r, marks) for r in results):
        raise StudyIncomplete("a result is not the one its run recorded")
    kinds = {m["id"]: m["kind"] for m in plan["mechanisms"]}
    clock = {(u["instrument"], u["strategy_version"]) for u in plan["units"] if kinds[u["mechanism"]] in multi_asset.CLOCK_KINDS}
    if any(((r["instrument"], r["strategy_version"]) in clock) != ("other times of day" in str(r["control"].get("method"))) for r in results):
        raise StudyIncomplete("a rule that is an hour is compared with the other hours, and only such a rule")

    cells = []
    for u in plan["units"]:
        name = (u["instrument"], u["strategy_version"])
        base = [found[(*name, windows[w], "base")] for w in u["windows"]]
        every = [found[(*name, windows[w], s)] for w in u["windows"] for s in plan["scenarios"]]
        cells.append({
            "mechanism": u["mechanism"], "instrument": u["instrument"], "timeframe": u["timeframe"], "strategy_version": u["strategy_version"],
            "own": pooled([r["without_market_r"] for r in base]), "net": pooled([r["net_r"] for r in base]),
            "every_window": all((r["without_market_r"]["mean"] or 0) > 0 for r in base),
            "every_cost": all((r["net_r"]["mean"] or 0) > 0 for r in every),
            "above_random": all(_above_random(r) for r in base),
            "regimes": {k: pooled([r["by_regime"][k] for r in base if k in r["by_regime"]]) for k in plan["regimes"]},
        })  # fmt: skip
    # a unit of an EARLIER plan, of any LAB study, was a chance to look good as well: splitting one study into small plans buys nothing
    earlier = {f"earlier-{k}": 1.0 for k in range(counted["earlier_units"])}
    own = holm({**{str(i): c["own"]["p"] for i, c in enumerate(cells)}, **earlier})
    net = holm({**{str(i): c["net"]["p"] for i, c in enumerate(cells)}, **earlier})
    # every state with enough trades is one more look, on every unit
    looks = holm({f"{i}:{k}": s["p"] for i, c in enumerate(cells) for k, s in c["regimes"].items() if _enough(s)} | earlier)
    pools = _pools(plan, found, windows, returns, before, earlier)
    for i, c in enumerate(cells):
        c["own"]["p_corrected"], c["net"]["p_corrected"] = own[str(i)], net[str(i)]
        good = [k for k in c["regimes"] if looks.get(f"{i}:{k}", 1.0) <= ALPHA and c["regimes"][k]["mean"] > 0]
        c["class"] = _cell_class(c, good)
        c["regimes_shown"] = good if c["class"] == "regime_dependent" else []
    return {"format": FORMAT, "plan_sha256": sha, "standing": "development data: an observation, never a validation",
            "units": len(cells), "regime_looks": len(looks) - len(earlier), "corrected_for": len(cells) + len(earlier),
            "programme_units": counted["programme_units"], "spread_basis": sorted({str(r["spread_basis"]) for r in results if r.get("spread_basis")}), "returns_sha256": returns_sha, "cells": cells, "together": pools,
            "mechanisms": [_mechanism(m, [c for c in cells if c["mechanism"] == m["id"]], returns, before,
                                        [p for p in pools if p["mechanism"] == m["id"]]) for m in plan["mechanisms"]]}  # fmt: skip


def _clustered(values: Sequence[float], days: Sequence[str]) -> dict[str, Any]:
    """The mean with a DAY as one draw, over every market that traded on it, and its one-sided p."""
    n = len(values)
    by: dict[str, float] = defaultdict(float)
    if not n:
        return {"n": 0, "days": 0, "mean": None, "p": 1.0}
    mean = math.fsum(values) / n
    for x, d in zip(values, days, strict=True):
        by[d] += x - mean
    g = len(by)
    se = math.sqrt(math.fsum(x * x for x in by.values()) * g / (g - 1)) / n if g > 1 else 0.0
    return {"n": n, "days": g, "mean": round(mean, 6), "p": 0.5 * math.erfc(mean / se / math.sqrt(2)) if se > 0 else 1.0}


def _periods(spells: Sequence[tuple[datetime, datetime]]) -> list[tuple[str, str]]:
    """Windows of several markets that overlap are one period (gold's own start is not another period)."""
    out: list[tuple[datetime, datetime]] = []
    for a, b in sorted(spells):
        if out and a < out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return [(a.date().isoformat(), b.date().isoformat()) for a, b in out]


def _pools(plan: Mapping[str, Any], found: Mapping[Any, Mapping[str, Any]], windows: Mapping[str, str], returns: portfolio.Returns, before: date,
           earlier: Mapping[str, float]) -> list[dict[str, Any]]:  # fmt: skip
    """One mechanism on one timeframe over all of its markets."""
    out = []
    for name, timeframe in sorted({(u["mechanism"], u["timeframe"]) for u in plan["units"]}):
        units = [u for u in plan["units"] if (u["mechanism"], u["timeframe"]) == (name, timeframe)]
        markets = sorted({u["instrument"] for u in units})
        groups = portfolio.groups(markets, returns, before)
        if len(groups) < 2:
            continue  # one market, or markets that are one bet: the units say all there is

        def trades(scenario: str, units: Sequence[Mapping[str, Any]] = units) -> list[tuple[str, Mapping[str, Any]]]:
            return [(u["instrument"], t) for u in units for w in u["windows"]
                    for t in found[(u["instrument"], u["strategy_version"], windows[w], scenario)]["trade_list"]]  # fmt: skip

        base = trades("base")
        measured = [t for _, t in base if t["above_random_r"] is not None]
        own = _clustered([t["own_r"] for _, t in base], [t["day"] for _, t in base])
        above = _clustered([t["above_random_r"] for t in measured], [t["day"] for t in measured])
        spells = _periods([(multi_asset.instant(a), multi_asset.instant(b)) for a, b in (plan["windows"][w] for u in units for w in u["windows"])])
        by_period = {f"{a}..{b}": _mean([t["own_r"] for _, t in base if a <= t["day"] < b]) for a, b in spells}
        without = {"+".join(g): _mean([t["own_r"] for s, t in base if s not in g]) for g in groups}
        costs = {s: _mean([t["net_r"] for _, t in trades(s)]) for s in plan["scenarios"]}
        out.append({"mechanism": name, "timeframe": timeframe, "markets": markets, "groups": groups, "own": own, "above_random": above,
                    "compared_with_random": len(measured), "by_period": by_period, "without_group": without, "net_by_cost": costs})  # fmt: skip
    p_own = holm({**{str(i): p["own"]["p"] for i, p in enumerate(out)}, **earlier})
    p_above = holm({**{str(i): p["above_random"]["p"] for i, p in enumerate(out)}, **earlier})
    for i, p in enumerate(out):
        p["own"]["p_corrected"], p["above_random"]["p_corrected"] = p_own[str(i)], p_above[str(i)]
        sure = p_own[str(i)] <= SHARE and p_above[str(i)] <= SHARE and p["compared_with_random"] >= 0.8 * p["own"]["n"]
        steady = all((x or 0) > 0 for part in ("by_period", "without_group", "net_by_cost") for x in p[part].values())
        p["class"] = "insufficient" if not _enough(p["own"]) else "shown" if sure and steady else "not_shown"
    return out


def _mean(values: Sequence[float]) -> float | None:
    return round(math.fsum(values) / len(values), 6) if values else None


def _above_random(r: Mapping[str, Any]) -> bool:
    """Beaten by few random sets, and compared on nearly all of its trades."""
    c = r["control"]
    return bool(c["p"] is not None and c["p"] <= ALPHA and c["trades"] >= 0.8 * r["net_r"]["n"])


def _cell_class(c: Mapping[str, Any], regimes: Sequence[str]) -> str:
    if not _enough(c["own"]):
        return "insufficient"
    if c["own"]["p_corrected"] <= SHARE and c["every_window"] and c["every_cost"] and c["above_random"]:
        return "shown"
    if regimes and c["every_cost"]:
        return "regime_dependent"
    if c["net"]["p_corrected"] <= ALPHA and c["own"]["p_corrected"] > ALPHA:
        return "trend_only"
    return "not_shown"


def _mechanism(m: Mapping[str, str], cells: Sequence[Mapping[str, Any]], returns: portfolio.Returns, before: date,
               pools: Sequence[Mapping[str, Any]]) -> dict[str, Any]:  # fmt: skip
    by = {k: sorted({c["instrument"] for c in cells if c["class"] == k})
          for k in ("shown", "regime_dependent", "trend_only", "not_shown", "insufficient")}  # fmt: skip
    independent = portfolio.groups(by["shown"], returns, before)
    if len(independent) >= 2:
        verdict = "works_in_several"
    elif any(p["class"] == "shown" for p in pools):
        verdict = "works_together"
    elif by["shown"]:
        verdict = "works_in_one"
    else:
        verdict = next((k for k in ("regime_dependent", "trend_only", "not_shown") if by[k]), "insufficient")
    return {"id": m["id"], "kind": m["kind"], "class": verdict, "independent_markets": len(independent), "groups": independent,
            "together": {p["timeframe"]: p["class"] for p in pools}, "markets": by, "untested_elsewhere": by["insufficient"]}  # fmt: skip


def lessons(result: Mapping[str, Any]) -> dict[str, Any]:
    """The study in words a person reads: no price, no p-value, no gate. Not a Learning v2 lesson and not in its record."""
    advice = {
        "works_in_several": "test again on data nobody has seen, on the same markets, without a change",
        "works_together": "test the same markets together again on data nobody has seen, without a change; no single market is proven",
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

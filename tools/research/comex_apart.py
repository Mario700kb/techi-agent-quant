"""Why do GC and XAUUSD not move together in some months: a defect of the data, or the market? Files of this computer only; no network.

    python tools/research/comex_apart.py --data DIR --store DIR_OF_REGISTERED_EXPORTS

The rule was written before the first answer (operator's task of 2026-12-27). A defect counts only when it can EXPLAIN the failure: each one is
repaired in turn, and then all together, and the month is measured again with the unchanged limit of ``comex_dataset``. When a repair brings the month
over the limit the cause is technical. When none does, and the distance between the two prices really wandered (it did not come back within the hour),
the cause is the market. Anything else is UNDECIDED. The same is asked once more of only the days the study reads (added after the first answer, which
named a day that the plan had already left out): a defect on a day nobody reads does not touch the study. Nothing is left out of the study by this tool and no limit is changed.

Prints yes / no, dates and one word a month; never a price or a derived figure (``research.comex.GRANTS``). Figures: ``DIR/APART_LOCAL.md``.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import statistics
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from maq_api.research import rule_screen
from research_engine import comex_cells as cc
from research_engine import comex_edge_study as study
from research_engine import scalp_edge_study as base
from research_engine.factors import LONDON
from tools.research.comex_dataset import LIMITS

RULE: Final[dict[str, Any]] = {
    "limit": LIMITS["spot_correlation"],
    "clock_minutes": 10,  # each DAY may take its own best shift: more than any real clock error could ask for
    "roll_days": 4,  # calendar days on each side of a change of contract
    "own_trades_usd": 0.5,  # the middle of the quote must lie this near to the last trade of the same minute
    "spike": {"times_median": 5.0, "comes_back": 0.8},  # a step between the two prices that is gone one bar later is a bad quote
    "wandered": 0.5,  # variance of the hourly change of the distance / 12 x that of the five-minute change; a bad quote gives about 0.1, a real move about 1
}


@dataclass(frozen=True, slots=True)
class Step:
    """Five minutes of both prices, as logarithmic returns; one contract at both ends."""

    end: int
    gc: float
    xau: float
    traded: float | None  # GC by its trades
    confirmed: bool  # both quotes agree with the trades of their minute
    whole: bool  # no missing minute in between
    unchanged: bool  # the broker's close did not move


def day(end: int) -> date:
    return datetime.fromtimestamp(end, UTC).date()


def steps(minutes: Mapping[int, cc.Minute], close: Mapping[int, float], shift: int = 0) -> list[Step]:
    """``shift`` minutes: GC read later (above 0) or earlier than the broker's bar."""
    out = []
    for end, now in sorted(close.items()):
        old = close.get(end - 300)
        first = end - cc.LEAD - 60 + 60 * shift
        a, b = minutes.get(first), minutes.get(first - 300)
        if old is None or a is None or b is None or a.contract != b.contract:
            continue
        out.append(Step(end, math.log(a.mid_close / b.mid_close), math.log(now / old),
                        math.log(a.close / b.close) if a.trades and b.trades else None,
                        all(m.trades > 0 and abs(m.close - m.mid_close) <= RULE["own_trades_usd"] for m in (a, b)),
                        all((m := minutes.get(first - 60 * k)) is not None and m.contract == a.contract for k in range(5)), now == old))  # fmt: skip
    return out


def together(rows: Sequence[tuple[float, float]]) -> float:
    return statistics.correlation([x for x, _ in rows], [y for _, y in rows]) if len(rows) >= 60 else 0.0


def pairs(found: Sequence[Step]) -> list[tuple[float, float]]:
    return [(s.gc, s.xau) for s in found]


def without_spikes(found: Sequence[Step]) -> list[Step]:
    apart = {s.end: s.gc - s.xau for s in found}
    usual = statistics.median(abs(x) for x in apart.values())
    bad: set[int] = set()
    for end, x in apart.items():
        after = apart.get(end + 300)
        if after is not None and abs(x) > RULE["spike"]["times_median"] * usual and abs(x + after) <= (1 - RULE["spike"]["comes_back"]) * abs(x):
            bad |= {end, end + 300}
    return [s for s in found if s.end not in bad]


def wandered(found: Sequence[Step]) -> float:
    """Variance ratio of the change of the distance between the prices, hour against twelve times five minutes."""
    apart = {s.end: s.gc - s.xau for s in found}
    hours = [sum(apart[end - 300 * k] for k in range(12)) for end in apart if all(end - 300 * k in apart for k in range(12))]
    one = statistics.pvariance(apart.values()) if len(apart) > 1 else 0.0
    return statistics.pvariance(hours) / (12 * one) if len(hours) > 60 and one else 0.0


def on_its_best_clock(shifted: Mapping[int, Sequence[Step]]) -> tuple[list[tuple[float, float]], list[date]]:
    """Every day with the shift that suits it best, and the days whose best shift is not zero AND lifts them over the limit."""
    by: dict[date, dict[int, list[Step]]] = defaultdict(lambda: defaultdict(list))
    for shift, found in shifted.items():
        for s in found:
            by[day(s.end)][shift].append(s)
    out: list[tuple[float, float]] = []
    wrong = []
    for d, choices in sorted(by.items()):
        fit = {shift: together(pairs(x)) for shift, x in choices.items()}
        best = max(fit, key=lambda k: (fit[k], -abs(k)))
        if best and fit.get(0, 0.0) < RULE["limit"] <= fit[best]:
            wrong.append(d)
        out += pairs(choices[best])
    return out, wrong


def month(shifted: Mapping[int, Sequence[Step]], left_out: Callable[[date], bool], rolls: Sequence[date]) -> dict[str, Any]:
    found = list(shifted[0])
    near = timedelta(days=RULE["roll_days"])

    def far(s: Step) -> bool:
        return all(abs(day(s.end) - r) > near for r in rolls)

    clean = without_spikes(found)
    clocked, wrong = on_its_best_clock(shifted)
    repaired = {
        "clock": clocked,
        "change_of_contract": pairs([s for s in found if far(s)]),
        "gaps": pairs([s for s in found if s.whole]),
        "quotes_not_confirmed_by_trades": pairs([s for s in found if s.confirmed]),
        "trades_instead_of_quotes": [(s.traded, s.xau) for s in found if s.traded is not None],
        "single_bad_quotes": pairs(clean),
        "frozen_broker_price": pairs([s for s in found if not s.unchanged]),
        "days_the_study_leaves_out": pairs([s for s in found if not left_out(day(s.end))]),
        "all_of_them": pairs([s for s in clean if far(s) and s.whole and s.confirmed and not s.unchanged and not left_out(day(s.end))]),
    }
    hours = [s for s in found if study.PLAN["hours_london"][0] <= datetime.fromtimestamp(s.end - 300, LONDON).hour < study.PLAN["hours_london"][1]]
    by: dict[date, list[Step]] = defaultdict(list)
    for s in found:
        by[day(s.end)].append(s)
    fit = {k: together(v) for k, v in repaired.items()}
    ratio, plain = wandered(clean), together(pairs(found))
    explains = [k for k, v in fit.items() if v >= RULE["limit"]]
    return {"plain": plain, "repaired": fit, "in_study_hours": together(pairs(hours)), "wandered": ratio,
            "low_days": [str(d) for d, x in sorted(by.items()) if len(x) >= 60 and together(pairs(x)) < RULE["limit"]],
            "wrong_clock_days": [str(d) for d in wrong], "explained_by": explains,
            "distance": statistics.pstdev([s.gc - s.xau for s in clean]), "gold": statistics.pstdev([s.xau for s in clean]),
            "cause": "TOGETHER" if plain >= RULE["limit"] else "TECHNICAL" if explains or wrong else "MARKET" if ratio >= RULE["wandered"] else "UNDECIDED"}  # fmt: skip


def confined(found: Sequence[Step], left_out: Callable[[date], bool]) -> bool:
    """No repair of the OTHER days brings the month over the limit: the defect lies on the left-out days alone."""
    away = [s for s in found if left_out(day(s.end))]
    kept = [s for s in found if not left_out(day(s.end))]
    tries = ([s for s in kept if s.whole], [s for s in kept if s.confirmed], [s for s in kept if not s.unchanged], without_spikes(kept))
    return bool(away) and all(together(pairs([*away, *x])) < RULE["limit"] for x in tries)


def measure(minutes: Sequence[cc.Minute], close: Mapping[int, float], left_out: Callable[[date], bool], *, studied: bool = False) -> dict[str, dict[str, Any]]:
    by = {m.start: m for m in minutes}
    rolls = [day(b.start) for a, b in itertools.pairwise(minutes) if a.contract != b.contract]
    reach = RULE["clock_minutes"]
    cut: dict[str, dict[int, list[Step]]] = defaultdict(lambda: {k: [] for k in range(-reach, reach + 1)})
    for shift in range(-reach, reach + 1):
        for s in steps(by, close, shift):
            if not (studied and left_out(day(s.end))):
                cut[f"{day(s.end):%Y-%m}"][shift].append(s)
    return {name: {**month(found, left_out, rolls), "only_left_out_days": confined(found[0], left_out)} for name, found in sorted(cut.items())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Why GC and XAUUSD come apart; prints yes / no and dates only")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--store", type=Path, required=True)
    args = parser.parse_args(argv)
    raw, _, minutes = study.load(args.store, args.data / "cells.csv")
    gold = rule_screen.frame(raw, sha256=study.XAU_M5, rule=base.CLOCK, timeframe="M5")
    close = {int(t.timestamp()) + 300: c for t, c in zip(gold.times, gold.prices["close"], strict=True)}
    away = study.left_out(study.PLAN)
    found, read = (measure(minutes, close, away, studied=x) for x in (False, True))
    apart = [m for m, x in found.items() if x["cause"] != "TOGETHER"]
    others = [x for m, x in found.items() if m not in apart]
    (args.data / "APART_LOCAL.md").write_text("\n".join([
        "# GC and XAUUSD apart: figures", "", "**Local only. Contains figures derived from CME data: do not give this file to a hosted AI model.**", "",
        "```json", json.dumps({"rule": RULE, "months": found, "days_the_study_reads": read}, indent=1), "```", ""]))  # fmt: skip
    print(json.dumps({"months": len(found), "months_apart": apart, "why": {m: {
        "cause": (x := found[m])["cause"], "repair_that_brings_it_over_the_limit": x["explained_by"], "days_with_a_wrong_clock": x["wrong_clock_days"],
        "together_in_the_study_hours": x["in_study_hours"] >= RULE["limit"], "the_distance_wandered": x["wandered"] >= RULE["wandered"],
        "distance_moved_more_than_in_every_other_month": x["distance"] > max(y["distance"] for y in others),
        "gold_moved_less_than_in_the_middle_month": x["gold"] < statistics.median(y["gold"] for y in others),
        "days_apart": x["low_days"], "the_defect_lies_on_left_out_days_only": x["only_left_out_days"]} for m in apart},
        "days_the_study_reads": {"months_apart": {m: x["cause"] for m, x in read.items() if x["cause"] != "TOGETHER"}, **{m: {
            "over_the_limit": read[m]["plain"] >= RULE["limit"], "in_the_study_hours": read[m]["in_study_hours"] >= RULE["limit"],
            "repair_that_brings_it_over_the_limit": read[m]["explained_by"], "days_with_a_wrong_clock": read[m]["wrong_clock_days"],
            "the_distance_wandered": read[m]["wandered"] >= RULE["wandered"], "days_apart": read[m]["low_days"]} for m in apart}}}, indent=1))  # fmt: skip
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:  # its message could hold a value of the data
        print(f"FAILED {type(error).__name__}", file=sys.stderr)
        sys.exit(1)

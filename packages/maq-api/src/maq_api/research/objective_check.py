"""Objective check (``techi-objective-check/1``): can a campaign's objective be met at all, asked before anything is paid.

It reads the limits an operator writes in words (hold at least / at most, bars, stop, expected move as a multiple of the
cost, number of ideas) and compares them with the bounds every candidate is validated against and with the recorded market
research of the timeframe.

A sentence is no proof by itself: "hold winners for at least 4 hours and close losers within 60 minutes" holds two limits a
strategy can keep. ``refusals`` therefore come only from sentences that say one thing about EVERY trade and nothing else
(``_EVERY_MIN`` / ``_EVERY_MAX``), and only when no candidate can keep them. The same doubt read from any other wording, and
what the market data make unlikely, is a ``warning`` with its numbers. A sentence it does not understand, or a negated one,
is not read: ``read`` shows the operator what was understood. No result, no gate, no text sent to a model.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from maq_api.messages import coded
from maq_api.research.styles import MINUTES

FORMAT: Final = "techi-objective-check/1"
_WORDS: Final = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                 "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "sixty": 60}  # fmt: skip
_N: Final = r"(?P<n>\d+(?:\.\d+)?|" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")"
_UNIT: Final = r"[\s-]*(?P<unit>minutes?|mins?|hours?|bars?)\b"
_HOLD: Final = r"\b(?:hold|holds|holding|held|keep|kept)\b[^.;]{0,40}?"
_MIN: Final = (re.compile(_HOLD + r"\b(?:at least|for no less than|more than)\s+" + _N + _UNIT),
               re.compile(_HOLD + _N + _UNIT + r"\s+or\s+(?:longer|more)"))  # fmt: skip
_MAX: Final = (re.compile(r"\b(?:close|closes|closed|exit|exits|exited|flat|end|ends)\b[^.;]{0,40}?\bwithin\s+" + _N + _UNIT),
               re.compile(_HOLD + r"\b(?:at most|up to|no longer than|not longer than|no more than|less than)\s+" + _N + _UNIT),
               re.compile(r"\btime (?:exit|limit)\b[^.;]{0,20}?\b(?:at most|up to|no more than)\s+" + _N + _UNIT),
               re.compile(_HOLD + _N + _UNIT + r"\s+or\s+(?:shorter|less)"))  # fmt: skip
_COST: Final = re.compile(r"\b" + _N + r"\s*(?:times|x)\s+(?:the\s+)?(?:round[- ]trip\s+|execution\s+|trading\s+)?costs?\b")
_STOP: Final = re.compile(r"\bstop\b[^.;]{0,30}?" + _N + r"\s*atr\s+or\s+wider")
_IDEAS: Final = re.compile(r"\b(?:propose|suggest|develop|give|create)\s+" + _N + r"\b(?!\s*(?:atr|minutes?|hours?|bars?))")
_NEGATED: Final = re.compile(r"\b(?:not|never|no need to|avoid|without|don't|do not|rather than|instead of)\b[^.;,:]*$")
_ALL: Final = r"(?:each|every|all)(?: the)? (?:trade|position)s?(?: open)?"
_EVERY_MIN: Final = (re.compile(r"(?:hold|keep) " + _ALL + r" (?:for )?(?:at least|no less than) " + _N + _UNIT),)
_EVERY_MAX: Final = (re.compile(r"(?:close|exit) " + _ALL + r" within " + _N + _UNIT),
                     re.compile(r"(?:hold|keep) " + _ALL + r" (?:for )?(?:at most|no longer than|no more than) " + _N + _UNIT))  # fmt: skip
#: words that give a limit a case of its own: with one of them in the objective nothing is proven
_CASES: Final = re.compile(r"\b(?:or|either|unless|except|otherwise|if|when|first|second|other|another|variants?|alternat\w*)\b")
#: above this share of the typical move the round trip leaves little room (a warning, never a limit)
HEAVY_COST: Final = 1 / 3


def _number(text: str) -> float:
    return float(_WORDS.get(text, 0) or text)


def _found(patterns: tuple[re.Pattern[str], ...], text: str) -> list[tuple[float, str, str]]:
    out = []
    for pattern in patterns:
        for m in pattern.finditer(text):
            clause = re.split(r"[.;:]", text[: m.start()])[-1]
            if _NEGATED.search(clause):  # "do not hold for two hours or longer" asks for the opposite: not read
                continue
            unit = str(m.groupdict().get("unit") or "")
            out.append((_number(m["n"]), "bars" if unit.startswith("bar") else "hours" if unit.startswith("hour")
                        else "minutes", " ".join(m.group(0).split())))  # fmt: skip
    return out


def _every(patterns: tuple[re.Pattern[str], ...], objective: str | None, step: int) -> list[float]:
    """The limits, in minutes, of the sentences that state one for every trade and nothing else."""
    text = " ".join(str(objective or "").lower().split())
    if _CASES.search(text):
        return []
    out = []
    for sentence in re.split(r"(?:[;!?]|\.(?!\d)|,? and (?=(?:hold|keep|close|exit) ))", text):
        for pattern in patterns:
            m = pattern.fullmatch(sentence.strip())
            if m:
                unit = m["unit"]
                out.append(_number(m["n"]) * (step if unit.startswith("bar") else 60 if unit.startswith("hour") else 1))
    return out


def read(objective: str | None, timeframe: str) -> dict[str, Any]:
    """The limits the objective states, in minutes, ATR and multiples of the cost, each with the words it was read from."""
    text = " ".join(str(objective or "").lower().split())
    step = MINUTES[timeframe]

    def minutes(items: list[tuple[float, str, str]]) -> list[tuple[float, str]]:
        return [(n * (step if unit == "bars" else 60 if unit == "hours" else 1), words) for n, unit, words in items]

    out: dict[str, Any] = {}
    low, high = minutes(_found(_MIN, text)), minutes(_found(_MAX, text))
    if low:
        out["hold_min_minutes"], out["hold_min_words"] = max(low)
    if high:
        out["hold_max_minutes"], out["hold_max_words"] = min(high)
    for key, pattern in (("cost_multiple", _COST), ("stop_min_atr", _STOP), ("ideas", _IDEAS)):
        hits = _found((pattern,), text)
        if hits:
            out[key], out[f"{key}_words"] = max(hits)[0], max(hits)[2]
    return out


def _horizon(costs: Mapping[str, Any], minutes: float) -> tuple[int, Mapping[str, Any]] | None:
    """The longest measured horizon inside ``minutes`` (the shortest one when all are longer)."""
    rows = sorted((int(str(k)[:-1]), v) for k, v in costs.items() if str(k).endswith("m") and isinstance(v, Mapping))
    inside = [r for r in rows if r[0] <= minutes]
    return (inside[-1] if inside else rows[0]) if rows else None


def check(objective: str | None, *, timeframe: str, exit_bounds: Mapping[str, Any], candidates: int | None = None,
          costs: Mapping[str, Any] | None = None, time_limit_required: bool = False) -> dict[str, Any]:  # fmt: skip
    """``exit_bounds``: the bounds every candidate of the campaign is validated against (style and timeframe applied);
    ``time_limit_required``: the campaign's style makes ``max_bars`` mandatory (without it a trade may last longer);
    ``costs``: ``cost_by_horizon`` of the template's recorded market research (None: the cost questions stay open)."""
    said = read(objective, timeframe)
    step = MINUTES[timeframe]
    low, high = (int(x) * step for x in exit_bounds["max_bars"])
    asked_min, asked_max = said.get("hold_min_minutes"), said.get("hold_max_minutes")
    refusals: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    def add(where: list[dict[str, Any]], code: str, **facts: Any) -> None:
        text, message = coded(code, **facts)
        where.append({"code": code.removeprefix("objective."), "text": text, "text_msg": message})

    every_min, every_max = max(_every(_EVERY_MIN, objective, step), default=None), min(_every(_EVERY_MAX, objective, step), default=None)
    if every_min is not None and every_max is not None and every_min > every_max:
        add(refusals, "objective.hold_contradiction", low=f"{every_min:g}", high=f"{every_max:g}")
    elif asked_min is not None and asked_max is not None and asked_min > asked_max:
        add(warnings, "objective.hold_contradiction", low=f"{asked_min:g}", high=f"{asked_max:g}")
    if every_min is not None and every_min > high and time_limit_required:
        add(refusals, "objective.hold_above_bounds", asked=f"{every_min:g}", allowed=high)
    elif asked_min is not None and asked_min > high:  # a trailing, indicator or session exit may hold longer
        add(warnings, "objective.hold_above_bounds", asked=f"{asked_min:g}", allowed=high)
    if every_max is not None and every_max < step:  # no exit but the stop or the target comes before the next bar
        add(refusals, "objective.hold_below_bounds", asked=f"{every_max:g}", allowed=low)
    elif asked_max is not None and asked_max < low:
        add(warnings, "objective.hold_below_bounds", asked=f"{asked_max:g}", allowed=low)
    stop, widest = said.get("stop_min_atr"), float(exit_bounds["stop_loss_atr"][1])
    if stop is not None and stop > widest:
        add(warnings, "objective.stop_above_bounds", asked=f"{stop:g}", allowed=f"{widest:g}")
    ideas = said.get("ideas")
    if ideas is not None and candidates is not None and ideas > candidates:
        add(warnings, "objective.more_ideas_than_slots", asked=f"{ideas:g}", allowed=candidates)
    horizon = min(float(high), asked_max) if asked_max is not None else float(high)
    row = _horizon(costs, horizon) if costs else None
    share = float((row[1].get("round_trip_to_median_abs_move") if row else None) or 0)
    if row is not None and share:
        minutes, stress = row[0], float(row[1].get("round_trip_to_median_abs_move_stress") or 0)
        multiple = said.get("cost_multiple")
        if multiple is not None and multiple > 1 / share:
            add(warnings, "objective.move_rarely_reaches_cost_multiple", asked=f"{multiple:g}", typical=f"{1 / share:.1f}",
                minutes=minutes)  # fmt: skip
        if share > HEAVY_COST or stress > 2 * HEAVY_COST:
            add(warnings, "objective.cost_heavy", share=round(share * 100), stress=round(stress * 100), minutes=minutes)
    return {"format": FORMAT, "read": said, "refusals": refusals, "warnings": warnings,
            "costs_checked": row is not None}  # fmt: skip

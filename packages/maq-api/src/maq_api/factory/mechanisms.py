"""Mechanism classifiers 3 and 4 (``techi-mechanism-classifier/N``) and the canonical executable rule of a specification.

``candidates.mechanism_signature`` versions 1 and 2 name a mechanism from the operands a condition reads. That puts a
different mechanism under one name (a return inside a band read as a band break, a "not yet at the high" limit read as a
breakout) and the same rule under two (z-score 20 crossing -2 is the close crossing the lower 20-bar band). Version 3 reads
operand kind, comparison direction and side together, and keeps the rule itself next to the name. Versions 1 and 2 stay as
they are: recorded campaigns keep their keys; only techi-generator/9 campaigns use version 3.

Version 4 (2026-12-27, AQ #38) corrects names version 3 got wrong; version 3 stays for the campaigns recorded with it:

* a volatility reading that CROSSES a level or its own average is a trigger (``volatility_cross``), not the state "volatile";
* a price crossing a line a fixed share away from an average on the stretched side is a fade of the average, not a
  crossing of it; the middle band is the average it is; a price written on the right with a factor reads as on the left;
* ``failed_break`` needs a price that went beyond the level and a close that did not. Open below and close above a level is a
  break of it, and "above 0.998 x the high, below the high" never touched it.

Pure functions over a specification's rules: no result, no data, nothing stored.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from typing import Any, Final

CLASSIFIER: Final = 3
#: the classifier of NEW campaigns (``research.campaigns.classifier_of``); one campaign has one, two are never compared
LATEST: Final = 4
CLASSIFIERS: Final = (CLASSIFIER, LATEST)

OHLC: Final = ("open", "high", "low", "close")
CROSS: Final = ("cross_above", "cross_below")
_UP: Final = ("gt", "ge", "cross_above")
_FLIP: Final = {"gt": "lt", "lt": "gt", "ge": "le", "le": "ge", "cross_above": "cross_below",
                "cross_below": "cross_above"}  # fmt: skip
_UPPER: Final = {"highest": "breakout_level", "session_high": "session_range_break",
                 "prev_day_high": "session_range_break"}  # fmt: skip
_LOWER: Final = {"lowest": "breakout_level", "session_low": "session_range_break",
                 "prev_day_low": "session_range_break"}  # fmt: skip
_OSCILLATORS: Final = ("rsi",)
_VOLATILITY: Final = ("atr", "stdev")
_AVERAGES: Final = ("ema", "sma")

#: what opens a position: an event or a location that carries the idea
TRIGGERS: Final = frozenset({"breakout_level", "session_range_break", "band_break", "band_fade", "failed_break",
                             "extreme_fade", "average_fade", "pullback_touch", "ma_cross", "di_cross", "oscillator",
                             "range_retest", "range_expansion_bar", "regime_change", "strength_cross"})  # fmt: skip
#: triggers read from indicator kinds the generators' catalog does not offer (``retest``, ``regime``): recognised in a
#: recorded version, never suggested to a model that could not write them
NOT_IN_CATALOG: Final = frozenset({"range_retest", "regime_change"})
#: triggers only version 4 names
SINCE_4: Final = frozenset({"volatility_cross"})
#: a confirmation next to a trigger; the trigger only of a rule that has no other one
WEAK_TRIGGERS: Final = frozenset({"candle_structure", "oscillator_state"})
#: one line per trigger for the generator (what the name means; never a result)
MEANING: Final[dict[str, str]] = {
    "breakout_level": "trade with a break of the N-bar high / low",
    "session_range_break": "trade with a break of a session or previous-day level",
    "band_break": "trade with a close beyond a volatility band",
    "band_fade": "trade against a stretched price: beyond a band or z-score, or its return inside",
    "failed_break": "trade against a level that was crossed and lost again",
    "extreme_fade": "trade against a new N-bar or session extreme",
    "average_fade": "trade against a price a fixed share away from an average",
    "pullback_touch": "trade with the trend after the bar touches an average",
    "ma_cross": "a price or average crossing an average",
    "di_cross": "plus_di and minus_di crossing",
    "oscillator": "rsi crossing a level",
    "range_retest": "a broken level tested again",
    "range_expansion_bar": "a wide bar",
    "regime_change": "the market state has just changed",
    "strength_cross": "adx crossing a level",
    "volatility_cross": "atr or standard deviation crossing a level or its own average",
    "candle_structure": "the shape of the bar alone",
    "oscillator_state": "an rsi range alone",
}


def triggers(version: int = CLASSIFIER) -> frozenset[str]:
    return TRIGGERS | SINCE_4 if version >= 4 else TRIGGERS


def _kinds(spec: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(k): dict(v) for k, v in (spec.get("indicators") or {}).items() if isinstance(v, Mapping)}


def _definition(ind: Mapping[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in ind.items() if v is not None}
    out.setdefault("source", "close")
    out.setdefault("exclude_current", False)
    return out


def _operand(value: Any) -> tuple[str | None, float]:
    if isinstance(value, Mapping):
        return str(value.get("of")), float(value.get("factor") or 1.0)
    return (value, 1.0) if isinstance(value, str) else (None, 1.0)


# --------------------------------------------------------------------------- the canonical rule
def _band_of_zscore(ind: Mapping[str, Any], number: float) -> tuple[str, dict[str, Any]] | None:
    """The 20-bar band a z-score level is: z = (close - mean) / stdev over the same window, so ``z > 2`` is
    ``close > mean + 2 stdev``. Only a close z-score, and only the middle and the 2-deviation bands of the catalog."""
    d = _definition(ind)
    if d.get("source") != "close" or d.get("exclude_current") or d.get("timeframe"):
        return None
    band = {0.0: "mid", 2.0: "upper", -2.0: "lower"}.get(float(number))
    if band is None:
        return None
    out: dict[str, Any] = {"kind": "bollinger", "period": d["period"], "source": "close", "exclude_current": False,
                           "band": band}  # fmt: skip
    if band != "mid":
        out["k"] = 2.0
    return f"bb{d['period']}_{band}", out


def canonical_condition(cond: Mapping[str, Any], kinds: Mapping[str, Mapping[str, Any]]
                        ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:  # fmt: skip
    """One condition in one notation (``a gt b`` = ``b lt a``; a z-score level = its band) and the definitions of the
    indicators the notation reads."""
    op, left, right = str(cond.get("op")), str(cond.get("left")), cond.get("right")
    used = {str(n): _definition(kinds[str(n)]) for n in (left, _operand(right)[0]) if n in kinds}
    if op == "between":
        return {"op": op, "left": left, "low": float(cond["low"]), "high": float(cond["high"])}, used
    if (kinds.get(left) or {}).get("kind") == "zscore" and isinstance(right, int | float):
        found = _band_of_zscore(kinds[left], float(right))
        if found is not None:
            left, right, used = "close", found[0], {found[0]: found[1]}
    if isinstance(right, str):
        flip = (left not in OHLC and right in OHLC) if (left in OHLC) != (right in OHLC) else left > right
        if flip:
            left, right, op = right, left, _FLIP[op]
    elif isinstance(right, Mapping):
        right = {"factor": round(float(right["factor"]), 6), "of": str(right["of"])}
    elif right is not None:
        right = float(right)
    return {"op": op, "left": left, "right": right}, used


def _text(cond: Mapping[str, Any]) -> str:
    def num(value: Any) -> str:
        return f"{float(value):g}"

    if cond["op"] == "between":
        return f"{cond['left']} between {num(cond['low'])} {num(cond['high'])}"
    right = cond["right"]
    if isinstance(right, Mapping):
        return f"{cond['left']} {cond['op']} {num(right['factor'])}*{right['of']}"
    return f"{cond['left']} {cond['op']} {right if isinstance(right, str) else num(right)}"


def _windows(value: Any) -> list[dict[str, Any]]:
    items = value if isinstance(value, list) else [value] if value else []
    return [dict(x) for x in items]


def _span(window: Mapping[str, Any]) -> str:
    return f"{window.get('start')}-{window.get('end')} {window.get('clock')}"


def _side_rules(value: Any) -> dict[str, list[Any]]:
    """``exit_when`` as stored ({side: [conditions]}) or as proposed ([{side, all}])."""
    if isinstance(value, Mapping):
        return {str(k): list(v or []) for k, v in value.items() if v}
    return {str(r["side"]): list(r["all"]) for r in value or []}


def canonical_rules(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The executable rule in one notation: what the generator reads and what two versions are compared by. ``entries``
    side -> sorted conditions, ``exit`` one line, ``window`` the entry hours (None: all)."""
    kinds = _kinds(spec)
    entries = {str(e.get("side")): sorted({_text(canonical_condition(c, kinds)[0]) for c in e.get("all") or []})
               for e in spec.get("entries") or []}  # fmt: skip
    ex = spec.get("exits") or {}
    parts = []
    for key, name in (("stop_loss_atr", "stop"), ("take_profit_atr", "target")):
        if ex.get(key):
            parts.append(f"{name} {float(ex[key]):g} atr")
    if ex.get("take_profit_r"):
        parts.append(f"target {float(ex['take_profit_r']):g} R")
    trail = ex.get("trailing_atr")
    if isinstance(trail, Mapping):
        parts.append(f"trail {float(trail['multiple']):g} atr after {float(trail.get('activation_atr') or 0):g}")
    even = ex.get("breakeven")
    if isinstance(even, Mapping):
        parts.append(f"breakeven +{float(even.get('offset_atr') or 0):g} after {float(even['trigger_atr']):g} atr")
    for side, conds in sorted(_side_rules(ex.get("exit_when")).items()):
        parts.append(f"{side} exit when " + " and ".join(sorted(_text(canonical_condition(c, kinds)[0]) for c in conds)))
    parts += [f"flat in {_span(w)}" for w in _windows(ex.get("session_exit"))]
    if ex.get("at_time"):
        parts.append("time exit " + json.dumps(ex["at_time"], sort_keys=True, default=str))
    if ex.get("max_bars"):
        parts.append(f"max {int(ex['max_bars'])} bars")
    hours = [_span(w) for w in _windows((spec.get("filters") or {}).get("time_window"))]
    return {"entries": dict(sorted(entries.items())), "exit": "; ".join(parts), "window": sorted(hours) or None}


def _definitions(spec: Mapping[str, Any]) -> dict[str, Any]:
    kinds = _kinds(spec)
    out: dict[str, Any] = {}
    conds = [c for e in spec.get("entries") or [] for c in e.get("all") or []]
    conds += [c for v in _side_rules((spec.get("exits") or {}).get("exit_when")).values() for c in v]
    for c in conds:
        out.update(canonical_condition(c, kinds)[1])
    for name in list(out):  # an indicator of an indicator (the average of atr14)
        source = out[name].get("source")
        if source in kinds:
            out[source] = _definition(kinds[source])
    return out


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def rule_identity(spec: Mapping[str, Any]) -> str:
    """The identity of everything that decides a trade: timeframe, canonical entries, the indicators they read, exits,
    filters, conflict rule. Two versions with one identity trade alike; names, texts and notation do not count."""
    rules = canonical_rules(spec)
    return _sha({"timeframe": spec.get("timeframe"), "instrument": spec.get("instrument"), "rules": rules,
                 "definitions": _definitions(spec), "filters": spec.get("filters"),
                 "conflict": spec.get("entry_conflict"), "history": spec.get("min_history_bars"),
                 "risk": spec.get("risk")})  # fmt: skip


# --------------------------------------------------------------------------- the classifier
def _level(kind: Mapping[str, Any]) -> tuple[str, bool] | None:
    """(tag of a break, is an upper level) of a level indicator; None for anything else."""
    name = str(kind.get("kind"))
    if name == "bollinger" and kind.get("band") in ("upper", "lower"):
        return "band_break", kind["band"] == "upper"
    if name in _UPPER:
        return _UPPER[name], True
    return (_LOWER[name], False) if name in _LOWER else None


def _price_and_level(cond: Mapping[str, Any], side: str, tag: str, upper: bool) -> str:
    """A price against a level. With the side beyond it = the break; against the side beyond it (or crossing back over
    it) = a fade; everything else only says where the price is."""
    op, buy = str(cond["op"]), side == "buy"
    above = op in _UP
    factor = _operand(cond.get("right"))[1]
    if factor != 1.0 and (factor > 1.0) != upper:  # "near the level" (0.998 x the high) is not beyond it
        return "level_room"
    band = tag == "band_break"
    if upper == buy:  # the level a break of this side goes through
        return tag if above == buy else "level_room"
    if op in CROSS:  # the opposite level, crossed in either direction: the stretched price or its return
        return "band_fade" if band else "failed_break" if above == buy else "extreme_fade"
    return ("band_fade" if band else "extreme_fade") if above != buy else "level_room"


def _oriented(cond: Mapping[str, Any]) -> Mapping[str, Any]:
    """Version 4: ``level op f x price`` as ``price flipped-op (1/f) x level``, so a price is always on the left."""
    price, factor = _operand(cond.get("right"))
    if not isinstance(cond.get("right"), Mapping) or price not in OHLC or cond["left"] in OHLC or factor <= 0:
        return cond
    return {"op": _FLIP[str(cond["op"])], "left": price, "right": {"factor": 1 / factor, "of": cond["left"]}}


def _tags(cond: Mapping[str, Any], side: str, kinds: Mapping[str, Mapping[str, Any]], version: int = CLASSIFIER) -> str:
    """The one tag of a canonical condition."""
    if version >= 4:
        cond = _oriented(cond)
    op, left = str(cond["op"]), str(cond["left"])
    other, factor = _operand(cond.get("right"))
    k, o = dict(kinds.get(left) or {}), dict(kinds.get(str(other)) or {})
    kind, okind = str(k.get("kind")), str(o.get("kind"))
    buy, above, cross = side == "buy", op in _UP, op in CROSS
    if "retest" in (kind, okind):
        return "range_retest"
    if "external" in (kind, okind):
        return "cross_asset"
    if "regime" in (kind, okind):
        return "regime_change" if k.get("within") or o.get("within") else "market_regime"
    if {kind, okind} & {"plus_di", "minus_di"}:
        return "di_cross" if cross else "directional_bias"
    if kind == "adx" or okind == "adx":
        return "strength_cross" if cross else "trend_strength" if above or op == "between" else "range_regime"
    if kind in _OSCILLATORS:
        return "oscillator" if cross else "oscillator_state"
    if kind == "zscore":
        if op == "between" or not isinstance(cond.get("right"), int | float):
            return "band_location"
        level = float(cond["right"])
        if level == 0:
            return "ma_cross" if cross else "price_vs_average"
        return _price_and_level(cond, side, "band_break", level > 0)
    volatile = [x for x, d in ((kind, k), (okind, o))
                if x in _VOLATILITY or (x == "sma" and str(d.get("source")) not in OHLC)]  # fmt: skip
    if volatile:
        if cross and version >= 4:
            return "volatility_cross"
        if factor > 1 and not above:
            return "volatility_cap"
        if (factor < 1 and above) or (other is None and above):
            return "volatility_floor"
        return "volatility_expansion" if above else "volatility_compression"
    first, second = _level(k) if k else None, _level(o) if o else None
    if left in OHLC and second is not None:
        return _price_and_level(cond, side, *second)
    if first is not None and second is not None:
        return "recent_extreme"
    if kind == "bollinger" or okind == "bollinger":  # the middle band is an average
        return "ma_cross" if cross else "price_vs_average"
    if k.get("timeframe") or o.get("timeframe"):
        return "higher_timeframe_trend"
    averages = (kind in _AVERAGES) + (okind in _AVERAGES)
    if averages == 2:
        return "ma_cross" if cross else "trend_filter"
    if averages == 1 and (left in OHLC or other in OHLC):
        if cross:  # a line below the average for a buy, above it for a sell: stretched away from it, or coming back
            return "average_fade" if version >= 4 and factor != 1.0 and (factor < 1.0) == buy else "ma_cross"
        if factor != 1.0 and above != buy:  # beyond the average against the side; the other way only limits a chase
            return "average_fade" if (factor < 1.0) == buy else "price_vs_average"
        if factor == 1.0 and left == ("low" if buy else "high") and above != buy:
            return "pullback_touch"
        return "price_vs_average"
    if {left, str(other)} <= {"high", "low"}:
        return "range_expansion_bar"
    if left in OHLC and other in OHLC:
        return "candle_structure"
    return "price_vs_average" if left in OHLC or other in OHLC else "custom_condition"


def _entry(entry: Mapping[str, Any], kinds: Mapping[str, Mapping[str, Any]], version: int = CLASSIFIER) -> dict[str, set[str]]:
    """tag -> the canonical condition texts that carry it, for one side."""
    side = str(entry.get("side"))
    if version >= 4:  # the middle band is the average of its window
        kinds = {n: {**d, "kind": "sma"} if (d.get("kind"), d.get("band")) == ("bollinger", "mid") else d for n, d in kinds.items()}
    out: dict[str, set[str]] = {}
    through: dict[str, set[bool]] = {}  # level -> on which side of it prices of this bar are
    texts: dict[str, set[str]] = {}
    beyond: dict[str, dict[str, bool]] = {}  # version 4: level -> price field -> is it above
    crossed: dict[str, dict[str, bool]] = {}
    for raw in entry.get("all") or []:
        cond, used = canonical_condition(raw, kinds)
        known = {**kinds, **used}
        text = _text(cond)
        out.setdefault(_tags(cond, side, known, version), set()).add(text)
        level, factor = _operand(cond.get("right"))
        if cond["left"] in OHLC and level in known and _level(known[level]) and cond["op"] not in CROSS:
            through.setdefault(level, set()).add(cond["op"] in _UP)
            if factor == 1.0 or version < 4:
                texts.setdefault(level, set()).add(text)
                beyond.setdefault(level, {})[str(cond["left"])] = cond["op"] in _UP
        if isinstance(cond.get("right"), str) and str((known.get(str(level)) or {}).get("kind")) in _AVERAGES:
            crossed.setdefault(str(level), {})[str(cond["left"])] = cond["op"] in _UP
    for average, fields in crossed.items():  # opened on one side of an average and closed on the other
        if fields.get("open") is not None and fields.get("close") == (side == "buy") != fields["open"]:
            out.setdefault("ma_cross", set()).update(t for t in out.get("price_vs_average", ()) if average in t.split())
    for level, sides in through.items():  # high above a level and close below it (or the mirror): crossed and lost
        if (len(sides) == 2) if version < 4 else _lost(beyond.get(level, {})):
            for tag in list(out):
                out[tag] -= texts[level]
                if not out[tag]:
                    del out[tag]
            out.setdefault("failed_break", set()).update(texts[level])
    return out


def _lost(above: Mapping[str, bool]) -> bool:
    """The bar went beyond a level and closed back: its high above and its close below, or the mirror."""
    close = above.get("close")
    return close is not None and above.get("low" if close else "high") is (not close)


def classify(spec: Mapping[str, Any], version: int = CLASSIFIER) -> dict[str, Any]:
    """The mechanism of a specification under classifier ``version``, in the shape of ``candidates.mechanism_signature`` plus the
    rule itself (``rules``) and the conditions that trigger it (``trigger``)."""
    from maq_api.factory.candidates import _exit_style

    if version not in CLASSIFIERS:
        raise ValueError(f"unknown mechanism classifier {version}")
    kinds = _kinds(spec)
    found = {str(e.get("side")): _entry(e, kinds, version) for e in spec.get("entries") or []}
    core: set[str] = set()
    context: set[str] = set()
    trigger: dict[str, list[str]] = {}
    known = triggers(version)
    strong = any(set(tags) & known for tags in found.values())
    for side, tags in found.items():
        mine = set(tags) & (known if strong else WEAK_TRIGGERS)
        core |= mine
        context |= set(tags) - mine
        trigger[side] = sorted({t for tag in mine for t in tags[tag]})
    context -= core
    if (spec.get("filters") or {}).get("time_window"):
        context.add("session_window")
    style, modifiers = _exit_style(spec.get("exits") or {})
    context |= modifiers
    sides = {"buy": "long_only", "sell": "short_only"}.get("+".join(sorted(found)), "two_sided")
    key = ("+".join(sorted(core)) or "no_trigger") + f"|{style}"
    variant_key = "+".join(sorted(core | context)) + f"|{sides}|{style}"
    return {"tags": sorted(core | context), "core": sorted(core), "context": sorted(context), "sides": sides,
            "exit": style, "signature": _sha([f"v{version}", key])[:16], "key": key,
            "variant_signature": _sha([f"v{version}", variant_key])[:16], "variant_key": variant_key,
            "classifier": version, "rules": canonical_rules(spec), "trigger": dict(sorted(trigger.items()))}  # fmt: skip


def untried(tested: Iterable[str], version: int = CLASSIFIER) -> list[str]:
    """The trigger kinds a generated answer can express and no tested mechanism used (``tested`` = their core tags)."""
    seen = set(tested)
    return sorted(t for t in triggers(version) if t not in seen and t not in NOT_IN_CATALOG)

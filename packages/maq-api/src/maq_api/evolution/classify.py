"""SF2.2 (audit F04 / F05): canonical mechanism classification of a local-grammar candidate, read from its RULES.

The Strategy Factory 2.0 / 2.1 member ``family`` is the archetype the first ancestor was drawn from: mutation and
crossover keep it even when they replace the entry trigger (audit: up to 47 % of RC-0042 descendants carried a label
whose trigger they lacked). This module derives the mechanism from the executable conditions instead:

* every condition of a side is read on the BUY side (a sell side is mirrored back with ``grammar.mirror_condition``);
* a condition is an entry TRIGGER (``TRIGGER_SHAPES``: the shapes the grammar's trigger builders produce) or a
  CONTEXT filter (trend stack, volatility compression / expansion, ...); operand kinds are decided BEFORE any generic
  rule (an RSI cross is an oscillator trigger, a close crossing a channel is a breakout: never a moving-average cross);
* the family of a side is the most specific grammar archetype whose trigger set contains the side's trigger and whose
  mandatory contexts are all present (a channel break inside volatility compression = volatility_filtered);
* the result is multi-label: primary family, every matching family, triggers, contexts, filters (time windows), exit
  style and ``ambiguous`` (sides or triggers that imply different families). A side without a trigger is
  ``unclassified``: never forced into a label.

Pure, deterministic, no I/O. ``CLASSIFIER_FORMAT`` is recorded with every classification (a new rule = a new
format); historical member rows keep their stored labels (corrections are derived annotations, never rewrites)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

CLASSIFIER_FORMAT: Final = "techi-sf22-mechanism-class/1"
UNCLASSIFIED: Final = "unclassified"

AVERAGES: Final = frozenset({"ema20", "ema50", "ema200", "ema50_h1", "bb20_mid"})
PRICES: Final = frozenset({"open", "high", "low", "close"})
CHANNEL_HIGH: Final = frozenset({"hh20", "hh50"})
SESSION_HIGH: Final = frozenset({"asia_high", "prev_day_high", "london_high", "ny_high"})
#: trigger priority when a side has several (the first found decides the primary family; the rest are recorded)
TRIGGER_ORDER: Final = ("session_breakout", "channel_breakout", "band_break", "band_fade", "di_cross",
                        "rsi_momentum", "rsi_reversion", "ma_cross", "pullback", "candle")  # fmt: skip


def _right(c: Mapping[str, Any]) -> Any:
    r = c.get("right")
    return r.get("of") if isinstance(r, Mapping) else r


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, int | float) and not isinstance(x, bool) else None


def condition_role(c: Mapping[str, Any]) -> tuple[str, str] | None:
    """(``trigger`` | ``context``, kind) of one BUY-side condition, None for a shape the grammar never builds."""
    op, left, right = str(c.get("op")), c.get("left"), _right(c)
    names = {left, right}
    number = _num(c.get("right"))
    cross = op == "cross_above"
    up = op in ("gt", "ge", "cross_above")
    if isinstance(left, str) and left.startswith("rg_"):  # Market Intelligence P1: a causal regime is a context filter
        return "context", f"regime:{left[3:]}"
    if isinstance(left, str) and left.startswith("x_"):  # Market Intelligence P2: a cross-asset context filter
        return "context", f"external:{left[2:]}"
    # operand kinds first (F05): oscillators, directional indices, channels, sessions, bands
    if left == "rsi14":
        if op == "between":
            low = _num(c.get("low"))
            return ("trigger", "rsi_momentum") if low is not None and low >= 50 else ("context", "rsi_band")
        if number is None:
            return None
        if cross and number >= 50:
            return "trigger", "rsi_momentum"
        if (op in ("lt", "le") and number <= 35) or (cross and number <= 35):
            return "trigger", "rsi_reversion"
        if op in ("gt", "ge"):
            return "context", "rsi_bias"
        return "context", "rsi_oversold"
    if names == {"plus_di14", "minus_di14"}:
        return ("trigger", "di_cross") if cross else ("context", "di_bias")
    if left == "adx14":
        return "context", "adx_trend" if up else "adx_range"
    if left == "close" and right in CHANNEL_HIGH and up:
        return "trigger", "channel_breakout"
    if left == "close" and right in SESSION_HIGH and up:
        return "trigger", "session_breakout"
    if left == "zscore20" and number is not None:
        return ("trigger", "band_break") if up and number > 0 else (
            ("trigger", "band_fade") if not up and number < 0 else ("context", "zscore_bias"))
    if left == "close" and right == "bb20_upper" and up:
        return "trigger", "band_break"
    if left in ("close", "low") and right == "bb20_lower" and not up:
        return "trigger", "band_fade"
    if isinstance(c.get("right"), Mapping):  # scaled: volatility regime or a price band
        if left in ("atr14", "stdev20"):
            return "context", "vol_expansion" if up else "vol_compression"
        return "context", "price_band"
    if cross and left in PRICES | AVERAGES and right in AVERAGES:
        return "trigger", "ma_cross"
    if left == "low" and right in AVERAGES and op in ("lt", "le"):
        return "trigger", "pullback"
    if left in AVERAGES and right in AVERAGES:
        return "context", "trend_stack" if {left, right} == {"ema20", "ema50"} else "long_trend"
    if left == "close" and right == "ema50_h1":
        return "context", "htf_trend"
    if left == "close" and right in AVERAGES:
        return "context", "long_trend" if right == "ema200" else "above_average"
    if names == {"close", "open"}:
        return "trigger", "candle"
    return None


def _archetype_families(trigger: str, contexts: set[str]) -> list[tuple[int, str]]:
    """(specificity, family) of every grammar archetype that the trigger and the present contexts satisfy."""
    from maq_api.evolution import grammar

    out = []
    for name, (family, triggers, mandatory, _optional, _kind) in grammar.ARCHETYPES.items():
        if trigger in triggers and set(mandatory) <= contexts:
            out.append((len(mandatory), family))
            del name
    return out


def classify_side(conds: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    roles = [condition_role(c) for c in conds]
    triggers = [k for r in roles if r is not None and r[0] == "trigger" for k in (r[1],)]
    contexts = {k for r in roles if r is not None and r[0] == "context" for k in (r[1],)}
    unknown = sum(1 for r in roles if r is None)
    # a candle shape next to another trigger is a confirmation (bull candle context), not the trigger
    if len(triggers) > 1 and "candle" in triggers:
        triggers = [t for t in triggers if t != "candle"]
        contexts.add("bull_candle")
    ordered = sorted(set(triggers), key=TRIGGER_ORDER.index)
    families: set[str] = set()
    primary = UNCLASSIFIED
    for i, trig in enumerate(ordered):
        found = sorted(_archetype_families(trig, contexts), reverse=True)
        families |= {f for _, f in found}
        if i == 0 and found:
            primary = found[0][1]
    return {"primary": primary, "families": sorted(families), "triggers": ordered, "contexts": sorted(contexts),
            "unknown_conditions": unknown, "ambiguous": len({f for t in ordered for _, f in
                                                             _archetype_families(t, contexts)}) > 1}  # fmt: skip


def classify(cand: Mapping[str, Any], g: Any) -> dict[str, Any]:
    """The canonical classification of a candidate (``CLASSIFIER_FORMAT``)."""
    from maq_api.evolution import grammar

    sides: dict[str, dict[str, Any]] = {}
    for e in cand.get("entries") or []:
        side = str(e.get("side"))
        conds = list(e.get("all") or [])
        if side == "sell":
            conds = [grammar.mirror_condition(dict(c), g) for c in conds]
        sides[side] = classify_side(conds)
    primaries = {v["primary"] for v in sides.values()}
    first = sides.get("buy") or sides.get("sell") or {"primary": UNCLASSIFIED, "families": [], "triggers": []}
    exits = cand.get("exits") or {}
    return {
        "format": CLASSIFIER_FORMAT,
        "primary": first["primary"],  # the buy side's (a one-sided candidate: its only side); see ``ambiguous``
        "families": sorted({f for v in sides.values() for f in v["families"]}),
        "triggers": sorted({t for v in sides.values() for t in v["triggers"]}),
        "contexts": sorted({c for v in sides.values() for c in v["contexts"]}),
        "sides": sorted(sides),
        "per_side": sides,
        "time_windows": bool(cand.get("time_windows")),
        "exit_style": grammar.exit_style_of(exits),
        "ambiguous": len(primaries) > 1 or any(v["ambiguous"] for v in sides.values()),
        "identical_sides": _identical_sides(cand, g),
    }


def _identical_sides(cand: Mapping[str, Any], g: Any) -> bool:
    """Both sides read the SAME conditions (not mirrored): under ``entry_conflict: abstain`` they can never trade, under
    the legacy rule the first listed side always wins (audit F02)."""
    import json

    entries = {str(e.get("side")): e.get("all") or [] for e in cand.get("entries") or []}
    if set(entries) != {"buy", "sell"}:
        return False

    def norm(conds: Sequence[Any]) -> list[str]:
        return sorted(json.dumps(c, sort_keys=True) for c in conds)

    return norm(entries["buy"]) == norm(entries["sell"])


def niche(cls: Mapping[str, Any]) -> str:
    """The SF2.2 niche key: primary family, trigger set and exit style (derived from the rules)."""
    return f"{cls['primary']}|{'+'.join(cls['triggers']) or 'no_trigger'}|{cls['exit_style']}"[:200]

"""Strategy Factory Phase B: AI-proposed candidates -> validated ``techi-strategy/1`` specifications.

The AI fills ONLY the approved fields (operator decision 2026-11-24): the indicators it uses
(from the campaign's parity allow-list, D-C1), the BUY/SELL entry conditions, the exits (ATR
stop and target multiples and a time limit, inside the campaign's bounds) and the filter
parameters (only stricter than the template's). Everything else (risk, costs, execution,
conventions, engine, instrument, timeframe, status, optimisation) is copied from the frozen
template version; the strategy id and version are assigned by code. The answer is data parsed
into closed models: nothing is ever executed.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from maq_api.factory.spec import FORMAT as FORMAT_V1
from maq_api.factory.spec import FORMAT_V2, StrategySpec, load

PRICE = ("open", "high", "low", "close", "ema20", "ema50")  # price-like operands
FAMILIES = ("trend_following", "momentum", "mean_reversion", "pullback", "breakout",
            "volatility_filtered")  # fmt: skip
TEMPLATE_KEYS = ("format", "engine", "instrument", "timeframe", "risk", "execution", "costs",
                 "optimisation", "conventions")  # fmt: skip
MAX_CONDITIONS = 8
# v03.4.10: the validator's own bounds as named constants (the single source of truth that the
# techi-generator/5 schema and its ALLOWED_VALUES prompt section are generated from; values unchanged)
OHLC = ("open", "high", "low", "close")  # always allowed as price operands
OSCILLATOR = "rsi14"
EXIT_ATR = "atr14"  # the exits are multiples of it: required among the indicators
SCALED_FACTOR = (0.95, 1.05)  # a {factor, of} price band, inclusive
RSI_LOW, RSI_HIGH = 0, 100  # rsi14 numbers: exclusive for gt/lt/ge/le, inclusive for between
FILTER_MAX_MINUTES = {"before_break_minutes": 180, "after_open_minutes": 180,
                      "weekend_close_buffer_minutes": 600}  # fmt: skip
WEEKEND_MIN_DEFAULT = 1  # a template without a weekend buffer: from 1 minute


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


Text = Annotated[str, Field(min_length=3)]


class AiScaled(_Model):
    """A band around a price: factor x a price field or EMA (factor 0.95..1.05)."""

    factor: float = Field(description="0.95 to 1.05")
    of: str = Field(description="a price field or EMA: open, high, low, close, ema20, ema50")


PriceOrIndicator = Field(
    description="open, high, low, close, ema20, ema50 or rsi14 (only ids in indicators)"
)


class AiCondition(_Model):
    """One condition. gt/lt/ge/le: left versus right. between: rsi14 inside [low, high]."""

    op: Literal["gt", "lt", "ge", "le", "between"]
    left: str = PriceOrIndicator
    right: float | str | AiScaled | None = Field(
        default=None,
        description="for gt/lt/ge/le: another price field or EMA, a {factor, of} band, or (rsi14 only) a number "
        "in (0, 100); null for between",
    )
    low: float | None = Field(default=None, description="between only: lower rsi14 bound, 0-100")
    high: float | None = Field(default=None, description="between only: upper rsi14 bound, 0-100")


class AiEntry(_Model):
    """One entry rule: the side it opens and an AND list of conditions."""

    side: Literal["buy", "sell"]
    all: Annotated[list[AiCondition], Field(min_length=1, max_length=MAX_CONDITIONS,
                                            description="AND list: every condition must hold")]  # fmt: skip


class AiExits(_Model):
    """Exits in multiples of atr14; a stop is required, and a take profit or a time limit."""

    stop_loss_atr: float
    take_profit_atr: float | None = None
    max_bars: int | None = Field(default=None, description="time limit in M5 bars")


class AiFilters(_Model):
    """Optional no-entry windows, only stricter (longer) than the template's."""

    before_break_minutes: int | None = None
    after_open_minutes: int | None = None
    weekend_close_buffer_minutes: int | None = None


class AiCandidate(_Model):
    """One candidate strategy (closed: an extra key refuses the candidate; the system assigns every id)."""

    family: Literal["trend_following", "momentum", "mean_reversion", "pullback", "breakout",
                    "volatility_filtered"]  # fmt: skip
    hypothesis: Annotated[str, Field(min_length=20, max_length=1000)]
    rationale: Annotated[str, Field(min_length=20, max_length=2000)]
    regime_assumptions: Annotated[list[Annotated[str, Field(min_length=3, max_length=300)]], Field(min_length=1, max_length=5)]  # fmt: skip
    indicator_selection: Annotated[str, Field(min_length=10, max_length=600)]
    evidence_refs: Annotated[list[Annotated[str, Field(min_length=3, max_length=40)]], Field(
        min_length=1, max_length=10, description="ids that exist in RESEARCH")]  # fmt: skip
    known_limitations: Annotated[list[Annotated[str, Field(min_length=3, max_length=300)]], Field(min_length=1, max_length=6)]  # fmt: skip
    indicators: Annotated[list[str], Field(min_length=1, max_length=4,
                                           description="a subset of ALLOWED_INDICATORS; atr14 is required")]  # fmt: skip
    entries: Annotated[list[AiEntry], Field(
        min_length=1, max_length=2,
        description='a LIST of entry objects, at most one per side: [{"side": "buy", "all": [...]}, '
                    '{"side": "sell", "all": [...]}]')]  # fmt: skip
    exits: AiExits
    filters: AiFilters = AiFilters()


class AiAnswer(_Model):
    """The parser's envelope: each candidate is validated on its own (one bad candidate never refuses
    the others), so the items stay untyped here."""

    candidates: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=10)]


class AiAnswerContract(_Model):
    """The response contract sent to the model: the parser's envelope with its items typed as the
    parser's own ``AiCandidate``. The schema is generated from these models, never written by hand."""

    candidates: Annotated[list[AiCandidate], Field(min_length=1, max_length=10)]


# --------------------------------------------------------------------------- techi-generator/4 contract
# v03.4.7 (SF-MTF): the same fields, types and bounds as above; only the time limit is described in bars of
# the TEMPLATE timeframe (TIMEFRAME in the request). The parser validates with AiCandidate (identical
# fields); these models exist so that the contract sent with a v4 request says what it means. The v2/v3
# contract above is unchanged byte for byte (pinned).
class AiExitsTf(AiExits):
    """Exits in multiples of atr14 of the template timeframe's bar; a stop is required, and a take profit or a
    time limit."""

    max_bars: int | None = Field(
        default=None, description="time limit in bars of the template timeframe (TIMEFRAME)"
    )


class AiCandidateTf(AiCandidate):
    """One candidate strategy (closed: an extra key refuses the candidate; the system assigns every id)."""

    exits: AiExitsTf


class AiAnswerContractTf(_Model):
    """The techi-generator/4 response contract (multi-timeframe): ``AiAnswerContract`` with the time limit
    in bars of the template timeframe."""

    candidates: Annotated[list[AiCandidateTf], Field(min_length=1, max_length=10)]


# --------------------------------------------------------------------------- techi-generator/5 contract
# v03.4.10: the same fields and structure as the techi-generator/4 contract (the parser still validates with
# AiCandidate), with every bound the validator enforces written into the schema: ``enum`` where the provider's
# structured outputs enforce it (ids, operands), ``minimum``/``maximum``/``maxItems``/length keywords where
# they do not (the SDK's ``transform_schema`` moves those into the field description) plus a plain-language
# description. Everything is generated from ``allowed_values``, which reads the validator's own constants,
# the template's filters and the campaign's exit bounds; nothing is written by hand. No field becomes
# optional or a union that was not one in v4 (the provider's 24 optional / 16 union parameter limits).
ALLOWED_VALUES_FORMAT = "techi-allowed-values/1"
TEXT_FIELDS = ("hypothesis", "rationale", "regime_assumptions", "indicator_selection", "evidence_refs",
               "known_limitations")  # fmt: skip


def _counts(prop: Mapping[str, Any]) -> dict[str, int]:
    """The length / count keywords of one field of the parser's model, under short names."""
    names = {"minLength": "min_chars", "maxLength": "max_chars", "minItems": "min_items",
             "maxItems": "max_items"}  # fmt: skip
    out = {names[k]: int(prop[k]) for k in names if k in prop}
    items = prop.get("items") or {}
    out.update(
        {f"item_{names[k]}": int(items[k]) for k in ("minLength", "maxLength") if k in items}
    )
    return out


def allowed_values(template: Mapping[str, Any], parity: Mapping[str, Any], exit_bounds: Mapping[str, Any],
                   max_candidates: int) -> dict[str, Any]:  # fmt: skip
    """Every bound the validator enforces on a candidate of this campaign (``semantic_problems``, ``_filters``,
    ``assemble`` and the parser's closed model), in one JSON-able record: the single source of the
    techi-generator/5 schema and of its ALLOWED_VALUES prompt section. Frozen in the pre-registration."""
    ids = sorted(parity)
    allowed = set(ids)
    price = [n for n in PRICE if _operand_class(n, allowed) == "price"]
    oscillator = [OSCILLATOR] if _operand_class(OSCILLATOR, allowed) == "oscillator" else []
    props = AiCandidate.model_json_schema()["properties"]
    entry = AiEntry.model_json_schema()["properties"]
    answer_max = int(AiAnswer.model_json_schema()["properties"]["candidates"]["maxItems"])
    return {
        "format": ALLOWED_VALUES_FORMAT,
        "candidates_per_answer": [1, min(int(max_candidates), answer_max)],
        "families": list(FAMILIES),
        "indicators": {"ids": ids, "required": [EXIT_ATR], **_counts(props["indicators"])},
        "entries": {"sides": ["buy", "sell"], "one_per_side": True, **_counts(props["entries"]),
                    "conditions": _counts(entry["all"])},
        "operands": {"price": price, "oscillator": oscillator},
        "price_band_factor": list(SCALED_FACTOR),
        "rsi14_number_exclusive": [RSI_LOW, RSI_HIGH],
        "rsi14_between_inclusive": [RSI_LOW, RSI_HIGH],
        "exits": {k: list(exit_bounds[k]) for k in ("stop_loss_atr", "take_profit_atr", "max_bars")},
        "filters": filter_bounds(template),
        "text": {k: _counts(props[k]) for k in TEXT_FIELDS},
    }  # fmt: skip


def span(lo: Any, hi: Any) -> str:
    return f"{lo} to {hi}"


def contract_v5(allowed: Mapping[str, Any]) -> dict[str, Any]:
    """The techi-generator/5 response contract: the techi-generator/4 contract with ``allowed``'s bounds."""
    return _bounded_contract(copy.deepcopy(AiAnswerContractTf.model_json_schema()), allowed, "AiCandidateTf")


def _bounded_contract(schema: dict[str, Any], allowed: Mapping[str, Any], cand_def: str) -> dict[str, Any]:
    """``allowed``'s bounds written into a generated contract (v5: unchanged steps; v6 adds its own after)."""
    defs = schema["$defs"]
    lo, hi = allowed["candidates_per_answer"]
    schema["properties"]["candidates"].update(
        maxItems=hi, description=f"{span(lo, hi)} candidates, at most MAX_CANDIDATES_THIS_CALL"
    )
    cand = defs[cand_def]["properties"]
    ind = allowed["indicators"]
    cand["indicators"]["items"] = {"type": "string", "enum": list(ind["ids"])}
    cand["indicators"]["description"] = (
        f"{span(ind['min_items'], ind['max_items'])} ids of {', '.join(ind['ids'])}; "
        f"{', '.join(ind['required'])} is required"
    )
    price, osc = allowed["operands"]["price"], allowed["operands"]["oscillator"]
    cond = defs["AiCondition"]["properties"]
    cond["left"] = {"enum": [*price, *osc], "title": "Left",
                    "description": f"a price field or EMA ({', '.join(price)})"
                                   + (f" or {', '.join(osc)}" if osc else "")
                                   + "; an EMA or rsi14 only if it is in the candidate's indicators"}  # fmt: skip
    r_lo, r_hi = allowed["rsi14_number_exclusive"]
    b_lo, b_hi = allowed["rsi14_between_inclusive"]
    cond["right"]["anyOf"] = [
        {"type": "number", "exclusiveMinimum": r_lo, "exclusiveMaximum": r_hi,
         "description": f"rsi14 only: a number strictly between {r_lo} and {r_hi}"},
        {"enum": list(price), "description": "another price field or EMA, never the left operand"},
        {"$ref": "#/$defs/AiScaled"},
        {"type": "null"},
    ]  # fmt: skip
    for key, word in (("low", "lower"), ("high", "upper")):
        cond[key]["anyOf"][0] = {"type": "number", "minimum": b_lo, "maximum": b_hi}
        cond[key]["description"] = (
            f"between only: {word} rsi14 bound, {span(b_lo, b_hi)} (low < high)"
        )
    entry = defs["AiEntry"]["properties"]["all"]
    conds = allowed["entries"]["conditions"]
    entry.update(minItems=conds["min_items"], maxItems=conds["max_items"],
                 description=f"AND list of {span(conds['min_items'], conds['max_items'])} conditions: every "
                             "condition must hold; no duplicate condition")  # fmt: skip
    ent = allowed["entries"]
    cand["entries"].update(minItems=ent["min_items"], maxItems=ent["max_items"])
    f_lo, f_hi = allowed["price_band_factor"]
    scaled = defs["AiScaled"]["properties"]
    scaled["factor"] = {"type": "number", "minimum": f_lo, "maximum": f_hi, "title": "Factor",
                        "description": span(f_lo, f_hi)}  # fmt: skip
    scaled["of"] = {"enum": list(price), "title": "Of",
                    "description": "another price field or EMA, never the left operand"}  # fmt: skip
    ex, exits = allowed["exits"], defs["AiExitsTf"]["properties"]
    exits["stop_loss_atr"].update(minimum=ex["stop_loss_atr"][0], maximum=ex["stop_loss_atr"][1],
                                  description=f"stop distance in atr14, {span(*ex['stop_loss_atr'])}")  # fmt: skip
    exits["take_profit_atr"]["anyOf"][0].update(
        minimum=ex["take_profit_atr"][0], maximum=ex["take_profit_atr"][1]
    )
    exits["take_profit_atr"]["description"] = (
        f"target distance in atr14, {span(*ex['take_profit_atr'])}, or null (then max_bars is required)"
    )
    exits["max_bars"]["anyOf"][0].update(minimum=ex["max_bars"][0], maximum=ex["max_bars"][1])
    exits["max_bars"]["description"] = (
        f"time limit in bars of the template timeframe (TIMEFRAME), {span(*ex['max_bars'])}, or null"
    )
    filters = defs["AiFilters"]["properties"]
    for key, window in allowed["filters"].items():
        if window is None:  # the template has no such window: only null is valid
            filters[key] = {"type": "null", "default": None, "title": filters[key]["title"],
                            "description": "the template has no such window: always null"}  # fmt: skip
            continue
        filters[key]["anyOf"][0] = {"type": "integer", "minimum": window[0], "maximum": window[1]}
        filters[key]["description"] = (
            f"minutes, {span(*window)} (the template's {window[0]} or longer), or null to keep the template's"
        )
    for key, counts in allowed["text"].items():
        prop = cand[key]
        prop.update({kw: counts[name] for kw, name in (("minLength", "min_chars"), ("maxLength", "max_chars"),
                                                       ("minItems", "min_items"), ("maxItems", "max_items"))
                     if name in counts})  # fmt: skip
        for kw, name in (("minLength", "item_min_chars"), ("maxLength", "item_max_chars")):
            if name in counts:
                prop["items"][kw] = counts[name]
    cand["family"]["enum"] = list(allowed["families"])
    return schema


# --------------------------------------------------------------------------- semantic validation
def _operand_class(name: str, allowed: set[str]) -> str | None:
    if name in PRICE and (name in OHLC or name in allowed):
        return "price"
    if name == OSCILLATOR and name in allowed:
        return "oscillator"
    return None


def semantic_problems(c: AiCandidate, parity: dict[str, Any], bounds: dict[str, Any]) -> list[str]:
    """Every reason the rules are unsupported, meaningless or outside the campaign's bounds."""
    problems: list[str] = []
    allowed = set(c.indicators)
    unknown = allowed - set(parity)
    if unknown:
        problems.append(f"indicators outside the parity allow-list (D-C1): {sorted(unknown)}")
    if EXIT_ATR not in allowed:
        problems.append("the exits need atr14 among the indicators")
    if len({e.side for e in c.entries}) != len(c.entries):
        problems.append("two entries for the same side")
    for e in c.entries:
        seen: set[tuple[Any, ...]] = set()
        for i, cond in enumerate(e.all, 1):
            where = f"{e.side} condition {i}"
            left = _operand_class(cond.left, allowed)
            if left is None:
                problems.append(
                    f"{where}: left operand {cond.left!r} is not an allowed price field or indicator"
                )
                continue
            if cond.op == "between":
                if (
                    left != "oscillator"
                    or cond.low is None
                    or cond.high is None
                    or cond.right is not None
                ):
                    problems.append(f"{where}: between is allowed only on rsi14 with low and high")
                elif not RSI_LOW <= cond.low < cond.high <= RSI_HIGH:
                    problems.append(f"{where}: rsi14 between needs 0 <= low < high <= 100")
            elif cond.low is not None or cond.high is not None or cond.right is None:
                problems.append(f"{where}: {cond.op} needs right only")
            elif left == "oscillator":
                if (
                    not isinstance(cond.right, float | int)
                    or not RSI_LOW < float(cond.right) < RSI_HIGH
                ):
                    problems.append(f"{where}: rsi14 is compared only with a number in (0, 100)")
            elif isinstance(cond.right, float | int):
                problems.append(
                    f"{where}: a price is never compared with a fixed number (absolute levels)"
                )
            elif isinstance(cond.right, str):
                if _operand_class(cond.right, allowed) != "price" or cond.right == cond.left:
                    problems.append(
                        f"{where}: {cond.left} is compared only with another price field or EMA"
                    )
            else:  # Scaled: factor x a price-like operand, close to 1 (a band around it)
                if _operand_class(cond.right.of, allowed) != "price" or cond.right.of == cond.left:
                    problems.append(
                        f"{where}: the scaled operand must be another price field or EMA"
                    )
                elif not SCALED_FACTOR[0] <= cond.right.factor <= SCALED_FACTOR[1]:
                    problems.append(
                        f"{where}: a scaled price band needs a factor in "
                        f"[{SCALED_FACTOR[0]}, {SCALED_FACTOR[1]}]"
                    )
            key = _norm(cond)
            if key in seen:
                problems.append(f"{where}: duplicate condition")
            seen.add(key)
        # a simple contradiction: rsi14 bounds that leave nothing
        lo, hi = float(RSI_LOW), float(RSI_HIGH)
        for cond in e.all:
            if cond.left == OSCILLATOR:
                if cond.op == "between" and cond.low is not None and cond.high is not None:
                    lo, hi = max(lo, cond.low), min(hi, cond.high)
                elif isinstance(cond.right, float | int):
                    if cond.op in ("gt", "ge"):
                        lo = max(lo, float(cond.right))
                    else:
                        hi = min(hi, float(cond.right))
        if lo >= hi:
            problems.append(f"{e.side}: the rsi14 conditions contradict each other (never true)")
    ex = c.exits
    sl, tp, mb = bounds["stop_loss_atr"], bounds["take_profit_atr"], bounds["max_bars"]
    if not sl[0] <= ex.stop_loss_atr <= sl[1]:
        problems.append(f"stop_loss_atr outside the campaign bounds {sl}")
    if ex.take_profit_atr is not None and not tp[0] <= ex.take_profit_atr <= tp[1]:
        problems.append(f"take_profit_atr outside the campaign bounds {tp}")
    if ex.max_bars is not None and not mb[0] <= ex.max_bars <= mb[1]:
        problems.append(f"max_bars outside the campaign bounds {mb}")
    if ex.take_profit_atr is None and ex.max_bars is None:
        problems.append("an exit needs a take profit or a time limit besides the stop")
    return problems


def _norm(cond: AiCondition) -> tuple[Any, ...]:
    """A condition in one canonical direction: a gt b == b lt a, a ge b == b le a."""
    right: Any = cond.right
    if isinstance(right, AiScaled):
        right = ("scaled", round(right.factor, 6), right.of)
    if cond.op == "between":
        return ("between", cond.left, cond.low, cond.high)
    if isinstance(right, str) and cond.op in ("lt", "le") and cond.left > right:
        return ({"lt": "gt", "le": "ge"}[cond.op], right, cond.left)
    if isinstance(right, str) and cond.op in ("gt", "ge") and cond.left > right:
        return ({"gt": "lt", "ge": "le"}[cond.op], right, cond.left)
    return (cond.op, cond.left, right)


# --------------------------------------------------------------------------- template assembly
def filter_bounds(template: Mapping[str, Any]) -> dict[str, list[int] | None]:
    """The values each optional candidate filter may take on ``template`` (inclusive; None: the template has
    no such window, so the filter must stay null). The validator (``_filters``) and the techi-generator/5
    contract both read this one function."""
    base = dict(template.get("filters") or {})
    roll = dict(base.get("rollover") or {})
    out: dict[str, list[int] | None] = {}
    for key in ("before_break_minutes", "after_open_minutes"):
        out[key] = (
            [int(roll.get(key, 0)), FILTER_MAX_MINUTES[key]]
            if roll.get("rule") == "server_session_window"
            else None
        )
    weekend = base.get("weekend_close_buffer_minutes") or WEEKEND_MIN_DEFAULT
    out["weekend_close_buffer_minutes"] = [
        int(weekend),
        FILTER_MAX_MINUTES["weekend_close_buffer_minutes"],
    ]
    return out


def _filters(template: dict[str, Any], f: AiFilters) -> tuple[dict[str, Any] | None, list[str]]:
    """The template's filters with only stricter parameters (longer no-entry windows)."""
    base = dict(template.get("filters") or {})
    problems: list[str] = []
    roll = dict(base.get("rollover") or {})
    bounds = filter_bounds(template)
    for key in ("before_break_minutes", "after_open_minutes"):
        value = getattr(f, key)
        if value is None:
            continue
        window = bounds[key]
        if window is None or not window[0] <= value <= window[1]:
            problems.append(
                f"filters.{key}: only a value from the template's {roll.get(key)} to "
                f"{FILTER_MAX_MINUTES[key]}"
            )
        else:
            roll[key] = value
    if roll:
        base["rollover"] = roll
    if f.weekend_close_buffer_minutes is not None:
        current, top = bounds["weekend_close_buffer_minutes"] or (WEEKEND_MIN_DEFAULT, 0)
        if not current <= f.weekend_close_buffer_minutes <= top:
            problems.append(
                f"filters.weekend_close_buffer_minutes: only from the template's {current} to {top}"
            )
        else:
            base["weekend_close_buffer_minutes"] = f.weekend_close_buffer_minutes
    return (base or None), problems


def dataset_problems(readers: Sequence[str], block: Mapping[str, Any] | None) -> list[str]:
    """v03.10.2 (B3), techi-generator/6 and /7 with a ``dataset_capabilities`` block: the assembled specification's
    bar-spread readers (``StrategySpec.bar_spread_readers()``, the ONE rule of ``research.resolution``) refused while
    a planned dataset lacks ``broker_bar_spread`` and its stage was not acknowledged as unavailable. A candidate
    cannot choose such an element (they are inherited from the template: ``TEMPLATE_KEYS`` copies ``filters`` and
    ``costs``), so this only refuses a template that the campaign creation check would already have refused."""
    from maq_api.research import resolution

    if not block or not readers:
        return []
    lacking = [d for d in block.get("datasets") or []
               if resolution.BAR_SPREAD_CAPABILITY not in (d.get("capabilities") or []) and not d.get("acknowledged_unavailable")]  # fmt: skip
    if not lacking:
        return []
    stages = ", ".join(f"{d['stage']} ({d.get('source_kind')})" for d in lacking)
    return [f"the specification reads the bar spread ({', '.join(readers)}) but the {stages} dataset has no "
            f"{resolution.BAR_SPREAD_CAPABILITY}: it could not run there"]


def assemble(template: dict[str, Any], c: AiCandidate, *, strategy_id: str, parity: dict[str, Any],
             catalog: Mapping[str, Any] | None = None) -> tuple[StrategySpec | None, list[str]]:  # fmt: skip
    """The full specification: the template's frozen sections + the candidate's approved fields. v03.9.5
    (techi-generator/6): ``catalog`` = the parity allow-list + the research indicators; a candidate that uses a
    higher-timeframe indicator or a time window becomes ``techi-strategy/2`` (a strict superset: every frozen
    template section stays byte-equal)."""
    definitions = dict(catalog) if catalog is not None else dict(parity)
    filters, problems = _filters(template, c.filters)
    windows = list(getattr(c, "time_windows", None) or [])
    if windows:
        filters = {**(filters or {}), "time_window": [w.model_dump() for w in windows]}
    entries = []
    for e in c.entries:
        conds = []
        for cond in e.all:
            d: dict[str, Any] = {"op": cond.op, "left": cond.left}
            if cond.op == "between":
                d.update(low=cond.low, high=cond.high, bounds="inclusive")
            else:
                d["right"] = (
                    cond.right.model_dump() if isinstance(cond.right, AiScaled) else cond.right
                )
            conds.append(d)
        entries.append({"side": e.side, "all": conds})
    exits: dict[str, Any] = {
        "atr": "atr14",
        "stop_loss_atr": c.exits.stop_loss_atr,
        "trailing": "none",
    }
    if c.exits.take_profit_atr is not None:
        exits["take_profit_atr"] = c.exits.take_profit_atr
    if c.exits.max_bars is not None:
        exits["max_bars"] = c.exits.max_bars
    data = {k: template[k] for k in TEMPLATE_KEYS if k in template}
    data.update(strategy_id=strategy_id, version="1.0", status="RESEARCH", type=c.family,
                description=c.hypothesis, indicators={k: definitions[k] for k in c.indicators if k in definitions},
                entries=entries, exits=exits)  # fmt: skip
    if filters is not None:
        data["filters"] = filters
    upgraded = bool(windows) or any("timeframe" in dict(data["indicators"][k]) for k in data["indicators"])
    if upgraded:
        data["format"] = FORMAT_V2
    if problems:
        return None, problems
    try:
        spec = load(data)
    except ValidationError as error:
        return None, [
            f"the assembled specification is invalid: {e['loc']}: {e['msg']}"
            for e in error.errors()[:5]
        ]
    drift = [k for k in TEMPLATE_KEYS if k in template and not (upgraded and k == "format")
             and spec.model_dump(mode="json", exclude_none=True).get(k)
             != load(template).model_dump(mode="json", exclude_none=True).get(k)]  # fmt: skip
    if drift:  # defence in depth: the frozen sections must be byte-equal after validation
        return None, [f"template sections changed: {drift}"]
    return spec, []


def rule_fingerprint(spec: StrategySpec) -> str:
    """The rules only (entries in canonical form, exits, filters): two specifications with other
    texts, ids or condition order but the same rules have the same fingerprint (a duplicate)."""
    d = spec.model_dump(mode="json", exclude_none=True)
    entries = []
    for e in d["entries"]:
        conds = sorted({json.dumps(_norm(AiCondition(**{k: v for k, v in c.items() if k != "bounds"})), default=str)
                        for c in e["all"]})  # fmt: skip
        entries.append((e["side"], conds))
    body = {"indicators": sorted(d["indicators"]), "entries": sorted(entries), "exits": d["exits"],
            "filters": d.get("filters")}  # fmt: skip
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


# --------------------------------------------------------------------------- techi-generator/6 (v03.9.5)
# The research capability catalog: closed, named indicator definitions of the EXISTING techi-strategy grammar that the
# research engine executes (``research_engine.engine``: highest/lowest with exclude_current, an SMA of another
# indicator, a closed higher-timeframe bar; ``filters.time_window``). They are NOT verified for MQL5 execution: only
# the parity allow-list (D-C1, ``campaign.PARITY_INDICATORS``) is. A version using any of them is researched in Docker
# only and is refused by the MT5 EA (``mql5_parity``, ``ea.service``).
RESEARCH_INDICATORS: dict[str, dict[str, Any]] = {
    "ema200": {"kind": "ema", "period": 200, "source": "close", "exclude_current": False},
    "hh20": {"kind": "highest", "period": 20, "source": "high", "exclude_current": True},
    "ll20": {"kind": "lowest", "period": 20, "source": "low", "exclude_current": True},
    "hh50": {"kind": "highest", "period": 50, "source": "high", "exclude_current": True},
    "ll50": {"kind": "lowest", "period": 50, "source": "low", "exclude_current": True},
    "atr14_sma50": {"kind": "sma", "period": 50, "source": "atr14", "exclude_current": False},
    "ema50_h1": {"kind": "ema", "period": 50, "source": "close", "exclude_current": False, "timeframe": "H1"},
}
#: what each research indicator needs among the candidate's indicators
REQUIRES: dict[str, str] = {"atr14_sma50": "atr14"}
PRICE_V6 = (*OHLC, "ema20", "ema50", "ema200", "ema50_h1", "hh20", "ll20", "hh50", "ll50")
VOLATILITY = ("atr14", "atr14_sma50")
VOLATILITY_FACTOR = (0.5, 2.0)  # a {factor, of} volatility band: compression below 1, expansion above
TIME_CLOCKS = ("london", "new_york", "utc")
MAX_TIME_WINDOWS = 2
MAX_INDICATORS_V6 = 8
ALLOWED_VALUES_FORMAT_V6 = "techi-allowed-values/2"
EXECUTION_CAPABILITY = ("mql5_verified", "research_engine_only")


def research_catalog(template: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """The research indicators a template may use: a higher-timeframe indicator needs a decision timeframe below it
    (``spec.HTF_MINUTES`` / ``DECISION_MINUTES``), so an H1 template gets no H1 indicator."""
    tf = str(template.get("timeframe") or "")
    return {k: dict(v) for k, v in RESEARCH_INDICATORS.items()
            if "timeframe" not in v or tf in ("M5", "M15")}  # fmt: skip


class AiTimeWindow(_Model):
    """[start, end) of the local time of day on ``clock`` in which entries are allowed (no wrap past midnight)."""

    clock: Literal["london", "new_york", "utc"]
    start: Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$", description="HH:MM")]
    end: Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$", description="HH:MM, after start")]


class AiCandidateV6(AiCandidateTf):
    """One techi-generator/6 candidate: the v5 fields, up to 8 indicators of the research catalog and optional entry
    time windows."""

    indicators: Annotated[list[str], Field(min_length=1, max_length=MAX_INDICATORS_V6,
                                           description="a subset of ALLOWED_INDICATORS; atr14 is required")]  # fmt: skip
    time_windows: Annotated[list[AiTimeWindow], Field(max_length=MAX_TIME_WINDOWS)] | None = Field(
        default=None, description="null, or 1-2 local time windows in which entries are allowed")


class AiAnswerContractV6(_Model):
    candidates: Annotated[list[AiCandidateV6], Field(min_length=1, max_length=10)]


# --------------------------------------------------------------------------- techi-generator/7 (v03.9.9 H4)
PARAMETER_SPACE_FORMAT: Final = "techi-parameter-space/1"
MAX_PARAMETERS: Final = 3
MAX_PARAMETER_VALUES: Final = 3
#: the numeric parameters a candidate may open to deterministic exploration (its own exits and conditions only)
PARAMETER_PATH: Final = (r"^(exits\.(stop_loss_atr|take_profit_atr|max_bars)"
                         r"|entries\.[0-9]\.all\.[0-9]{1,2}\.(factor|value|low|high))$")  # fmt: skip


class AiParameter(_Model):
    """One numeric parameter of the candidate's OWN rules and 2-3 alternative values (never an expression)."""

    path: Annotated[str, Field(pattern=PARAMETER_PATH, description=(
        "exits.stop_loss_atr | exits.take_profit_atr | exits.max_bars | entries.I.all.J.factor (a {factor, of} band) "
        "| entries.I.all.J.value (a number on the right) | entries.I.all.J.low / .high (between); I and J count from 0 "
        "in this candidate's own entries and conditions"))]  # fmt: skip
    values: Annotated[list[float], Field(min_length=2, max_length=MAX_PARAMETER_VALUES,
                                         description="2-3 distinct alternative values inside ALLOWED_VALUES")]  # fmt: skip


class AiCandidateV7(AiCandidateV6):
    """One techi-generator/7 candidate: a v6 candidate and, optionally, up to three numeric parameters with 2-3
    values each that the research campaign explores deterministically (no further AI call). The structure (the
    mechanism) is never part of the space."""

    parameter_space: Annotated[list[AiParameter], Field(max_length=MAX_PARAMETERS)] | None = Field(
        default=None, description="null, or 1-3 numeric parameters of this candidate's own rules")


class AiAnswerContractV7(_Model):
    candidates: Annotated[list[AiCandidateV7], Field(min_length=1, max_length=10)]


def _with_value(c: AiCandidateV6, path: str, value: float) -> dict[str, Any]:
    data = c.model_dump(mode="json")
    parts = path.split(".")
    if parts[0] == "exits":
        data["exits"][parts[1]] = int(value) if parts[1] == "max_bars" else value
        return data
    cond = data["entries"][int(parts[1])]["all"][int(parts[3])]
    if parts[4] == "factor":
        cond["right"]["factor"] = value
    elif parts[4] == "value":
        cond["right"] = value
    else:
        cond[parts[4]] = value
    return data


def parameter_space_problems(c: AiCandidateV7, catalog: Mapping[str, Any], bounds: Mapping[str, Any]) -> list[str]:
    """Why a candidate's ``parameter_space`` cannot be explored (empty = valid): a path must name a numeric value of
    the candidate's own rules (a band factor, a right-hand number, a between bound, an exit), values distinct and
    finite (whole bars for max_bars), and EVERY combination must pass the v6 rules unchanged (bounds, operand
    classes, between order): a contradictory space is refused whole. Never an expression or new structure."""
    space = list(c.parameter_space or [])
    if not space:
        return []
    problems: list[str] = []
    paths = [p.path for p in space]
    if len(set(paths)) != len(paths):
        problems.append("a parameter path is listed twice")
    for p in space:
        values = [float(v) for v in p.values]
        if len(set(values)) != len(values) or any(not math.isfinite(v) for v in values):
            problems.append(f"{p.path}: values must be distinct finite numbers")
        parts = p.path.split(".")
        if parts[0] == "exits":
            if getattr(c.exits, parts[1]) is None:
                problems.append(f"{p.path}: the candidate does not set this exit")
            if parts[1] == "max_bars" and any(v != int(v) or v < 1 for v in values):
                problems.append(f"{p.path}: whole bars of at least 1")
            continue
        i, j, field_name = int(parts[1]), int(parts[3]), parts[4]
        if i >= len(c.entries) or j >= len(c.entries[i].all):
            problems.append(f"{p.path}: no such entry condition")
            continue
        cond = c.entries[i].all[j]
        ok = ((field_name == "factor" and isinstance(cond.right, AiScaled))
              or (field_name == "value" and cond.op != "between" and isinstance(cond.right, int | float)
                  and not isinstance(cond.right, bool))
              or (field_name in ("low", "high") and cond.op == "between"))  # fmt: skip
        if not ok:
            problems.append(f"{p.path}: not a numeric {field_name} of this condition")
    if problems:
        return problems
    import itertools

    for combo in itertools.product(*[[float(v) for v in p.values] for p in space]):
        data = c.model_dump(mode="json")
        for p, value in zip(space, combo, strict=True):
            data = _with_value(AiCandidateV7.model_validate(data), p.path, value)
        variant = AiCandidateV7.model_validate(data)
        found = semantic_problems_v6(variant, catalog, bounds)
        if found:
            return [f"the combination {dict(zip(paths, combo, strict=True))} is invalid: {found[0]}"]
    return []


def parameter_space_to_spec(c: AiCandidateV7) -> list[dict[str, Any]]:
    """The candidate's parameter space on the assembled specification's own paths (``assemble`` keeps the entry and
    condition order): ``exits.X``, ``entries.I.all.J.right.factor``, ``entries.I.all.J.right``, ``.low``, ``.high``."""
    out = []
    for p in c.parameter_space or []:
        parts = p.path.split(".")
        if parts[0] == "exits":
            path = p.path
        else:
            base = f"entries.{parts[1]}.all.{parts[3]}"
            path = {"factor": f"{base}.right.factor", "value": f"{base}.right"}.get(parts[4], f"{base}.{parts[4]}")
        integral = p.path == "exits.max_bars"
        out.append({"path": path, "values": [int(v) if integral else float(v) for v in p.values]})
    return out


def allowed_values_v6(template: Mapping[str, Any], parity: Mapping[str, Any], exit_bounds: Mapping[str, Any],
                      max_candidates: int) -> dict[str, Any]:  # fmt: skip
    """The v5 record plus the research catalog, the operand classes, the volatility band, the time windows and which
    indicators are MQL5-verified. Frozen in the pre-registration; the single source of the v6 schema and prompt."""
    research = research_catalog(template)
    out = allowed_values(template, parity, exit_bounds, max_candidates)
    ids = sorted({*parity, *research})
    out.update(
        format=ALLOWED_VALUES_FORMAT_V6,
        indicators={"ids": ids, "required": [EXIT_ATR], "min_items": 1, "max_items": MAX_INDICATORS_V6},
        indicator_definitions={k: (dict(parity[k]) if k in parity else research[k]) for k in ids},
        requires=dict(REQUIRES),
        mql5_verified_indicators=sorted(parity),
        operands={"price": [n for n in PRICE_V6 if n in OHLC or n in ids],
                  "volatility": [n for n in VOLATILITY if n in ids],
                  "oscillator": [OSCILLATOR] if OSCILLATOR in ids else []},
        volatility_band_factor=list(VOLATILITY_FACTOR),
        time_windows={"clocks": list(TIME_CLOCKS), "max_items": MAX_TIME_WINDOWS,
                      "rule": "HH:MM, start < end on the clock's local day; entries only inside a window"},
    )  # fmt: skip
    return out


def contract_v6(allowed: Mapping[str, Any]) -> dict[str, Any]:
    """The techi-generator/6 response contract: the v5 bounds on ``AiCandidateV6`` plus the volatility operands, the
    wider band for volatility ratios and the time windows. Generated from ``allowed``; nothing is written by hand."""
    return _contract_v6_family(AiAnswerContractV6, "AiCandidateV6", allowed)


def contract_v7(allowed: Mapping[str, Any]) -> dict[str, Any]:
    """v03.9.9 (H4) techi-generator/7: the v6 contract plus the optional bounded ``parameter_space`` of a candidate."""
    return _contract_v6_family(AiAnswerContractV7, "AiCandidateV7", allowed)


def _contract_v6_family(model: type[BaseModel], name: str, allowed: Mapping[str, Any]) -> dict[str, Any]:
    schema = _bounded_contract(copy.deepcopy(model.model_json_schema()), allowed, name)
    defs = schema["$defs"]
    price, vol, osc = allowed["operands"]["price"], allowed["operands"]["volatility"], allowed["operands"]["oscillator"]
    cond = defs["AiCondition"]["properties"]
    cond["left"] = {"enum": [*price, *vol, *osc], "title": "Left",
                    "description": f"a price-like operand ({', '.join(price)}), a volatility operand ({', '.join(vol)})"
                                   f" or {', '.join(osc)}; an indicator only if it is in the candidate's indicators"}  # fmt: skip
    cond["right"]["anyOf"][1] = {"enum": [*price, *vol], "description": "another operand of the SAME class as left"}
    lo, hi = allowed["price_band_factor"]
    v_lo, v_hi = allowed["volatility_band_factor"]
    scaled = defs["AiScaled"]["properties"]
    scaled["factor"] = {"type": "number", "minimum": min(lo, v_lo), "maximum": max(hi, v_hi), "title": "Factor",
                        "description": f"price band {span(lo, hi)}; volatility band {span(v_lo, v_hi)}"}  # fmt: skip
    scaled["of"] = {"enum": [*price, *vol], "title": "Of", "description": "another operand of the SAME class as left"}
    tw = defs["AiTimeWindow"]["properties"]
    tw["clock"]["enum"] = list(allowed["time_windows"]["clocks"])
    return schema


def operand_classes(ids: set[str]) -> dict[str, str]:
    """The class of every operand a v6 candidate with indicators ``ids`` may use (price fields are always allowed)."""
    out = {n: "price" for n in PRICE_V6 if n in OHLC or n in ids}
    out.update({n: "volatility" for n in VOLATILITY if n in ids})
    if OSCILLATOR in ids:
        out[OSCILLATOR] = "oscillator"
    return out


def semantic_problems_v6(c: AiCandidateV6, catalog: Mapping[str, Any], bounds: Mapping[str, Any]) -> list[str]:
    """The v5 rules generalized to the research catalog: operands compare only within their class (a price with a
    price, a volatility with a volatility, rsi14 with a number), bands within the class's factor range, required
    indicators present, time windows well formed. Every unsupported element is refused (fail closed)."""
    problems: list[str] = []
    ids = set(c.indicators)
    unknown = ids - set(catalog)
    if unknown:
        problems.append(f"indicators outside the research catalog: {sorted(unknown)}")
    if EXIT_ATR not in ids:
        problems.append("the exits need atr14 among the indicators")
    for name, need in REQUIRES.items():
        if name in ids and need not in ids:
            problems.append(f"{name} needs {need} among the indicators")
    classes = operand_classes(ids & set(catalog))
    if len({e.side for e in c.entries}) != len(c.entries):
        problems.append("two entries for the same side")
    for e in c.entries:
        seen: set[tuple[Any, ...]] = set()
        lo_rsi, hi_rsi = float(RSI_LOW), float(RSI_HIGH)
        for i, cond in enumerate(e.all, 1):
            where = f"{e.side} condition {i}"
            left = classes.get(cond.left)
            if left is None:
                problems.append(f"{where}: left operand {cond.left!r} is not an allowed operand of the candidate")
                continue
            if cond.op == "between":
                if left != "oscillator" or cond.low is None or cond.high is None or cond.right is not None:
                    problems.append(f"{where}: between is allowed only on rsi14 with low and high")
                elif not RSI_LOW <= cond.low < cond.high <= RSI_HIGH:
                    problems.append(f"{where}: rsi14 between needs 0 <= low < high <= 100")
                else:
                    lo_rsi, hi_rsi = max(lo_rsi, cond.low), min(hi_rsi, cond.high)
            elif cond.low is not None or cond.high is not None or cond.right is None:
                problems.append(f"{where}: {cond.op} needs right only")
            elif left == "oscillator":
                if not isinstance(cond.right, float | int) or not RSI_LOW < float(cond.right) < RSI_HIGH:
                    problems.append(f"{where}: rsi14 is compared only with a number in (0, 100)")
                elif cond.op in ("gt", "ge"):
                    lo_rsi = max(lo_rsi, float(cond.right))
                else:
                    hi_rsi = min(hi_rsi, float(cond.right))
            elif isinstance(cond.right, float | int):
                problems.append(f"{where}: a {left} operand is never compared with a fixed number")
            elif isinstance(cond.right, str):
                if classes.get(cond.right) != left or cond.right == cond.left:
                    problems.append(f"{where}: {cond.left} is compared only with another {left} operand")
            else:
                band = SCALED_FACTOR if left == "price" else VOLATILITY_FACTOR
                if classes.get(cond.right.of) != left or cond.right.of == cond.left:
                    problems.append(f"{where}: the scaled operand must be another {left} operand")
                elif not band[0] <= cond.right.factor <= band[1]:
                    problems.append(f"{where}: a {left} band needs a factor in [{band[0]}, {band[1]}]")
            key = _norm(cond)
            if key in seen:
                problems.append(f"{where}: duplicate condition")
            seen.add(key)
        if lo_rsi >= hi_rsi:
            problems.append(f"{e.side}: the rsi14 conditions contradict each other (never true)")
    for i, w in enumerate(c.time_windows or [], 1):
        if w.start >= w.end:
            problems.append(f"time window {i}: start < end (no wrap past midnight)")
    ex = c.exits
    sl, tp, mb = bounds["stop_loss_atr"], bounds["take_profit_atr"], bounds["max_bars"]
    if not sl[0] <= ex.stop_loss_atr <= sl[1]:
        problems.append(f"stop_loss_atr outside the campaign bounds {sl}")
    if ex.take_profit_atr is not None and not tp[0] <= ex.take_profit_atr <= tp[1]:
        problems.append(f"take_profit_atr outside the campaign bounds {tp}")
    if ex.max_bars is not None and not mb[0] <= ex.max_bars <= mb[1]:
        problems.append(f"max_bars outside the campaign bounds {mb}")
    if ex.take_profit_atr is None and ex.max_bars is None:
        problems.append("an exit needs a take profit or a time limit besides the stop")
    return problems


def mql5_parity(spec: Mapping[str, Any], parity: Mapping[str, Any]) -> dict[str, Any]:
    """Whether a specification uses only MQL5-verified capabilities: techi-strategy/1, every indicator definition one
    of the parity allow-list's (D-C1) and no techi-strategy/2 element. Anything else is research-engine only."""
    reasons: list[str] = []
    if spec.get("format") != FORMAT_V1:
        reasons.append(f"format {spec.get('format')} (MQL5 parity covers {FORMAT_V1} only)")
    verified = [json.dumps(dict(v), sort_keys=True) for v in parity.values()]
    for name, definition in sorted((spec.get("indicators") or {}).items()):
        if json.dumps(dict(definition), sort_keys=True) not in verified:
            reasons.append(f"indicator {name} is not MQL5-verified")
    if ((spec.get("filters") or {}).get("time_window")) is not None:
        reasons.append("filters.time_window is not MQL5-verified")
    return {"capability": "research_engine_only" if reasons else "mql5_verified", "verified": not reasons,
            "reasons": reasons}  # fmt: skip


#: v03.9.7 (D3): the condition kinds that make the ENTRY TRIGGER of a mechanism; every other kind is a contextual filter
#: (trend, price location, higher timeframe, volatility regime, session window). A mechanism = trigger kinds + exit
#: style; a version that only adds, removes or retunes contextual filters (or restricts its sides) is a variant.
TRIGGER_TAGS: Final = frozenset({"breakout_level", "range_expansion_bar", "pullback_touch", "candle_structure",
                                 "oscillator"})  # fmt: skip
CONTEXT_TAGS: Final = frozenset({"trend_filter", "price_vs_average", "higher_timeframe_trend", "volatility_compression",
                                 "volatility_expansion", "session_window"})  # fmt: skip


def _condition_tags(spec: Mapping[str, Any]) -> set[str]:
    tags: set[str] = set()
    averages = {"ema20", "ema50", "ema200", "ema50_h1"}
    for e in spec.get("entries") or []:
        for cond in e.get("all") or []:
            left, right, op = cond.get("left"), cond.get("right"), cond.get("op")
            of = right.get("of") if isinstance(right, dict) else right
            names = {left, of}
            if names & {"hh20", "ll20", "hh50", "ll50"}:
                tags.add("breakout_level")
            if any(isinstance(n, str) and n.endswith("_h1") for n in names):
                tags.add("higher_timeframe_trend")
            if names <= set(VOLATILITY):
                tags.add("volatility_compression" if op in ("lt", "le") else "volatility_expansion")
            elif {left, of} <= {"high", "low"}:
                tags.add("range_expansion_bar")
            elif left in averages and of in averages:
                tags.add("trend_filter")
            elif left in ("low", "high") and of in averages:
                tags.add("pullback_touch")
            elif left in OHLC and of in averages:
                tags.add("price_vs_average")
            elif {left, of} <= set(OHLC):
                tags.add("candle_structure")
            elif left == OSCILLATOR:
                tags.add("oscillator")
    if (spec.get("filters") or {}).get("time_window"):
        tags.add("session_window")
    return tags


def mechanism_signature(spec: Mapping[str, Any]) -> dict[str, Any]:
    """The executable mechanism of a specification (not its name), read from the rules only, never stored in it.

    v03.9.7 (D3): ``signature`` / ``key`` name the MECHANISM: the entry-trigger kinds (``TRIGGER_TAGS``) and the exit
    style. The contextual filters (``CONTEXT_TAGS``) and the traded sides are ``context``; together with the mechanism
    they make the ``variant_key`` (the v03.9.5 key). Two versions with the same signature are variants of one
    mechanism: adding a session, trend or volatility filter never makes a new mechanism."""
    tags = _condition_tags(spec)
    sides = sorted({e.get("side") for e in spec.get("entries") or []})
    exits = spec.get("exits") or {}
    exit_style = "target" if exits.get("take_profit_atr") or exits.get("take_profit_r") else "time"
    side = {("buy",): "long_only", ("sell",): "short_only"}.get(tuple(sides), "two_sided")
    core = sorted(tags & TRIGGER_TAGS)
    context = sorted(tags - TRIGGER_TAGS)
    key = ("+".join(core) or "no_trigger") + f"|{exit_style}"
    variant_key = "+".join(sorted(tags)) + f"|{side}|{exit_style}"
    return {"tags": sorted(tags), "core": core, "context": context, "sides": side, "exit": exit_style,
            "signature": hashlib.sha256(key.encode()).hexdigest()[:16], "key": key,
            "variant_signature": hashlib.sha256(variant_key.encode()).hexdigest()[:16],
            "variant_key": variant_key}  # fmt: skip


#: P1-02 (techi-allocation-policy/1 research campaigns only): structural diversity of an initial generation. A tested
#: mechanism of the HISTORY block is a ``repeated_failure`` when every one of at least ``min_versions`` versions with
#: eligible development evidence had a non-positive execution-adjusted gross. A candidate repeating one of its tested
#: VARIANTS (same entry trigger, exit style, contextual conditions and sides: only numbers differ) is refused, with the
#: reason recorded on the refused candidate; an executable difference (another trigger, exit style, contextual condition
#: or side) is the falsifiable difference a re-test evaluates, and is accepted. Never a gate, never a blacklist of a
#: trigger or a family.
DIVERSITY_FORMAT: Final = "techi-structural-diversity/1"
DIVERSITY_MIN_VERSIONS: Final = 2
#: the tested variants listed per mechanism (the refusal checks the listed ones only)
DIVERSITY_MAX_VARIANTS: Final = 20
#: the prefix of a refusal (recorded on the refused candidate)
DIVERSITY_PROBLEM: Final = "structural diversity"
DIVERSITY: Final = {
    "format": DIVERSITY_FORMAT,
    "min_versions": DIVERSITY_MIN_VERSIONS,
    "rule": "a candidate repeating a tested variant (the same entry trigger, exit style, contextual conditions and "
            "sides; only numbers differ) of a mechanism marked repeated_failure is refused; another trigger, exit "
            "style, contextual condition or side is an executable, falsifiable difference and is accepted",
    "counting": "a version is positive when none of its eligible runs has a negative-gross lesson; a version without "
                "that evidence is never counted as a failure (fewer refusals, never more)",
}  # fmt: skip


def diversity_facts(versions: int, positive: int, tested_variants: Iterable[str]) -> dict[str, Any]:
    """P1-02: the structural-diversity facts of one tested mechanism of a HISTORY block (``DIVERSITY``)."""
    negative = max(int(versions) - int(positive), 0)
    return {"non_positive_execution_adjusted_gross": negative,
            "repeated_failure": negative >= DIVERSITY_MIN_VERSIONS and int(positive) == 0,
            "tested_variants": sorted(set(tested_variants))[:DIVERSITY_MAX_VARIANTS]}  # fmt: skip


def diversity_problems(
    mechanism: Mapping[str, Any], history: Mapping[str, Any] | None
) -> list[str]:
    """P1-02: why a candidate (its ``mechanism_signature``) repeats a repeatedly failed, tested variant of the
    pre-registered HISTORY block; empty when the block carries no ``structural_diversity`` rule (every earlier
    campaign) or the candidate differs executably."""
    rule = (history or {}).get("retrieval") or {}
    if not history or not isinstance(rule.get("structural_diversity"), Mapping):
        return []
    for tested in history.get("tested_mechanisms") or []:
        if (tested.get("repeated_failure") is True and tested.get("signature") == mechanism.get("signature")
                and mechanism.get("variant_signature") in (tested.get("tested_variants") or [])):  # fmt: skip
            return [f"{DIVERSITY_PROBLEM} ({DIVERSITY_FORMAT}): mechanism {mechanism.get('key')} had a non-positive "
                    f"execution-adjusted gross on {tested.get('non_positive_execution_adjusted_gross')} earlier "
                    f"version(s) and this candidate repeats a tested variant ({mechanism.get('variant_key')}); change "
                    "the trigger, the exit style, a contextual condition or the sides (an executable, falsifiable "
                    "difference)"]  # fmt: skip
    return []

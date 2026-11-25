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
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from maq_api.factory.spec import StrategySpec, load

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
    schema = copy.deepcopy(AiAnswerContractTf.model_json_schema())
    defs = schema["$defs"]
    lo, hi = allowed["candidates_per_answer"]
    schema["properties"]["candidates"].update(
        maxItems=hi, description=f"{span(lo, hi)} candidates, at most MAX_CANDIDATES_THIS_CALL"
    )
    cand = defs["AiCandidateTf"]["properties"]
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


def assemble(template: dict[str, Any], c: AiCandidate, *, strategy_id: str,
             parity: dict[str, Any]) -> tuple[StrategySpec | None, list[str]]:  # fmt: skip
    """The full specification: the template's frozen sections + the candidate's approved fields."""
    filters, problems = _filters(template, c.filters)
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
                description=c.hypothesis, indicators={k: parity[k] for k in c.indicators if k in parity},
                entries=entries, exits=exits)  # fmt: skip
    if filters is not None:
        data["filters"] = filters
    if problems:
        return None, problems
    try:
        spec = load(data)
    except ValidationError as error:
        return None, [
            f"the assembled specification is invalid: {e['loc']}: {e['msg']}"
            for e in error.errors()[:5]
        ]
    drift = [k for k in TEMPLATE_KEYS if k in template and spec.model_dump(mode="json", exclude_none=True).get(k)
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

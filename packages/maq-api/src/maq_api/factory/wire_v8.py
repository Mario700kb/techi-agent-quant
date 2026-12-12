"""techi-wire-v8/1 (v03.14.1, rc-0035): the PROVIDER-FACING response contract of techi-generator/8 and its deterministic
translation into the canonical ``candidates.AiCandidateV8`` (the strategy model, its validators and the assembly are
unchanged).

Why: the canonical v8 contract (optional and union-typed fields nested in repeated conditions and exit rules) compiles
to a grammar the provider refuses ("The compiled grammar is too large", rc-0035 and two verification requests). The
wire contract has NO optional field and NO union (``anyOf`` / ``oneOf`` / type arrays) once every ``$ref`` is expanded:

* a condition is ONE string of a closed grammar (``CONDITION``), never an object with optional parts;
* every canonical ``X | None`` is an explicit object ``{enabled, value}`` (``{provided, ...}`` for the explanation): a
  disabled field must carry exactly 0 / "" / [], so a sentinel never collides with a legitimate value;
* a canonical value is never repaired: anything inconsistent, unknown, malformed or non-finite refuses the candidate
  (``WireError``) before the canonical validators run, and nothing reaches assembly or a backtest unless those
  validators pass as well.

A pre-registration carries ``generator.response_contract = WIRE_FORMAT`` from v03.14.1 on; a v8 pre-registration
without it keeps its original canonical contract (identity and bytes unchanged). No ``eval``/``exec``: the grammar is
a fixed set of anchored regular expressions."""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

WIRE_FORMAT: Final = "techi-wire-v8/1"

#: the closed condition grammar (single spaces, nothing before or after)
MAX_CONDITION_CHARS: Final = 64
_ID: Final = r"[a-z][a-z0-9_]{0,31}"
_NUM: Final = r"-?(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,6})?"
_COMPARE: Final = r"gt|lt|ge|le|cross_above|cross_below"
_RE_NUMBER = re.compile(rf"(?P<left>{_ID}) (?P<op>{_COMPARE}) (?P<num>{_NUM})")
_RE_OPERAND = re.compile(rf"(?P<left>{_ID}) (?P<op>{_COMPARE}) (?P<right>{_ID})")
_RE_SCALED = re.compile(rf"(?P<left>{_ID}) (?P<op>{_COMPARE}) (?P<factor>{_NUM})\*(?P<of>{_ID})")
_RE_BETWEEN = re.compile(rf"(?P<left>{_ID}) between (?P<low>{_NUM}) (?P<high>{_NUM})")
_RE_NUM_ONLY = re.compile(_NUM)
CONDITION: Final = ("one string: '<operand> <op> <number>' | '<operand> <op> <operand>' | '<operand> <op> "
                    "<factor>*<operand>' (a band) | '<operand> between <low> <high>'; op = gt, lt, ge, le, "
                    "cross_above, cross_below; numbers in plain decimal notation (no exponent), single spaces")


class WireError(ValueError):
    """The proposal does not follow techi-wire-v8/1: the candidate is refused (never repaired)."""


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)


class WireNumber(_Wire):
    """An optional number made explicit: enabled false = none (value must then be 0)."""

    enabled: bool
    value: float


class WireInteger(_Wire):
    """An optional integer made explicit: enabled false = none (value must then be 0)."""

    enabled: bool
    value: int


class WireRule(_Wire):
    """An AND list of condition strings for one side."""

    side: Literal["buy", "sell"]
    all: Annotated[list[str], Field(min_length=1)]


class WireTimeWindow(_Wire):
    clock: Literal["london", "new_york", "utc"]
    start: Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$", description="HH:MM")]
    end: Annotated[str, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$", description="HH:MM, after start")]


class WireManagement(_Wire):
    """techi-strategy/3 exit management: enabled false = none (every other field 0 / [])."""

    enabled: bool
    trailing_atr: float
    trailing_activation_atr: float
    breakeven_trigger_atr: float
    breakeven_offset_atr: float
    exit_when: list[WireRule]
    session_exit: list[WireTimeWindow]


class WireExits(_Wire):
    stop_loss_atr: float
    take_profit_atr: WireNumber
    max_bars: WireInteger
    management: WireManagement


class WireFilters(_Wire):
    before_break_minutes: WireInteger
    after_open_minutes: WireInteger
    weekend_close_buffer_minutes: WireInteger


class WireTimeWindows(_Wire):
    """Entry time windows: enabled false = none (windows must then be [])."""

    enabled: bool
    windows: list[WireTimeWindow]


class WireParameter(_Wire):
    path: str
    values: Annotated[list[float], Field(min_length=1)]


class WireParameterSpace(_Wire):
    """The bounded parameter space: enabled false = none (parameters must then be [])."""

    enabled: bool
    parameters: list[WireParameter]


class WireExplanation(_Wire):
    """The structural explanation: provided false = none (every text must then be "")."""

    provided: bool
    observed_problem: str
    structural_change: str
    mechanism_modified: str
    expected_effect: str
    why_structural_not_parameter: str


class WireCandidate(_Wire):
    """One techi-generator/8 candidate in techi-wire-v8/1 (every field required, no union)."""

    family: Literal["trend_following", "momentum", "mean_reversion", "pullback", "breakout", "volatility_filtered"]
    hypothesis: str
    rationale: str
    regime_assumptions: Annotated[list[str], Field(min_length=1)]
    indicator_selection: str
    evidence_refs: Annotated[list[str], Field(min_length=1)]
    known_limitations: Annotated[list[str], Field(min_length=1)]
    indicators: Annotated[list[str], Field(min_length=1)]
    entries: Annotated[list[WireRule], Field(min_length=1)]
    exits: WireExits
    filters: WireFilters
    time_windows: WireTimeWindows
    parameter_space: WireParameterSpace
    explanation: WireExplanation


class WireAnswer(_Wire):
    candidates: Annotated[list[WireCandidate], Field(min_length=1)]


EXPLANATION_FIELDS: Final = ("observed_problem", "structural_change", "mechanism_modified", "expected_effect",
                             "why_structural_not_parameter")  # fmt: skip
MANAGEMENT_NUMBERS: Final = ("trailing_atr", "trailing_activation_atr", "breakeven_trigger_atr", "breakeven_offset_atr")


# --------------------------------------------------------------------------- conditions
def _number(text: str, where: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise WireError(f"{where}: a non-finite number")
    return value


def parse_condition(text: Any, operands: frozenset[str] | set[str], where: str) -> dict[str, Any]:
    """One condition string -> the canonical condition dict (``AiConditionV8`` fields). Refuses anything else."""
    if not isinstance(text, str):
        raise WireError(f"{where}: a condition is one string")
    if len(text) > MAX_CONDITION_CHARS:
        raise WireError(f"{where}: longer than {MAX_CONDITION_CHARS} characters")
    out: dict[str, Any]
    if m := _RE_BETWEEN.fullmatch(text):
        out = {"op": "between", "left": m["left"], "right": None, "low": _number(m["low"], where),
               "high": _number(m["high"], where)}  # fmt: skip
    elif m := _RE_SCALED.fullmatch(text):
        out = {"op": m["op"], "left": m["left"],
               "right": {"factor": _number(m["factor"], where), "of": m["of"]}, "low": None, "high": None}  # fmt: skip
    elif m := _RE_NUMBER.fullmatch(text):
        out = {"op": m["op"], "left": m["left"], "right": _number(m["num"], where), "low": None, "high": None}
    elif m := _RE_OPERAND.fullmatch(text):
        out = {"op": m["op"], "left": m["left"], "right": m["right"], "low": None, "high": None}
    else:
        raise WireError(f"{where}: malformed condition {text[:MAX_CONDITION_CHARS]!r} ({CONDITION})")
    names = [out["left"]]
    if isinstance(out["right"], str):
        names.append(out["right"])
    elif isinstance(out["right"], dict):
        names.append(out["right"]["of"])
    unknown = [n for n in names if n not in operands]
    if unknown:
        raise WireError(f"{where}: unknown operand(s) {unknown}")
    return out


def _fmt(value: Any) -> str:
    number = float(value)
    text = str(int(number)) if number.is_integer() and abs(number) < 1e6 else repr(number)
    if not _RE_NUM_ONLY.fullmatch(text):
        raise ValueError(f"{value!r} has no techi-wire-v8/1 notation")
    return text


def format_condition(cond: Mapping[str, Any]) -> str:
    """The canonical condition dict -> its condition string (the inverse of ``parse_condition``)."""
    if cond["op"] == "between":
        return f"{cond['left']} between {_fmt(cond['low'])} {_fmt(cond['high'])}"
    right = cond.get("right")
    if isinstance(right, Mapping):
        return f"{cond['left']} {cond['op']} {_fmt(right['factor'])}*{right['of']}"
    if isinstance(right, str):
        return f"{cond['left']} {cond['op']} {right}"
    return f"{cond['left']} {cond['op']} {_fmt(right)}"


# --------------------------------------------------------------------------- translation
def _optional(field: WireNumber | WireInteger, where: str) -> Any:
    if field.enabled:
        return field.value
    if field.value != 0:
        raise WireError(f"{where}: disabled, so its value must be 0 (got {field.value})")
    return None


def _rules(rules: list[WireRule], operands: frozenset[str] | set[str], where: str) -> list[dict[str, Any]]:
    return [{"side": r.side, "all": [parse_condition(c, operands, f"{where}[{i}].all[{j}]")
                                     for j, c in enumerate(r.all)]} for i, r in enumerate(rules)]  # fmt: skip


def to_canonical(proposal: Any, operands: frozenset[str] | set[str]) -> dict[str, Any]:
    """A techi-wire-v8/1 candidate -> the canonical AiCandidateV8 dict (validated afterwards by the canonical model,
    ``semantic_problems_v8`` and ``explanation_problems`` exactly as before). ``operands`` = every operand the
    campaign's ALLOWED_VALUES permits; the candidate's own indicator membership and classes are checked downstream."""
    try:
        w = WireCandidate.model_validate(proposal)
    except ValidationError as exc:
        found = "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()[:6])
        raise WireError(f"not {WIRE_FORMAT}: {found}") from None
    m = w.exits.management
    if m.enabled:
        if not any(getattr(m, k) for k in ("trailing_atr", "breakeven_trigger_atr")) and not m.exit_when \
                and not m.session_exit:  # fmt: skip
            raise WireError("exits.management: enabled without any trailing, breakeven, exit_when or session_exit")
        management: dict[str, Any] | None = {
            **{k: getattr(m, k) for k in MANAGEMENT_NUMBERS},
            "exit_when": _rules(m.exit_when, operands, "exits.management.exit_when"),
            "session_exit": [x.model_dump() for x in m.session_exit]}  # fmt: skip
    else:
        if any(getattr(m, k) != 0 for k in MANAGEMENT_NUMBERS) or m.exit_when or m.session_exit:
            raise WireError("exits.management: disabled, so every number must be 0 and every list []")
        management = None
    windows: list[dict[str, Any]] | None = None
    if w.time_windows.enabled:
        if not w.time_windows.windows:
            raise WireError("time_windows: enabled without a window")
        windows = [x.model_dump() for x in w.time_windows.windows]
    elif w.time_windows.windows:
        raise WireError("time_windows: disabled, so windows must be []")
    space: list[dict[str, Any]] | None = None
    if w.parameter_space.enabled:
        if not w.parameter_space.parameters:
            raise WireError("parameter_space: enabled without a parameter")
        space = [p.model_dump() for p in w.parameter_space.parameters]
    elif w.parameter_space.parameters:
        raise WireError("parameter_space: disabled, so parameters must be []")
    e = w.explanation
    if e.provided:
        explanation: dict[str, Any] | None = {k: getattr(e, k) for k in EXPLANATION_FIELDS}
    else:
        if any(getattr(e, k) for k in EXPLANATION_FIELDS):
            raise WireError("explanation: not provided, so every text must be empty")
        explanation = None
    filters = {k: v for k, v in ((k, _optional(getattr(w.filters, k), f"filters.{k}"))
                                 for k in ("before_break_minutes", "after_open_minutes",
                                           "weekend_close_buffer_minutes")) if v is not None}  # fmt: skip
    return {"family": w.family, "hypothesis": w.hypothesis, "rationale": w.rationale,
            "regime_assumptions": list(w.regime_assumptions), "indicator_selection": w.indicator_selection,
            "evidence_refs": list(w.evidence_refs), "known_limitations": list(w.known_limitations),
            "indicators": list(w.indicators), "entries": _rules(w.entries, operands, "entries"),
            "exits": {"stop_loss_atr": w.exits.stop_loss_atr,
                      "take_profit_atr": _optional(w.exits.take_profit_atr, "exits.take_profit_atr"),
                      "max_bars": _optional(w.exits.max_bars, "exits.max_bars"), "management": management},
            "filters": filters, "time_windows": windows, "parameter_space": space,
            "explanation": explanation}  # fmt: skip


def to_wire(canonical: Mapping[str, Any]) -> dict[str, Any]:
    """The canonical AiCandidateV8 dict -> techi-wire-v8/1 (tests, documentation; the inverse of ``to_canonical``)."""
    c = copy.deepcopy(dict(canonical))
    ex = c["exits"]
    m = ex.get("management")
    filters = c.get("filters") or {}

    def opt(value: Any) -> dict[str, Any]:
        return {"enabled": value is not None, "value": 0 if value is None else value}

    def rules(items: Any) -> list[dict[str, Any]]:
        return [{"side": r["side"], "all": [format_condition(x) for x in r["all"]]} for r in items or []]

    expl = c.get("explanation")
    return {**{k: c[k] for k in ("family", "hypothesis", "rationale", "regime_assumptions", "indicator_selection",
                                 "evidence_refs", "known_limitations", "indicators")},
            "entries": rules(c["entries"]),
            "exits": {"stop_loss_atr": ex["stop_loss_atr"], "take_profit_atr": opt(ex.get("take_profit_atr")),
                      "max_bars": opt(ex.get("max_bars")),
                      "management": ({"enabled": True, **{k: m[k] for k in MANAGEMENT_NUMBERS},
                                      "exit_when": rules(m.get("exit_when")), "session_exit": m.get("session_exit") or []}
                                     if m else {"enabled": False, **dict.fromkeys(MANAGEMENT_NUMBERS, 0),
                                                "exit_when": [], "session_exit": []})},
            "filters": {k: opt(filters.get(k)) for k in ("before_break_minutes", "after_open_minutes",
                                                        "weekend_close_buffer_minutes")},
            "time_windows": {"enabled": c.get("time_windows") is not None, "windows": c.get("time_windows") or []},
            "parameter_space": {"enabled": c.get("parameter_space") is not None,
                                "parameters": c.get("parameter_space") or []},
            "explanation": ({"provided": True, **{k: expl[k] for k in EXPLANATION_FIELDS}} if expl
                            else {"provided": False, **dict.fromkeys(EXPLANATION_FIELDS, "")})}  # fmt: skip


def operands_of(allowed: Mapping[str, Any]) -> frozenset[str]:
    """Every operand the campaign's ALLOWED_VALUES permits (the classes are checked by the canonical validators)."""
    return frozenset(n for group in (allowed.get("operands") or {}).values() for n in group)


# --------------------------------------------------------------------------- the provider contract
def _span(lo: Any, hi: Any) -> str:
    return f"{lo} to {hi}"


def contract(allowed: Mapping[str, Any]) -> dict[str, Any]:
    """The techi-wire-v8/1 response contract, generated from the wire models with ``allowed``'s values written into
    enums and descriptions only (no optional field, no union; nothing written by hand elsewhere)."""
    schema = copy.deepcopy(WireAnswer.model_json_schema())
    defs = schema["$defs"]
    lo, hi = allowed["candidates_per_answer"]
    schema["properties"]["candidates"]["description"] = f"{_span(lo, hi)} candidates, at most MAX_CANDIDATES_THIS_CALL"
    cand = defs["WireCandidate"]["properties"]
    ind = allowed["indicators"]
    cand["indicators"]["items"] = {"type": "string", "enum": list(ind["ids"])}
    cand["indicators"]["description"] = (f"{_span(ind['min_items'], ind['max_items'])} ids of ALLOWED_INDICATORS; "
                                         f"{', '.join(ind['required'])} is required")  # fmt: skip
    cand["family"]["enum"] = list(allowed["families"])
    ops = allowed["operands"]
    operand_text = "; ".join(f"{k}: {', '.join(v)}" for k, v in ops.items() if v)
    defs["WireRule"]["properties"]["all"]["items"] = {"type": "string", "description": (
        f"{CONDITION}. Operands ({operand_text}); an indicator only if it is in the candidate's indicators; "
        "compare same-class operands only")}  # fmt: skip
    ex = allowed["exits"]
    exits = defs["WireExits"]["properties"]
    exits["stop_loss_atr"]["description"] = f"stop distance in atr14, {_span(*ex['stop_loss_atr'])}"
    exits["take_profit_atr"]["description"] = (f"target in atr14 ({_span(*ex['take_profit_atr'])}); "
                                               "enabled false and value 0 = no target")  # fmt: skip
    exits["max_bars"]["description"] = (f"time limit in bars of TIMEFRAME ({_span(*ex['max_bars'])}); enabled false "
                                        "and value 0 = no time limit")  # fmt: skip
    for key, window in allowed["filters"].items():
        defs["WireFilters"]["properties"][key]["description"] = (
            "always enabled false, value 0 (the template has no such window)" if window is None
            else f"minutes {_span(*window)} (stricter than the template); enabled false and value 0 = the template's")
    defs["WireTimeWindow"]["properties"]["clock"]["enum"] = list(allowed["time_windows"]["clocks"])
    man = allowed["management"]
    defs["WireManagement"]["description"] = (
        f"exit management; enabled false = none (every number 0, every list []). trailing_atr 0 or "
        f"{_span(*man['trailing_atr'])}; breakeven_trigger_atr 0 or {_span(*man['breakeven_trigger_atr'])}; "
        f"exit_when 0-2 rules (one per entry side, {_span(*man['exit_when_conditions'])} conditions); "
        f"session_exit [] or one window")  # fmt: skip
    defs["WireTimeWindows"]["description"] = "enabled false and windows [] = no entry time window"
    defs["WireParameterSpace"]["description"] = "enabled false and parameters [] = no parameter space"
    defs["WireExplanation"]["description"] = ("provided true with five distinct texts in an improvement round; "
                                              "provided false and every text \"\" in an initial generation")  # fmt: skip
    return schema


def section(allowed: Mapping[str, Any]) -> str:
    """The RESPONSE_FORMAT lines of the prompt (rendered from ``allowed`` and this module only)."""
    return "\n".join([
        f"RESPONSE_FORMAT = {WIRE_FORMAT} (it overrides every field-format wording above; the rules and bounds "
        "stay the same):",
        f"- every condition (entries[].all, exits.management.exit_when[].all) is {CONDITION}",
        "- where a field above may be null, send the explicit object: take_profit_atr / max_bars / filters.* = "
        "{enabled, value} (enabled false: value 0); exits.management = {enabled, ...} (enabled false: numbers 0, "
        "lists []); time_windows = {enabled, windows}; parameter_space = {enabled, parameters}; explanation = "
        "{provided, five texts} (provided false: every text \"\")",
        "- a disabled field with a non-zero / non-empty value, an unknown operand or a malformed condition "
        "refuses the candidate",
    ])

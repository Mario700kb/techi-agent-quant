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

import hashlib
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from maq_api.factory.spec import StrategySpec, load

PRICE = ("open", "high", "low", "close", "ema20", "ema50")  # price-like operands
FAMILIES = ("trend_following", "momentum", "mean_reversion", "pullback", "breakout",
            "volatility_filtered")  # fmt: skip
TEMPLATE_KEYS = ("format", "engine", "instrument", "timeframe", "risk", "execution", "costs",
                 "optimisation", "conventions")  # fmt: skip
MAX_CONDITIONS = 8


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


# --------------------------------------------------------------------------- semantic validation
def _operand_class(name: str, allowed: set[str]) -> str | None:
    if name in PRICE and (name in ("open", "high", "low", "close") or name in allowed):
        return "price"
    if name == "rsi14" and name in allowed:
        return "oscillator"
    return None


def semantic_problems(c: AiCandidate, parity: dict[str, Any], bounds: dict[str, Any]) -> list[str]:
    """Every reason the rules are unsupported, meaningless or outside the campaign's bounds."""
    problems: list[str] = []
    allowed = set(c.indicators)
    unknown = allowed - set(parity)
    if unknown:
        problems.append(f"indicators outside the parity allow-list (D-C1): {sorted(unknown)}")
    if "atr14" not in allowed:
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
                elif not 0 <= cond.low < cond.high <= 100:
                    problems.append(f"{where}: rsi14 between needs 0 <= low < high <= 100")
            elif cond.low is not None or cond.high is not None or cond.right is None:
                problems.append(f"{where}: {cond.op} needs right only")
            elif left == "oscillator":
                if not isinstance(cond.right, float | int) or not 0 < float(cond.right) < 100:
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
                elif not 0.95 <= cond.right.factor <= 1.05:
                    problems.append(f"{where}: a scaled price band needs a factor in [0.95, 1.05]")
            key = _norm(cond)
            if key in seen:
                problems.append(f"{where}: duplicate condition")
            seen.add(key)
        # a simple contradiction: rsi14 bounds that leave nothing
        lo, hi = 0.0, 100.0
        for cond in e.all:
            if cond.left == "rsi14":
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
def _filters(template: dict[str, Any], f: AiFilters) -> tuple[dict[str, Any] | None, list[str]]:
    """The template's filters with only stricter parameters (longer no-entry windows)."""
    base = dict(template.get("filters") or {})
    problems: list[str] = []
    roll = dict(base.get("rollover") or {})
    for key in ("before_break_minutes", "after_open_minutes"):
        value = getattr(f, key)
        if value is None:
            continue
        if roll.get("rule") != "server_session_window" or not roll.get(key, 0) <= value <= 180:
            problems.append(
                f"filters.{key}: only a value from the template's {roll.get(key)} to 180"
            )
        else:
            roll[key] = value
    if roll:
        base["rollover"] = roll
    if f.weekend_close_buffer_minutes is not None:
        current = base.get("weekend_close_buffer_minutes") or 1
        if not current <= f.weekend_close_buffer_minutes <= 600:
            problems.append(
                f"filters.weekend_close_buffer_minutes: only from the template's {current} to 600"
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

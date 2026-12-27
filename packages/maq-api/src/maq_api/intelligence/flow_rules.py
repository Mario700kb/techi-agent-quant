"""Flow rules (``techi-flow-rule/1``): a rule on COMEX order flow as data, and its evaluation point in time.

LAB, imported by no live, generator or Learning module. It closes the gap between the figures of ``features.orderflow`` and the
Strategy Factory, whose format (``factory.spec``) holds no operand for flow. A rule is declared here, checked and replayed on
one-minute cells; the factory can read it once the licences allow that and its format has the operand (``evaluate``: ``columns``).

* A rule says WHEN and WHICH SIDE, nothing else. Stop, target, size, costs and fills stay with the strategy and the engine; a
  field for them is refused.
* ``role``: ``signal`` opens the idea; ``confirm`` keeps the signals of a registered strategy version (``base``) on which its
  conditions hold; ``veto`` drops those. The side of an entry is always the side of the TRADE.
* A figure that is not known at the decision keeps the trade away in every role: unknown is never "no objection".
* Every figure is named ``gc_...``: the mark by which ``research.firewall`` keeps rules, results and lessons from hosted models.

Real data need every use of ``USES`` in ``research.comex.GRANTS``. ``derived_figures`` is not granted, so today only synthetic
cells pass. A run on real data is a trial, counted by the one who starts it (``research.lab_looks``).
"""

from __future__ import annotations

import bisect
import hashlib
import itertools
import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from maq_api.features import orderflow as of
from maq_api.features.multiseries import Series
from maq_api.research import comex

FORMAT: Final = "techi-flow-rule/1"
RESULT: Final = "techi-comex-flow-result/1"
USES: Final = ("internal_backtest", "local_storage", "derived_figures")
Name = Literal["gc_imbalance", "gc_net_volume", "gc_session_net_volume", "gc_absorption", "gc_exhaustion", "gc_lead"]
#: figure -> (lowest, highest value, what it is)
FIGURES: Final[dict[Name, tuple[float, float, str]]] = {
    "gc_imbalance": (-1, 1, "(buy - sell) / (buy + sell) of the window"),
    "gc_net_volume": (-1e6, 1e6, "contracts bought minus sold by the aggressor in the window"),
    "gc_session_net_volume": (-1e6, 1e6, "the same since the session or the contract began"),
    "gc_absorption": (-1, 1, "+1 strong selling was taken, -1 strong buying was; a proxy"),
    "gc_exhaustion": (-1, 1, "+1 a new low without sellers, -1 a new high without buyers"),
    "gc_lead": (-50, 50, "how much further GC moved than XAUUSD, in usual moves"),
}  # fmt: skip
MINUTES: Final = {"M1": 1, "M5": 5, "M15": 15, "H1": 60}
_SESSION: Final = timedelta(hours=26)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FlowCondition(_Model):
    figure: Name
    op: Literal["gt", "ge", "lt", "le"]
    value: float

    @model_validator(mode="after")
    def _can_differ(self) -> FlowCondition:
        low, high, _ = FIGURES[self.figure]
        inside = low <= self.value < high if self.op in ("gt", "le") else low < self.value <= high
        if not inside:
            raise ValueError(f"{self.figure} {self.op} {self.value:g} is always or never true")
        return self

    def holds(self, x: float) -> bool:
        return {"gt": x > self.value, "ge": x >= self.value, "lt": x < self.value, "le": x <= self.value}[self.op]


class FlowEntry(_Model):
    side: Literal["buy", "sell"]
    all: Annotated[list[FlowCondition], Field(min_length=1, max_length=6)]

    @model_validator(mode="after")
    def _can_hold(self) -> FlowEntry:
        for name in {c.figure for c in self.all}:
            mine = [c for c in self.all if c.figure == name]
            above = max(((c.value, c.op == "gt") for c in mine if c.op in ("gt", "ge")), default=None)
            below = min(((c.value, c.op != "lt") for c in mine if c.op in ("lt", "le")), default=None)
            if above and below and (above[0] > below[0] or (above[0] == below[0] and (above[1] or not below[1]))):
                raise ValueError(f"the conditions on {name} can never hold together")
        return self


class FlowRule(_Model):
    format: Literal["techi-flow-rule/1"]
    rule_id: Annotated[str, Field(pattern=r"^FLOW-[A-Z0-9]+(-[A-Z0-9]+)*$", max_length=48)]
    hypothesis: Annotated[str, Field(min_length=20, max_length=600)]
    data: Literal["comex_gc_trades"]  # features.external.SOURCES
    role: Literal["signal", "confirm", "veto"]
    base: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None
    timeframe: Literal["M1", "M5", "M15", "H1"]  # a decision falls on the close of such a bar
    window_minutes: Annotated[int, Field(ge=1, le=240)]
    delay_seconds: Annotated[int, Field(ge=int(comex.ASSUMED_DELAY.total_seconds()), le=300)]
    entries: Annotated[list[FlowEntry], Field(min_length=1, max_length=2)]

    @model_validator(mode="after")
    def _shape(self) -> FlowRule:
        if (self.role == "signal") != (self.base is None):
            raise ValueError("base names the strategy version that confirm and veto act on; a signal has none")
        if len({e.side for e in self.entries}) != len(self.entries):
            raise ValueError("one entry a side")
        return self

    def version_id(self) -> str:
        return _sha(self.model_dump(mode="json"))

    def rule_key(self) -> str:
        """What decides the trades, without name, text or order: two rules with one key are the same rule."""
        sides = sorted((e.side, sorted({(c.figure, c.op, c.value) for c in e.all})) for e in self.entries)
        return _sha([self.data, self.role, self.base, self.timeframe, self.window_minutes, self.delay_seconds, sides])


def _sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def load(data: Mapping[str, Any]) -> FlowRule:
    return FlowRule.model_validate(dict(data))


# --------------------------------------------------------------------------- point in time
def figures(seen: Mapping[str, Any], cells: int) -> dict[Name, float | None]:
    """The figures of one ``orderflow.view``; all None unless the view is complete. ``cells``: how many of its session and contract
    are known; ``orderflow`` says 0 for an absorption or exhaustion also when these are too few, which is not "nothing seen"."""
    if seen["status"] != "ok":
        return dict.fromkeys(FIGURES)
    lead, before = seen["divergence"], cells - 1
    return {"gc_imbalance": seen["imbalance"], "gc_net_volume": seen["buy"] - seen["sell"],
            "gc_session_net_volume": seen["session_net_volume"],
            "gc_absorption": seen["absorption"] if before >= of.PARAMS["min_history"] else None,
            "gc_exhaustion": seen["exhaustion"] if before >= of.PARAMS["extreme"] else None, "gc_lead": None if lead is None else lead["in_usual_moves"]}  # fmt: skip


def _judge(rule: FlowRule, now: Mapping[Name, float | None], wanted: str | None) -> str | None:
    """The side to trade at one decision, or None. ``wanted``: the side of the strategy's own signal."""
    used = [e for e in rule.entries if wanted in (None, e.side)]
    if any(now[c.figure] is None for e in used for c in e.all):
        return None
    held = {e.side for e in used if all(c.holds(float(now[c.figure] or 0)) for c in e.all)}
    if rule.role == "signal":
        return next(iter(held)) if len(held) == 1 else None  # both sides at once is no side
    return wanted if (wanted in held) == (rule.role == "confirm") else None


def evaluate(rule: FlowRule, decisions: Sequence[datetime], cells: Sequence[of.Cell], *, source: str, start: datetime, end: datetime,
             base: Mapping[datetime, str] | None = None, gold: Series | None = None, authorization_ref: str | None = None) -> dict[str, Any]:  # fmt: skip
    """The signals of ``rule`` at ``decisions`` (closes of its timeframe, in order). ``base``: decision -> side of the strategy's own
    signals, for confirm and veto. ``columns`` holds every figure per decision, in the form ``engine.run(external=)`` reads."""
    for use in USES:
        comex.require(use, source=source)
    comex.check_window(start, end, source=source, authorization_ref=authorization_ref)
    if any(not start <= t < end for t in decisions) or any(not start <= c.start < end for c in cells):
        raise comex.ComexClosed("a decision or a cell lies outside the declared window")
    if any(a >= b for a, b in itertools.pairwise(decisions)) or any(
            (t - start.replace(hour=0, minute=0, second=0, microsecond=0)) % timedelta(minutes=MINUTES[rule.timeframe]) for t in decisions):  # fmt: skip
        raise ValueError(f"decisions must be closes of {rule.timeframe} bars, in order")
    if any(c.minutes != 1 for c in cells) or any(a.start >= b.start for a, b in itertools.pairwise(cells)):
        raise ValueError("one-minute cells, in order")
    if (base is None) != (rule.role == "signal") or set(base or ()) - set(decisions):
        raise ValueError("confirm and veto need the strategy's signals at these decisions; a signal rule takes none")
    if gold is None and any(c.figure == "gc_lead" for e in rule.entries for c in e.all):
        raise ValueError("gc_lead needs the prices of XAUUSD")
    delay, starts = timedelta(seconds=rule.delay_seconds), [c.start for c in cells]
    columns: dict[Name, list[float | None]] = {k: [] for k in FIGURES}
    signals: dict[datetime, str] = {}
    for t in decisions:
        near = cells[bisect.bisect_left(starts, t - _SESSION) : bisect.bisect_left(starts, t)]
        run = of._run(of.known(near, t, delay))
        now = figures(of.view(near, t, delay=delay, window=rule.window_minutes, gold=gold), len(run))
        for name, x in now.items():
            columns[name].append(x)
        if base is None or t in base:
            side = _judge(rule, now, base[t] if base else None)
            if side is not None:
                signals[t] = side
    known = sum(x is not None for x in columns["gc_imbalance"])
    return {"format": RESULT, "rule": rule.rule_id, "rule_version": rule.version_id(), "rule_key": rule.rule_key(), "source": source,
            "decisions": len(decisions), "coverage": round(known / len(decisions), 4) if decisions else 0.0, "signals": signals,
            "columns": columns, "restrictions": {"learning": False, "generator": False, "hosted_ai": False}}  # fmt: skip

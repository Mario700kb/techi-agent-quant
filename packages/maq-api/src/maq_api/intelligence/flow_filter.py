"""One decided trade of Fusion judged by COMEX order flow: keep, veto or no opinion (``techi-flow-filter/1``).

LAB. Deterministic, local, after the decision, and imported by nothing: no live, prompt, Learning or research-worker module. It opens
no trade, turns no side and has no size; ``Judgement`` has no field for one. Whether the filter is useful has not been measured: that
is the question of ``comex_value``, whose rules (``keeps``) and one flow window an engine (``comex_replay.WINDOW``) are used unchanged.

What ``comex_replay`` does not have is the moment of one decision: a signal that has expired, flow that is stale or missing, and a
record of each case. Only ``veto`` would ever leave a trade out. ``no_opinion`` leaves the decision of Fusion as it is, and is never
counted as a flow that agreed.

The side of the flow is ``orderflow.side``, the one ``comex_value`` was written for: early in a session (fewer than 30 cells) it cannot
see an absorption or an exhaustion and goes by the net flow alone.

It judges a trade that is about to be taken, so real data need the grant ``automated_trading`` (``research.comex.GRANTS``), which is
closed: today every real datum is refused. A study of past decisions is ``comex_replay``, not this module.
"""

from __future__ import annotations

import bisect
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Final, Literal

from maq_api.features import orderflow as of
from maq_api.intelligence import comex_replay as cr
from maq_api.intelligence import comex_value as cv
from maq_api.intelligence.scorecard import SIDES
from maq_api.research import comex

SCHEMA: Final = "techi-flow-filter/1"
USE: Final = "automated_trading"
Verdict = Literal["keep", "veto", "no_opinion"]
#: every reason and the verdict it belongs to
REASONS: Final[dict[str, Verdict]] = {
    "flow_with": "keep", "flow_silent": "keep", "flow_against": "veto", "flow_not_with": "veto", "not_a_trade": "no_opinion",
    "signal_expired": "no_opinion", "flow_stale": "no_opinion", "flow_unavailable": "no_opinion",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Signal:
    """What Fusion decided. ``expires_at``: the end of its own validity, None when it names none."""

    run_id: str
    action: str
    decided_at: datetime
    expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Judgement:
    signal: Signal
    judged_at: datetime
    engine: str
    rule: str
    delay: timedelta
    source: str
    reason: str
    flow_side: int | None = None  # +1, 0, -1; None: not known
    flow_as_of: str | None = None

    @property
    def verdict(self) -> Verdict:
        return REASONS[self.reason]

    def record(self) -> dict[str, Any]:
        """The shadow record: what the filter would have said. It carries no price, no size and no figure of the flow."""
        return {
            "schema": SCHEMA, "protocol_sha256": cv.protocol_sha256(), "run_id": self.signal.run_id, "action": self.signal.action,
            "decided_at": self.signal.decided_at.isoformat(), "judged_at": self.judged_at.isoformat(),
            "expires_at": self.signal.expires_at.isoformat() if self.signal.expires_at else None, "engine": self.engine, "rule": self.rule,
            "window_cells": cr.WINDOW[self.engine], "delay_seconds": self.delay.total_seconds(), "source": self.source,
            "verdict": self.verdict, "reason": self.reason, "flow_side": self.flow_side, "flow_as_of": self.flow_as_of, "acts": False,
            "restrictions": {"learning": False, "generator": False, "hosted_ai": False, "engine_change": False},
        }  # fmt: skip


def judge(signal: Signal, minute_cells: Sequence[of.Cell], at: datetime, *, engine: str, source: str, rule: str = "veto",
          delay: timedelta = comex.ASSUMED_DELAY, authorization_ref: str | None = None) -> Judgement:  # fmt: skip
    """The verdict at ``at``, the moment the trade would be sent, from the one-minute cells known by then (in time order).

    A signal has expired after its own end, and in any case once it is older than the flow window: from then on every cell of the
    window is newer than the decision."""
    comex.require(USE, source=source)
    if rule not in cv.PROTOCOL["rules"] or engine not in cr.WINDOW:
        raise ValueError(f"unknown rule or engine: {rule!r}, {engine!r}")
    if any(t.utcoffset() is None for t in (at, signal.decided_at, signal.expires_at or at)):
        raise ValueError("a time without a zone")
    if delay < timedelta(0) or at < signal.decided_at:
        raise ValueError("a negative delay, or a judgement before the decision")
    if signal.action not in (*SIDES, "HOLD"):
        raise ValueError(f"unknown action {signal.action!r}")
    comex.check_window(at - cr._SESSION, at, source=source, authorization_ref=authorization_ref)

    def said(reason: str, side: int | None = None, as_of: str | None = None) -> Judgement:
        return Judgement(signal, at, engine, rule, delay, source, reason, side, as_of)

    if signal.action not in SIDES:
        return said("not_a_trade")
    limit = signal.decided_at + timedelta(minutes=cr.WINDOW[engine])
    if at >= (limit if signal.expires_at is None else min(limit, signal.expires_at)):
        return said("signal_expired")
    starts = [c.start for c in minute_cells]
    near = minute_cells[bisect.bisect_left(starts, at - cr._SESSION) : bisect.bisect_left(starts, at)]
    if any(c.minutes != 1 for c in near):
        raise ValueError("the window is counted in one-minute cells")
    seen = of.view(near, at, delay=delay, window=cr.WINDOW[engine])
    if seen["status"] != "ok":
        return said("flow_stale" if seen["status"] == "stale" else "flow_unavailable", None, seen.get("as_of"))
    flow, mine = of.side(seen), SIDES[signal.action]
    if cv.keeps(rule, mine, flow):
        return said("flow_with" if flow == mine else "flow_silent", flow, seen["as_of"])
    return said("flow_against" if flow == -mine else "flow_not_with", flow, seen["as_of"])


def _one_kind(judged: Iterable[Judgement]) -> list[Judgement]:
    rows = list(judged)
    if len({(j.engine, j.rule, j.delay, j.source) for j in rows}) > 1:
        raise ValueError("records of two engines, rules, delays or sources are not one sample")
    if len({j.signal.run_id for j in rows}) != len(rows):
        raise ValueError("a decision is judged twice")
    return rows


def sides(judged: Iterable[Judgement]) -> dict[str, int]:
    """The flow side of each decision for ``comex_value.with_flow``; one without an opinion is left out, never read as silent."""
    return {j.signal.run_id: j.flow_side for j in _one_kind(judged) if j.flow_side is not None}


def counts(judged: Iterable[Judgement]) -> dict[str, Any]:
    """How often each reason was given. It says nothing about whether a veto was right."""
    rows = _one_kind(judged)
    trades = [j for j in rows if j.reason != "not_a_trade"]
    return {"schema": SCHEMA, "judged": len(rows), "trades": len(trades), "reasons": dict(sorted(Counter(j.reason for j in rows).items())),
            "coverage": round(sum(j.flow_side is not None for j in trades) / len(trades), 4) if trades else None,
            "usefulness": "not measured"}  # fmt: skip

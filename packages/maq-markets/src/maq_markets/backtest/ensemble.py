"""The trend ensemble used in phase 2 (crypto plan): votes of the 12 pre-declared rules.

Each rule keeps its own virtual long/flat state (a Donchian rule's exit depends on whether *it*
is long, not on the book), updated once per closed daily candle. The ensemble's vote on day t is
how many of the 12 are long; the book is long while at least half are (``MAJORITY``).

The same function serves the backtest and the live service, so a live decision can always be
replayed on the same candles (phase 2 criterion: paper signals match the backtest engine).
The majority threshold is a natural midpoint, not a fitted value; the ensemble itself was not one
of the 12 declared variants, so its backtest is reported as information only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from maq_markets.backtest.engine import Bar
from maq_markets.backtest.rules import RULES, Rule

MAJORITY = 0.5


@dataclass(frozen=True)
class Votes:
    day_index: int
    long: tuple[str, ...]  # the rules that are long after this candle
    known: int  # rules with enough history to vote
    total: int

    @property
    def share(self) -> float:
        return len(self.long) / self.total if self.total else 0.0

    @property
    def wants_long(self) -> bool:
        return self.known == self.total and self.share >= MAJORITY


def replay(bars: Sequence[Bar], until: int, rules: Sequence[Rule] = RULES) -> Votes:
    """Each rule's state after candle ``until``, replayed from the start of ``bars``."""
    states = dict.fromkeys((r.name for r in rules), False)
    known: set[str] = set()
    for t in range(until + 1):
        for rule in rules:
            want = rule.desired(bars, t, states[rule.name])
            if want is not None:
                states[rule.name] = want
                known.add(rule.name)
    return Votes(until, tuple(sorted(n for n, s in states.items() if s)), len(known), len(rules))


class EnsembleRule:
    """The majority ensemble as a ``Rule`` for the backtest engine (sequential days only)."""

    name = "ensemble_majority"
    family = "ensemble"

    def __init__(self, rules: Sequence[Rule] = RULES) -> None:
        self.rules = tuple(rules)
        self.lookback = max(r.lookback for r in self.rules)
        self._states: dict[str, bool] = {}
        self._known: set[str] = set()
        self._last = -1

    def _reset(self) -> None:
        self._states = dict.fromkeys((r.name for r in self.rules), False)
        self._known = set()
        self._last = -1

    def desired(self, bars: Sequence[Bar], t: int, long_now: bool) -> bool | None:
        if t <= self._last or not self._states:
            self._reset()
            for earlier in range(t):  # warm up to t (the engine may start late)
                self._step(bars, earlier)
        self._step(bars, t)
        if len(self._known) < len(self.rules):
            return None
        return sum(self._states.values()) / len(self.rules) >= MAJORITY

    def _step(self, bars: Sequence[Bar], t: int) -> None:
        for rule in self.rules:
            want = rule.desired(bars, t, self._states[rule.name])
            if want is not None:
                self._states[rule.name] = want
                self._known.add(rule.name)
        self._last = t

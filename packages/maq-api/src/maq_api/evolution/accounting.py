"""SF2-07: conservative trial accounting of a Strategy Factory 2.0 search lineage (decision OD-SF2-02).

Pure, deterministic, standard library only. A :class:`Ledger` holds non-negative integer counters; updates return a
new ledger (append-only semantics: increments are never negative). A continuation lineage merges ledgers by SUMMING
them, never max/min, so splitting a search into several campaigns can never reduce a count.

Counter meanings (each counted by the caller once per event):

``generated``            candidates proposed by any operator (random, mutation, crossover, immigrant, AI, variant);
``invalid``              proposals refused by validation (discarded, never screened);
``duplicate``            valid proposals whose ``rule_fingerprint`` was already evaluated in the lineage (not re-run);
``screened``             DISTINCT fingerprints whose screening finished with status ``ok``;
``screen_errors``        DISTINCT fingerprints whose screening was attempted and ended with status ``error``;
``selection_evaluated``  finalist-candidate evaluations on the selection partition (a recorded look, see below);
``finalists``            members handed to formal evaluation (<= 10 per campaign);
``formally_evaluated``   hypotheses evaluated by the existing formal pipeline (screened finalists and anything else);
``formally_qualified``   formal evaluations that qualified (reported only);
``ai_generated``, ``mutations``, ``crossovers``, ``immigrants``  provenance of ``generated`` (reported only);
``parameter_variants``   AI or parameter variants evaluated formally WITHOUT a screening pass.

Selection burden (the number of hypotheses the search looked at, which the finalist's DSR must pay for):

    burden(ledger) = max(screened + screen_errors, selection_evaluated, finalists)
                     + max(parameter_variants, formally_evaluated - finalists, 0)
    selection_burden(ledgers) = sum of burden(ledger) over the ledgers

* every distinct evaluated fingerprint counts once, an errored screening too (the hypothesis was attempted);
* duplicates are never subtracted: deduplication only avoids re-running, it can never lower the count below the
  distinct fingerprints actually evaluated;
* ``selection_evaluated`` / ``finalists`` are re-evaluations of fingerprints already screened; they enter only as a
  floor, so inconsistent bookkeeping can never lower the count;
* formally evaluated hypotheses that never went through screening (AI or parameter variants) are added; when the two
  ways of counting them disagree the larger one is used;
* the burden is computed per ledger and summed: a lineage split into several campaigns is never cheaper than the
  same search recorded as one (sums of maxima >= maximum of sums).

An effective-trial estimate (correlation clustering, ``n / (1 + (n - 1) rho)``) is deliberately NOT used: it is
unverified for this search and could only lower the count. The raw count is conservative: it can make the finalist's
DSR stricter, never weaker.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from typing import Any, Final

LEDGER_FORMAT: Final = "techi-sf2-trial-ledger/1"

COUNTERS: Final[tuple[str, ...]] = (
    "generated",
    "invalid",
    "duplicate",
    "screened",
    "screen_errors",
    "selection_evaluated",
    "finalists",
    "formally_evaluated",
    "formally_qualified",
    "ai_generated",
    "mutations",
    "crossovers",
    "immigrants",
    "parameter_variants",
)


def _count(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    if value < 0:
        raise ValueError(f"{name} must not be negative")
    return value


@dataclass(frozen=True, slots=True)
class Ledger:
    """Immutable trial counters of one campaign (or of a merged lineage)."""

    generated: int = 0
    invalid: int = 0
    duplicate: int = 0
    screened: int = 0
    screen_errors: int = 0
    selection_evaluated: int = 0
    finalists: int = 0
    formally_evaluated: int = 0
    formally_qualified: int = 0
    ai_generated: int = 0
    mutations: int = 0
    crossovers: int = 0
    immigrants: int = 0
    parameter_variants: int = 0

    def __post_init__(self) -> None:
        for name in COUNTERS:
            _count(name, getattr(self, name))

    def add(self, **increments: int) -> Ledger:
        """A new ledger with the given non-negative increments (unknown counter -> ``ValueError``)."""
        unknown = sorted(set(increments) - set(COUNTERS))
        if unknown:
            raise ValueError(f"unknown counters: {unknown}")
        values = {
            name: getattr(self, name) + _count(name, increments.get(name, 0)) for name in COUNTERS
        }
        return Ledger(**values)

    def merge(self, other: Ledger) -> Ledger:
        """The lineage ledger: every counter summed (never max/min)."""
        return Ledger(**{name: getattr(self, name) + getattr(other, name) for name in COUNTERS})

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": LEDGER_FORMAT,
            "counters": {name: getattr(self, name) for name in COUNTERS},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Ledger:
        """Strict reader of :meth:`to_dict`: wrong format, unknown counters, non-int or negative values refuse;
        an absent counter is 0."""
        if not isinstance(data, Mapping) or data.get("format") != LEDGER_FORMAT:
            raise ValueError(f"not a {LEDGER_FORMAT} document")
        counters = data.get("counters")
        if not isinstance(counters, Mapping):
            raise ValueError("counters must be an object")
        unknown = sorted(set(counters) - set(COUNTERS))
        if unknown:
            raise ValueError(f"unknown counters: {unknown}")
        return cls(**{name: _count(name, counters.get(name, 0)) for name in COUNTERS})


assert (
    tuple(f.name for f in fields(Ledger)) == COUNTERS
)  # the dataclass and the public tuple never drift


def ledger_burden(ledger: Ledger) -> int:
    """The conservative number of hypotheses evaluated in ONE ledger (see the module docstring)."""
    screened = max(
        ledger.screened + ledger.screen_errors, ledger.selection_evaluated, ledger.finalists
    )
    unscreened_formal = max(
        ledger.parameter_variants, ledger.formally_evaluated - ledger.finalists, 0
    )
    return screened + unscreened_formal


def selection_burden(ledgers: Iterable[Ledger]) -> int:
    """Total evaluated hypotheses of a lineage: the per-ledger burdens summed (never deduplicated across ledgers,
    never an effective-N estimate)."""
    total = 0
    for ledger in ledgers:
        if not isinstance(ledger, Ledger):
            raise TypeError("selection_burden takes Ledger objects")
        total += ledger_burden(ledger)
    return total


def dsr_trial_count(existing_n_sel: int, burden: int) -> int:
    """N for the finalist's DSR (G4): the existing N_sel plus the raw selection burden. Never lower than either
    input and monotone in both; no effective-trial shortcut (unverified, and it could only lower N)."""
    return _count("existing_n_sel", existing_n_sel) + _count("burden", burden)

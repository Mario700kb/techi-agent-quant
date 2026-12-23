"""MCI (operator decision OD-DATA-3, 2026-12-14): the RESERVED confirmatory span ``E`` (2010-2017), ``techi-confirm-span/1``.

Why a separate register and not a new ``techi-span/1`` version: every runner result embeds the active span-register
sha256 and the frozen V protocol pins ``evaluation_register_sha256`` to the CURRENT register body; adding a span there
would make the frozen validation protocol unusable. The 2010-2017 window is already outside every registered span, so
``spans.classify`` returns ``U`` for it and every development, screening, generation, learning and validation job is
refused there (fail closed). This register adds the confirmatory MEANING on top of that refusal:

* ``E`` = [2010-01-01T00:00Z, 2017-12-01T00:00Z): prospective confirmatory data. Never exploratory: no factor study,
  no strategy search, no evolution, no dashboard chart, no learning evidence. Its market observations are read only
  (a) by automated INTEGRITY checks that report counts, gaps, duplicates, clock offsets and spread distributions (no
  price level, no return, no P&L), and (b) once, by a G4-C confirmatory evaluation of a pre-registered claim
  (``research.confirmatory``), after which the windows it read are burned for every later claim.
* Embargo [2017-12-01T00:00Z, 2018-01-01T00:00Z): neither E nor D. Its length is ``embargo_days`` of the longest
  feature look-back plus holding horizon of any registered protocol, never less than 31 days (operator minimum one
  month). The embargo stays ``U`` in ``techi-span/1`` (already non-executable).

A new provider covering E is still E (temporal exposure is provider-independent: ``touches_e``).

OD-DATA-4 (operator decision 2026-12-23): the one look of claim g4c-0001 (R013-EV, failed) consumed E. The register below
is the record that claim was sealed under and never changes. The release of E to development is a separate fact,
``released``, true only once ``spans.DEVELOPMENT_2010_ACTIVATED`` is: from then on E accepts no claim, for ever, and its
development use is decided by ``techi-span/1`` alone. The embargo stays closed in both states.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from . import spans

FORMAT: Final = "techi-confirm-span/1"
MIN_EMBARGO_DAYS: Final = 31  # operator minimum: one month


def _t(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


@dataclass(frozen=True)
class ConfirmSpan:
    id: str
    instrument: str
    start: datetime
    end: datetime
    status: Literal["reserved", "eligible", "burned"]
    decision: str

    def view(self) -> dict[str, Any]:
        return {"id": self.id, "instrument": self.instrument, "start": self.start.isoformat(),
                "end": self.end.isoformat(), "status": self.status, "decision": self.decision}  # fmt: skip


E_SPAN: Final = ConfirmSpan(
    "xauusd-confirmatory-e", "XAUUSD", _t("2010-01-01T00:00:00"), _t("2017-12-01T00:00:00"), "reserved",
    "OD-DATA-3 2026-12-14: reserved prospective confirmatory period; integrity checks only until a pre-registered "
    "G4-C claim is approved; one look per window",
)  # fmt: skip
EMBARGO: Final = (_t("2017-12-01T00:00:00"), _t("2018-01-01T00:00:00"))
#: the D span the embargo protects (its first bar)
D_START: Final = _t("2018-01-01T00:00:00")


def register() -> dict[str, Any]:
    body = {"format": FORMAT, "spans": [E_SPAN.view()],
            "embargo": {"start": EMBARGO[0].isoformat(), "end": EMBARGO[1].isoformat(),
                        "min_days": MIN_EMBARGO_DAYS},
            # the span register in force when E was reserved and claimed: a later span version never changes this record
            "span_register_sha256": spans.register_with_v_eligible()["sha256"]}  # fmt: skip
    return {**body, "sha256": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()}


REGISTER_SHA256: Final = register()["sha256"]


def released() -> bool:
    """OD-DATA-4 is active: E is development data (``techi-span/1``) and takes no confirmatory claim any more."""
    return spans.DEVELOPMENT_2010_ACTIVATED


def released_window(start: datetime | str, end: datetime | str, instrument: str = "XAUUSD") -> bool:
    """True when E no longer governs this window: E is released and the window lies inside it, off the embargo."""
    return released() and classify(start, end, instrument)["class"] == "E"


def embargo_days(lookback_sessions: int, holding_sessions: float = 0.0) -> int:
    """The embargo a protocol needs between E and D: its longest look-back plus holding horizon in calendar days
    (sessions x 7/5, rounded up, plus 3 days for holidays), never less than ``MIN_EMBARGO_DAYS``."""
    if lookback_sessions < 0 or holding_sessions < 0:
        raise ValueError("horizons are non-negative")
    need = math.ceil((lookback_sessions + holding_sessions) * 7 / 5) + 3
    return max(MIN_EMBARGO_DAYS, need)


def embargo_covers(lookback_sessions: int, holding_sessions: float = 0.0) -> bool:
    """True when the registered embargo is long enough for a protocol with these horizons."""
    return (EMBARGO[1] - EMBARGO[0]) >= timedelta(days=embargo_days(lookback_sessions, holding_sessions))


def _aware(value: datetime | str) -> datetime:
    return spans._aware(value)


def touches_e(start: datetime | str, end: datetime | str, instrument: str = "XAUUSD") -> bool:
    """Provider-independent: any data of ``instrument`` in ``[start, end)`` that overlaps E or its embargo."""
    lo, hi = _aware(start), _aware(end)
    if instrument != E_SPAN.instrument:
        return False
    return lo < EMBARGO[1] and E_SPAN.start < hi


def classify(start: datetime | str, end: datetime | str, instrument: str = "XAUUSD") -> dict[str, Any]:
    """``E`` (inside E only), ``E_EMBARGO`` (touches the embargo) or ``NOT_E``."""
    lo, hi = _aware(start), _aware(end)
    if hi <= lo:
        raise ValueError("the window must end after it starts")
    if not touches_e(lo, hi, instrument):
        return {"class": "NOT_E", "register_sha256": REGISTER_SHA256}
    if lo < EMBARGO[1] and EMBARGO[0] < hi:
        return {"class": "E_EMBARGO", "register_sha256": REGISTER_SHA256}
    inside = E_SPAN.start <= lo and hi <= E_SPAN.end
    return {"class": "E" if inside else "E_EMBARGO", "span": E_SPAN.id, "register_sha256": REGISTER_SHA256}


Purpose = Literal["integrity", "confirmatory", "development", "exploratory", "validation", "learning"]


class ConfirmatoryRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def assert_access(start: datetime | str, end: datetime | str, *, purpose: Purpose,
                  claim_id: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Fail closed. Integrity checks may read E (counts and distributions only); a confirmatory read needs the id of
    an APPROVED, not yet evaluated G4-C claim (checked by ``research.confirmatory``); everything else is refused."""
    found = classify(start, end)
    if found["class"] == "NOT_E":
        return found
    if found["class"] == "E_EMBARGO" and purpose != "integrity":
        raise ConfirmatoryRefused("embargo_refused", "the window touches the E/D embargo: never executable")
    if purpose == "integrity":
        return found
    if purpose == "confirmatory":
        if released():
            raise ConfirmatoryRefused("span_released", "E was consumed and released to development: no further claim")
        if not claim_id:
            raise ConfirmatoryRefused("claim_required", "a confirmatory read needs an approved G4-C claim")
        return {**found, "claim_id": claim_id}
    if purpose in ("development", "exploratory") and released_window(start, end) \
            and spans.classify(start, end)["span_class"] == "D":  # fmt: skip
        return {**found, "released": True}
    raise ConfirmatoryRefused(
        "confirmatory_span_refused", f"{purpose} work never reads the reserved confirmatory span E"
    )

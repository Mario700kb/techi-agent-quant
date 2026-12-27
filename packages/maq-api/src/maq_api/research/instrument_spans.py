"""Which period of an instrument research may read (``techi-instrument-span/1``): the five instruments besides gold.

Gold keeps ``research.spans`` (its register and sha256 are unchanged; every gold result embeds it). The new instruments follow
the SAME calendar, on purpose: markets move together, so a year looked at in one of them is no longer unseen in another. A
window takes the most restrictive class it touches, time outside every span is U (not executable), and an unregistered
instrument has no span at all.

* D: from the start of the broker's history to 2021-12-31, and 2024-01-01 to 2025-09-25T09:40;
* V: 2022-01-03 to 2024-01-01: closed (``reserved``) until the operator opens it for one named plan;
* C: 2025-09-25T09:45 to 2026-08-10: never development. The gold factory has used it, and gold moves with the others;
* H: from 2026-08-10: protected, for every instrument.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Final

from maq_api.research import instruments, spans
from maq_api.research.spans import Span, SpanRefused

FORMAT: Final = "techi-instrument-span/1"
_WHY: Final = "operator, 2026-12-27: LAB research on six instruments, one calendar for all of them"


def _of(symbol: str) -> tuple[Span, ...]:
    s, t = symbol.lower(), spans._t
    return (
        Span(f"{s}-lab-d-early", "D", symbol, t("2000-01-01T00:00:00"), t("2021-12-31T00:00:00"), "reserved", _WHY,
             "pretraining_possible"),
        Span(f"{s}-lab-v", "V", symbol, t("2022-01-03T00:00:00"), t("2024-01-01T00:00:00"), "reserved", _WHY,
             "pretraining_possible"),
        Span(f"{s}-lab-d-late", "D", symbol, t("2024-01-01T00:00:00"), t("2025-09-25T09:40:00"), "reserved", _WHY,
             "pretraining_possible"),
        Span(f"{s}-lab-c", "C", symbol, t("2025-09-25T09:45:00"), t("2026-08-10T00:00:00"), "burned", _WHY,
             "pretraining_possible"),
        Span(f"{s}-holdout", "H", symbol, t("2026-08-10T00:00:00"), None, "protected", _WHY, "post_cutoff"),
    )  # fmt: skip


SPANS: Final[tuple[Span, ...]] = tuple(
    s for symbol in instruments.SYMBOLS if symbol != instruments.GOLD for s in _of(symbol)
)
REGISTER_SHA256: Final = hashlib.sha256(
    json.dumps({"format": FORMAT, "spans": [s.view() for s in SPANS]}, sort_keys=True).encode()
).hexdigest()


def classify(start: datetime | str, end: datetime | str, instrument: str) -> dict[str, Any]:
    """``spans.classify`` with the instrument's own spans; gold is answered by the gold register itself."""
    symbol = instruments.symbol_of(instrument)
    if symbol == instruments.GOLD:
        return spans.classify(start, end)
    return spans.classify_in(SPANS, REGISTER_SHA256, start, end, symbol)


def assert_window(start: datetime | str, end: datetime | str, *, instrument: str) -> dict[str, Any]:
    """Development only, fail closed: the whole range that is read, warm-up included, lies in ONE development span."""
    symbol = instruments.symbol_of(instrument)
    found = classify(start, end, symbol)
    cls = found["span_class"]
    if cls == "H":
        raise SpanRefused("holdout_refused", f"{symbol}: the window touches the protected period")
    if cls == "V":
        raise SpanRefused("validation_span_refused", f"{symbol}: 2022-2023 is kept for one later check")
    if cls == "C":
        raise SpanRefused("exposed_span_refused", f"{symbol}: the window touches data already used elsewhere")
    if cls != "D":
        raise SpanRefused("unclassified_refused", f"{symbol}: the window touches unclassified time")
    return found

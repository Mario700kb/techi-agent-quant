"""OD-18 (operator decision 2026-12-02, option A): the dataset visibility register ``techi-span/1``.

ONE reviewed constant (like ``factory.promotion_decisions.DECISIONS``): never a second switch in env, web or the DB. A
change is a new register version in a reviewed commit. Every research datum belongs to a span class:

* ``D`` authorized development data: the only class the AI strategy generator may see (and only learning-eligible,
  reproduced evidence of it);
* ``V`` independent validation data: evaluated once by the validator; its results never reach generation,
  optimization or selection. NONE is registered: the 2018-2023 data (A6) are not available yet, so validation is
  blocked, never substituted;
* ``H`` the protected hold-out (from 2026-08-10T00:00Z, the most conservative of the three recorded boundaries,
  audit X-1): never read here, never in any payload;
* ``C`` previously exposed (contaminated) data: the factory out-of-sample window was reused by four campaigns and the
  R6.3 July runs, so it is veto-only confirmation data, never validation and never generator-visible.

Data outside every registered span are ``U`` (unclassified) and treated as not visible (fail closed). A window takes
the MOST restrictive class it touches.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

SpanClass = Literal["D", "V", "H", "C", "U"]
FORMAT: Final = "techi-span/1"
#: restrictiveness: a window touching several classes takes the highest
RANK: Final = {"D": 0, "U": 1, "C": 2, "V": 3, "H": 4}
LABELS: Final = {"D": "authorized development", "V": "independent validation", "H": "protected hold-out",
                 "C": "previously exposed (contaminated)", "U": "unclassified (not visible)"}  # fmt: skip


@dataclass(frozen=True)
class Span:
    id: str
    span_class: SpanClass
    instrument: str
    start: datetime
    end: datetime | None  # None: open-ended
    status: Literal["in_use", "burned", "unseen", "protected"]
    source: str
    llm_exposure: Literal["pretraining_possible", "post_cutoff"]

    def view(self) -> dict[str, Any]:
        out = asdict(self)
        out["start"] = self.start.isoformat()
        out["end"] = None if self.end is None else self.end.isoformat()
        out["label"] = LABELS[self.span_class]
        return out


def _t(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


#: OD-18 A. Factory IS = D; factory OOS = C (burned); hold-out = H; no V span until A6 data are authorized.
SPANS: Final[tuple[Span, ...]] = (
    Span("xauusd-factory-is", "D", "XAUUSD", _t("2024-01-01T00:00:00"), _t("2025-09-25T09:40:00"), "in_use",
         "OD-18 A 2026-12-02: factory in-sample, generator-visible since campaign 2", "pretraining_possible"),
    Span("xauusd-factory-oos", "C", "XAUUSD", _t("2025-09-25T09:45:00"), _t("2026-08-10T00:00:00"), "burned",
         "OD-18 A 2026-12-02: reused by four campaigns and the R6.3 July runs: veto only", "pretraining_possible"),
    Span("xauusd-holdout", "H", "XAUUSD", _t("2026-08-10T00:00:00"), None, "protected",
         "OD-06 A / audit X-1: the most conservative recorded boundary", "post_cutoff"),
)  # fmt: skip


def register() -> dict[str, Any]:
    body = {"format": FORMAT, "spans": [s.view() for s in SPANS],
            "validation_spans": [s.id for s in SPANS if s.span_class == "V"]}  # fmt: skip
    return {**body, "sha256": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()}


REGISTER_SHA256: Final = register()["sha256"]


def _aware(value: datetime | str) -> datetime:
    parsed = (
        datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
    )
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def classify(
    start: datetime | str, end: datetime | str, instrument: str = "XAUUSD"
) -> dict[str, Any]:
    """The class of the window ``[start, end)``: the most restrictive class it touches; uncovered parts are ``U``."""
    lo, hi = _aware(start), _aware(end)
    if hi <= lo:
        raise ValueError("the window must end after it starts")
    touched: list[Span] = []
    covered: list[tuple[datetime, datetime]] = []
    for span in SPANS:
        if span.instrument != instrument:
            continue
        s_end = span.end or datetime.max.replace(tzinfo=UTC)
        if span.start < hi and lo < s_end:
            touched.append(span)
            covered.append((max(lo, span.start), min(hi, s_end)))
    covered.sort()
    gap, cursor = False, lo
    for a, b in covered:
        if a > cursor:
            gap = True
        cursor = max(cursor, b)
    gap = gap or cursor < hi or not covered
    classes = [s.span_class for s in touched] + (["U"] if gap else [])
    worst: SpanClass = max(classes, key=lambda c: RANK[c])
    return {"span_class": worst, "label": LABELS[worst], "spans": [s.id for s in touched], "unclassified_part": gap,
            "generator_visible_window": worst == "D", "register_sha256": REGISTER_SHA256}  # fmt: skip


class SpanRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def assert_job_window(
    start: datetime | str, end: datetime | str, *, purpose: str = "development"
) -> dict[str, Any]:
    """Worker boundary: a development job never touches V or H; a validation job needs a window inside V only."""
    found = classify(start, end)
    cls = found["span_class"]
    if cls == "H":
        raise SpanRefused("holdout_refused", "the window touches the protected hold-out")
    if purpose == "validation":
        if cls != "V":
            raise SpanRefused(
                "validation_data_unavailable",
                "no registered validation span covers this window (A6)",
            )
    elif cls == "V":
        raise SpanRefused(
            "validation_span_refused", "development work never touches validation data"
        )
    return found


def class_at(at: datetime | str, instrument: str = "XAUUSD") -> SpanClass:
    """The class of one instant (a span's end is inclusive here: a date written at a boundary belongs to the span it
    closes, e.g. the in-sample end 2025-09-25T09:40 is development data)."""
    when = _aware(at)
    found: list[SpanClass] = [s.span_class for s in SPANS if s.instrument == instrument and s.start <= when
                              and (s.end is None or when <= s.end)]  # fmt: skip
    if not found:
        return "U"
    return max(found, key=lambda c: RANK[c])

"""OD-18 (operator decision 2026-12-02, option A): the dataset visibility register ``techi-span/1``.

ONE reviewed constant (like ``factory.promotion_decisions.DECISIONS``): never a second switch in env, web or the DB. A
change is a new register version in a reviewed commit. Every research datum belongs to a span class:

* ``D`` authorized development data: the only class the AI strategy generator may see (and only learning-eligible,
  reproduced evidence of it);
* ``V`` independent validation data: evaluated once by the validator; its results never reach generation,
  optimization or selection. The 2022-2023 HistData window is registered as a RESERVED candidate (operator decision
  2026-12-03): protected from every development read now, but NOT validation-eligible until its exposure, integrity
  and statistical-power checks pass (a reviewed register version then sets its status to ``eligible``);
* ``H`` the protected hold-out (from 2026-08-10T00:00Z, the most conservative of the three recorded boundaries,
  audit X-1): never read here, never in any payload;
* ``C`` previously exposed (contaminated) data: the factory out-of-sample window was reused by four campaigns and the
  R6.3 July runs, so it is veto-only confirmation data, never validation and never generator-visible.

Data outside every registered span are ``U`` (unclassified): not visible and NOT EXECUTABLE (fail closed; this
includes the 2021-12-31 -> 2022-01-03 embargo between the HistData D and V windows). A window takes the MOST
restrictive class it touches. A ``reserved`` D span is executable for development jobs but not generator-visible
until a reviewed register version releases it (the two D sources, factory 2024-2025 and HistData 2018-2021, are
separate spans and never pooled).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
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
    status: Literal["in_use", "burned", "unseen", "protected", "reserved", "eligible"]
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


#: OD-18 A. Factory IS = D; factory OOS = C (burned); hold-out = H. A6 (operator decision 2026-12-03): HistData
#: 2018-2021 = D (reserved, development robustness), embargo 2021-12-31 -> 2022-01-03 = U (not executable),
#: 2022-2023 = candidate V (reserved: protected, not validation-eligible). Boundaries in UTC after the
#: ``techi-histdata-clock/1`` normalization.
#:
#: H1-D1 option A (operator direction 2026-12-08; stage 1: recorded HERE, in this comment, and in
#: docs/phase-3/A6_HISTORICAL_DATA.md section 11; the span stays ``reserved``). The register body, and so
#: ``REGISTER_SHA256`` bc61da42..., is deliberately UNCHANGED: the research runner embeds the register sha of its
#: dataset and read-range span checks in every result (``research_engine/runner.py``) and the validator re-hashes
#: the result, so a register-text change would make every recorded evidence record reproduce as a mismatch. A
#: future register change needs a reproduction plan first. The proposed validation span is exactly
#: [2022-01-03T00:00Z, 2024-01-01T00:00Z) for EVERY source (HistData, IC Markets MT5 exports): never development,
#: AI generation, optimization or learning. Excluded intervals:
#:   * 2021-12-01 .. 2021-12-31T00:00Z stays development (``xauusd-histdata-d``; already read for data admission);
#:   * [2021-12-31T00:00Z, 2022-01-03T00:00Z) embargo: U, not executable for any purpose (the IC Markets Sunday
#:     2022-01-02 23:00Z open falls inside it, so a V file starts at 2022-01-03T00:00Z, never earlier);
#:   * [2023-02-01T00:00Z, 2023-08-02T00:00Z) coverage exclusion ``techi-coverage/1`` (``VALIDATION_EXCLUSIONS``),
#:     source-agnostic: no validation window may touch it;
#:   * weekend breaks, the daily break and documented holiday closures are market gaps inside V, never filled; an
#:     undocumented closure fails closed (``gap_open_position``) until a reviewed 2022-2023 closure calendar exists.
#: Discontinuity handling: two exports, V1 [2022-01-03T00:00Z, 2023-02-01T00:00Z) and V2 [2023-08-02T00:00Z,
#: 2024-01-01T00:00Z) (last trading bar ends 2023-12-29T22:00Z), each its own dataset and its own validation window;
#: a window never crosses the exclusion and never mixes V with an adjacent span (``validation_window_mixed``); no
#: position or indicator state is carried across the exclusion; how the two results are combined is fixed in the
#: pre-registered protocol before any V read (operator decision, docs/phase-3/A6_HISTORICAL_DATA.md section 11).
SPANS: Final[tuple[Span, ...]] = (
    Span("xauusd-histdata-d", "D", "XAUUSD", _t("2018-01-01T00:00:00"), _t("2021-12-31T00:00:00"), "reserved",
         "A6 operator decision 2026-12-03: HistData development robustness (clock techi-histdata-clock/1); "
         "separate source from xauusd-factory-is, never pooled; not generator-visible while reserved",
         "pretraining_possible"),
    Span("xauusd-histdata-v-candidate", "V", "XAUUSD", _t("2022-01-03T00:00:00"), _t("2024-01-01T00:00:00"),
         "reserved", "A6 operator decision 2026-12-03: candidate independent validation, protected now; final "
         "eligibility needs the exposure, integrity and power checks; 2023-02..07 excluded by techi-coverage/1",
         "pretraining_possible"),
    Span("xauusd-factory-is", "D", "XAUUSD", _t("2024-01-01T00:00:00"), _t("2025-09-25T09:40:00"), "in_use",
         "OD-18 A 2026-12-02: factory in-sample, generator-visible since campaign 2", "pretraining_possible"),
    Span("xauusd-factory-oos", "C", "XAUUSD", _t("2025-09-25T09:45:00"), _t("2026-08-10T00:00:00"), "burned",
         "OD-18 A 2026-12-02: reused by four campaigns and the R6.3 July runs: veto only", "pretraining_possible"),
    Span("xauusd-holdout", "H", "XAUUSD", _t("2026-08-10T00:00:00"), None, "protected",
         "OD-06 A / audit X-1: the most conservative recorded boundary", "post_cutoff"),
)  # fmt: skip


#: Pre-registered objective coverage rule (operator decision 2026-12-03), applied identically to every HistData
#: partition: a source month whose intraday outages (gaps >= 30 min, the CME daily break excluded) total MORE than
#: 24.0 h is excluded from every eligible validation window. 2023-02..07 (51.5-158.6 h) fail it; 2020-11 (24.0 h,
#: one 19 h outage on 2020-11-30) is at the threshold and passes, recorded as borderline. Measured by
#: ``acquisition.ticks.assess`` (A6 section 10).
COVERAGE_RULE: Final = {"id": "techi-coverage/1", "outage_min_minutes": 30, "daily_break_excluded": True,
                        "max_monthly_outage_hours": 24.0, "excluded_when": "outage_hours > max_monthly_outage_hours",
                        "borderline": ["2020-11"]}  # fmt: skip
#: Windows that no validation job may touch (coverage rule failures). Whole UTC days, widened outward from the
#: source-local month boundaries (2023-02-01 05:00Z .. 2023-08-01 04:00Z).
VALIDATION_EXCLUSIONS: Final = (
    (_t("2023-02-01T00:00:00"), _t("2023-08-02T00:00:00"), "techi-coverage/1: 2023-02..07 incomplete"),
)


def register() -> dict[str, Any]:
    body = {"format": FORMAT, "spans": [s.view() for s in SPANS],
            "validation_spans": [s.id for s in SPANS if s.span_class == "V" and s.status != "reserved"],
            "reserved_spans": [s.id for s in SPANS if s.status == "reserved"],
            "coverage_rule": COVERAGE_RULE,
            "validation_exclusions": [{"start": a.isoformat(), "end": b.isoformat(), "reason": r}
                                      for a, b, r in VALIDATION_EXCLUSIONS]}  # fmt: skip
    return {**body, "sha256": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()}


REGISTER_SHA256: Final = register()["sha256"]
ADJACENT_GRACE: Final = timedelta(minutes=5)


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
        # two registered spans closer than one M5 bar are adjacent: a span's end bar belongs to the span it closes
        # (the factory IS ends 09:40, the OOS starts 09:45); any other uncovered stretch is unclassified
        if a > cursor and (cursor == lo or a - cursor > ADJACENT_GRACE):
            gap = True
        cursor = max(cursor, b)
    gap = gap or cursor < hi or not covered
    classes = [s.span_class for s in touched] + (["U"] if gap else [])
    worst: SpanClass = max(classes, key=lambda c: RANK[c])
    visible = worst == "D" and not any(s.status == "reserved" for s in touched)
    return {"span_class": worst, "label": LABELS[worst], "spans": [s.id for s in touched], "unclassified_part": gap,
            "generator_visible_window": visible, "register_sha256": REGISTER_SHA256}  # fmt: skip


class SpanRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def assert_job_window(
    start: datetime | str, end: datetime | str, *, purpose: str = "development"
) -> dict[str, Any]:
    """Worker boundary, fail closed: nothing runs on unclassified data; a development job never touches V or H; a
    validation job needs a window inside an ELIGIBLE V span that touches no coverage exclusion. Callers pass the
    whole range they read, warm-up included."""
    found = classify(start, end)
    cls = found["span_class"]
    if cls == "H":
        raise SpanRefused("holdout_refused", "the window touches the protected hold-out")
    if found["unclassified_part"] and cls != "V":
        raise SpanRefused("unclassified_refused", "the window touches unclassified (U) data: not executable")
    if purpose == "validation":
        if cls != "V" or found["unclassified_part"]:
            raise SpanRefused(
                "validation_data_unavailable",
                "no registered validation span covers this window (A6)",
            )
        lo, hi = _aware(start), _aware(end)
        touched = [s for s in SPANS if s.id in found["spans"]]
        if any(s.status == "reserved" for s in touched):
            raise SpanRefused("validation_not_eligible", "the validation span is reserved, not yet eligible")
        # H1-D1 G1: an adjacent D/C span (e.g. the factory IS right after V) never mixes in
        if any(s.span_class != "V" for s in touched):
            raise SpanRefused(
                "validation_window_mixed", "a validation window lies inside V spans only"
            )
        if any(a < hi and lo < b for a, b, _ in VALIDATION_EXCLUSIONS):
            raise SpanRefused("validation_window_excluded", "the window touches a coverage-rule exclusion")
    elif cls == "V":
        raise SpanRefused(
            "validation_span_refused", "development work never touches validation data"
        )
    return found


def validation_spans_touched(
    start: datetime | str, end: datetime | str, instrument: str = "XAUUSD"
) -> list[str]:
    """H1-D1 G2: the ids of the V spans (reserved or eligible) that the window ``[start, end)`` touches."""
    found = classify(start, end, instrument)
    return [s.id for s in SPANS if s.id in found["spans"] and s.span_class == "V"]


def generator_visible_at(at: datetime | str, instrument: str = "XAUUSD") -> bool:
    """True only inside a released (not reserved) D span."""
    when = _aware(at)
    hits = [s for s in SPANS if s.instrument == instrument and s.start <= when and (s.end is None or when <= s.end)]
    return bool(hits) and all(s.span_class == "D" and s.status != "reserved" for s in hits)


def class_at(at: datetime | str, instrument: str = "XAUUSD") -> SpanClass:
    """The class of one instant (a span's end is inclusive here: a date written at a boundary belongs to the span it
    closes, e.g. the in-sample end 2025-09-25T09:40 is development data)."""
    when = _aware(at)
    found: list[SpanClass] = [s.span_class for s in SPANS if s.instrument == instrument and s.start <= when
                              and (s.end is None or when <= s.end)]  # fmt: skip
    if not found:
        return "U"
    return max(found, key=lambda c: RANK[c])

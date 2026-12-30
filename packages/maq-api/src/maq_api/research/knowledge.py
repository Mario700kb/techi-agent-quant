"""The knowledge register: every study, closed line of research, decision about one and known defect of research code, in one
reviewed file (``knowledge_register.json``, plan ``docs/phase-3/AI_CONTROL_CENTER.md`` section 5).

Pure and read only: no database, no network, no figure of its own. It says what a document of the repository says, with an exact
quote and a sha256 of the place it was read from; ``tests/test_knowledge_documents.py`` compares both with the documents, so a
changed source needs a new review. PAPER figures are never here: ``live_tool`` names the tool that reads them.

It is for the operator and his general chat. A generator, or a session that writes strategies, never reads it: it holds verdicts.

The file is read at the first call, never at import: a broken register raises ``KnowledgeError`` in these functions and stops nothing else.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, Final, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

FORMAT: Final = "techi-knowledge-register/1"
FILE: Final = Path(__file__).with_name("knowledge_register.json")
MAX_LIMIT: Final = 100
MAX_BYTES: Final = 40_000  # of several records in one answer; the rest is named, never cut off in silence
MAX_READ: Final = 12

Family = Literal["scalping", "intraday", "fusion", "strategy_factory", "learning", "comex", "multi_asset", "volatility",
                 "edge_discovery", "decision_intelligence", "crypto", "data", "platform"]  # fmt: skip
Class = Literal["registered_trial", "mechanism_study", "variant", "negative_control", "untested_hypothesis", "invalid_experiment",
                "synthetic", "historical_replay", "paper_result", "prospective_measurement", "technical_test", "specification",
                "decision", "known_defect"]  # fmt: skip
Status = Literal["GO", "NO_GO", "REJECTED", "FAIL", "INCONCLUSIVE", "UNTESTED", "NOT_MEASURED", "INVALID", "DIAGNOSIS",
                 "MEASURING", "MIXED", "NOT_APPLICABLE"]  # fmt: skip
#: why a question ended as it did (OD-64), beside the recorded status and never instead of it. ``no_edge_before_costs``: no advantage over zero or chance was
#: shown before costs; ``after_costs``: something was there and the costs are larger; ``overfitting``: passed development, failed on other data;
#: ``no_power``: too little data to answer; ``blocked``: data or licence; ``void``: a fault of the method; ``not_stated``: the source does not say,
#: or the record gives its status only
Reason = Literal["no_edge_before_costs", "after_costs", "overfitting", "no_power", "blocked", "not_measured", "void", "not_stated", "go"]  # fmt: skip
#: what an entry idea is made of; closed, so that two studies of one idea are found under one word
Term = Literal["agent_votes", "breakout", "calendar", "candle", "carry", "cross_market", "ema_cross", "exhaustion", "failed_breakout",
               "limit_entry", "mean_reversion", "momentum", "news", "opening_range", "order_flow", "oscillator", "pullback", "retest",
               "session_time", "stop_distance", "trend_following", "volatility_compression", "volatility_expansion",
               "volatility_level"]  # fmt: skip
Timeframe = Literal["M1", "M5", "M15", "H1", "H4", "D1"]
SYMBOLS: Final = ("XAUUSD", "EURUSD", "USDJPY", "US500", "DE40", "XTIUSD", "BTCUSDT", "ETHUSDT")
_SYMBOL: Final = "|".join(SYMBOLS)

FAMILIES: Final[tuple[str, ...]] = get_args(Family)
CLASSES: Final[tuple[str, ...]] = get_args(Class)
STATUSES: Final[tuple[str, ...]] = get_args(Status)
REASONS: Final[tuple[str, ...]] = get_args(Reason)
TERMS: Final[tuple[str, ...]] = get_args(Term)
TIMEFRAMES: Final[tuple[str, ...]] = get_args(Timeframe)

#: the triggers of the mechanism classifier (``factory.mechanisms``, version 4) in the words of the register
TRIGGER_TERMS: Final = MappingProxyType({
    "breakout_level": ("breakout",), "session_range_break": ("breakout", "opening_range", "session_time"),
    "band_break": ("breakout", "volatility_expansion"), "band_fade": ("mean_reversion",), "failed_break": ("failed_breakout",),
    "extreme_fade": ("mean_reversion", "exhaustion"), "average_fade": ("mean_reversion",), "pullback_touch": ("pullback",),
    "ma_cross": ("ema_cross", "trend_following"), "di_cross": ("trend_following",), "oscillator": ("oscillator", "mean_reversion"),
    "range_retest": ("retest",), "range_expansion_bar": ("volatility_expansion", "momentum"),
    "regime_change": ("volatility_level", "trend_following"), "strength_cross": ("momentum", "trend_following"),
    "volatility_cross": ("volatility_expansion", "volatility_compression"),
    "candle_structure": ("candle",), "oscillator_state": ("oscillator",),
})  # fmt: skip

#: a record whose question was measured, against one that was only written down
TESTED: Final[frozenset[str]] = frozenset(
    {"GO", "NO_GO", "REJECTED", "FAIL", "INCONCLUSIVE", "DIAGNOSIS", "MIXED"}
)
#: the reasons a status may have; a status that is no verdict on an idea has none
_REASONS: Final = {"GO": {"go"}, "INVALID": {"void"}, "MIXED": {"not_stated"}, "INCONCLUSIVE": {"no_power", "not_measured", "not_stated"},
                   **{s: {"no_edge_before_costs", "after_costs", "overfitting", "not_stated"} for s in ("NO_GO", "REJECTED", "FAIL")},
                   **{s: {"blocked", "not_measured"} for s in ("UNTESTED", "NOT_MEASURED")}}  # fmt: skip
#: classes that say nothing about an entry idea
_NOT_AN_IDEA: Final = frozenset(
    {"technical_test", "specification", "known_defect", "synthetic", "paper_result"}
)

Text = Annotated[str, StringConstraints(min_length=3, max_length=700, strip_whitespace=True)]
Id = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:[.-][a-z0-9]+)*$", max_length=60)]


class KnowledgeError(RuntimeError):
    """The register cannot be read or breaks one of its own rules."""


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class Figure(_Closed):
    """One figure in R, in a share or in ATR. Never a price and never an amount of money."""

    name: Text
    value: Annotated[
        str, StringConstraints(pattern=r"^[+-]?\d[\d.]*(?: to [+-]?\d[\d.]*)?$", max_length=30)
    ]
    unit: Literal["R", "%", "ATR", "ratio"]


class Source(_Closed):
    """Where a record was read. ``hash_of``: the whole section, or only the paragraph in a document that changes every week."""

    path: Annotated[str, StringConstraints(pattern=r"^(?:docs/|CLAUDE\.md$)[^\s]*", max_length=160)]
    #: Markdown: the heading without its marks, None for the part above the first ``##``. JSON: the dotted path of the value
    section: Annotated[str, StringConstraints(max_length=200)] | None
    quote: Annotated[str, StringConstraints(min_length=12, max_length=400)]
    hash_of: Literal["section", "paragraph"] = "section"
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Record(_Closed):
    id: Id
    title: Text
    family: Family
    cls: Class = Field(alias="class")
    status: Status
    status_text: Text
    reason_class: Reason | None = None
    date: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    version: Text | None = None
    commit: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{7,40}$")] | None = None
    period: Text | None = None
    sample: Text | None = None
    figures: tuple[Figure, ...] = Field(default=(), max_length=6)
    limits: tuple[Text, ...] = Field(default=(), max_length=6)
    does_not_say: tuple[Text, ...] = Field(default=(), max_length=6)
    #: one symbol, or several written "XAUUSD, US500"
    instrument: (
        Annotated[str, StringConstraints(pattern=rf"^(?:{_SYMBOL})(?:, (?:{_SYMBOL}))*$")] | None
    ) = None
    timeframes: tuple[Timeframe, ...] = ()
    mechanism_terms: tuple[Term, ...] = ()
    sources: tuple[Source, ...] = Field(min_length=1, max_length=4)
    related: tuple[Id, ...] = ()
    supersedes: tuple[Id, ...] = ()
    live_tool: Annotated[str, StringConstraints(pattern=r"^[a-z_]+$")] | None = None
    visibility: Literal["full", "status_only"] = "full"

    @model_validator(mode="after")
    def _rules(self) -> Self:
        figures = bool(self.figures or self.sample)
        wanted = set() if self.cls in _NOT_AN_IDEA else _REASONS.get(self.status, set())
        if (self.reason_class not in wanted) if wanted else (self.reason_class is not None):
            raise ValueError(f"{self.id}: {self.status} cannot have the reason {self.reason_class}; {', '.join(sorted(wanted)) or 'none'}")
        if self.visibility == "status_only" and self.reason_class in ("no_edge_before_costs", "after_costs", "overfitting"):
            raise ValueError(f"{self.id}: a record that gives its status only does not say how it failed")
        if self.status in ("UNTESTED", "NOT_MEASURED") and figures:
            raise ValueError(f"{self.id}: {self.status} carries no figure and no sample")
        if self.status in ("INCONCLUSIVE", "INVALID") and not self.limits:
            raise ValueError(f"{self.id}: {self.status} needs its reason in limits")
        if self.live_tool and figures:
            raise ValueError(
                f"{self.id}: the figures come from {self.live_tool}, never from the register"
            )
        if self.family == "comex" and self.visibility != "status_only":
            raise ValueError(f"{self.id}: a COMEX record gives its status only")
        if self.visibility == "status_only":
            words = (
                self.id,
                self.title,
                self.status_text,
                *self.limits,
                *self.does_not_say,
                *(s.quote for s in self.sources),
            )
            if (
                figures
                or self.period
                or self.version
                or self.commit
                or any(re.search(r"\d", w) for w in words)
            ):
                raise ValueError(
                    f"{self.id}: a record that gives its status only holds no figure, sample, period or digit"
                )
        return self


class _Register(_Closed):
    format: Literal["techi-knowledge-register/1"]
    reviewed: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    records: tuple[Record, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _links(self) -> Self:
        ids = Counter(r.id for r in self.records)
        if twice := [i for i, n in ids.items() if n > 1]:
            raise ValueError(f"used twice: {', '.join(twice)}")
        for r in self.records:
            if lost := [i for i in (*r.related, *r.supersedes) if i not in ids or i == r.id]:
                raise ValueError(f"{r.id} names {', '.join(lost)}")
        return self


@lru_cache(maxsize=1)
def _read(path: Path) -> tuple[Record, ...]:
    try:
        return _Register.model_validate_json(path.read_bytes()).records
    except (OSError, ValueError) as error:  # pydantic's ValidationError is a ValueError
        raise KnowledgeError(f"knowledge register unreadable: {str(error)[:400]}") from error


def load() -> tuple[Record, ...]:
    """Every record, checked once and kept."""
    return _read(FILE)


# ------------------------------------------------------------------ words
#: one word for several, in Albanian and English (after ``_fold``)
_SYNONYMS: Final[tuple[tuple[str, ...], ...]] = (
    ("breakout", "carje", "thyerje"), ("pullback", "terheqje"), ("reversion", "kthim"), ("gold", "xauusd", "ari", "arit", "xau"),
    ("silver", "argjend", "argjendi", "xagusd"), ("dollar", "dollari", "usd"), ("volatility", "volatilitet", "paqendrueshmeri"),
    ("replay", "perseritje", "riluajtje"), ("cost", "kosto", "kostot", "costs"), ("news", "lajme", "lajmet"),
    ("decision", "vendim", "vendimi"), ("defect", "defekt", "defekti", "bug", "gabim"), ("study", "studim", "studimi"),
    ("order", "urdher"), ("flow", "fluks", "rrjedhe"), ("protocol", "protokoll", "protokolli"), ("agent", "agjent", "agjentet"),
    ("session", "seance", "seanca"), ("market", "treg", "tregu", "tregje"), ("hypothesis", "hipoteze", "hipoteza"),
    ("scorecard", "vleresim"), ("strategy", "strategji", "strategjia"), ("data", "dhena"), ("opening", "hapje", "hapja"),
    ("oil", "nafte", "nafta", "xtiusd"), ("factory", "fabrika", "fabrike"),
)  # fmt: skip
_SAME: Final = {word: group for group in _SYNONYMS for word in group}
_STOP: Final = frozenset({
    "a", "an", "and", "are", "why", "when", "has", "have", "pse", "kur", "at", "did", "do", "does", "for", "how", "in", "is", "it", "of", "on", "or", "our", "the", "to", "was",
    "were", "what", "which", "with", "ka", "dhe", "e", "i", "ne", "nga", "per", "te", "u", "eshte", "cfare", "cili", "cila", "si", "me", "nje",
})  # fmt: skip
#: the studies call the same answer NO-GO, REJECTED or FAIL: one of these words in a text finds all three, the filter only its own
_CLOSED: Final = frozenset({"NO_GO", "REJECTED", "FAIL"})
#: a status asked for in words: matched with the status itself, so that GO never finds a NO-GO
_STATUS_PHRASES: Final[tuple[tuple[str, frozenset[str]], ...]] = (
    ("no go", _CLOSED), ("not measured", frozenset({"NOT_MEASURED"})), ("not applicable", frozenset({"NOT_APPLICABLE"})),
    ("i pamatur", frozenset({"NOT_MEASURED"})), ("e pamatur", frozenset({"NOT_MEASURED"})),
    ("te pamatura", frozenset({"NOT_MEASURED"})), ("refuzuar", _CLOSED), ("rejected", _CLOSED),
    ("inconclusive", frozenset({"INCONCLUSIVE"})), ("untested", frozenset({"UNTESTED"})), ("patestuar", frozenset({"UNTESTED"})),
    ("diagnosis", frozenset({"DIAGNOSIS"})), ("diagnoze", frozenset({"DIAGNOSIS"})), ("measuring", frozenset({"MEASURING"})),
    ("invalid", frozenset({"INVALID"})), ("mixed", frozenset({"MIXED"})), ("fail", _CLOSED), ("go", frozenset({"GO"})),
)  # fmt: skip


def _fold(text: str) -> str:
    """Lower case, no accents, everything that is no letter or digit a space."""
    plain = unicodedata.normalize("NFKD", text.lower())
    return " ".join(
        re.sub(
            r"[^a-z0-9]+", " ", "".join(c for c in plain if not unicodedata.combining(c))
        ).split()
    )


def _words(record: Record) -> frozenset[str]:
    parts = [record.id, record.title, record.status_text, record.family, record.cls, record.version or "", record.instrument or "",
             *record.timeframes, *record.mechanism_terms]  # fmt: skip
    if record.visibility == "full":
        parts += [*record.limits, *record.does_not_say, record.period or ""]
    return frozenset(_fold(" ".join(parts)).split())


def _hit(token: str, words: Iterable[str]) -> bool:
    """A whole word, or the beginning of one from four letters on (``reject`` finds ``rejected``, ``p01`` only ``p01``)."""
    options = _SAME.get(token, (token,))
    return any(
        w == o or (len(o) >= 4 and not o.isdigit() and w.startswith(o))
        for w in words
        for o in options
    )


def _one_of(
    name: str, value: str | None, allowed: tuple[str, ...], change: Callable[[str], str] = str
) -> str | None:
    if value is None or not value.strip():
        return None
    found = change(value.strip())
    if found not in allowed:
        raise ValueError(f"unknown {name} {value[:40]!r}; one of: {', '.join(allowed)}")
    return found


Asked = str | Sequence[str] | None


def _some_of(name: str, values: Asked, allowed: tuple[str, ...], change: Callable[[str], str]) -> frozenset[str]:
    """One value or several of a filter; empty = the filter is not used."""
    asked = (values,) if values is None or isinstance(values, str) else values
    return frozenset(v for v in (_one_of(name, one, allowed, change) for one in asked) if v is not None)


def _row(record: Record) -> dict[str, Any]:
    return {"id": record.id, "title": record.title, "class": record.cls, "status": record.status, "date": record.date,
            "family": record.family, **({"reason_class": record.reason_class} if record.reason_class else {})}  # fmt: skip


def summary(record: Record) -> dict[str, Any]:
    """What a comparison of studies needs, from the record itself; a record that gives its status only stays that way."""
    if record.visibility == "status_only":
        return read(record.id)
    have = record.model_dump(mode="json", by_alias=True, include={"status_text", "instrument", "timeframes", "mechanism_terms", "period", "sample",
                                                                 "limits", "does_not_say", "live_tool"})  # fmt: skip
    figures = [f"{f.name}: {f.value} {f.unit}" for f in record.figures]
    return {**_row(record), **{k: v for k, v in have.items() if v}, **({"figures": figures} if figures else {})}


def _fitting(rows: Sequence[dict[str, Any]]) -> int:
    """How many of ``rows`` one answer can hold: at least one."""
    size = 0
    for n, row in enumerate(rows):
        size += len(json.dumps(row).encode()) + 2
        if size > MAX_BYTES and n:
            return n
    return len(rows)


def _newest(records: Iterable[Record]) -> list[Record]:
    return sorted(sorted(records, key=lambda r: r.id), key=lambda r: r.date, reverse=True)


def search(
    text: str | None = None, family: Asked = None, cls: Asked = None, status: Asked = None,
    timeframe: Asked = None, limit: int = 20, instrument: Asked = None, offset: int = 0, summaries: bool = False,
) -> dict[str, Any]:  # fmt: skip
    """The records that fit, newest first: ``{"total", "rows", "partial", "next_offset"}``.

    A filter takes one value or several (any of them). ``summaries``: every row with its verdict, sample, figures and limits.
    ``next_offset`` is where the next part starts, None at the end.

    Every word of ``text`` must be there. When no record has them all, the records with the most of them come back and
    ``partial`` is true. An unknown filter value is a ``ValueError``, never an empty answer."""
    families = _some_of("family", family, FAMILIES, str.lower)
    classes = _some_of("class", cls, CLASSES, str.lower)
    verdicts = _some_of("status", status, STATUSES, lambda s: re.sub(r"[\s-]+", "_", s.upper()))
    frames = _some_of("timeframe", timeframe, TIMEFRAMES, str.upper)
    symbols = _some_of("instrument", instrument, SYMBOLS, str.upper)
    found = [r for r in load() if (not families or r.family in families) and (not classes or r.cls in classes)
             and (not verdicts or r.status in verdicts) and (not frames or not frames.isdisjoint(r.timeframes))
             and (not symbols or not symbols.isdisjoint((r.instrument or "").split(", ")))]  # fmt: skip
    asked = f" {_fold(text or '')} "
    wanted: set[str] = set()
    for phrase, statuses in _STATUS_PHRASES:
        if f" {phrase} " in asked:
            asked = asked.replace(f" {phrase} ", "  ")
            wanted |= statuses
    if wanted:
        found = [r for r in found if r.status in wanted]
    tokens = {t for t in asked.split() if t not in _STOP}
    partial = False
    if tokens:
        scores = {
            r.id: sum(_hit(t, words) for t in tokens) for r in found for words in (_words(r),)
        }
        best = max(scores.values(), default=0)
        partial = 0 < best < len(tokens)
        found = [r for r in found if best and scores[r.id] == best]
    start = max(0, int(offset))
    part = _newest(found)[start : start + max(1, min(int(limit), MAX_LIMIT))]
    rows = [summary(r) if summaries else _row(r) for r in part]
    rows = rows[: _fitting(rows)]
    end = start + len(rows)
    return {
        "total": len(found),
        "rows": rows,
        "partial": partial,
        "next_offset": end if rows and end < len(found) else None,
    }


def read(record_id: str) -> dict[str, Any]:
    """One record. A record that gives its status only comes back without anything else. ``KeyError`` for an unknown id."""
    record = next((r for r in load() if r.id == record_id), None)
    if record is None:
        raise KeyError(record_id)
    if record.visibility == "status_only":
        return {**_row(record), "status_text": record.status_text, "limits": list(record.limits), "does_not_say": list(record.does_not_say),
                "sources": sorted({s.path for s in record.sources}), "related": list(record.related),
                "visibility": record.visibility}  # fmt: skip
    return record.model_dump(mode="json", by_alias=True)


def read_many(record_ids: Sequence[str]) -> dict[str, Any]:
    """Several records as ``read`` gives each: ``{"records", "unknown", "not_read"}``. What did not fit is named in ``not_read``."""
    wanted = list(dict.fromkeys(record_ids))
    known = {r.id for r in load()}
    ids = [i for i in wanted if i in known]
    found = [read(i) for i in ids[:MAX_READ]]
    n = _fitting(found)
    return {"records": found[:n], "unknown": [i for i in wanted if i not in known], "not_read": ids[n:]}


def related_to(
    mechanism_terms: Iterable[str], instrument: str | None = None, timeframe: str | None = None
) -> list[dict[str, Any]]:
    """Every record that tested or closed a related idea, the closest first; for the operator's diversity card.

    A term is a word of ``TERMS`` or a trigger of the mechanism classifier (``TRIGGER_TERMS``); an unknown one is a
    ``ValueError``: "nothing related" must never mean "not understood". Another instrument or timeframe is said, not hidden."""
    terms: set[str] = set()
    for term in mechanism_terms:
        name = _fold(term).replace(" ", "_")
        if name not in TRIGGER_TERMS and name not in TERMS:
            raise ValueError(f"unknown mechanism term {term[:40]!r}")
        terms.update(TRIGGER_TERMS.get(name, (name,)))
    timeframe = _one_of("timeframe", timeframe, TIMEFRAMES, str.upper)
    symbol = instrument.strip().upper() if instrument and instrument.strip() else None
    out: list[tuple[tuple[int, bool, bool, bool], dict[str, Any]]] = []
    for record in _newest(load()):
        shared = sorted(terms.intersection(record.mechanism_terms))
        if not shared or record.cls in _NOT_AN_IDEA:
            continue
        same_instrument = (
            None
            if symbol is None or not record.instrument
            else symbol in record.instrument.split(", ")
        )
        same_timeframe = (
            None if timeframe is None or not record.timeframes else timeframe in record.timeframes
        )
        tested = record.status in TESTED
        row = {**_row(record), "status_text": record.status_text, "terms": shared, "same_instrument": same_instrument,
               "same_timeframe": same_timeframe, "tested": tested}  # fmt: skip
        out.append(
            (
                (-len(shared), same_instrument is not True, same_timeframe is not True, not tested),
                row,
            )
        )
    return [row for _key, row in sorted(out, key=lambda x: x[0])]


@dataclass(frozen=True)
class ClosedFamily:
    """A mechanism family that a decision or a study written down beforehand has ended. It informs the operator; it blocks nothing and
    counts nothing: N stays with ``trial_ledger`` and ``lab_looks``."""

    key: str
    title: str
    decision: str
    reopens_with: str
    records: tuple[str, ...]
    instruments: tuple[str, ...] = ("XAUUSD",)
    timeframes: tuple[str, ...] = ()  # empty: no chart of a strategy can carry it
    style: str | None = None  # None: whatever the style
    #: empty: whatever the entry idea; else one of these words of ``TERMS``. No trigger of the classifier carries ``cross_market`` or ``news``: those
    #: two families are found only by a caller that names the word
    terms: tuple[str, ...] = ()
    state: Literal["closed", "parked"] = "closed"
    #: selection units spent in the LAB, as ``LAB_LOOKS.jsonl`` holds them; None: spent elsewhere, or a study that gives its status only
    lab_units: int | None = None


_SIX: Final = ("XAUUSD", "EURUSD", "USDJPY", "US500", "DE40", "XTIUSD")
#: reviewed by hand; only what a decision or a study's own rules say. A new entry needs both its decision and its records
CLOSED: Final[tuple[ClosedFamily, ...]] = (
    ClosedFamily("closed-candle-scalping", "Scalping on completed M1 and M5 candles", "OD-57: no new scalping study on completed M1 and M5 candles without the operator's own decision",
                 "the operator's own decision, with a reason why its trades move much more than one usual bar", ("scalping.closed-candle-studies", "scalping.p6-p01-breakout"),
                 timeframes=("M1", "M5"), style="scalping", lab_units=38),
    ClosedFamily("tick-order", "The order of the ticks as an entry (T1, S7)", "OD-62: T1 ended as a NO-GO; no variant, no second run, no collection of ticks",
                 "nothing on these ticks", ("scalping.t1-tick-order", "scalping.s7-tick-entry"), lab_units=4),
    ClosedFamily("tick-burst", "A burst of ticks inside 15 seconds as an entry (T2)", "OD-64: T2 ended as a NO-GO; no variant, no second run, no ProScalping engine",
                 "new information that is neither the size, the speed nor the number of ticks", ("scalping.t2-tick-burst",), lab_units=4),
    ClosedFamily("dollar-silver", "Gold against dollar and silver inside the day", "OD-50: no variant, no inversion, no new threshold", "nothing on these rules",
                 ("intraday.usd-silver-a", "intraday.usd-silver-b"), timeframes=("H1",), terms=("cross_market",), lab_units=2),
    ClosedFamily("opening-range", "The break of the first hour of the home session", "OD-55: closed for the six markets on M15 and H1, no variant", "nothing on this history",
                 ("multi-asset.study-1-opening-range",), instruments=_SIX, timeframes=("M15", "H1"), terms=("opening_range",), lab_units=12),
    ClosedFamily("volatility-forecast", "A better forecast of the next bar's size than ATR14", "OD-57: ATR14 stays, no variant, no module", "nothing on this history",
                 ("volatility.next-bar-size",), instruments=_SIX, lab_units=7),
    ClosedFamily("comex-flow", "Order flow of gold futures as a signal", "The study's own rule: the conditions are closed, no variant and no inverted signal",
                 "a written licence for live use and new data", ("comex.flow-conditions",)),
    ClosedFamily("news-stop-pair", "A pair of stop orders before US releases (R013-EV)", "The one confirmatory look failed and used up its period (OD-DATA-4)",
                 "another mechanism with its own hypothesis", ("strategy-factory.r013-ev",), timeframes=("M1", "M5", "M15"), terms=("news",)),
    ClosedFamily("trend-h4-d1", "Trend following on H4 and D1", "OD-56: parked", "longer history and dated financing", ("multi-asset.trend-h4-d1",),
                 instruments=_SIX, timeframes=("H4", "D1"), terms=("trend_following",), state="parked"),
)  # fmt: skip


#: a trigger that covers more than the study of a family did: every session's range and yesterday's high and low, not the first hour alone
BROADER: Final = MappingProxyType({"session_range_break": frozenset({"opening_range"})})


@dataclass(frozen=True)
class Ended:
    """An ended family beside a new idea. ``open_points`` empty: the idea is in it. Else what would have to be known to say so."""

    family: ClosedFamily
    open_points: tuple[str, ...] = ()


def ended_for(instrument: str, timeframe: str | None, style: str | None, triggers: Iterable[str] | None) -> list[Ended]:
    """The ended families a new test touches, or may touch. None means "not known" and is never read as "no": ``style`` None and ``triggers``
    None keep a family with the open point named. ``triggers``: words of ``TERMS`` or of the mechanism classifier; an empty list says that
    only what holds for every entry idea counts. Families without a chart are not here (``without_a_chart``)."""
    names = None if triggers is None else list(triggers)
    sure = {t for n in names or () for t in TRIGGER_TERMS.get(n, (n,)) if t not in BROADER.get(n, ())}
    broad = {t for n in names or () for t in BROADER.get(n, ())}
    found = []
    for f in CLOSED:
        if instrument not in f.instruments or not f.timeframes or (timeframe is not None and timeframe not in f.timeframes):
            continue
        if f.style is not None and style is not None and style != f.style:
            continue
        if f.terms and names is not None and not (sure | broad).intersection(f.terms):
            continue
        points = [("the chart: " + ", ".join(f.timeframes)) if timeframe is None else "",
                  f"the style: {f.style}" if f.style is not None and style is None else "",
                  "the entry idea" if f.terms and names is None else "",
                  "whether it is the same rule: this kind of entry covers more" if f.terms and names is not None and not sure.intersection(f.terms) else ""]  # fmt: skip
        found.append(Ended(f, tuple(p for p in points if p)))
    return found


def closed_for(instrument: str, timeframe: str, style: str | None, triggers: Iterable[str] = ()) -> list[ClosedFamily]:
    """The ended families a new test is certainly in."""
    return [e.family for e in ended_for(instrument, timeframe, style, triggers) if not e.open_points]


def without_a_chart(instrument: str) -> list[ClosedFamily]:
    """Ended questions that no chart of a strategy carries: ticks, order flow, a forecast of size."""
    return [f for f in CLOSED if instrument in f.instruments and not f.timeframes]


def page() -> dict[str, Any]:
    """The recorded studies with their verdicts and reasons, and the ended families, for the Learning page. A record that gives its status
    only shows nothing else."""
    shown = [{**_row(r), "status_text": r.status_text, "instrument": r.instrument if r.visibility != "status_only" else None,
              "timeframes": list(r.timeframes) if r.visibility != "status_only" else []} for r in _newest(load())]  # fmt: skip
    return {"format": "techi-knowledge-page/1", "records": shown,
            "families": [{"key": f.key, "title": f.title, "state": f.state, "decision": f.decision, "reopens_with": f.reopens_with, "records": list(f.records)}
                         for f in CLOSED]}  # fmt: skip


def counts() -> dict[str, int]:
    """Number of records by status, every status named."""
    have = Counter(r.status for r in load())
    return {s: have[s] for s in STATUSES}  # type: ignore[index]

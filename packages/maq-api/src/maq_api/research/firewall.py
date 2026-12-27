"""OD-18: the AI context boundary (A0 doc 15 §5). Enforced in the backend before any payload is rendered.

Visibility matrix (who may see what):

=====================  ==============  ==================  =============================  ==========
consumer               D lessons (G)   V/C diagnostics (X)  V/C verdicts, gates, DSR      H anything
=====================  ==============  ==================  =============================  ==========
generator              yes             no                   no                             no
hypothesis agent       yes             no                   no                             no
post-mortem agents     yes             yes (quarantined)    yes (quarantined)              no
=====================  ==============  ==================  =============================  ==========

A generator-facing payload (``generator`` / ``hypothesis_generation``) is refused when ANY of these holds:
* an item carries ``span_class`` other than ``D`` or ``generator_visible`` false;
* a date lies outside the registered D spans (V, C, H or unclassified time). Dates are found in string values AND
  dictionary keys, written ISO (``2022-03-15``), MT5-dotted (``2022.03.15 10:00``) or slashed (``2022/03/15``), as a
  month (``2022-03``: the whole month must be development data), or as an epoch number (seconds or milliseconds)
  that falls inside the validation span or the hold-out (other numbers are never read as dates: seeds, counts and
  sizes pass) (H1-D1 G4, 2026-12-08);
* a key names a validation verdict, a gate, a benchmark percentile, a DSR or a trial count.
Post-mortem outputs are stored with ``generator_visible: false`` and never re-enter a generator payload.

EVERY consumer here is a hosted model, so for all of them (post-mortem too) a payload is refused when it carries anything
made from COMEX data (``licensed``): the exchange forbids it whatever the span (the ``GRANTS`` of the COMEX module). The rule reads
marks: formats, dataset, contract names, and the ``gc_`` prefix every figure of a flow rule has. A sentence without a mark is
not recognised, so nothing made from COMEX data may be stored where lessons are built from.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Any, Final

from maq_api.research import spans

GENERATOR_FACING: Final = frozenset({"generator", "hypothesis_generation"})
FORBIDDEN_KEYS: Final = frozenset({
    "gates", "gate_distances", "dsr", "dsr_bases", "n_raw", "n_eff", "trial_count", "benchmark", "benchmark_percentile",
    "verdict", "validation", "out_of_sample", "holdout", "oos", "qualification_verdict",
    # v03.9.7: the non-gating benchmark v2 diagnostic, the G2 percentile and its pass flag, and the p95-normalized
    # random-median excess never reach a generator (only the net above the random median, a D observation, does)
    "benchmark_v2", "benchmark_p95", "g2_pass", "random_median_excess",
    # Market Intelligence P0: development folds / diagnostics (descriptive, reused data) never reach a generator
    "development_diagnostics",
})  # fmt: skip
_DATE = re.compile(r"\b(\d{4})([-./])(\d{2})\2(\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?))?")
#: a month written alone (``2022-03``; never part of a longer date or number)
_MONTH = re.compile(r"(?<![\d./-])((?:19|20)\d{2})-(0[1-9]|1[0-2])(?!\d|[./-]\d)")
#: epoch numbers read as instants: seconds and milliseconds between 2000-01-01 and 2100-01-01 UTC; only those that
#: fall inside the protected intervals (``_EPOCH_REFUSED``) are refused
_EPOCH_REFUSED: Final = frozenset({"V", "H"})
_EPOCH_S: Final = (946_684_800, 4_102_444_800)
_EPOCH_MS: Final = (946_684_800_000, 4_102_444_800_000)


#: the marks of COMEX data and of anything made from them (``intelligence.flow_rules``, ``techi-comex-*``)
LICENSED: Final = re.compile(r"(?i:techi-(?:comex|flow-|features-orderflow)|comex_gc_trades|GLBX\.MDP3|session_net_volume)"
                             r"|\bgc_[a-z]|\bGC\.(?:[a-z]\.\d|FUT|OPT)|\bGC[FGHJKMNQUVXZ]\d{1,4}\b")  # fmt: skip


class FirewallRefused(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def _walk(value: Any, path: str = "") -> Iterable[tuple[str, Any]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield f"{path}.{key}" if path else str(key), item
            yield from _walk(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _walk(item, f"{path}[{i}]")


def _list_scalars(value: Any, path: str = "") -> Iterable[tuple[str, Any]]:
    """Every scalar written directly in a list, at any depth (``_walk`` yields dictionary items only)."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _list_scalars(item, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            if isinstance(item, dict | list):
                yield from _list_scalars(item, f"{path}[{i}]")
            else:
                yield f"{path}[{i}]", item


def _keys(value: Any) -> Iterable[str]:
    """Every dictionary key of a payload, at any depth (a date may be written as a key)."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


def _instant_class(at: datetime) -> str:
    cls = str(spans.class_at(at))
    if cls == "D" and not spans.generator_visible_at(at):
        cls = "U"  # a reserved D span is not generator-visible
    return cls


def _dates(text: str) -> Iterator[tuple[str, str]]:
    """(class, written text) of every date in ``text``: days (ISO, MT5-dotted, slashed; the boundary instant belongs
    to the span it closes) and months (the most restrictive class of the whole month)."""
    for match in _DATE.finditer(text):
        year, _sep, month, day, clock = match.groups()
        try:
            at = spans._aware(f"{year}-{month}-{day}T{clock or '00:00'}")
        except ValueError:
            continue
        yield _instant_class(at), match.group(0)
    for match in _MONTH.finditer(text):
        year, month = int(match.group(1)), int(match.group(2))
        lo = datetime(year, month, 1, tzinfo=UTC)
        hi = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=UTC)
        found = spans.classify(lo, hi)
        cls = str(found["span_class"])
        if cls == "D" and not found["generator_visible_window"]:
            cls = "U"
        yield cls, match.group(0)


def _epoch_class(value: Any) -> str | None:
    """The class of a number read as an epoch instant (None: not a number in the epoch ranges)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if _EPOCH_S[0] <= value < _EPOCH_S[1]:
        seconds = float(value)
    elif _EPOCH_MS[0] <= value < _EPOCH_MS[1]:
        seconds = float(value) / 1000
    else:
        return None
    return _instant_class(datetime.fromtimestamp(seconds, tz=UTC))


def _protected_epoch(value: Any) -> str | None:
    """The class of a number read as an epoch instant only when it lies in a protected interval (V or H)."""
    cls = _epoch_class(value)
    return cls if cls in _EPOCH_REFUSED else None


def _date_class(text: str) -> str | None:
    """The most restrictive span class of every date written in ``text`` (None: no date)."""
    worst: str | None = None
    for cls, _written in _dates(text):
        if worst is None or spans.RANK[cls] > spans.RANK[worst]:
            worst = cls
    return worst


def licensed(payload: Any) -> str | None:
    """The first mark of COMEX data anywhere in ``payload`` (keys and values); None when there is none."""
    if isinstance(payload, dict):
        parts: Iterable[Any] = itertools.chain.from_iterable(payload.items())
    elif isinstance(payload, list | tuple | set | frozenset):
        parts = payload
    else:
        found = LICENSED.search(str(payload))
        return found.group(0) if found else None
    return next((mark for part in parts if (mark := licensed(part)) is not None), None)


def check(payload: dict[str, Any], consumer: str) -> dict[str, Any]:
    """Refuse a generator-facing payload that leaks anything but D, and for every consumer one made from COMEX data;
    return a summary of what was checked."""
    if (mark := licensed(payload)) is not None:
        raise FirewallRefused("licensed_data", f"{mark}: COMEX data and what is made from them never reach a hosted model")
    if consumer not in GENERATOR_FACING:
        return {"consumer": consumer, "generator_facing": False, "checked": 0}
    checked = 0
    for path, value in _walk(payload):
        leaf = path.rsplit(".", 1)[-1].split("[", 1)[0]
        if leaf in FORBIDDEN_KEYS:
            raise FirewallRefused(
                "forbidden_key", f"{path}: validation, gate or DSR data never reach {consumer}"
            )
        if leaf == "span_class" and value != "D":
            raise FirewallRefused(
                "span_not_visible", f"{path}: class {value} is not generator-visible"
            )
        if leaf == "generator_visible" and value is not True:
            raise FirewallRefused("not_generator_visible", f"{path}: a quarantined item")
        cls = _date_class(value) if isinstance(value, str) else _protected_epoch(value)
        if cls is not None and cls != "D":
            raise FirewallRefused("date_outside_development", f"{path}: a {spans.LABELS[cls]} date")
        checked += 1
    # H1-D1 G4: a date written as a list element (never counted)
    for path, value in _list_scalars(payload):
        cls = _date_class(value) if isinstance(value, str) else _protected_epoch(value)
        if cls is not None and cls != "D":
            raise FirewallRefused("date_outside_development", f"{path}: a {spans.LABELS[cls]} date")
    for key in _keys(payload):  # H1-D1 G4: a date written as a key
        cls = _date_class(key)
        if cls is not None and cls != "D":
            raise FirewallRefused(
                "date_outside_development", f"key {key!r}: a {spans.LABELS[cls]} date"
            )
    return {"consumer": consumer, "generator_facing": True, "checked": checked,
            "register_sha256": spans.REGISTER_SHA256}  # fmt: skip


def validation_leak(payload: Any, *, epochs: bool = True) -> str | None:
    """H1-D1 G2: the first validation-span (V) date anywhere in ``payload`` (string values, keys and, with ``epochs``,
    epoch numbers), for ANY consumer; None when there is none. Used where the full development-only check cannot
    apply (the factory research context)."""
    for path, value in [*_walk({"value": payload}), *_list_scalars({"value": payload})]:
        if epochs and _epoch_class(value) == "V":
            return f"{path}: {value}"
        if isinstance(value, str):
            for cls, written in _dates(value):
                if cls == "V":
                    return f"{path}: {written}"
    for key in _keys(payload):
        for cls, written in _dates(key):
            if cls == "V":
                return f"key {key!r}: {written}"
    return None


def first_leak(text: str) -> tuple[str, str] | None:
    """(class, date) of the first date in ``text`` outside the development spans; None when there is none."""
    for cls, written in _dates(text):
        if cls != "D":
            return cls, written
    return None

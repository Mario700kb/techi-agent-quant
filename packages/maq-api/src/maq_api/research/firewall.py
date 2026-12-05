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
* a date string lies outside the registered D spans (V, C, H or unclassified time);
* a key names a validation verdict, a gate, a benchmark percentile, a DSR or a trial count.
Post-mortem outputs are stored with ``generator_visible: false`` and never re-enter a generator payload.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Final

from maq_api.research import spans

GENERATOR_FACING: Final = frozenset({"generator", "hypothesis_generation"})
FORBIDDEN_KEYS: Final = frozenset({
    "gates", "gate_distances", "dsr", "dsr_bases", "n_raw", "n_eff", "trial_count", "benchmark", "benchmark_percentile",
    "verdict", "validation", "out_of_sample", "holdout", "oos", "qualification_verdict",
    # v03.9.7: the non-gating benchmark v2 diagnostic, the G2 percentile and its pass flag, and the p95-normalized
    # random-median excess never reach a generator (only the net above the random median, a D observation, does)
    "benchmark_v2", "benchmark_p95", "g2_pass", "random_median_excess",
})  # fmt: skip
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?))?")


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


def _date_class(text: str) -> str | None:
    """The most restrictive span class of every date written in ``text`` (None: no date)."""
    worst: str | None = None
    for match in _DATE.finditer(text):
        day, clock = match.group(1), match.group(2) or "00:00"
        try:
            at = spans._aware(f"{day}T{clock}")
        except ValueError:
            continue
        cls = str(spans.class_at(at))
        if cls == "D" and not spans.generator_visible_at(at):
            cls = "U"  # a reserved D span is not generator-visible
        if worst is None or spans.RANK[cls] > spans.RANK[worst]:
            worst = cls
    return worst


def check(payload: dict[str, Any], consumer: str) -> dict[str, Any]:
    """Refuse a generator-facing payload that leaks anything but D; return a summary of what was checked."""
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
        if isinstance(value, str):
            cls = _date_class(value)
            if cls is not None and cls != "D":
                raise FirewallRefused(
                    "date_outside_development", f"{path}: a {spans.LABELS[cls]} date"
                )
        checked += 1
    return {"consumer": consumer, "generator_facing": True, "checked": checked,
            "register_sha256": spans.REGISTER_SHA256}  # fmt: skip


def first_leak(text: str) -> tuple[str, str] | None:
    """(class, date) of the first date in ``text`` outside the development spans; None when there is none."""
    for match in _DATE.finditer(text):
        day, clock = match.group(1), match.group(2) or "00:00"
        try:
            cls = str(spans.class_at(f"{day}T{clock}"))
            if cls == "D" and not spans.generator_visible_at(f"{day}T{clock}"):
                cls = "U"  # a reserved D span is not generator-visible
        except ValueError:
            continue
        if cls != "D":
            return cls, match.group(0)
    return None

"""Post-deployment check helpers that accept a GROWING history (standard library only).

Why (v03.5 operational fix): the update scripts are generated outside the repository
(``work/bundle-tools/make_v03*_bundle.py``) and each one derives from the previous one. Their module checks
carried assertions written for the day they were made, e.g. the v03.4.5 block

    assert labels == ["NO QUALIFIED CANDIDATES", "NO QUALIFIED CANDIDATES"], labels

asserts EXACTLY two campaign results: the first later campaign with a recorded result (campaign-3, -4, -5 ...)
makes every later update script die in a check that has nothing to do with the release. The same pattern
appears for counts (``== 2``) and for ``scalar()`` without an ORDER BY (the first row is not defined).

The rule these helpers implement: an append-only history is checked as "the recorded PREFIX is unchanged and
at least N entries exist", never as "exactly these entries":

* ``check_history(values, expected_prefix, allowed=...)`` - the first entries equal the historical ones (in id
  order), there are at least that many, and every later entry is one of the allowed values;
* ``check_at_least(count, minimum, what)`` - a count of an append-only table never falls below what was seen;
* ``render_history_assertion`` / ``render_at_least_assertion`` - the same check as ONE line of Python for the
  ``docker exec techi-api-1 python -c '...'`` blocks of the update scripts (no single quote, no backslash, no
  newline: safe inside the shell's single-quoted program), so a generator substitutes it for a hard-coded one.

Nothing here touches a deployed package: the generator note in docs/phase-3/SF_RESEARCH_LAB.md shows the
substitution for the next bundle; the packages in work/v03*/ stay as they were deployed.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence

RESULT_LABELS = ("NO QUALIFIED CANDIDATES", "QUALIFIED CANDIDATES")
# the label query of the campaign results, in id order (the historical checks used no ORDER BY with scalar())
RESULT_LABELS_SQL = (
    "select details->>(:k) from factory_candidate_events where event = :e order by id"
)


class PostcheckError(AssertionError):
    pass


def check_history(
    values: Sequence[object],
    expected_prefix: Sequence[object],
    *,
    allowed: Iterable[object] | None = None,
    what: str = "history",
) -> list[object]:
    """``values`` (in id order) start with ``expected_prefix`` exactly, hold at least that many entries, and
    every entry after the prefix is in ``allowed`` (when given). Returns the entries after the prefix."""
    got, prefix = list(values), list(expected_prefix)
    if len(got) < len(prefix):
        raise PostcheckError(
            f"{what}: {len(got)} entries, at least {len(prefix)} expected (an append-only record shrank)"
        )
    if got[: len(prefix)] != prefix:
        raise PostcheckError(
            f"{what}: the recorded entries changed: {got[: len(prefix)]!r} != {prefix!r}"
        )
    later = got[len(prefix) :]
    if allowed is not None:
        ok = list(allowed)
        bad = [v for v in later if v not in ok]
        if bad:
            raise PostcheckError(f"{what}: unexpected later entries {bad!r} (allowed: {ok!r})")
    return later


def check_at_least(count: int, minimum: int, what: str = "count") -> int:
    """An append-only count is at least what an earlier release saw (more is normal growth)."""
    if count < minimum:
        raise PostcheckError(
            f"{what}: {count}, at least {minimum} expected (an append-only record shrank)"
        )
    return count


def _literal(value: object) -> str:
    text = json.dumps(value, ensure_ascii=True)
    if "'" in text or "\\" in text or "\n" in text:
        raise ValueError("the value cannot be embedded in a single-quoted shell program")
    return text


def render_history_assertion(
    var: str, expected_prefix: Sequence[str], allowed: Sequence[str] = RESULT_LABELS
) -> str:
    """One line of Python asserting ``check_history`` on the variable ``var`` (inline; the image does not ship
    this module). Example output for the v03.4.5 block::

        assert len(labels) >= 2 and labels[:2] == ["NO QUALIFIED CANDIDATES", "NO QUALIFIED CANDIDATES"] and
        all(x in ["NO QUALIFIED CANDIDATES", "QUALIFIED CANDIDATES"] for x in labels[2:]), labels
    """
    if not var.isidentifier():
        raise ValueError(f"{var!r} is not a Python identifier")
    n = len(expected_prefix)
    line = (
        f"assert len({var}) >= {n} and {var}[:{n}] == {_literal(list(expected_prefix))} and "
        f"all(x in {_literal(list(allowed))} for x in {var}[{n}:]), {var}"
    )
    return line


def render_at_least_assertion(var: str, minimum: int) -> str:
    if not var.isidentifier():
        raise ValueError(f"{var!r} is not a Python identifier")
    return f"assert {var} >= {int(minimum)}, {var}"


def substitute(script: str, old: str, new: str) -> str:
    """Replace exactly one occurrence (the generators' asserted substitution; fails when the anchor moved)."""
    n = script.count(old)
    if n != 1:
        raise PostcheckError(
            f"expected exactly one occurrence of the anchor, found {n}: {old[:80]!r}"
        )
    return script.replace(old, new)

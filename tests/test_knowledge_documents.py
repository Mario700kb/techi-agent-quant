"""The knowledge register against the documents of the repository.

Every quote must stand in the place its record names, and that place must be the text that was read: its sha256 is part of the
record. When one of these tests fails, a source changed: read the new text, correct the record if it now says something else, and
only then take the sha256 of the message."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest

from maq_api.research import firewall, knowledge, lab_looks

ROOT = Path(__file__).resolve().parents[1]
#: these documents change every week: the paragraph of the quote is compared, not the whole section
LIVING = ("CLAUDE.md", "docs/PENDING.md", "docs/PROJECT_STATE.md", "docs/roadmap/README.md")
RECORDS = {r.id: r for r in knowledge.load()}
SOURCES = [
    pytest.param(r.id, s, id=f"{r.id}-{n}")
    for r in RECORDS.values()
    for n, s in enumerate(r.sources)
]


def flat(text: str) -> str:
    return " ".join(text.split())


def place(text: str, section: str | None) -> str:
    """The text of one Markdown section with its heading, up to the next heading of its level; None: all above the first ``##``."""
    lines = text.splitlines()
    level, start, fenced, found = 2, 0 if section is None else -1, False, []
    for i, line in enumerate(lines):
        fenced ^= line.lstrip().startswith("```")
        heading = None if fenced else re.match(r"(#{1,6}) +(.*?)\s*$", line)
        if (
            start >= 0
            and heading
            and i > start
            and len(heading[1]) <= level
            and not (section is None and heading[1] == "#")
        ):
            found.append("\n".join(lines[start:i]))
            start = -1
            if section is None:
                break
        if start < 0 and section is not None and heading and heading[2] == section:
            level, start = len(heading[1]), i
    if start >= 0:
        found.append("\n".join(lines[start:]))
    assert len(found) == 1, f"{len(found)} sections named {section!r}"
    return found[0]


def paragraph(text: str, quote: str) -> str:
    """The block of lines that holds the quote: between blank lines, headings and items of a list."""
    blocks: list[list[str]] = [[]]
    for line in text.splitlines():
        if not line.strip() or re.match(r"\s*(?:[-*]|\d+\.) |#", line):
            blocks.append([])
        blocks[-1].append(line)
    held = [b for b in map("\n".join, blocks) if flat(quote) in flat(b)]
    assert len(held) == 1, f"{len(held)} paragraphs hold {quote!r}"
    return held[0]


def digest(
    path: str, section: str | None, quote: str, hash_of: str, text: str | None = None
) -> str:
    """The sha256 of the named place; refuses a quote that is not in it."""
    text = (ROOT / path).read_text(encoding="utf-8") if text is None else text
    if path.endswith(".json"):
        value: Any = json.loads(text)
        for key in (section or "").split("."):
            value = value[int(key)] if isinstance(value, list) else value[key]
        body = (
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False, sort_keys=True)
        )
    else:
        body = place(text, section)
        assert flat(quote) in flat(body), f"{path}: the quote is not in {section!r}"
        body = paragraph(body, quote) if hash_of == "paragraph" else body
    assert flat(quote) in flat(body), f"{path}: the quote is not in {section!r}"
    return hashlib.sha256(flat(body).encode()).hexdigest()


@pytest.mark.parametrize(("record", "source"), SOURCES)
def test_every_quote_stands_in_its_unchanged_place(record: str, source: knowledge.Source) -> None:
    now = digest(source.path, source.section, source.quote, source.hash_of)
    assert now == source.sha256, (
        f"{record}: {source.path} ({source.section}) changed: review the record, then write {now}"
    )


@pytest.mark.parametrize("record", [r for r in RECORDS.values() if r.figures], ids=lambda r: r.id)
def test_every_figure_is_written_in_a_source(record: knowledge.Record) -> None:
    written = " ".join((ROOT / s.path).read_text(encoding="utf-8") for s in record.sources)
    numbers = set(re.findall(r"[+-]?\d+(?:\.\d+)?", written.replace("\u2212", "-")))
    for figure in record.figures:
        for number in figure.value.split(" to "):
            assert number in numbers, f"{record.id}: {figure.name} {number}"


def test_a_living_document_is_compared_by_paragraph() -> None:
    wrong = [
        r.id
        for r in RECORDS.values()
        for s in r.sources
        if s.path in LIVING and s.hash_of != "paragraph"
    ]
    assert not wrong


@pytest.mark.parametrize("hash_of", ["section", "paragraph"])
def test_a_changed_source_is_noticed(hash_of: str) -> None:
    text = "# T\n\nintro\n\n## One\n\nThe rule is closed.\n\n- a NO-GO\n\n### Below\n\nmore\n\n## Two\n\nother\n"
    before = digest("x.md", "One", "The rule is closed.", hash_of, text)
    assert (
        digest("x.md", "One", "The rule is closed.", hash_of, text.replace("other", "changed"))
        == before
    )
    assert (
        digest(
            "x.md",
            "One",
            "The rule is closed.",
            hash_of,
            text.replace("is closed.\n", "is closed. Corrected.\n"),
        )
        != before
    )
    later = digest(
        "x.md",
        "One",
        "The rule is closed.",
        hash_of,
        text.replace("more", "a correction further down"),
    )
    assert (later != before) is (hash_of == "section")
    for broken in (
        text.replace("closed", "open"),
        text.replace("## One", "## 1"),
        text + "\n## One\n\nThe rule is closed.\n",
    ):
        with pytest.raises(AssertionError):
            digest("x.md", "One", "The rule is closed.", hash_of, broken)
    assert digest("x.md", None, "intro", "section", text) == digest(
        "x.md", None, "intro", "section", text.replace("other", "x")
    )


# ------------------------------------------------------------------ the record of LAB looks
_EDGE = "techi-scalp-edge-study/1"
_FLOW = "techi-comex-edge-study/1"
#: every verdict of ``LAB_LOOKS.jsonl`` and the records that tell it; a new line fails until its study is in the register
LOOKS: dict[tuple[str, str], tuple[str, ...]] = {
    ("techi-cross-asset-study/1", "B"): ("intraday.usd-silver-b",),
    ("techi-cross-asset-study/1", "A"): ("intraday.usd-silver-a",),
    (_EDGE, "S01_momentum"): ("scalping.edge-s01-momentum",),
    (_EDGE, "S02_failed_breakout"): ("scalping.edge-s02-failed-breakout",),
    (_EDGE, "S03_shock_reversion"): ("scalping.edge-s03-shock-reversion",),
    (_EDGE, "S04_compression_breakout"): ("scalping.edge-s04-compression-breakout",),
    (_EDGE, "S05_regime_pullback"): ("scalping.edge-s05-regime-pullback",),
    (_EDGE, "S06_control"): ("scalping.edge-s06-control",),
    (_EDGE, "P01_breakout"): ("scalping.p6-p01-breakout",),
    (_EDGE, "P02_pullback"): ("scalping.p6-p02-pullback",),
    (_EDGE, "P03_reversion"): ("scalping.p6-p03-reversion",),
    (_EDGE, "protocol_6_replay"): ("scalping.p6-replay",),
    **{(_FLOW, f"flow.C0{n}"): ("comex.flow-conditions",) for n in range(1, 9)},
    (_FLOW, "filter.SF-XAU-M5-MOM-001.v0.5.yaml"): ("comex.filter-scalping",),
    (_FLOW, "filter.SF-XAU-M15-MOM-001.v0.4.yaml"): ("comex.filter-intraday",),
    (_FLOW, "filter.SF-XAU-H1-MOM-001.v0.5.yaml"): ("comex.filter-intraday",),
    ("techi-multi-asset-study/1", "whole_plan"): ("multi-asset.study-1-opening-range",),
    ("techi-volatility-check/1", "whole_plan"): ("volatility.next-bar-size",),
    ("techi-tick-order-study/1", "whole_plan"): ("scalping.t1-tick-order",),
    ("techi-burst-study/1", "whole_plan"): ("scalping.t2-tick-burst",),
    ("techi-feasibility-map/1", "whole_plan"): ("edge-discovery.feasibility-map",),
}  # fmt: skip


def _looks() -> dict[tuple[str, str], str]:
    lines = (
        (ROOT / "docs/evidence/ledger" / lab_looks.FILE).read_text(encoding="utf-8").splitlines()
    )
    out: dict[tuple[str, str], str] = {}
    for row in lab_looks.read(lines):
        # "reached" says how far a condition came; it is no verdict
        parts = {
            k: v for k, v in (row.get("verdicts") or {}).items() if not k.startswith("reached.")
        }
        for name, verdict in (parts or {row["hypothesis"]: row["verdict"]}).items():
            short = re.sub(r"^(flow\.C\d\d)_.*", r"\1", name)
            out[(row["study"], short)] = verdict.upper().replace("-", "_").replace(" ", "_")
    return out


def test_every_lab_look_has_its_records_with_the_same_verdict() -> None:
    looks = _looks()
    assert set(looks) == set(LOOKS)
    for key, verdict in looks.items():
        assert {RECORDS[i].status for i in LOOKS[key]} == {verdict}, key


def test_the_lab_looks_stay_out_of_the_register_text() -> None:
    """The study formats of licensed data are marks the firewall refuses: only this test may name them."""
    text = knowledge.FILE.read_text(encoding="utf-8")
    assert not firewall.LICENSED.search(text)

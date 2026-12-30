"""The rules of the knowledge register and the four functions that read it. The documents behind it: ``tests/test_knowledge_documents.py``."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from maq_api.assistant import tools
from maq_api.factory import mechanisms
from maq_api.research import firewall, knowledge

RECORDS = knowledge.load()
BY_ID = {r.id: r for r in RECORDS}


def make(**change: Any) -> knowledge.Record:
    base = {
        "id": "x.one", "title": "A title", "family": "scalping", "class": "variant", "status": "NO_GO", "status_text": "It is closed.",
        "date": "2026-12-21", "sources": [{"path": "docs/x.md", "section": None, "quote": "It was closed.", "sha256": "0" * 64}],
    }  # fmt: skip
    record = {**base, **change}
    reasons = {} if record["class"] in knowledge._NOT_AN_IDEA else knowledge._REASONS.get(record["status"], {})
    return knowledge.Record.model_validate({**({"reason_class": min(reasons)} if reasons else {}), **record})


# ------------------------------------------------------------------ the schema
FIGURE = {"name": "mean net", "value": "-0.10", "unit": "R"}


@pytest.mark.parametrize("change", [
    {"extra": 1}, {"status": "NO-GO"}, {"family": "other"}, {"class": "idea"}, {"mechanism_terms": ["magic"]}, {"timeframes": ["M2"]},
    {"instrument": "GOLD"}, {"instrument": "XAUUSD,US500"}, {"sources": []}, {"date": "21.12.2026"}, {"live_tool": "Get It"},
    {"status": "UNTESTED", "figures": [FIGURE]}, {"status": "UNTESTED", "sample": "20 trades"},
    {"status": "NOT_MEASURED", "figures": [FIGURE]}, {"status": "NOT_MEASURED", "sample": "20 trades"},
    {"status": "INCONCLUSIVE"}, {"status": "INVALID"}, {"live_tool": "get_paper_trades", "figures": [FIGURE]},
    {"figures": [{**FIGURE, "unit": "USD"}]}, {"figures": [{**FIGURE, "value": "about 3"}]},
    {"family": "comex"}, {"visibility": "status_only", "status_text": "Closed after 3 runs."},
    {"visibility": "status_only", "sample": "many"}, {"visibility": "status_only", "figures": [FIGURE]},
    {"visibility": "status_only", "period": "last year"}, {"visibility": "status_only", "limits": ["Only 2 years."]},
])  # fmt: skip
def test_a_record_that_breaks_a_rule_is_refused(change: dict[str, Any]) -> None:
    make()
    with pytest.raises(ValidationError):
        make(**change)


def test_a_verdict_says_why_and_a_reason_fits_its_status() -> None:
    assert make(reason_class="after_costs").reason_class == "after_costs"
    for wrong in ({"reason_class": None}, {"reason_class": "go"}, {"reason_class": "blocked"}, {"status": "MEASURING", "reason_class": "no_power"},
                  {"status": "INVALID", "limits": ["A fault."], "reason_class": "no_power"}, {"class": "technical_test", "reason_class": "after_costs"}):  # fmt: skip
        with pytest.raises(ValidationError):
            make(**wrong)


def test_a_reason_makes_an_open_answer_valid() -> None:
    assert make(status="INCONCLUSIVE", limits=["Too few signals changed."]).limits
    assert make(family="comex", visibility="status_only", reason_class="not_stated").visibility == "status_only"


# ------------------------------------------------------------------ a broken file
@pytest.mark.parametrize("content", [
    None, "", "{", '{"format": "other", "reviewed": "2026-12-28", "records": []}',
    json.dumps({"format": knowledge.FORMAT, "reviewed": "2026-12-28", "records": []}),
])  # fmt: skip
def test_a_broken_register_raises_one_clear_error(
    content: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "register.json"
    if content is not None:
        file.write_text(content, encoding="utf-8")
    monkeypatch.setattr(knowledge, "FILE", file)
    calls = (
        knowledge.load,
        knowledge.search,
        lambda: knowledge.read("x"),
        lambda: knowledge.related_to(["breakout"]),
        knowledge.counts,
    )
    for call in calls:
        with pytest.raises(knowledge.KnowledgeError, match="knowledge register unreadable"):
            call()


@pytest.mark.parametrize(
    "second",
    [{}, {"id": "x.two", "related": ["x.three"]}, {"id": "x.two", "supersedes": ["x.two"]}],
)
def test_ids_are_unique_and_links_lead_somewhere(second: dict[str, Any]) -> None:
    records = [make().model_dump(by_alias=True), make(**second).model_dump(by_alias=True)]
    with pytest.raises(ValidationError):
        knowledge._Register.model_validate(
            {"format": knowledge.FORMAT, "reviewed": "2026-12-28", "records": records}
        )


def test_the_file_is_not_read_at_import() -> None:
    source = Path(knowledge.__file__).read_text(encoding="utf-8")
    assert not re.search(r"^[A-Z_]+.*= *(?:load|_read)\(", source, re.MULTILINE)


# ------------------------------------------------------------------ what the texts may hold
def _texts(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, list | tuple):
        return [t for v in value for t in _texts(v)]
    return [value] if isinstance(value, str) else []


@pytest.mark.parametrize("record", RECORDS, ids=lambda r: r.id)
def test_a_record_is_safe_for_the_chat(record: knowledge.Record) -> None:
    whole = record.model_dump(mode="json", by_alias=True)
    for payload in (whole, knowledge.read(record.id)):
        firewall.check(payload, "assistant")
        assert len(json.dumps(payload, ensure_ascii=False).encode()) < 6_000
    for text in _texts(whole):
        assert tools.LEVEL.sub("#", text) == text
        assert not re.search(
            r"\S+@\S+\.\w|\b\d{1,3}(?:\.\d{1,3}){3}\b|figd_|\bpassword\b|\blogin\b|\b\d{7,10}\b",
            text,
            re.IGNORECASE,
        ), text


@pytest.mark.parametrize("record", [r for r in RECORDS if r.family == "comex"], ids=lambda r: r.id)
def test_a_comex_record_gives_its_status_only(record: knowledge.Record) -> None:
    given = knowledge.read(record.id)
    assert not {"figures", "sample", "period", "version", "commit"} & set(given)
    dated = {"date", "sources"}  # the day of the record and the names of public documents
    assert not re.search(r"\d", json.dumps({k: v for k, v in given.items() if k not in dated}))


def test_the_live_tools_exist() -> None:
    assert {r.live_tool for r in RECORDS if r.live_tool} <= {t.name for t in tools.TOOLS}


def test_protected_and_paper_figures_are_not_in_the_register() -> None:
    for r in RECORDS:
        if r.cls in ("paper_result", "prospective_measurement"):
            assert not r.figures and not r.sample, r.id
    assert BY_ID["decision-intelligence.scorecard"].live_tool is None


def test_protocol_6_is_told_as_three_kinds_of_evidence() -> None:
    replay = BY_ID["scalping.p6-replay"]
    assert (replay.cls, replay.status) == ("historical_replay", "DIAGNOSIS")
    assert "2021-04-06" in replay.status_text and "replay account was used up" in replay.status_text
    rejected = {r.id for r in RECORDS if r.id.startswith("scalping.p6-") and r.status == "REJECTED"}
    assert rejected == {
        "scalping.p6-p01-breakout",
        "scalping.p6-p02-pullback",
        "scalping.p6-p03-reversion",
    }
    assert (
        BY_ID["scalping.p6-logic-test"].cls == "synthetic"
        and BY_ID["scalping.p6-rules"].cls == "specification"
    )
    paper = BY_ID["scalping.p6-paper"]
    assert (paper.cls, paper.live_tool, paper.figures) == (
        "paper_result",
        "get_scalping_status",
        (),
    )


# ------------------------------------------------------------------ search
def ids(**asked: Any) -> list[str]:
    return [row["id"] for row in knowledge.search(limit=100, **asked)["rows"]]


def test_search_filters_and_sorts() -> None:
    everything = knowledge.search(limit=1000)
    assert (
        everything["total"] == len(RECORDS) == len(everything["rows"]) and not everything["partial"]
    )
    assert [r["date"] for r in everything["rows"]] == sorted(
        (r["date"] for r in everything["rows"]), reverse=True
    )
    # a reason only beside a verdict that has one (OD-64)
    assert all(
        set(row) - {"reason_class"} == {"id", "title", "class", "status", "date", "family"}
        and ("reason_class" in row) == (any(r.id == row["id"] and r.reason_class for r in RECORDS))
        for row in everything["rows"]
    )
    assert len(json.dumps(everything, ensure_ascii=False).encode()) < 20_000
    assert len(knowledge.search()["rows"]) == 20 and len(knowledge.search(limit=0)["rows"]) == 1
    assert set(ids(family="comex", status="INCONCLUSIVE")) == {"comex.filter-intraday"}
    assert set(ids(timeframe="d1")) >= {"multi-asset.trend-h4-d1", "crypto.phase-1-trend-rules"}
    assert ids(cls="negative_control") == ["scalping.edge-s06-control"]


@pytest.mark.parametrize(
    "asked", [{"family": "gold"}, {"cls": "idea"}, {"status": "closed"}, {"timeframe": "M2"}]
)
def test_an_unknown_filter_is_an_error_and_no_empty_answer(asked: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="unknown"):
        knowledge.search(**asked)


@pytest.mark.parametrize(
    "asked",
    [
        {"status": "GO"},
        {"text": "GO"},
        {"text": "cfare ka go"},
        {"status": "go", "text": "breakout"},
    ],
)
def test_a_no_go_is_never_found_under_go(
    asked: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert all(BY_ID[i].status == "GO" for i in ids(**asked))
    # the register holds no GO today: with one beside a NO-GO of the same words, only the GO is found
    pair = (
        make(id="x.yes", title="A breakout", status="GO"),
        make(id="x.no", title="A breakout: NO-GO"),
    )
    monkeypatch.setattr(knowledge, "load", lambda: pair)
    assert ids(**asked) == ["x.yes"]
    assert ids(text="breakout no-go") == ids(status="NO-GO") == ["x.no"]


@pytest.mark.parametrize(("text", "found"), [
    ("p01", "scalping.p6-p01-breakout"), ("P01 REJECTED", "scalping.p6-p01-breakout"), ("protokolli 6 replay", "scalping.p6-replay"),
    ("ari dhe argjendi", "intraday.usd-silver-b"), ("çarje e hapjes", "multi-asset.study-1-opening-range"),
    ("dollari no-go", "intraday.usd-silver-a"), ("të pamatura", "edge-discovery.tokyo-fixing"),
    ("volatilitet", "volatility.next-bar-size"), ("rc-0029", "strategy-factory.rc0029"), ("R013-EV", "strategy-factory.r013-ev"),
])  # fmt: skip
def test_words_find_their_records(text: str, found: str) -> None:
    assert found in ids(text=text)


def test_a_text_without_a_full_match_says_so() -> None:
    result = knowledge.search("breakout xyzzy")
    assert result["partial"] and result["rows"]
    assert knowledge.search("xyzzy") == {"total": 0, "rows": [], "partial": False, "next_offset": None}


def test_a_figure_is_not_a_word_of_a_status_only_record() -> None:
    assert "comex.licence" not in ids(text="get")


# ------------------------------------------------------------------ read, related, counts
def test_read() -> None:
    record = knowledge.read("intraday.usd-silver-a")
    assert record["class"] == "registered_trial" and record["sources"][0]["quote"]
    with pytest.raises(KeyError):
        knowledge.read("nothing")


def test_related_studies_come_closest_first() -> None:
    rows = knowledge.related_to(["opening_range", "breakout"], "XAUUSD", "M15")
    assert rows[0]["id"] == "multi-asset.study-1-opening-range"
    assert (
        rows[0]["terms"] == ["breakout", "opening_range"]
        and rows[0]["same_instrument"]
        and rows[0]["same_timeframe"]
        and rows[0]["tested"]
    )
    assert not {r["class"] for r in rows} & {
        "technical_test",
        "specification",
        "known_defect",
        "synthetic",
        "paper_result",
    }
    crypto = next(r for r in rows if r["id"] == "crypto.phase-1-trend-rules")
    assert crypto["same_instrument"] is False and crypto["same_timeframe"] is False
    assert any(not r["tested"] for r in knowledge.related_to(["calendar"]))
    assert knowledge.related_to([]) == []


def test_every_trigger_of_the_classifier_has_its_words() -> None:
    assert set(knowledge.TRIGGER_TERMS) == set(mechanisms.triggers(4)) | set(
        mechanisms.WEAK_TRIGGERS
    )
    assert {t for terms in knowledge.TRIGGER_TERMS.values() for t in terms} <= set(knowledge.TERMS)
    assert "scalping.edge-s02-failed-breakout" in {
        r["id"] for r in knowledge.related_to(["failed_break"], "XAUUSD", "M5")
    }
    with pytest.raises(ValueError, match="unknown mechanism term"):
        knowledge.related_to(["breakout", "magic"])


def test_counts_name_every_status() -> None:
    counted = knowledge.counts()
    assert list(counted) == list(knowledge.STATUSES) and sum(counted.values()) == len(RECORDS)


def test_the_whole_register_can_be_read_as_summaries_in_parts() -> None:
    seen: list[str] = []
    offset: int | None = 0
    parts = 0
    while offset is not None:
        got = knowledge.search(limit=30, offset=offset, summaries=True)
        assert len(json.dumps(got).encode()) < 48_000 and got["rows"]
        seen += [r["id"] for r in got["rows"]]
        offset, parts = got["next_offset"], parts + 1
    assert sorted(seen) == sorted(r.id for r in knowledge.load()) and parts <= 4
    assert knowledge.search(offset=1000)["rows"] == [] and knowledge.search(offset=1000)["next_offset"] is None


def test_what_does_not_fit_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    ids = [r.id for r in knowledge.load()][:5]
    monkeypatch.setattr(knowledge, "MAX_BYTES", 2500)
    got = knowledge.read_many([*ids, ids[0]])
    assert got["records"] and got["not_read"] and [r["id"] for r in got["records"]] + got["not_read"] == ids
    assert knowledge.search(summaries=True)["next_offset"] == len(knowledge.search(summaries=True)["rows"])


def test_a_summary_opens_nothing_that_is_closed() -> None:
    rows = knowledge.search(family="comex", summaries=True, limit=100)["rows"]
    assert rows and all(row == knowledge.read(row["id"]) and row["visibility"] == "status_only" and "figures" not in row for row in rows)


def test_several_values_of_a_filter_mean_any_of_them() -> None:
    both = {r["id"] for r in knowledge.search(status=["NO_GO", "GO"], limit=100)["rows"]}
    each = [{r["id"] for r in knowledge.search(status=s, limit=100)["rows"]} for s in ("NO_GO", "GO")]
    assert both == each[0] | each[1] and each[0] and knowledge.search(status=[], limit=100)["total"] == len(knowledge.load())
    gold = knowledge.search(instrument="XAUUSD", limit=100)["total"]
    assert 0 < gold < len(knowledge.load())
    with pytest.raises(ValueError, match="instrument"):
        knowledge.search(instrument=["XAUUSD", "GBPUSD"])

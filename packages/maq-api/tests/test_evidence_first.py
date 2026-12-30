"""OD-64: ended families, what an idea would have to earn, and where a strategy stands. Everything here informs; nothing blocks."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from maq_api.assistant import drafting, tools
from maq_api.research import feasibility, knowledge
from maq_api.services import config_versions as cv
from maq_api.services import research_hypotheses as hyp

from .test_assistant import _call
from .test_campaign_wizard import ROUTE
from .test_research_campaigns import _body, _ctx, lab  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]


def test_every_ended_family_names_records_a_decision_and_its_units() -> None:
    records = {r.id for r in knowledge.load()}
    assert len({f.key for f in knowledge.CLOSED}) == len(knowledge.CLOSED)
    for family in knowledge.CLOSED:
        assert family.records and set(family.records) <= records, family.key
        assert set(family.terms) <= set(knowledge.TERMS) and set(family.timeframes) <= set(knowledge.TIMEFRAMES), family.key
        assert family.decision and family.reopens_with
    comex = next(f for f in knowledge.CLOSED if f.key == "comex-flow")
    assert comex.lab_units is None and not any(c.isdigit() for c in comex.title + comex.decision + comex.reopens_with)


def test_the_units_of_a_family_are_those_of_the_ledger() -> None:
    lines = [json.loads(x) for x in (ROOT / "docs/evidence/ledger/LAB_LOOKS.jsonl").read_text().splitlines() if x.strip()]
    of = {"closed-candle-scalping": "techi-scalp-edge-study/1", "tick-order": "techi-tick-order-study/1", "tick-burst": "techi-burst-study/1", "dollar-silver": "techi-cross-asset-study/1",
          "opening-range": "techi-multi-asset-study/1", "volatility-forecast": "techi-volatility-check/1"}  # fmt: skip
    assert {f.key for f in knowledge.CLOSED if f.lab_units is not None} == set(of)
    for family in knowledge.CLOSED:
        if family.lab_units is not None:
            assert family.lab_units == sum(x["n_sel"] for x in lines if x["study"] == of[family.key]), family.key


def test_the_page_shows_every_study_and_keeps_the_licence_rule(client: TestClient) -> None:
    said = client.get("/api/v1/research/knowledge").json()
    assert len(said["records"]) == len(knowledge.load()) and [f["key"] for f in said["families"]] == [f.key for f in knowledge.CLOSED]
    closed = {r.id for r in knowledge.load() if r.visibility == "status_only"}
    assert closed and all(r["instrument"] is None and r["timeframes"] == [] for r in said["records"] if r["id"] in closed)
    assert all("figures" not in r for r in said["records"])


def _idea(**change: Any) -> dict[str, Any]:
    return {"title": "Bursts turn back", "mechanism": "A large order pays for speed.", "falsification": "The edge is below the cost.", "source": "operator",
            "prediction": {"metric": "summary.expectancy", "direction": "increase", "size": 0.1}, **change}  # fmt: skip


def test_an_idea_is_written_down_before_a_strategy_exists(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    study = {"criteria": "above the cost in both windows", "trial_budget": 4, "stop_rule": "no variant after a NO-GO"}
    with _ctx(client).database.session() as db:
        made = hyp.create(db, lab["actor"], _idea(study=study))
        assert made["content"]["applies_to"] == [] and made["content"]["study"] == study
        with pytest.raises(cv.VersionError, match="a test needs"):
            hyp.change_status(db, lab["actor"], made["key"], status="under_test", reason="start", evidence_refs=[], base_version=1)
        moved = hyp.change_status(db, lab["actor"], made["key"], status="under_test", reason="start", evidence_refs=[], base_version=1,
                                  applies_to=[lab["versions"][0]])  # fmt: skip
        assert moved["content"]["applies_to"] == [lab["versions"][0]] and moved["content"]["study"] == study  # how it is judged never changes
        with pytest.raises(cv.VersionError, match="evidence"):  # still no verdict without evidence
            hyp.change_status(db, lab["actor"], made["key"], status="rejected", reason="no", evidence_refs=[], base_version=2)
        given_up = hyp.create(db, lab["actor"], _idea())
        assert hyp.change_status(db, lab["actor"], given_up["key"], status="retired", reason="too weak", evidence_refs=[], base_version=1)


@pytest.mark.parametrize("study", [{}, {"trial_budget": 0}, {"trial_budget": True}, {"trial_budget": 101}, {"criteria": " "}, {"rule": "buy"}])
def test_how_an_idea_is_judged_has_closed_fields(client: TestClient, lab: dict[str, Any], study: dict[str, Any]) -> None:  # noqa: F811
    with _ctx(client).database.session() as db, pytest.raises(cv.VersionError, match="study"):
        hyp.create(db, lab["actor"], _idea(study=study))


@pytest.mark.parametrize(("market", "style", "triggers", "keys"), [
    (("XAUUSD", "M5"), "scalping", [], ["closed-candle-scalping"]),
    (("XAUUSD", "M5"), "intraday", ["breakout_level"], []),
    (("XAUUSD", "H1"), "intraday", ["session_range_break"], []),  # yesterday's high too: near, never "in"
    (("EURUSD", "M15"), None, ["opening_range"], ["opening-range"]),
    (("XAUUSD", "H4"), "swing", ["ma_cross"], ["trend-h4-d1"]),
    (("XAUUSD", "H1"), "intraday", ["band_fade"], []),
    (("EURUSD", "M5"), "scalping", [], []),
])  # fmt: skip
def test_a_family_is_found_by_market_style_and_idea(market: tuple[str, str], style: str | None, triggers: list[str], keys: list[str]) -> None:
    assert [f.key for f in knowledge.closed_for(*market, style, triggers)] == keys


def _near(*asked: Any) -> dict[str, tuple[str, ...]]:
    return {e.family.key: e.open_points for e in knowledge.ended_for(*asked)}


def test_what_is_not_known_is_said_and_never_read_as_no() -> None:
    assert list(_near("XAUUSD", "H1", "intraday", ["session_range_break"])) == ["opening-range"]
    assert "covers more" in _near("XAUUSD", "H1", "intraday", ["session_range_break"])["opening-range"][0]
    assert _near("XAUUSD", "H1", "intraday", ["opening_range"]) == {"opening-range": ()}
    assert _near("XAUUSD", "M5", None, []) == {"closed-candle-scalping": ("the style: scalping",)}
    assert _near("XAUUSD", None, "scalping", [])["closed-candle-scalping"] == ("the chart: M1, M5",)
    assert "closed-candle-scalping" not in _near("XAUUSD", None, "intraday", None)
    assert _near("XAUUSD", "M5", "intraday", []) == {} and _near("BTCUSDT", None, None, None) == {}
    assert {f.key for f in knowledge.without_a_chart("XAUUSD")} == {"tick-order", "tick-burst", "volatility-forecast", "comex-flow"}


def test_the_card_names_a_family_and_what_is_only_near() -> None:
    inside, near = drafting.evidence_first("scalping", "XAUUSD", "M5"), drafting.evidence_first("intraday", "XAUUSD", "H1", ["session_range_break"])
    assert inside["closed_family"].startswith("OD-57") and "Scalping on completed" in inside["closed_family"] and "near_family" not in inside
    assert "closed_family" not in near and near["near_family"].startswith("The break of the first hour")


def test_a_record_that_gives_its_status_only_does_not_say_how_it_failed() -> None:
    record = next(r for r in knowledge.load() if r.id == "comex.flow-conditions")
    assert record.reason_class == "not_stated"
    with pytest.raises(ValueError, match="does not say how it failed"):
        knowledge.Record.model_validate({**record.model_dump(by_alias=True), "reason_class": "after_costs"})


def test_nobody_chooses_the_versions_after_the_result(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    first, other = lab["versions"][0], "b" * 64
    with _ctx(client).database.session() as db:
        key = hyp.create(db, lab["actor"], _idea())["key"]
        hyp.change_status(db, lab["actor"], key, status="under_test", reason="start", evidence_refs=[], base_version=1, applies_to=[first])
        for status in ("supported", "rejected", "retired"):
            with pytest.raises(cv.VersionError, match="when the test begins"):
                hyp.change_status(db, lab["actor"], key, status=status, reason="other one", evidence_refs=[], base_version=2, applies_to=[other])


def test_a_version_with_a_result_cannot_become_the_test_of_an_older_idea(client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    first, second = lab["versions"][:2]
    with _ctx(client).database.session() as db:
        key = hyp.create(db, lab["actor"], _idea())["key"]
        with pytest.raises(cv.VersionError, match="no result yet"):
            hyp.change_status(db, lab["actor"], key, status="under_test", reason="start", evidence_refs=["e" * 64], base_version=1, applies_to=[first])
        assert hyp._with_a_result(db, {first, second}) == set()
        monkeypatch.setattr(hyp, "_with_a_result", lambda _, versions: versions & {second})
        with pytest.raises(cv.VersionError, match="already has a result"):
            hyp.change_status(db, lab["actor"], key, status="under_test", reason="start", evidence_refs=[], base_version=1, applies_to=[first, second])
        assert hyp.change_status(db, lab["actor"], key, status="under_test", reason="start", evidence_refs=[], base_version=1, applies_to=[first])["content"]["status"] == "under_test"


def test_the_small_map_is_the_recorded_one() -> None:
    kept, whole = feasibility.recorded_map(), json.loads((ROOT / "docs/evidence/feasibility-map/RESULT.json").read_text())
    assert kept["plan_sha256"] == whole["plan_sha256"]
    seen = 0
    for frame, windows in whole["map"].items():
        for window, sessions in windows.items():
            for name, cell in sessions.items():
                if name == "left_out" or cell.get("too_few"):
                    continue
                got = kept["cells"][frame][name][window]
                assert got["move_bp"] == cell["move"]["mean"]
                for account in ("raw", "standard"):
                    assert got[account] == {k: cell["cost"][f"{account} normal"][k] for k in ("bp", "break_even", "class")}
                years = cell["years_needed"]["one_test"]["one_a_day"]
                assert (got["years_at_55"], got["years_at_60"]) == (years["0.55"], years["0.60"])
                seen += 1
    assert seen == sum(len(w) for f in kept["cells"].values() for w in f.values())


def test_the_economics_follow_the_holding_time() -> None:
    assert list(feasibility.held_for(1)["bars"]) == ["M1"] and list(feasibility.held_for(90)["bars"]) == ["H1", "H4"]
    assert feasibility.held_for(1440, "london")["bars"]["D1"]["session"] == "all"  # a day has no session
    for wrong in (0, 1441):
        with pytest.raises(ValueError, match="holding"):
            feasibility.held_for(wrong)
    with pytest.raises(ValueError, match="session"):
        feasibility.held_for(5, "tokyo")


def test_the_chat_can_ask_what_an_idea_would_have_to_earn(client: TestClient) -> None:
    asked = {"holding_minutes": 5, "session": "london", "timeframe": "M5", "style": "scalping", "mechanism": "breakout_level", "stop_bp": 10, "target_r": 1.5}
    said = tools.invoke(_call(client), "check_idea_economics", asked)["data"]
    assert [f["title"] for f in said["ended_families"]] == ["Scalping on completed M1 and M5 candles"] and said["studies_of_the_idea"]
    assert said["ended_families"][0]["applies"] == "yes"
    half = tools.invoke(_call(client), "check_idea_economics", {"holding_minutes": 5, "timeframe": "M5"})["data"]["ended_families"]
    assert "the style: scalping" in next(f for f in half if f["title"].startswith("Scalping"))["applies"]
    raw = said["with_this_stop"]["raw"]
    newest = said["bars"]["M5"]["windows"]["2024-2025"]["raw"]["bp"]
    assert raw["cost_r"] == pytest.approx(newest / 10, abs=1e-4) and raw["win_rate"]["needed"] == 0.4
    plain = tools.invoke(_call(client), "check_idea_economics", {"holding_minutes": 60})["data"]
    assert plain["ended_families"] and all(f["applies"].startswith("may apply") for f in plain["ended_families"])  # nothing was said about the idea
    assert any("S7" in x for x in plain["ended_without_a_chart"]) and "with_this_stop" not in plain and "Diagnosis only" in plain["note"]
    with pytest.raises(tools.ToolRefused):  # a session that writes rules never sees a verdict
        tools.invoke(_call(client, "research"), "check_idea_economics", {"holding_minutes": 5})


def test_the_chat_can_ask_where_a_strategy_stands(client: TestClient, lab: dict[str, Any]) -> None:  # noqa: F811
    said = tools.invoke(_call(client), "get_strategy_status", {"version_id": lab["versions"][0]})["data"]
    assert said["research"]["blocked_by"] and said["research"]["next_required_action"] and said["to_paper_and_demo"]["steps"]
    assert next(s for s in said["to_paper_and_demo"]["steps"] if s["key"] == "execution")["status"] == "locked"
    with pytest.raises(tools.ToolRefused, match="no registered version"):
        tools.invoke(_call(client), "get_strategy_status", {"version_id": "0" * 64})


def test_a_campaign_is_told_what_is_known_and_never_refused_for_it(client: TestClient, lab: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    out = client.post(ROUTE, json=_body(lab)).json()
    assert out["valid"] is True
    known = [c for c in out["checks"] if c["check"].startswith(("closed_", "studies_"))]
    assert [c["check"] for c in known if c["check"].startswith("closed_")] == ["closed_closed-candle-scalping_XAUUSD_M5"]  # two versions, one line
    assert "OD-57" in known[0]["message"] and all(c["message_msg"]["code"].startswith("knowledge.") for c in known)
    monkeypatch.setattr(knowledge, "load", lambda: (_ for _ in ()).throw(knowledge.KnowledgeError("damaged")))
    damaged = client.post(ROUTE, json=_body(lab)).json()  # an unreadable register never stops the operator
    assert damaged["valid"] is True and [c["check"] for c in damaged["checks"] if c["check"].startswith(("closed_", "studies_"))] == ["closed_closed-candle-scalping_XAUUSD_M5"]
    monkeypatch.undo()
    body = _body(lab)
    body["generation"] = {**(body.get("generation") or {}), "style": "intraday"}  # the style of what is generated is not that of a listed version
    assert "closed_closed-candle-scalping_XAUUSD_M5" in [c["check"] for c in client.post(ROUTE, json=body).json()["checks"]]

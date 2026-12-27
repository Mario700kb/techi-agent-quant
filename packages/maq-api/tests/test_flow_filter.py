"""The LAB filter after Fusion: reasons, clocks, gates and isolation. Synthetic cells only."""

from __future__ import annotations

import dataclasses
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.features import orderflow as of
from maq_api.intelligence import comex_replay as cr
from maq_api.intelligence import comex_value as cv
from maq_api.intelligence import flow_filter as ff
from maq_api.intelligence.scorecard import Decision, Vote
from maq_api.research import comex

ROOT = Path(__file__).resolve().parents[3]
T0 = datetime(2024, 6, 4, 13, 0, tzinfo=UTC)
AT = T0 + timedelta(minutes=20, seconds=5)


def cell(minute: int, buy: int, sell: int, unnamed: int = 0) -> of.Cell:
    return of.Cell(T0 + timedelta(minutes=minute), 1, "GCQ4", 2350.0, 2351.0, 2349.0, 2350.5, buy, sell, unnamed, 1)


BUYING = [cell(i, 9, 1) for i in range(20)]
SELLING = [cell(i, 1, 9) for i in range(20)]
EVEN = [cell(i, 5, 5) for i in range(20)]


def judge(cells: list[of.Cell], action: str = "BUY", at: datetime = AT, *, decided: datetime = AT, expires: datetime | None = None,
          **more: Any) -> ff.Judgement:  # fmt: skip
    return ff.judge(ff.Signal("r1", action, decided, expires), cells, at, **{"engine": "intraday", "source": "synthetic", **more})


@pytest.mark.parametrize(
    ("cells", "action", "rule", "verdict", "reason"),
    [
        (BUYING, "BUY", "veto", "keep", "flow_with"), (SELLING, "SELL", "veto", "keep", "flow_with"),
        (BUYING, "SELL", "veto", "veto", "flow_against"), (SELLING, "BUY", "veto", "veto", "flow_against"),
        (EVEN, "BUY", "veto", "keep", "flow_silent"), (EVEN, "BUY", "confirm", "veto", "flow_not_with"),
        (BUYING, "BUY", "confirm", "keep", "flow_with"), (BUYING, "SELL", "confirm", "veto", "flow_against"),
        (SELLING, "HOLD", "veto", "no_opinion", "not_a_trade"), ([], "BUY", "confirm", "no_opinion", "flow_unavailable"),
        ([cell(i, 1, 1, 9) for i in range(20)], "BUY", "confirm", "no_opinion", "flow_unavailable"),
        (SELLING[10:], "BUY", "veto", "no_opinion", "flow_unavailable"),  # younger than the window
    ],
)  # fmt: skip
def test_every_verdict_has_its_reason(cells: list[of.Cell], action: str, rule: str, verdict: str, reason: str) -> None:
    found = judge(cells, action, rule=rule)
    assert (found.verdict, found.reason) == (verdict, reason)
    assert (found.flow_side is None) == (verdict == "no_opinion")


def test_old_flow_is_stale_and_never_a_veto() -> None:
    late = AT + timedelta(minutes=5)
    found = judge(SELLING, at=late, decided=late)
    assert (found.verdict, found.reason, found.flow_side) == ("no_opinion", "flow_stale", None) and found.flow_as_of


def test_a_signal_expires_by_its_own_end_and_by_the_flow_window() -> None:
    assert judge(SELLING, expires=AT).reason == "signal_expired"
    assert judge(SELLING, expires=AT + timedelta(seconds=1)).reason == "flow_against"
    more = [cell(i, 1, 9) for i in range(40)]
    for minutes, reason in ((14, "flow_against"), (15, "signal_expired")):
        assert judge(more, at=AT + timedelta(minutes=minutes), expires=AT + timedelta(hours=4)).reason == reason
    assert judge(more, at=AT + timedelta(minutes=5), engine="scalping").reason == "signal_expired"


def test_nothing_that_arrives_later_changes_a_verdict() -> None:
    before = judge(BUYING)
    assert judge([*BUYING, *(cell(i, 0, 500) for i in range(20, 60))]) == before
    # the minute that has just ended counts only after the delivery delay
    edge = T0 + timedelta(minutes=20)
    turned = [*EVEN[:19], cell(19, 0, 900)]
    assert judge(turned, at=edge + timedelta(seconds=1), decided=edge).reason == "flow_silent"
    assert judge(turned, at=edge + timedelta(seconds=2), decided=edge).reason == "flow_against"


def test_it_agrees_with_the_offline_replay_and_feeds_the_same_judge() -> None:
    rng = random.Random(5)
    cells = [cell(i, rng.randint(0, 9), rng.randint(0, 9)) for i in range(400) if rng.random() > 0.02]
    found = [Decision(f"d{k}", T0 + timedelta(minutes=k, seconds=rng.randint(0, 59)), 2350.0, 2350.3, 1.0,
                      {cv.SYSTEM: Vote("ok", rng.choice(("BUY", "SELL")))}, {15: (2351.0, 2351.3), 60: (2349.0, 2349.3)}) for k in range(5, 420, 3)]  # fmt: skip
    for engine in cr.WINDOW:
        judged = [judge(cells, str(d.votes[cv.SYSTEM].action), d.t0, decided=d.t0, engine=engine) for d in found]
        judged = [dataclasses.replace(j, signal=dataclasses.replace(j.signal, run_id=d.run_id)) for j, d in zip(judged, found, strict=True)]
        assert ff.sides(judged) == cr.flow_sides(found, cells, engine, comex.ASSUMED_DELAY)
        assert {j.verdict for j in judged} == {"keep", "veto", "no_opinion"}
    out = cv.evaluate(cv.with_flow(found, ff.sides(judged)), "intraday", resamples=50)
    assert out["restrictions"]["fusion_change"] is False
    said = ff.counts(judged)
    assert said["judged"] == len(found) == sum(said["reasons"].values()) and 0 < said["coverage"] < 1 and said["usefulness"] == "not measured"


def test_a_missing_opinion_is_never_read_as_a_silent_flow() -> None:
    assert ff.sides([judge([])]) == {} and ff.sides([judge(EVEN)]) == {"r1": 0}
    assert ff.counts([judge([], "HOLD")])["coverage"] is None
    with pytest.raises(ValueError, match="twice"):
        ff.sides([judge(EVEN), judge(EVEN)])
    with pytest.raises(ValueError, match="one sample"):
        ff.counts([judge(EVEN), judge(EVEN, rule="confirm")])


def test_the_record_holds_no_trade_and_no_flow_figure() -> None:
    record = judge(SELLING).record()
    assert json.loads(json.dumps(record)) == record
    assert (record["action"], record["verdict"], record["reason"], record["acts"]) == ("BUY", "veto", "flow_against", False)
    assert not any(record["restrictions"].values()) and record["protocol_sha256"] == cv.protocol_sha256()
    named = {f.name for c in (ff.Signal, ff.Judgement) for f in dataclasses.fields(c)} | set(record)
    assert not [n for n in named if any(w in n for w in ("volume", "size", "price", "stop", "lot", "imbalance", "profile", "contract"))]


def test_real_data_are_refused_until_live_use_is_granted(monkeypatch: pytest.MonkeyPatch) -> None:
    assert comex.GRANTS[ff.USE] is None
    for source in ("authorized_dev", "real", ""):
        with pytest.raises(comex.ComexClosed, match="automated_trading"):
            judge(BUYING, source=source, authorization_ref="x")
    monkeypatch.setitem(comex.GRANTS, ff.USE, "letter")  # the grant opens one gate: the period and its reference stay
    with pytest.raises(comex.DataGateClosed):
        judge(BUYING, source="authorized_dev")
    protected = datetime(2026, 8, 12, 13, tzinfo=UTC)
    with pytest.raises(comex.ComexClosed):
        judge(BUYING, at=protected, decided=protected)  # also under the word "synthetic"


@pytest.mark.parametrize(
    ("change", "match"),
    [({"rule": "reverse"}, "unknown rule"), ({"engine": "swing"}, "unknown rule or engine"), ({"action": "CLOSE"}, "unknown action"),
     ({"delay": timedelta(seconds=-1)}, "negative delay"), ({"decided": AT + timedelta(seconds=1)}, "before the decision"),
     ({"decided": AT.replace(tzinfo=None)}, "without a zone")],
)  # fmt: skip
def test_what_it_does_not_know_is_refused(change: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        judge(BUYING, **change)


def test_no_module_of_the_system_imports_it() -> None:
    own = ROOT / "packages/maq-api/src/maq_api/intelligence/flow_filter.py"
    places = [ROOT / p for p in ("packages", "agents", "fusion", "scripts", "research_engine", "learning")]
    users = [p for place in places if place.is_dir() for p in place.rglob("*.py") if "tests" not in p.parts and p != own and "flow_filter" in p.read_text()]
    assert users == []

"""techi-generator/9: mechanisms read from the rules, the objective check, the rule screen before a backtest, the learning
history across timeframes and the open slots. Every model answer is a fake; no paid call, no protected data."""

from __future__ import annotations

import hashlib
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import anthropic
import pytest
from sqlalchemy import select

from maq_api.db.models import FactoryCandidate, FactoryGenerationRun, ResearchJob
from maq_api.factory import campaign as fc
from maq_api.factory import candidates as cands
from maq_api.factory import generator, generator_v9, mechanisms, mt5_export, timeframes, wire_v8
from maq_api.factory.spec import load
from maq_api.research import (
    campaigns,
    firewall,
    history_v2,
    objective_check,
    qualification,
    rule_screen,
    screening,
)
from maq_api.services import config_versions as cv

from .test_factory_generator import FakeModel, answer
from .test_factory_mtf_campaign import _db
from .test_research_factory_integration import (
    MODEL,
    _ai,
    _body,
    _child_pre,
    _start,
    _state,
    _tick,
    world,  # noqa: F401
)
from .test_research_rc2_corrective import _icm
from .test_ws_de_generator_v8 import v3_proposal

RULE = "fixed_+02"
INDICATORS = {"ema20": {"kind": "ema", "source": "close", "period": 20}, "ema50": {"kind": "ema", "source": "close", "period": 50},
              "rsi14": {"kind": "rsi", "source": "close", "period": 14}, "atr14": {"kind": "atr", "period": 14}}  # fmt: skip
WIDE = {"indicators": ["atr14", "adx14", "ema20"],
        "entries": [{"side": "buy", "all": [{"op": "gt", "left": "adx14", "right": 5}, {"op": "gt", "left": "close", "right": "ema20"}]},
                    {"side": "sell", "all": [{"op": "gt", "left": "adx14", "right": 5}, {"op": "lt", "left": "close", "right": "ema20"}]}],
        "exits": {"stop_loss_atr": 1.5, "take_profit_atr": 2.0, "max_bars": 1}}  # fmt: skip


def _slots(*items: dict[str, Any]) -> list[str]:
    base = {"mechanism": "session breakout", "reason": "already_tested", "detail": "Tested four times, no edge before costs."}
    return ["{reason} | {mechanism} | - | {detail}".format(**{**base, **x}) for x in items]


def _with_slots(text: str, *items: dict[str, Any]) -> str:
    return json.dumps({**json.loads(text), "open_slots": _slots(*items)})


# --------------------------------------------------------------------------- 1. mechanisms
def _spec(entries: list[dict[str, Any]], exits: dict[str, Any] | None = None, **over: Any) -> dict[str, Any]:
    kinds = {**INDICATORS, "bb20_lower": {"kind": "bollinger", "source": "close", "period": 20, "k": 2.0, "band": "lower"},
             "zscore20": {"kind": "zscore", "source": "close", "period": 20}}  # fmt: skip
    return {"indicators": kinds, "entries": entries, "exits": exits or {"stop_loss_atr": 1.5, "max_bars": 12}, **over}


def test_the_mechanism_comes_from_the_rules_and_one_notation_reads_as_another() -> None:
    a = _spec([{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema20"}, {"op": "lt", "left": "rsi14", "right": 30}]}])
    b = _spec([{"side": "buy", "all": [{"op": "lt", "left": "rsi14", "right": 30}, {"op": "lt", "left": "ema20", "right": "close"}]}])
    assert mechanisms.rule_identity(a) == mechanisms.rule_identity(b)
    assert mechanisms.classify(a)["signature"] == mechanisms.classify(b)["signature"]
    other = _spec([{"side": "buy", "all": [{"op": "lt", "left": "rsi14", "right": 35}, {"op": "lt", "left": "ema20", "right": "close"}]}])
    assert mechanisms.rule_identity(other) != mechanisms.rule_identity(a)
    # a label never changes what the rules are
    assert mechanisms.classify({**a, "family": "breakout"})["key"] == mechanisms.classify(a)["key"]


def test_a_low_zscore_is_the_same_mechanism_as_a_close_below_the_band() -> None:
    band = _spec([{"side": "buy", "all": [{"op": "lt", "left": "close", "right": "bb20_lower"}]}])
    score = _spec([{"side": "buy", "all": [{"op": "lt", "left": "zscore20", "right": -2.0}]}])
    assert mechanisms.classify(band)["core"] == mechanisms.classify(score)["core"] == ["band_fade"]


def test_the_earlier_classifier_is_unchanged_and_never_mixed() -> None:
    spec = _spec([{"side": "buy", "all": [{"op": "lt", "left": "close", "right": "bb20_lower"}]}])
    old = cands.mechanism_signature(spec)
    assert "classifier" not in old and cands.mechanism_signature(spec, 1) == old
    assert cands.mechanism_signature(spec, 3)["classifier"] == mechanisms.CLASSIFIER
    assert campaigns.classifier_of({"generation": {"generator": "techi-generator/8"}}) == 1
    assert campaigns.classifier_of({"generation": {"generator": "techi-generator/9"}}) == 3


def test_every_untried_trigger_has_a_meaning() -> None:
    left = mechanisms.untried(["band_fade"])
    assert left and "band_fade" not in left and all(mechanisms.MEANING[t] for t in left)
    assert set(mechanisms.untried(["band_fade"], 4)) - set(left) == {"volatility_cross"} and mechanisms.MEANING["volatility_cross"]


BREAK = {"hh20": {"kind": "highest", "source": "high", "period": 20, "exclude_current": True},
         "atr14_sma50": {"kind": "sma", "source": "atr14", "period": 50},
         "bb20_mid": {"kind": "bollinger", "source": "close", "period": 20, "band": "mid"}}  # fmt: skip


@pytest.mark.parametrize(("rules", "three", "four"), [
    # AQ #38, ce157f10: the crossing of the average volatility opens the trade, the bar's shape only gives the side
    ([("atr14", "cross_above", (1.2, "atr14_sma50")), ("close", "gt", "open")], ["candle_structure"], ["volatility_cross"]),
    ([("atr14", "gt", (1.2, "atr14_sma50")), ("close", "gt", "open")], ["candle_structure"], ["candle_structure"]),  # a state
    # AQ #38, 9a1277fe: bought 0.4 % below the average
    ([("close", "cross_below", (0.996, "ema20"))], ["ma_cross"], ["average_fade"]),
    ([("ema20", "cross_above", (1 / 0.996, "close"))], ["ma_cross"], ["average_fade"]),  # the same rule, written the other way
    ([("close", "cross_above", (1.004, "ema20"))], ["ma_cross"], ["ma_cross"]),
    ([("close", "cross_above", "ema20")], ["ma_cross"], ["ma_cross"]),
    ([("low", "lt", "bb20_mid"), ("close", "gt", "open")], ["candle_structure"], ["pullback_touch"]),  # as with sma20
    # a level is lost only by a price that went beyond it
    ([("open", "lt", "hh20"), ("close", "gt", "hh20")], ["failed_break"], ["breakout_level"]),
    ([("close", "gt", (0.998, "hh20")), ("close", "lt", "hh20"), ("rsi14", "cross_above", 50)], ["failed_break", "oscillator"], ["oscillator"]),
    ([("high", "gt", "hh20"), ("close", "lt", "hh20")], ["failed_break"], ["failed_break"]),
])  # fmt: skip
def test_classifier_4_names_the_trigger_and_3_keeps_its_names(rules: list[tuple[Any, ...]], three: list[str], four: list[str]) -> None:
    conds = [{"op": op, "left": a, "right": {"factor": b[0], "of": b[1]} if isinstance(b, tuple) else b} for a, op, b in rules]
    spec = _spec([{"side": "buy", "all": conds}])
    spec["indicators"].update(BREAK)
    old, new = cands.mechanism_signature(spec, 3), cands.mechanism_signature(spec, 4)
    assert (old["core"], new["core"]) == (three, four)
    assert (old["classifier"], new["classifier"]) == (3, 4) and old["signature"] != new["signature"] and old["rules"] == new["rules"]


def test_the_signatures_of_classifier_3_are_pinned() -> None:
    spec = _spec([{"side": "buy", "all": [{"op": "cross_below", "left": "close", "right": {"factor": 0.996, "of": "ema20"}}]}])
    found = mechanisms.classify(spec)
    assert (found["key"], found["signature"], found["variant_signature"]) == ("ma_cross|time", "977a13b3bc8b3d56", "0fb7d2b4d48a0bfb")
    with pytest.raises(ValueError):
        mechanisms.classify(spec, 5)


def test_the_learning_page_names_every_version_with_one_classifier() -> None:
    from types import SimpleNamespace

    from maq_api.routes.research_learning import _version_facts

    spec = _spec([{"side": "buy", "all": [{"op": "cross_below", "left": "close", "right": {"factor": 0.996, "of": "ema20"}}]}])
    rows = SimpleNamespace(tuples=lambda: SimpleNamespace(all=lambda: [("a", spec), ("b", {"indicators": 1})]))
    # the campaign recorded the name of classifier 3; an unreadable or missing specification is never guessed
    contents = [("rc-1", {"generated": [{"version": "a", "mechanism": {"key": "ma_cross|time", "classifier": 3}}]})]
    found = _version_facts(SimpleNamespace(execute=lambda _q: rows), contents, {"a": {}, "b": {}, "c": {}}, {}, {})
    assert {v: f["mechanism"] for v, f in found.items()} == {"a": "average_fade|time", "b": "unknown", "c": "unknown"}


def test_a_campaign_keeps_the_classifier_it_was_recorded_with() -> None:
    nine = {"generator": "techi-generator/9"}
    assert campaigns.classifier_of({"generation": {**nine, "classifier": 4}}) == 4
    assert campaigns.classifier_of({"generation": {"generator": "techi-generator/8", "classifier": 4}}) == 1  # and refused at creation


@pytest.mark.parametrize("classifier", [None, 3])
def test_a_new_campaign_and_its_requests_use_classifier_4(world: dict[str, Any], classifier: int | None) -> None:  # noqa: F811
    from .test_research_factory_integration import _child_pre

    w = world
    key = _start(w, generation=_new(w, **({"classifier": classifier} if classifier else {})), limits=_limits())
    _tick(w, key)
    assert _store(w, key, FakeModel(answer(v3_proposal(**WIDE))))["status"] == "done"
    state, pre, used = _state(w, key), _child_pre(w, key), classifier or 4
    assert state["generation"]["classifier"] == campaigns.classifier_of(state) == used
    assert pre.get("classifier") == (4 if used == 4 else None) and ("classifier" in pre) == (used == 4)
    with _db(w["client"]).session() as db:
        spec = campaigns._spec_of(db, state["generated"][0]["version"])
        assert spec is not None and state["generated"][0]["mechanism"]["signature"] == mechanisms.classify(spec, used)["signature"]
        row = db.scalars(select(FactoryCandidate).order_by(FactoryCandidate.id.desc())).first()
        assert row is not None and row.research["mechanism"]["classifier"] == used
        for bad in ({"classifier": 5}, {"classifier": 4, "generator": "techi-generator/8"}):
            with pytest.raises(cv.VersionError, match="classifier"):
                campaigns._validate_generation(_new(w, **{"generator": "techi-generator/9", **bad}), db)


# --------------------------------------------------------------------------- 2. the objective
BOUNDS = {"stop_loss_atr": [0.5, 5.0], "take_profit_atr": [0.5, 10.0], "max_bars": [1, 24]}
COSTS = {"15m": {"round_trip_to_median_abs_move": 0.32, "round_trip_to_median_abs_move_stress": 0.7},
         "240m": {"round_trip_to_median_abs_move": 0.05, "round_trip_to_median_abs_move_stress": 0.1}}  # fmt: skip


@pytest.mark.parametrize(("text", "code"), [
    ("Hold every trade for at least 4 hours and close every trade within 60 minutes.", "hold_contradiction"),
    ("Trade gold. Keep each position open for at least 3 bars. Close all trades within 1.5 hours.", "hold_contradiction"),
    ("Hold each trade for at least 36 hours.", "hold_above_bounds"),
    ("Close every trade within 15 minutes.", "hold_below_bounds"),
])  # fmt: skip
def test_only_a_limit_on_every_trade_that_no_candidate_can_keep_is_refused(text: str, code: str) -> None:
    found = objective_check.check(text, timeframe="H1", exit_bounds=BOUNDS, costs=COSTS, time_limit_required=True)
    assert [x["code"] for x in found["refusals"]] == [code]
    assert found["refusals"][0]["text_msg"]["code"] == f"objective.{code}"


@pytest.mark.parametrize("text", [
    "Hold winners for at least 4 hours and close losing trades within 60 minutes.",
    "Hold for at least two hours. Be flat within 30 minutes of the New York close.",
    "Keep at least 4 hours between entries. Close every trade within 60 minutes.",
    "Hold at least 4 bars, exit within 2 bars of an opposite signal.",
    "Fade spikes that end within 30 minutes.",
    "Hold every trade for at least 4 hours unless the trend ends. Close every trade within 60 minutes.",
    "First idea: hold every trade for at least 4 hours. Second idea: close every trade within 60 minutes.",
    "Hold each trade for at least 36 hours using only a trailing stop, no time limit.",
    "Hold positions for at least 36 hours.",
    "Use a trailing stop of 7 ATR or wider.",
])  # fmt: skip
def test_limits_on_different_things_are_a_doubt_never_a_refusal(text: str) -> None:
    found = objective_check.check(text, timeframe="H1", exit_bounds=BOUNDS, costs=COSTS, time_limit_required=True)
    assert found["refusals"] == []


def test_a_long_holding_time_is_only_a_doubt_where_a_trade_needs_no_time_limit() -> None:
    found = objective_check.check("Hold each trade for at least 36 hours.", timeframe="H1", exit_bounds=BOUNDS, costs=COSTS)
    assert found["refusals"] == [] and [x["code"] for x in found["warnings"]] == ["hold_above_bounds"]


@pytest.mark.parametrize("text", [
    "Trade the London open.", "Do not hold for 36 hours or longer.", "Hold for about a day.", "", "Close by the end of the session.",
])  # fmt: skip
def test_what_is_not_understood_or_negated_never_refuses(text: str) -> None:
    assert objective_check.check(text, timeframe="H1", exit_bounds=BOUNDS, costs=COSTS)["refusals"] == []


def test_an_unlikely_move_or_heavy_cost_is_a_warning_with_its_numbers() -> None:
    found = objective_check.check("Close within 15 minutes; expect a move of five times the cost.", timeframe="M5",
                                  exit_bounds={**BOUNDS, "max_bars": [1, 288]}, candidates=3, costs=COSTS)  # fmt: skip
    assert found["refusals"] == []
    assert {x["code"] for x in found["warnings"]} == {"move_rarely_reaches_cost_multiple", "cost_heavy"}
    ideas = objective_check.check("Propose five strategies.", timeframe="M5", exit_bounds=BOUNDS, candidates=3)
    assert [x["code"] for x in ideas["warnings"]] == ["more_ideas_than_slots"] and ideas["costs_checked"] is False


# --------------------------------------------------------------------------- 3. the rule screen
EXPORT = _icm(n=6000, end=datetime(2024, 3, 8, 20, 0, tzinfo=UTC))
SHA = hashlib.sha256(EXPORT).hexdigest()


def _template(name: str) -> dict[str, Any]:
    import yaml

    root = Path(__file__).resolve().parents[3] / "config/strategies"
    return dict(yaml.safe_load((root / name).read_text()))


def _rules(entries: list[dict[str, Any]], timeframe: str = "M15", **over: Any) -> dict[str, Any]:
    spec = _template(f"SF-XAU-{timeframe}-MOM-001.v0.{5 if timeframe == 'M5' else 4}.yaml")
    spec.pop("filters", None)
    return {**spec, "format": "techi-strategy/3", "entries": entries, **over}


CROSS = [{"side": "buy", "all": [{"op": "cross_above", "left": "ema20", "right": "ema50"}]},
         {"side": "sell", "all": [{"op": "cross_below", "left": "ema20", "right": "ema50"}]}]  # fmt: skip
DIP = [{"side": "buy", "all": [{"op": "gt", "left": "ema20", "right": "ema50"}, {"op": "between", "left": "rsi14", "low": 35, "high": 50, "bounds": "exclusive"}]},
       {"side": "sell", "all": [{"op": "lt", "left": "ema20", "right": "ema50"}, {"op": "between", "left": "rsi14", "low": 50, "high": 65, "bounds": "exclusive"}]}]  # fmt: skip


BOTH = [{"side": "buy", "all": [{"op": "gt", "left": "rsi14", "right": 40}]}, {"side": "sell", "all": [{"op": "lt", "left": "rsi14", "right": 60}]}]
HOURS = {"time_window": [{"clock": "utc", "start": "07:00", "end": "12:00"}]}


@pytest.mark.parametrize("timeframe", ["M5", "M15", "H1"])
@pytest.mark.parametrize(("entries", "over"), [(CROSS, {}), (DIP, {}), (DIP, {"filters": HOURS}), (BOTH, {"entry_conflict": "abstain"})],
                         ids=["cross", "dip", "hours", "abstain"])  # fmt: skip
def test_every_trade_of_the_engine_is_a_signal_of_the_screen(entries: list[dict[str, Any]], over: dict[str, Any], timeframe: str) -> None:
    from research_engine import engine

    spec = load(_rules(entries, timeframe, **over))
    bars = rule_screen.frame(EXPORT, sha256=SHA, rule=RULE, timeframe=timeframe)
    source = timeframes.source_bars(mt5_export.parse(EXPORT), RULE)
    built = list(source) if timeframe == "M5" else timeframes.aggregate(list(source), timeframe, dataset_sha256=SHA, rule=RULE).bars
    assert [b.time for b in built] == bars.times
    if timeframe == "H1":  # the export is shorter than the hourly warm-up: a fixed random walk of 1,500 bars instead
        rng, price, rows = random.Random(7), 2000.0, []
        for _ in range(1500):
            moves = [price, *(price + rng.gauss(0, 2) for _ in range(3))]
            rows.append({"open": price, "high": max(moves), "low": min(moves), "close": moves[-1]})
            price = moves[-1]
        times = [datetime(2024, 1, 2, tzinfo=UTC) + timedelta(hours=n) for n in range(len(rows))]
        bars = rule_screen.Frame("H1", 60, RULE, times, {k: [x[k] for x in rows] for k in rule_screen.PRICES})
    found = rule_screen.signals(spec, bars, rule_screen._Indicators(bars), bars.times[0], datetime(2024, 4, 1, tzinfo=UTC))
    contract = engine.Contract(tick_size=0.01, tick_value=1.0, volume_min=0.0001, volume_step=0.0001, point=0.01, contract_size=100.0)
    priced = [engine.Bar(time=t, **{k: bars.prices[k][i] for k in rule_screen.PRICES}, spread=0.2) for i, t in enumerate(bars.times)]
    trades = engine.run(spec, priced, contract, engine.Costs()).trades
    assert trades and all(found.get(t.signal_index) == t.side for t in trades)
    assert len(found) >= len(trades)  # an upper limit, so "too few signals" is a proof


def test_a_signal_never_reads_a_later_bar() -> None:
    spec = load(_rules(DIP))
    whole = rule_screen.frame(EXPORT, sha256=SHA, rule=RULE, timeframe="M15")
    cut = 900
    part = rule_screen.Frame(whole.timeframe, whole.minutes, whole.rule, whole.times[:cut],
                             {k: v[:cut] for k, v in whole.prices.items()})  # fmt: skip
    end = datetime(2024, 4, 1, tzinfo=UTC)
    full = rule_screen.signals(spec, whole, rule_screen._Indicators(whole), whole.times[0], end)
    early = rule_screen.signals(spec, part, rule_screen._Indicators(part), part.times[0], end)
    assert early == {t: s for t, s in full.items() if t < cut - 1}


def test_a_small_series_store_changes_no_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    bars = rule_screen.frame(EXPORT, sha256=SHA, rule=RULE, timeframe="M15")
    end = datetime(2024, 4, 1, tzinfo=UTC)
    whole = [rule_screen.signals(load(_rules(e)), bars, rule_screen._Indicators(bars), bars.times[0], end) for e in (CROSS, DIP)]
    monkeypatch.setattr(rule_screen, "MAX_CACHED", 2 * len(bars.times))
    small = rule_screen._Indicators(bars)
    assert [rule_screen.signals(load(_rules(e)), bars, small, bars.times[0], end) for e in (CROSS, DIP)] == whole
    assert len(small.cache) == 2


def test_any_rule_besides_the_signals_makes_two_versions_differ() -> None:
    base = _rules(DIP)
    assert rule_screen._rest(base) == rule_screen._rest({**base, "strategy_id": "SF-XAU-OTHER", "version": "9.9", "description": "x"})
    once = [{**DIP[0], "once_per": "leg"}, DIP[1]]
    for other in ({"entries": once}, {"costs": {**(base.get("costs") or {}), "spread_statistics": {"window_days": 9}}},
                  {"exits": {**base["exits"], "max_bars": 7}}, {"entry_conflict": "abstain"}):  # fmt: skip
        assert rule_screen._rest({**base, **other}) != rule_screen._rest(base), other


def test_the_screen_refuses_other_bytes_and_protected_data() -> None:
    with pytest.raises(rule_screen.ScreenError, match="does not hash"):
        rule_screen.frame(EXPORT, sha256="0" * 64, rule=RULE, timeframe="M15")
    late = _icm(n=300, end=datetime(2026, 8, 12, 12, 0, tzinfo=UTC))
    with pytest.raises(rule_screen.ScreenError, match="not development data"):
        rule_screen.frame(late, sha256=hashlib.sha256(late).hexdigest(), rule=RULE, timeframe="M15")


def _ask(tmp_path: Path, candidates: list[Any], earlier: list[Any], need: int = 100) -> dict[str, Any]:
    path = tmp_path / SHA
    path.write_bytes(EXPORT)
    window = ["2024-02-19T00:00:00+00:00", "2024-03-08T00:00:00+00:00"]

    def item(name: str, spec: dict[str, Any]) -> dict[str, Any]:
        return {"id": name, "spec": spec, "window": window}

    request = {"dataset": SHA, "rule": RULE, "timeframe": "M15", "min_trades": need,
               "candidates": [item(k, v) for k, v in candidates], "earlier": [item(k, v) for k, v in earlier]}  # fmt: skip
    return {x["id"]: x for x in rule_screen.run(request, path)["candidates"]}


def test_a_repeat_is_named_and_only_the_very_same_trades_are_proven(tmp_path: Path) -> None:
    base, wider = _rules(DIP), _rules(DIP, exits={**_rules(DIP)["exits"], "stop_loss_atr": 3.0})
    found = _ask(tmp_path, [("same", base), ("wider", wider), ("cross", _rules(CROSS))], [("a" * 64, base)], need=20)
    assert found["same"]["nearest"][0]["same_trades"] is True and found["same"]["repeat"] is True
    assert found["wider"]["nearest"][0]["share"] == 1.0 and found["wider"]["repeat"] is True
    assert next(n for n in found["wider"]["nearest"] if n["id"] == "a" * 64)["same_trades"] is False
    assert found["cross"]["repeat"] is False

    def judged(name: str, same: set[str]) -> dict[str, Any]:
        return screening.judge(found[name], base, minutes=15, proven=same, noted=[], costs=None)

    assert [x["code"] for x in judged("same", {"a" * 64})["refused"]] == ["same_trades"]
    assert judged("same", set())["refused"] == []  # evaluated on other data only: not proven here, a warning
    assert [x["code"] for x in judged("same", set())["warnings"]] == ["repeats_signals"]
    assert judged("wider", {"a" * 64})["refused"] == []
    found["cross"]["needed"] = found["cross"]["signals"]  # exactly enough is possible, one fewer is not
    assert judged("cross", set())["refused"] == []
    found["cross"]["needed"] += 1
    assert [x["code"] for x in judged("cross", set())["refused"]] == ["too_few_signals"]


def test_a_candidate_the_screen_cannot_read_goes_on() -> None:
    out = screening.judge({"checked": False, "reason": "x"}, _rules(DIP), minutes=15, proven=set(), noted=[], costs=None)
    assert out["refused"] == [] and [x["code"] for x in out["warnings"]] == ["not_checked"]


# --------------------------------------------------------------------------- 4. the prompt and the answer
def test_the_prompt_shows_short_ids_that_lead_back_to_one_record() -> None:
    a, b = "ab" * 32, "abababab" + "cd" * 28
    text = generator_v9.shorten(f"{a} {b} {a}")
    assert a not in text and b not in text
    refs = generator_v9.resolve(text, [{"x": [a]}, {"y": b}])
    assert sorted(v for v in refs.values() if v) == sorted([a, b])  # two ids with one beginning stay two


def test_the_system_prompt_states_one_rule_per_question() -> None:
    for tf in generator.GENERATOR_TIMEFRAMES_MTF:
        new, old = generator.system_for("techi-generator/9", tf), generator.system_v8(tf)
        assert len(new) < len(old) / 2 and "open_slots" in new


@pytest.mark.parametrize("rows", [None, "text", [1, {}], ["because | x | - | d"], ["cost | x | -"], ["cost | x | - | "]])
def test_a_malformed_open_slot_is_counted_never_a_refusal(rows: Any) -> None:
    out = generator_v9.open_slots({"open_slots": rows}, ["mr:x"], 3, 1)
    assert out["open"] == [] and out["unexplained"] == 2


def test_an_open_slot_text_keeps_every_field() -> None:
    rows = ["cost | gap fade | mr:x | Pays 2 | 3 times the spread.", "no_evidence|drift| #12345678 |Nothing.", "other | x | - | y"]
    out = generator_v9.open_slots({"open_slots": rows}, ["mr:x"], 3, 0)
    assert out["unreadable"] == out["unexplained"] == 0
    assert out["open"][0] == {"mechanism": "gap fade", "reason": "cost", "detail": "Pays 2 | 3 times the spread.",
                              "evidence_ref": "mr:x", "evidence_known": True}  # fmt: skip
    assert [(x["evidence_ref"], x["evidence_known"]) for x in out["open"][1:]] == [("#12345678", False), (None, None)]


EXPLAINED = [f"{k}: The parent rule loses because of this, as text {i}: see the record." for i, k in enumerate(wire_v8.EXPLANATION_FIELDS)]


def test_the_explanation_texts_are_read_by_name_and_never_repaired() -> None:
    assert generator_v9.to_wire_v8({"explanation": []})["explanation"] == {"provided": False, **dict.fromkeys(wire_v8.EXPLANATION_FIELDS, "")}
    got = generator_v9.to_wire_v8({"family": "x", "explanation": EXPLAINED[::-1]})
    assert got["family"] == "x" and got["explanation"]["provided"] is True
    assert got["explanation"]["observed_problem"].endswith("as text 0: see the record.")
    for bad in (None, "text", [1], EXPLAINED[:4], [*EXPLAINED, EXPLAINED[0]], ["because: x", *EXPLAINED[1:]], ["no name", *EXPLAINED[1:]]):
        with pytest.raises(wire_v8.WireError, match="explanation"):
            generator_v9.to_wire_v8({"explanation": bad})


def test_a_candidate_in_the_new_form_means_exactly_what_it_meant_in_the_earlier_one() -> None:
    canonical = cands.AiCandidateV8.model_validate(v3_proposal(explanation={
        k: f"Point {i} of the structural change." for i, k in enumerate(wire_v8.EXPLANATION_FIELDS)})).model_dump()  # fmt: skip
    old = wire_v8.to_wire(canonical)
    new = {**old, "explanation": [f"{k}: {v}" for k, v in old["explanation"].items() if k != "provided"]}
    operands = {"close", *canonical["indicators"], *cands.PRICE_V6, *cands.VOLATILITY_V3, *cands.OSCILLATORS_V8, *cands.UNITLESS_V8}
    assert generator_v9.to_wire_v8(new) == old
    assert wire_v8.to_canonical(generator_v9.to_wire_v8(new), operands) == wire_v8.to_canonical(old, operands)


GRAMMAR_400 = ("Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', 'message': 'The compiled grammar is "
               "too large, which would cause performance issues. Simplify your tool schemas or reduce the number of strict tools.'}}")  # fmt: skip


@pytest.mark.parametrize("name", ["SF-XAU-M5-MOM-001.v0.5.yaml", "SF-XAU-M15-MOM-001.v0.4.yaml", "SF-XAU-H1-MOM-001.v0.4.yaml"])
def test_the_answer_schema_stays_below_the_one_the_provider_accepted(name: str) -> None:
    """rc-0035 and rc-0060: "The compiled grammar is too large". The limit is not published, no free check compiles a schema,
    so the /8 schema (accepted for M5, M15 and H1: rc-0059, rc-0058, rc-0057) is the measure, and a changed shape needs
    one real call before a release."""
    allowed = cands.allowed_values_v9(_template(name), fc.PARITY_INDICATORS, {
        "stop_loss_atr": [0.5, 5.0], "take_profit_atr": [0.5, 10.0], "max_bars": [1, 96]}, 3)  # fmt: skip
    new, accepted = (generator_v9.shape(anthropic.transform_schema(x.contract(allowed))) for x in (generator_v9, wire_v8))
    assert all(new[k] <= accepted[k] for k in accepted) and new["nodes"] < accepted["nodes"], (new, accepted)
    assert new["optional"] == new["unions"] == 0
    assert {k: v for k, v in new.items() if k != "enum_values"} == generator_v9.PROVEN_SHAPE, (
        "the answer schema changed: prove it with one real call, then record the new shape")


def test_a_refused_schema_is_a_technical_failure_and_teaches_nothing(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    key = _start(w, generation=_new(w), limits=_limits())
    _tick(w, key)
    model = FakeModel(RuntimeError(GRAMMAR_400))
    assert _store(w, key, model)["status"] == "failed"
    for _ in range(3):
        _tick(w, key)
    state = _state(w, key)
    out = state["outcome"]
    assert model.calls == 1 and state["status"] == "completed"  # never asked again on its own
    assert out["result"] == "INCONCLUSIVE" and out["evaluation"] == "completed_with_technical_errors"
    assert out["rejected"] == out["candidates"] == [] and out["evaluations"] == {} and state["generated"] == []
    [failure] = out["technical_failures"]
    assert failure["kind"] == "technical" and failure["code"] == "generation_failed" and "grammar is too large" in failure["detail"]
    view = campaigns.outcome_view(out, "completed", [], state["ai"])
    assert view is not None and view["result"] == "INCONCLUSIVE"
    with _db(w["client"]).session() as db:  # nothing a later campaign could read as a lesson, a tested or a stopped idea
        assert db.scalars(select(FactoryCandidate)).all() == [] and db.scalars(select(ResearchJob)).all() == []
        assert history_v2.collect(db, "rc-9999", "XAUUSD") == [] and history_v2.not_tested(db, "rc-9999", "M15") == []


def _new(w: dict[str, Any], **over: Any) -> dict[str, Any]:
    return {"model": MODEL, "templates": [w["m15"]], **over}


def _limits(n: int = 3) -> dict[str, Any]:
    return {"max_generated": n, "max_iterations": 0, "max_backtests": 40, "max_duration_hours": 24, "max_ai_usd": 1.0}


def _store(w: dict[str, Any], key: str, model: Any) -> dict[str, Any]:
    return campaigns.ai_step(_db(w["client"]).session, key, lambda name: model, store=w["store"].root)


def test_an_answer_without_an_idea_is_valid_and_its_reasons_are_kept(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    key = _start(w, generation=_new(w), limits=_limits())
    _tick(w, key)
    model = FakeModel(_with_slots(answer(), {}, {"mechanism": "gap fade", "reason": "not_expressible"}))
    out = _store(w, key, model)
    assert out["status"] == "done" and out["versions"] == [] and model.calls == 1
    [req] = _state(w, key)["ai"]
    assert req["open_slots"]["asked"] == 3 and req["open_slots"]["proposed"] == 0
    assert [x["reason"] for x in req["open_slots"]["open"]] == ["already_tested", "not_expressible"]
    assert req["open_slots"]["unexplained"] == 1 and "screen" not in req  # nothing to screen
    pre = _child_pre(w, key)
    assert pre["generator"]["version"] == "techi-generator/9"
    assert pre["generator"]["response_contract"] == generator_v9.WIRE_FORMAT
    assert model.prompts[0][0] == generator.system_for("techi-generator/9", "M15")


def test_the_screen_stops_an_idea_before_its_backtest_and_the_trial_count_stays(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    key = _start(w, generation=_new(w), limits=_limits())
    _tick(w, key)
    model = FakeModel(_with_slots(answer(v3_proposal(), v3_proposal(**WIDE)), {}))
    out = _store(w, key, model)
    [req] = _state(w, key)["ai"]
    assert out["status"] == "done", out
    assert req["screen"]["status"] == "checked", req["screen"]
    refused = [x for x in req["screen"]["candidates"] if x["refused"]]
    kept = [x for x in req["screen"]["candidates"] if not x["refused"]]
    assert len(refused) == 1 and len(kept) == 1 and len(out["versions"]) == 1
    assert refused[0]["refused"][0]["code"] == "too_few_signals"
    assert refused[0]["signals"] < qualification.min_trades("development_candidate") <= kept[0]["signals"]
    assert req["refusals"]["feasibility"] == 1 and req["open_slots"]["proposed"] == 2
    with _db(w["client"]).session() as db:  # the proposal stays on record, unregistered: no version, so no job and no trial
        rows = db.scalars(select(FactoryCandidate).order_by(FactoryCandidate.id)).all()
        assert [r.status for r in rows] == ["accepted", "accepted"]
        planned, _ = campaigns.plan(db, _state(w, key), w["store"].index())
        assert {p.strategy_version for p in planned} == set(out["versions"])
        found = history_v2.not_tested(db, "rc-9999", "M15")
        assert len(found) == 1 and "needed" in found[0]["stopped"]
        assert history_v2.not_tested(db, "rc-9999", "H1") == []


def test_an_idea_the_screen_stopped_may_be_asked_again(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    for name in ("first", "second"):  # never tested, so never "equivalent to" a known one: the screen decides again
        key = _start(w, name=name, generation=_new(w), limits=_limits())
        _tick(w, key)
        _store(w, key, FakeModel(answer(v3_proposal())))
        [req] = _state(w, key)["ai"]
        assert [x["refused"][0]["code"] for x in req["screen"]["candidates"]] == ["too_few_signals"], (name, req)
        assert req["refusals"]["other_validation"] == 0


def test_same_trades_are_proven_only_by_a_complete_test_under_equal_conditions(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    key = _start(w, name="old", generation=_new(w), limits=_limits())
    _tick(w, key)
    [old] = _store(w, key, FakeModel(answer(v3_proposal(**WIDE))))["versions"]
    child = str(_state(w, key)["ai"][0]["child"])

    def proven(evidence: Any = "ev-1", **development: Any) -> list[str]:
        """What a later campaign (the same candidate asked under another key) may treat as tested alike."""
        with _db(w["client"]).session() as db:
            _, content = campaigns.latest(db, key)
            now = json.loads(json.dumps({**content, "generated": [], "strategies": []}))
            past = json.loads(json.dumps(content))
            past["development"].update(development)
            past["outcome"] = {"evaluations": {old: {"stages": {"development": {"runs": [{"evidence": "ev-0"}, {"evidence": evidence}]}}}}}
            campaigns._write(db, campaigns._owner(db, key), key, past, "test", campaigns.latest(db, key)[0])
            db.flush()
            found = screening._request(db, "rc-9999", now, child)
            db.rollback()
        assert found is not None and [x["id"] for x in found["earlier"]] == [old]  # compared in every case (a warning)
        return list(found["proven"])

    assert proven() == [old]
    assert proven(evidence=None) == []  # a run without evidence: never really tested
    assert proven(cost_profile="0" * 64) == []  # other costs: it could pass here
    with _db(w["client"]).session() as db:  # its own campaign: compared before any outcome is written
        found = screening._request(db, key, campaigns.latest(db, key)[1], child)
    assert found is not None and found["proven"] == [old]


def test_an_explored_candidate_is_never_stopped_as_a_repeat(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    key = _start(w, generation=_new(w), limits=_limits())
    _tick(w, key)
    _store(w, key, FakeModel(answer(v3_proposal(**WIDE))))
    with _db(w["client"]).session() as db:
        content = json.loads(json.dumps(campaigns.latest(db, key)[1]))
        row = db.scalars(select(FactoryCandidate)).one()
        child = str(content["ai"][0]["child"])
        assert screening._request(db, key, content, child)["explored"] == []  # type: ignore[index]
        content["generation"]["hybrid"] = True
        with db.no_autoflush:
            row.research = {**(row.research or {}), "parameter_space": {"parameters": [{}]}}
            assert screening._request(db, key, content, child)["explored"] == [str(row.id)]  # type: ignore[index]
        db.rollback()


def test_a_campaign_without_a_tested_idea_is_inconclusive(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    key = _start(w, generation=_new(w), limits=_limits())
    _tick(w, key)
    _store(w, key, FakeModel(_with_slots(json.dumps({"candidates": []}), {}, {})))
    for _ in range(3):
        _tick(w, key)
    state = _state(w, key)
    assert state["status"] == "completed" and state["outcome"]["result"] == "INCONCLUSIVE"
    view = campaigns.outcome_view(state["outcome"], "completed", [], state["ai"])
    assert view is not None and view["result"] == "INCONCLUSIVE" and "no idea reached a backtest" in view["summary"]


def test_one_template_that_fits_the_objective_is_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    views = {"a": {"refusals": [{"text": "too long"}]}, "b": {"refusals": []}}
    monkeypatch.setattr(campaigns, "objective_view", lambda _s, _g, t, *_: views[t])
    assert campaigns.objective_problem(None, {"templates": ["a", "b"]}) is None  # type: ignore[arg-type]
    assert "too long" in str(campaigns.objective_problem(None, {"templates": ["a"]}))  # type: ignore[arg-type]


def test_without_the_dataset_every_idea_goes_on_with_the_reason(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    key = _start(w, generation=_new(w), limits=_limits())
    _tick(w, key)
    out = _ai(w, key, FakeModel(answer(v3_proposal(), v3_proposal(**WIDE))))
    [req] = _state(w, key)["ai"]
    assert len(out["versions"]) == 2 and req["screen"]["status"] == "not_checked" and "store" in req["screen"]["reason"]
    for g in _state(w, key)["generated"]:
        assert "not_checked" in [x["code"] for x in g["warnings"]]


def test_a_fault_of_the_screen_never_holds_a_paid_answer_back(world: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    w = world
    key = _start(w, generation=_new(w), limits=_limits())
    _tick(w, key)

    def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(screening, "_request", broken)
    out = _store(w, key, FakeModel(answer(v3_proposal(**WIDE))))
    assert out["status"] == "done" and len(out["versions"]) == 1
    assert _state(w, key)["ai"][0]["screen"]["reason"] == "RuntimeError"


def test_a_contradictory_objective_is_refused_at_creation_and_before_a_paid_call(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    bad = "Hold every trade for at least four hours and close every trade within 60 minutes."
    with _db(w["client"]).session() as db:
        with pytest.raises(Exception, match="cannot be met"):
            campaigns.create(db, w["actor"], _body(w, generation=_new(w, objective=bad)))
        with pytest.raises(Exception, match="COMEX data never reach a hosted model"):
            campaigns.create(db, w["actor"], _body(w, generation=_new(w, objective="Follow the flow of GCZ6 in the London session.")))
        # an earlier generator keeps its earlier behaviour
        campaigns.create(db, w["actor"], _body(w, name="v8", generation=_new(w, objective=bad, generator="techi-generator/8")))
    key = _start(w, name="late", generation=_new(w, objective="Trade the London session."), limits=_limits())
    with _db(w["client"]).session() as db:  # a recorded body that became contradictory never reaches the provider
        version, content = campaigns.latest(db, key)
        content = json.loads(json.dumps(content))
        content["generation"]["objective"] = bad
        campaigns._write(db, campaigns._owner(db, key), key, content, "test", version)
    _tick(w, key)
    model = FakeModel(answer(v3_proposal()))
    out = _store(w, key, model)
    assert model.calls == 0 and "cannot be met" in str(out.get("error")) and not _state(w, key)["ai"][0].get("cost_usd")


def test_the_reservation_records_what_every_short_id_stands_for(world: dict[str, Any]) -> None:  # noqa: F811
    w = world
    key = _start(w, generation=_new(w), limits=_limits())
    _tick(w, key)
    model = FakeModel(answer(v3_proposal(**WIDE)))
    _store(w, key, model)
    prompt = model.prompts[0][1]
    assert generator_v9._HASH.search(prompt) is None
    with _db(w["client"]).session() as db:
        row = db.scalars(select(FactoryGenerationRun).where(FactoryGenerationRun.kind == "reserved")).first()
        assert row is not None and row.details["prompt_refs"]


# --------------------------------------------------------------------------- 5. the learning history
def _lesson(kind: str, version: str, **metrics: Any) -> dict[str, Any]:
    return {"lesson_id": hashlib.sha256(f"{kind}{version}".encode()).hexdigest(), "kind": kind, "metrics": metrics}


def _row(version: str, spec: dict[str, Any], market: float, timeframe: str) -> dict[str, Any]:
    spec = {**spec, "timeframe": timeframe}
    return {"version": version, "campaign": "rc-0001", "spec": spec, "mechanism": mechanisms.classify(spec),
            "lessons": [_lesson("market_adjusted_result", version, net_without_market=market)],
            "facts": {"trades_min": 120, "net": {"base": -50.0, "stress": -90.0}}}  # fmt: skip


def test_other_timeframes_keep_their_label_and_untried_triggers_are_named() -> None:
    fade = _spec([{"side": "buy", "all": [{"op": "lt", "left": "close", "right": "bb20_lower"}]}])
    dip = _spec([{"side": "buy", "all": [{"op": "cross_above", "left": "rsi14", "right": 30}]}])
    rows = [_row("a" * 64, fade, -10.0, "M15"), _row("b" * 64, dip, 25.0, "H1"), _row("c" * 64, fade, -5.0, "H1")]
    mine = history_v2.tested(rows[:1], diversity=True)
    assert mine[0]["versions"] == 1 and mine[0]["rules"][0]["net_without_market"] == -10.0
    other = history_v2.elsewhere(rows[1:])
    assert {x["timeframe"] for x in other} == {"H1"} and len(other) == 2
    left = {x["trigger"]: x for x in history_v2.untried(rows, "M15")}
    assert "band_fade" not in left  # tested here
    kinds = {str(v.get("kind")) for v in cands.research_catalog_v8(_template("SF-XAU-M15-MOM-001.v0.4.yaml")).values()}
    assert not kinds & {"retest", "regime"} and not {"range_retest", "regime_change"} & set(left)  # an answer cannot write them
    tag = mechanisms.classify(dip)["core"][0]
    assert left[tag]["tested_on"] == ["H1"] and left[tag]["means"]
    firewall.check({"tested": mine, "other": other, "untried": list(left.values())}, "generator")


def test_a_cut_off_answer_recovers_with_the_compact_history(world: dict[str, Any]) -> None:  # noqa: F811
    from .test_research_factory_integration import _CutOff

    w = world
    key = _start(w, generation=_new(w), limits={**_limits(), "max_ai_usd": 5.0})
    _tick(w, key)
    model = _CutOff(then=answer(v3_proposal(**WIDE)))
    first = _store(w, key, model)
    assert first["status"] == "failed" and "max_tokens" in first["error"] and "screen" not in _state(w, key)["ai"][0]
    second = _store(w, key, model)
    assert second["status"] == "done" and len(second["versions"]) == 1 and model.calls == 2, second
    fade = _spec([{"side": "buy", "all": [{"op": "lt", "left": "close", "right": "bb20_lower"}]}])
    rows = [_row("a" * 64, fade, -10.0, "M15")]
    block = {"format": history_v2.FORMAT, "lessons": [], "lesson_ids": [], "tested_mechanisms": history_v2.tested(rows, diversity=False),
             "other_timeframes": [], "untried_triggers": history_v2.untried(rows, "M15"), "not_tested": [],
             "policy_sha256": "0" * 64, "retrieval": {}}  # fmt: skip
    small = campaigns.compact_history(block)
    assert small is not None and small["format"] == history_v2.FORMAT
    assert small["tested_mechanisms"][0]["rules"] and small["untried_triggers"]


def test_recorded_campaigns_keep_their_generator() -> None:
    assert campaigns.GENERATORS == ("techi-generator/8", "techi-generator/9")
    assert not campaigns.is_v8({"generation": {}}) and campaigns.generator_of({"generation": {}}) is None

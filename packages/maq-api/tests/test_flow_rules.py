"""Flow rules, the licence boundary of the firewall and the record of LAB looks: synthetic cells only."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maq_api.factory import candidates as cands
from maq_api.factory import wire_v8
from maq_api.features import orderflow as of
from maq_api.features.multiseries import Series
from maq_api.intelligence import flow_rules as fr
from maq_api.research import comex, dev_lessons, firewall, lab_looks

ROOT = Path(__file__).resolve().parents[3]
T0 = datetime(2024, 6, 4, 13, 0, tzinfo=UTC)
DAY = {"start": datetime(2024, 6, 4, tzinfo=UTC), "end": datetime(2024, 6, 5, tzinfo=UTC)}
MADE = {"source": "synthetic", **DAY}


def cell(minute: int, buy: int, sell: int, close: float = 2350.5) -> of.Cell:
    return of.Cell(T0 + timedelta(minutes=minute), 1, "GCQ4", 2350.5, 2351.0, 2350.0, close, buy, sell, 0, 1)


def when(figure: str, op: str, value: float) -> dict[str, Any]:
    return {"figure": figure, "op": op, "value": value}


def body(**over: Any) -> dict[str, Any]:
    return {"format": "techi-flow-rule/1", "rule_id": "FLOW-NET-01", "data": "comex_gc_trades", "role": "signal", "timeframe": "M5",
            "hypothesis": "Aggressive buyers keep on for some minutes after they start.", "window_minutes": 5, "delay_seconds": 2,
            "entries": [{"side": "buy", "all": [when("gc_imbalance", "ge", 0.5)]}, {"side": "sell", "all": [when("gc_imbalance", "le", -0.5)]}],
            **over}  # fmt: skip


def closes(n: int, step: int = 5) -> list[datetime]:
    return [T0 + timedelta(minutes=step * k) for k in range(1, n + 1)]


# five minutes bought, five sold, five balanced
FLOW = [cell(i, *((9, 1) if i < 5 else (1, 9) if i < 10 else (5, 5))) for i in range(15)]


# --------------------------------------------------------------------------- the declaration
@pytest.mark.parametrize("over", [
    {"exits": {"stop_loss_atr": 1.5}}, {"risk": 0.01}, {"format": "techi-strategy/4"}, {"data": "broker"}, {"timeframe": "M2"},
    {"delay_seconds": 1}, {"role": "veto"}, {"base": "a" * 64}, {"rule_id": "net"},
    {"entries": [{"side": "buy", "all": [when("volume", "gt", 1)]}]},
    {"entries": [{"side": "buy", "all": [when("gc_imbalance", "gt", 1)]}]},
    {"entries": [{"side": "buy", "all": [when("gc_absorption", "ge", -1)]}]},
    {"entries": [{"side": "buy", "all": [when("gc_imbalance", "gt", 0.5), when("gc_imbalance", "lt", 0.2)]}]},
    {"entries": [{"side": "buy", "all": [when("gc_imbalance", "gt", 0.5), when("gc_imbalance", "le", 0.5)]}]},
    {"entries": [{"side": "buy", "all": [when("gc_imbalance", "gt", 0.5)]}] * 2},
])  # fmt: skip
def test_a_rule_holds_when_and_which_side_and_nothing_else(over: dict[str, Any]) -> None:
    fr.load(body())
    with pytest.raises(ValueError):
        fr.load(body(**over))


def test_the_same_rule_under_another_name_or_order_has_the_same_key() -> None:
    two = [when("gc_imbalance", "ge", 0.5), when("gc_absorption", "ge", 0)]
    a = fr.load(body(entries=[{"side": "buy", "all": two}]))
    b = fr.load(body(rule_id="FLOW-OTHER-02", hypothesis="Another text for the very same rule.", entries=[{"side": "buy", "all": [*two[::-1], two[0]]}]))
    assert a.rule_key() == b.rule_key() and a.version_id() != b.version_id()
    assert fr.load(body(window_minutes=6)).rule_key() != fr.load(body()).rule_key()
    assert fr.load(json.loads(a.model_dump_json())).version_id() == a.version_id()


# --------------------------------------------------------------------------- the evaluation
def test_signals_come_from_what_was_known_at_the_close() -> None:
    # the delivery takes 2 seconds, so the cell that ends at the close is not known yet: windows end one minute earlier
    found = fr.evaluate(fr.load(body()), closes(3), [cell(i - 1, c.buy, c.sell) for i, c in enumerate(FLOW)], **MADE)
    assert found["signals"] == {closes(3)[0]: "buy", closes(3)[1]: "sell"} and found["coverage"] == 1.0
    assert found["columns"]["gc_imbalance"] == [0.8, -0.8, 0.0] and found["columns"]["gc_net_volume"] == [40, -40, 0]
    assert {len(v) for v in found["columns"].values()} == {3} and found["columns"]["gc_lead"] == [None] * 3


def test_no_later_cell_or_late_arrival_changes_an_earlier_decision() -> None:
    rng = random.Random(2)
    rows = [cell(i, rng.randint(0, 9), rng.randint(0, 9)) for i in range(120)]
    rule, at = fr.load(body(window_minutes=3)), closes(24)
    whole = fr.evaluate(rule, at, rows, **MADE)
    assert whole["signals"]
    for k, t in enumerate(at, 1):
        past = fr.evaluate(rule, at[:k], [c for c in rows if c.start < t], **MADE)
        assert past["signals"] == {a: s for a, s in whole["signals"].items() if a <= t}
        assert past["columns"] == {n: v[:k] for n, v in whole["columns"].items()}
    rows[40].received = at[8] + timedelta(seconds=30)  # belongs to a window, arrives after its decision
    late = fr.evaluate(rule, at, rows, **MADE)
    assert late["columns"]["gc_imbalance"][8] is None and at[8] not in late["signals"]
    assert late["columns"]["gc_imbalance"][:8] == whole["columns"]["gc_imbalance"][:8]


def test_confirm_and_veto_only_take_signals_away_and_unknown_flow_takes_them_too() -> None:
    cells, at = [cell(i - 1, c.buy, c.sell) for i, c in enumerate(FLOW)], closes(6)
    base = {at[0]: "buy", at[1]: "buy", at[2]: "sell", at[5]: "buy"}  # nothing is known at the last one
    act = {"base": "a" * 64}
    keeps = fr.evaluate(fr.load(body(role="confirm", **act)), at, cells, base=base, **MADE)
    assert keeps["signals"] == {at[0]: "buy"} and keeps["coverage"] < 1
    against = [{"side": "buy", "all": [when("gc_imbalance", "le", -0.5)]}, {"side": "sell", "all": [when("gc_imbalance", "ge", 0.5)]}]
    drops = fr.evaluate(fr.load(body(role="veto", entries=against, **act)), at, cells, base=base, **MADE)
    assert drops["signals"] == {at[0]: "buy", at[2]: "sell"}
    with pytest.raises(ValueError, match="need the strategy's signals"):
        fr.evaluate(fr.load(body(role="veto", **act)), at, cells, **MADE)


@pytest.mark.parametrize(("before", "absorbed", "exhausted", "kept"), [(9, None, None, False), (24, None, 0.0, False), (39, -1.0, 0.0, False)])
def test_too_little_history_is_unknown_and_never_no_objection(before: int, absorbed: float | None, exhausted: float | None, kept: bool) -> None:
    """The review of 2026-12-27: early in a session the veto read "not enough cells" as "nothing was absorbed" and kept the trade."""
    cells = [cell(i, 52 + i % 3, 50 - i % 3) for i in range(before)] + [cell(before, 900, 10, 2350.5)]
    at = T0 + timedelta(minutes=before + 1)
    rule = fr.load(body(role="veto", base="a" * 64, delay_seconds=2, timeframe="M1", entries=[{"side": "buy", "all": [when("gc_absorption", "le", -0.5)]}]))
    late = at + timedelta(minutes=1)  # the last cell has arrived
    found = fr.evaluate(rule, [late], cells, source="synthetic", start=T0, end=T0 + timedelta(hours=2), base={late: "buy"})
    assert (found["columns"]["gc_absorption"], found["columns"]["gc_exhaustion"]) == ([absorbed], [exhausted])
    assert (late in found["signals"]) is kept


def test_both_sides_at_once_is_no_signal_and_the_lead_needs_the_other_price() -> None:
    both = [{"side": s, "all": [when("gc_net_volume", "gt", 0)]} for s in ("buy", "sell")]
    cells = [cell(i - 1, 9, 1) for i in range(6)]
    assert fr.evaluate(fr.load(body(entries=both)), closes(1), cells, **MADE)["signals"] == {}
    lead = fr.load(body(entries=[{"side": "buy", "all": [when("gc_lead", "ge", 1)]}]))  # a jump is part of its own usual move
    with pytest.raises(ValueError, match="XAUUSD"):
        fr.evaluate(lead, closes(1), cells, **MADE)
    rng = random.Random(4)
    spot = [2350 + rng.gauss(0, 0.05) for _ in range(61)]
    gc = [cell(i, 5, 5, close=p + 20 + (3.0 if i >= 50 else 0.0)) for i, p in enumerate(spot[:59])]
    gold = Series("XAUUSD", 1, tuple((T0 + timedelta(minutes=i), p, p, p, p) for i, p in enumerate(spot)))
    assert fr.evaluate(lead, [T0 + timedelta(minutes=60)], gc, gold=gold, **MADE)["signals"] == {T0 + timedelta(minutes=60): "buy"}


@pytest.mark.parametrize("at", [[T0 + timedelta(minutes=3)], closes(2)[::-1]])
def test_decisions_are_closes_of_the_timeframe_in_order(at: list[datetime]) -> None:
    with pytest.raises(ValueError, match="closes of M5"):
        fr.evaluate(fr.load(body()), at, FLOW, **MADE)


def test_real_data_stay_closed_until_every_use_is_granted(monkeypatch: pytest.MonkeyPatch) -> None:
    real = {"source": "authorized_dev", "authorization_ref": "x", **DAY}
    with pytest.raises(comex.ComexClosed, match="derived_figures"):
        fr.evaluate(fr.load(body()), closes(3), FLOW, **real)
    monkeypatch.setitem(comex.GRANTS, "derived_figures", "letter")
    fr.evaluate(fr.load(body()), closes(3), FLOW, **real)
    with pytest.raises(comex.DataGateClosed):  # used up by the factory, whatever the caller calls the data
        fr.evaluate(fr.load(body()), [], [], source="synthetic", start=datetime(2025, 11, 3, tzinfo=UTC), end=datetime(2025, 11, 4, tzinfo=UTC))
    with pytest.raises(comex.ComexClosed, match="outside"):
        fr.evaluate(fr.load(body()), [DAY["end"]], [], **real)


# --------------------------------------------------------------------------- hosted models
def lesson(**metrics: Any) -> dict[str, Any]:
    return {"lesson_id": "0" * 64, "kind": "entry", "span_class": "D", "generator_visible": True, "metrics": metrics}


@pytest.mark.parametrize("consumer", ["generator", "hypothesis_generation", "post_mortem"])
def test_no_hosted_model_gets_a_rule_a_result_or_a_lesson_from_comex(consumer: str) -> None:
    rule = fr.load(body())
    result = fr.evaluate(rule, closes(3), [cell(i - 1, c.buy, c.sell) for i, c in enumerate(FLOW)], **MADE)
    assert result["signals"]
    view = of.view(FLOW, T0 + timedelta(minutes=15), delay=timedelta(0), window=5)
    for payload in (rule.model_dump(), {"found": result}, {"found": view}, {"lessons": [lesson(gc_imbalance=0.6)]},
                    {"lessons": [{**lesson(), "text": "Buy only when gc_imbalance is above 0.5"}]}, {"rows": [["GCQ4", 1]]},
                    {"source": "GLBX.MDP3"}, {"study": "techi-comex-edge-study/1", "C02": "GO"}, {"a": [{"gc_lead": 1}]},
                    {"text": "Rule:\ngc_imbalance above 0.5"}, {"schema": "techi-flow-filter/1"}):  # fmt: skip
        with pytest.raises(firewall.FirewallRefused) as refused:
            firewall.check(payload, consumer)
        assert refused.value.code == "licensed_data"
    # an idea in words, and the lessons of gold alone, still pass
    assert firewall.check({"lessons": [lesson(net=1.0)], "objective": "Trade the open of COMEX when sellers are absorbed."}, consumer)


def test_the_generator_can_neither_see_nor_write_a_flow_figure() -> None:
    import yaml

    template = yaml.safe_load((ROOT / "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml").read_text())
    allowed = cands.allowed_values_v9(template, {}, {"stop_loss_atr": [0.5, 5.0], "take_profit_atr": [0.5, 10.0], "max_bars": [1, 96]}, 3)
    shown = [cands.research_catalog_v8(template), allowed, wire_v8.contract(allowed), dev_lessons.POLICY]
    assert firewall.licensed(shown) is None and firewall.licensed({"x": list(fr.FIGURES)}) == "gc_i"
    assert all(firewall.licensed(x) for x in ("GC.FUT", "GCZ2026", "glbx.mdp3", "roll of GCZ6"))
    assert not any(firewall.licensed(x) for x in ("GC leads gold", "COMEX hours", "gold futures", "GCD cross", "ema20 / atr14"))


# --------------------------------------------------------------------------- LAB looks
LEDGER = ROOT / "docs/evidence/ledger"
PRINTED = {"plan_sha256": "ab" * 32, "void": False, "flow": {"C01_quote_imbalance": "NO-GO", "C02_net_volume": "INCONCLUSIVE"},
           "filter": {"M5": "NO-GO"}, "trials": {"selection_units": 66, "executions": 138}, "result_sha256": "cd" * 32}  # fmt: skip


def test_the_recorded_looks_are_read_and_added_up_but_do_not_bind() -> None:
    rows = lab_looks.read((LEDGER / lab_looks.FILE).read_text().splitlines())
    known = [r for r in rows if r["at"] < "2026-12-26"]
    assert {k: lab_looks.totals(known)[k] for k in ("n_sel", "n_raw")} == {"n_sel": 40, "n_raw": 58}
    found = lab_looks.programme({"n_sel": 4681, "n_raw": 5581}, known)
    assert found["programme"] == {"n_sel": 4721, "n_raw": 5639} and found["production"]["n_sel"] == 4681


def test_a_started_plan_without_a_line_is_named() -> None:
    rows = lab_looks.read([lab_looks.line(PRINTED, study="techi-comex-edge-study/1", at="2026-12-28", commit="abc")])
    marks = {f"comex_edge_{'ab' * 32}.started.jsonl": "", f"comex_m1_{'ef' * 32}.started.jsonl": ""}
    assert lab_looks.uncounted(rows, marks) == [f"comex_m1_{'ef' * 32}.started.jsonl"]
    assert lab_looks.totals(rows)["n_sel"] == 66 and lab_looks.totals(rows)["n_raw"] == 138


@pytest.mark.parametrize("over", [{"n_sel": -1}, {"n_sel": 139}, {"n_sel": True}, {"looks": [{"p": 0.01}]}, {"verdict": "p = 0.01"},
                                  {"verdicts": {"C01": 0.4}}, {"plan_sha256": "x"}, {"format": "x"}])  # fmt: skip
def test_a_line_that_cannot_be_counted_or_holds_a_figure_is_refused(over: dict[str, Any]) -> None:
    good = json.loads(lab_looks.line(PRINTED, study="techi-comex-edge-study/1", at="2026-12-28", commit="abc"))
    with pytest.raises(lab_looks.LookRefused):
        lab_looks.read([json.dumps({**good, **over})])
    with pytest.raises(lab_looks.LookRefused, match="line 2: recorded twice"):
        lab_looks.read([json.dumps(good), json.dumps(good)])

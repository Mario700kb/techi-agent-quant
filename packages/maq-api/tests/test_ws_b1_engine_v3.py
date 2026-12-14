"""WS-B1: techi-strategy/3 in the Python research engine (exits, cross ops, example mechanisms) and the byte identity
of every /1 and /2 result. SYNTHETIC bars only (never broker data); no database, no network."""

from __future__ import annotations

import copy
import json
from dataclasses import asdict, fields
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.factory.spec import FORMAT_V3, StrategySpec, load
from research_engine import engine, runner

from . import ws_b1_support as support

MONDAY = datetime(2026, 11, 2, 8, 0, tzinfo=UTC)
GOLD = engine.Contract(
    tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01, point=0.01
)
SPREAD = 0.2
FLAT = (100.0, 100.5, 99.5, 100.0)  # TR 1.0, no signal (close == open)
UP = (100.0, 100.5, 99.5, 100.2)  # a BUY signal at its close (TR 1.0)
DOWN = (100.0, 100.5, 99.5, 99.8)  # a SELL signal at its close


def spec(side: str = "buy", **exits: Any) -> StrategySpec:
    """BUY (SELL) when a bar closes above (below) its open; stop 1 x ATR(2); techi-strategy/3 exits."""
    cond = {"op": "gt" if side == "buy" else "lt", "left": "close", "right": "open"}
    return load({
        "format": FORMAT_V3, "strategy_id": "SF-WSB1-ENGINE", "version": "0.1", "status": "RESEARCH",
        "engine": "agent_quant_mt5", "instrument": "XAUUSD", "timeframe": "M5", "type": "test",
        "indicators": {"atr2": {"kind": "atr", "period": 2}, "sma3": {"kind": "sma", "period": 3}},
        "entries": [{"side": side, "all": [cond]}],
        "exits": {"atr": "atr2", "stop_loss_atr": 1.0, "max_bars": 10, **exits},
        "risk": {"risk_per_trade": 0.01, "max_positions": 1, "cooldown_bars": 0},
    })  # fmt: skip


def bars_from(
    ohlc: list[tuple[float, float, float, float]], start: datetime = MONDAY
) -> list[engine.Bar]:
    return [
        engine.Bar(start + timedelta(minutes=5 * i), o, h, lo, c, SPREAD)
        for i, (o, h, lo, c) in enumerate(ohlc)
    ]


def warm(k: int = 3) -> list[tuple[float, float, float, float]]:
    return [FLAT] * k  # ATR(2) = 1.0 from bar 2


def first(result: engine.Result) -> engine.Trade:
    assert result.trades
    return result.trades[0]


# ============================================================================ byte identity of /1 and /2
#: Result.digest() of the BASELINE engine (commit 25c6ba3, before techi-strategy/3) on ``ws_b1_support`` bars
BASELINE = {
    "config/strategies/SF-XAU-H1-MOM-001.v0.4.yaml|full": "c3b526c9c4cb99461f7ff1fd7129bd24db521e277727ce586a75483717d473e5",
    "config/strategies/SF-XAU-H1-MOM-001.v0.4.yaml|gaps": "784cd7aba1a70661a84de8a51646cf8afbbaf7bd06f1800609ce5de1377f2ad2",
    "config/strategies/SF-XAU-H1-MOM-001.v0.4.yaml|modeled": "c335e5c79e22aa75b3c2184e64e553c54a1520b463061f03273021e399a56a8f",
    "config/strategies/SF-XAU-H1-MOM-001.v0.5.yaml|full": "c3b526c9c4cb99461f7ff1fd7129bd24db521e277727ce586a75483717d473e5",
    "config/strategies/SF-XAU-H1-MOM-001.v0.5.yaml|gaps": "784cd7aba1a70661a84de8a51646cf8afbbaf7bd06f1800609ce5de1377f2ad2",
    "config/strategies/SF-XAU-H1-MOM-001.v0.5.yaml|modeled": "da971b03e07fcd65cb12ebbbf5eb5c6ecc8afde4a45a0680a1d9b02a6f348cf9",
    "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml|full": "14f97c9e423cadd18801d5026c06bf2d56ad22dc0025ab3c87491e96064dc3bd",
    "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml|gaps": "53d534ad6de2b72cf29dded75e6a45fbe73189e7f25158f9a5e14801f0222759",
    "config/strategies/SF-XAU-M15-MOM-001.v0.4.yaml|modeled": "86ede4eae04dc8d7f4f2755f21b81dabbf67df84d0f0e63f174a9cfa00d7782c",
    "config/strategies/SF-XAU-M5-MOM-001.v0.1.yaml|full": "6b152597c020c6fc0108ab87ce5782477975ac77ce6d61b92e405eacd073c036",
    "config/strategies/SF-XAU-M5-MOM-001.v0.1.yaml|gaps": "808892379173a1940ca41b1b34760b95ddc86bda971dc5cd95abd661f0a061b1",
    "config/strategies/SF-XAU-M5-MOM-001.v0.1.yaml|modeled": "5dac19a53f1cf7b61053cac22e5891de218da058635e3b12136fbe9127cda159",
    "config/strategies/SF-XAU-M5-MOM-001.v0.2.yaml|full": "f6f773b368295c02d4d1b661712d2a8108cd781f58ccc4c4909023245f6ad798",
    "config/strategies/SF-XAU-M5-MOM-001.v0.2.yaml|gaps": "3b5b0300b55ed5efc968d6967e5e35e471cced1f4728e1bb7128da2a1d4cc2ec",
    "config/strategies/SF-XAU-M5-MOM-001.v0.2.yaml|modeled": "40b83abb3522507c4f333e5e65dae42d43d78635d2eee5487fe6fd060d44fd37",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.1.yaml|full": "ed6d4b18a6602352272924280313729b56ad29e97b2ad08397f687aab3fa7e90",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.1.yaml|gaps": "18d9d33cf2ad5f91162de1f7b07e0aa8c36ab9e421d71f9e4e626761dbe8514d",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.1.yaml|modeled": "1412d15a7b5e5e83441d77b2d57b0a3241e34866061536f30fa1915c1be89af3",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.yaml|full": "ed6d4b18a6602352272924280313729b56ad29e97b2ad08397f687aab3fa7e90",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.yaml|gaps": "18d9d33cf2ad5f91162de1f7b07e0aa8c36ab9e421d71f9e4e626761dbe8514d",
    "config/strategies/SF-XAU-M5-MOM-001.v0.3.yaml|modeled": "1412d15a7b5e5e83441d77b2d57b0a3241e34866061536f30fa1915c1be89af3",
    "config/strategies/SF-XAU-M5-MOM-001.v0.5.yaml|full": "ed6d4b18a6602352272924280313729b56ad29e97b2ad08397f687aab3fa7e90",
    "config/strategies/SF-XAU-M5-MOM-001.v0.5.yaml|gaps": "18d9d33cf2ad5f91162de1f7b07e0aa8c36ab9e421d71f9e4e626761dbe8514d",
    "config/strategies/SF-XAU-M5-MOM-001.v0.5.yaml|modeled": "3ad03045fcdfcfa1e855fe219401b8d8e5c5aa62b7eab65bf18de64609045870",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H1-TSM-V1.v0.1.yaml|full": "eceec37bbb7622d1f1ce3d6de6eb2a5b88e81a114725c761458b7222de78fdd6",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H1-TSM-V1.v0.1.yaml|gaps": "80a380f494fdeb9e2b7782beb7cf6f18e731332d53aa7708835c41ce2efedd8e",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H1-TSM-V1.v0.1.yaml|modeled": "eceec37bbb7622d1f1ce3d6de6eb2a5b88e81a114725c761458b7222de78fdd6",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H1-TSM.v0.1.yaml|full": "7e7c5f69bcf5621e73f60696f07793ba82509ae9a80e33629f593509cad31699",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H1-TSM.v0.1.yaml|gaps": "34a15af8c15a79635cf46abcca63f4e5f49bd1a3119c10d8cdd4bbfe498e3851",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H1-TSM.v0.1.yaml|modeled": "10dd96a280ea701a21b03a5abd5d20737237feee1bb179ea38036ca2033ecedf",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H3-SPB-V1.v0.1.yaml|full": "bee87b30051816c4a764b0222a858dced3c31ed41e8eee707b57212737c19964",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H3-SPB-V1.v0.1.yaml|gaps": "16e9ee3261c25da683a164d6c6701ca9db64bf91dc1e672504b092e9ec3e7635",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H3-SPB-V1.v0.1.yaml|modeled": "bee87b30051816c4a764b0222a858dced3c31ed41e8eee707b57212737c19964",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H3-SPB.v0.1.yaml|full": "bee87b30051816c4a764b0222a858dced3c31ed41e8eee707b57212737c19964",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H3-SPB.v0.1.yaml|gaps": "16e9ee3261c25da683a164d6c6701ca9db64bf91dc1e672504b092e9ec3e7635",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H3-SPB.v0.1.yaml|modeled": "bee87b30051816c4a764b0222a858dced3c31ed41e8eee707b57212737c19964",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H5-VEX-V1.v0.1.yaml|full": "cfab6f7138a0f47222a5ca9ba26d74037742e092c3cfc21b4d6a7e4e6fb41e80",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H5-VEX-V1.v0.1.yaml|gaps": "f5a878625478446181da06ae9f34e04ca83f03308c22375715b84f365fcf1849",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H5-VEX-V1.v0.1.yaml|modeled": "194cb1e5f13d23fe6d699d88f26758e25e359ec1dc37b40a7aaa5c70f8a4556c",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H5-VEX.v0.1.yaml|full": "4defdde44ba02e3ab8d225a988ffb607f14f3f2b159a78d12a11cc559888e3f4",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H5-VEX.v0.1.yaml|gaps": "739463e1a9a61d6cb07ea701f43eb3e5f20656b1b42d0daefb7366a30cd1238a",
    "docs/phase-3/b3/strategies/SF-XAU-B3-H5-VEX.v0.1.yaml|modeled": "4defdde44ba02e3ab8d225a988ffb607f14f3f2b159a78d12a11cc559888e3f4",
    "v2a|full": "83dde7ee4a993d17be02d8136ba6d11154691532807099e069135279f455076c",
    "v2a|gaps": "fa775859a8fa785fef396d8201a1609e12ae948d84b4510e49c4e7d02894532a",
    "v2a|modeled": "b54133a46624ea9c7d90a5f07a134d176b80ba1ce7c5ef5eacb4925d504fab1c",
    "v2b|full": "92e0f783999cd9c01116c13e33daf335c45dcef438ae186c2c2e80108bc4b00b",
    "v2b|gaps": "GapRejected 2024-03-15T23:55:00+00:00",
    "v2b|modeled": "1bc53d7b08d0a30029e4ffa5cef53eb49da1476e539e00e06eb5946a258ef82c",
}  # fmt: skip


class TestByteIdentity:
    def test_every_v1_and_v2_result_equals_the_baseline_engine(self) -> None:
        assert support.pinned_runs() == BASELINE

    def test_the_pins_exercise_trades_in_both_formats(self) -> None:
        traded = {spec.format for name, spec in support.pinned_specs().items()
                  if engine.run(spec, support.synthetic_bars(engine.TIMEFRAME_MINUTES[spec.timeframe],
                                                             support.DAYS[spec.timeframe]),
                                support.GOLD, support.costs(modeled=True)).trades}  # fmt: skip
        assert traded == {"techi-strategy/1", "techi-strategy/2"}

    def test_the_trade_record_is_unchanged(self) -> None:
        assert [f.name for f in fields(engine.Trade)] == [
            "side", "signal_index", "entry_index", "entry_time", "entry_price", "volume", "stop", "target",
            "exit_index", "exit_time", "exit_price", "reason", "gross", "commission", "swap", "net"]  # fmt: skip

    def test_the_engine_identity_binds_the_v3_indicators(self) -> None:
        assert runner.INDICATOR_FILES[0] == "factory/indicators_ext.py"  # + the Market Intelligence modules (v03.19.2)
        assert "indicators_ext" not in "".join(runner.ENGINE_FILES)


# ============================================================================ exits
class TestTrailingAndBreakeven:
    def test_the_trail_moves_at_the_close_and_applies_from_the_next_bar(self) -> None:
        # entry at bar 4 open: 100.0 + 0.2 = 100.2, initial stop 99.2 (ATR(2) at bar 3 = 1.0)
        # bar 4: low 99.3 stays above 99.2; at its close: best bid 101.0, ATR(2) = (1.0 + 1.7)/2 -> stop 99.65
        bars = bars_from(
            [*warm(), UP, (100.0, 101.0, 99.3, 100.8), (100.8, 100.9, 99.6, 100.0), FLAT]
        )
        t = first(engine.run(spec(trailing_atr={"multiple": 1.0}), bars, GOLD, engine.Costs()))
        assert t.entry_price == pytest.approx(100.2) and t.stop == pytest.approx(
            99.2
        )  # the INITIAL stop
        assert (t.exit_index, t.reason) == (5, "trailing_stop") and t.exit_price == pytest.approx(
            99.65
        )
        plain = first(engine.run(spec(), bars, GOLD, engine.Costs()))
        assert (
            plain.reason != "stop" and plain.exit_index != 5
        )  # without the trail the stop is never hit

    def test_a_gap_through_the_moved_stop_fills_at_the_open(self) -> None:
        bars = bars_from([*warm(), UP, (100.0, 101.0, 99.3, 100.8), (99.5, 99.9, 99.4, 99.6)])
        t = first(
            engine.run(
                spec(trailing_atr={"multiple": 1.0}), bars, GOLD, engine.Costs(slippage=0.05)
            )
        )
        assert t.reason == "trailing_stop_gap" and t.exit_price == pytest.approx(99.5 - 0.05)

    def test_activation_waits_for_the_favourable_excursion(self) -> None:
        bars = bars_from(
            [*warm(), UP, (100.0, 101.0, 99.3, 100.8), (100.8, 100.9, 99.6, 100.0), FLAT]
        )
        late = spec(
            trailing_atr={"multiple": 1.0, "activation_atr": 2.0}
        )  # 0.8 < 2 x 1.0: not active
        t = first(engine.run(late, bars, GOLD, engine.Costs()))
        assert t.reason == "boundary"
        early = spec(trailing_atr={"multiple": 1.0, "activation_atr": 0.5})  # 0.8 >= 0.5: active
        assert first(engine.run(early, bars, GOLD, engine.Costs())).reason == "trailing_stop"

    def test_breakeven_moves_the_stop_to_the_fill_plus_the_offset(self) -> None:
        # excursion 101.0 - 100.2 = 0.8 >= 0.5 x 1.0 -> stop 100.2 + 0.1 x 1.0 = 100.3 from bar 5
        bars = bars_from([*warm(), UP, (100.0, 101.0, 99.3, 100.8), (100.8, 100.9, 100.25, 100.5)])
        t = first(
            engine.run(
                spec(breakeven={"trigger_atr": 0.5, "offset_atr": 0.1}), bars, GOLD, engine.Costs()
            )
        )
        assert (t.exit_index, t.reason) == (5, "breakeven_stop") and t.exit_price == pytest.approx(
            100.3
        )
        far = spec(breakeven={"trigger_atr": 1.0})  # 0.8 < 1.0: never triggered
        assert first(engine.run(far, bars, GOLD, engine.Costs())).reason == "boundary"

    def test_with_both_the_tightest_stop_wins_and_never_loosens(self) -> None:
        bars = bars_from([*warm(), UP, (100.0, 101.0, 99.3, 100.8), (100.8, 100.9, 100.25, 100.5),
                          (100.5, 100.6, 100.29, 100.4), FLAT])  # fmt: skip
        both = spec(
            breakeven={"trigger_atr": 0.5, "offset_atr": 0.1}, trailing_atr={"multiple": 1.0}
        )
        t = first(engine.run(both, bars, GOLD, engine.Costs()))
        assert t.reason == "breakeven_stop" and t.exit_price == pytest.approx(
            100.3
        )  # 100.3 > the trail's 99.65

    def test_a_sell_trails_on_the_ask(self) -> None:
        # entry at bar 4 open bid 100.0; initial stop 101.0; bar 4: ask low = 99.0 + 0.2 = 99.2,
        # ATR(2) = (1.0 + max(1.5, 0.7, 0.8)) / 2 = 1.25 -> stop 99.2 + 1.25 = 100.45 from bar 5
        bars = bars_from(
            [*warm(), DOWN, (100.0, 100.5, 99.0, 99.5), (99.5, 100.3, 99.4, 100.0), FLAT]
        )
        t = first(
            engine.run(spec("sell", trailing_atr={"multiple": 1.0}), bars, GOLD, engine.Costs())
        )
        assert t.stop == pytest.approx(101.0)
        assert (t.exit_index, t.reason) == (5, "trailing_stop") and t.exit_price == pytest.approx(
            100.45
        )


class TestIndicatorAndSessionExits:
    def test_an_exit_condition_at_a_close_fills_at_the_next_open(self) -> None:
        rule = {"buy": [{"op": "lt", "left": "close", "right": "open"}]}
        # the entry bar (4) closes down: exit at the open of bar 5 (bid open - slippage)
        bars = bars_from(
            [*warm(), UP, (100.0, 100.5, 99.8, 99.9), (99.95, 100.4, 99.9, 100.1), FLAT]
        )
        t = first(engine.run(spec(exit_when=rule), bars, GOLD, engine.Costs(slippage=0.05)))
        assert (t.exit_index, t.reason) == (5, "indicator_exit") and t.exit_price == pytest.approx(
            99.95 - 0.05
        )

    def test_a_cross_exit_and_a_cross_entry(self) -> None:
        # entry: close crosses above sma3; exit: close crosses below sma3
        doc = json.loads(spec().canonical())
        doc["entries"] = [
            {"side": "buy", "all": [{"op": "cross_above", "left": "close", "right": "sma3"}]}
        ]
        doc["exits"]["exit_when"] = {
            "buy": [{"op": "cross_below", "left": "close", "right": "sma3"}]
        }
        closes = [100.0, 100.0, 100.0, 99.0, 101.0, 102.0, 103.0, 102.0, 102.0, 102.0]
        bars = bars_from([(c, c + 0.5, c - 0.5, c) for c in closes])
        t = first(engine.run(load(doc), bars, GOLD, engine.Costs()))
        # sma3: t3 99.67 (close 99 below), t4 100.0 (close 101 above: cross) -> entry at bar 5
        # t6: close 103 > sma3 102; t7: close 102 < sma3 102.33 -> cross below at 7 -> exit at bar 8 (stop 100.2
        # = 102.2 - ATR(2) 2.0 is never touched)
        assert (t.signal_index, t.entry_index, t.exit_index, t.reason) == (
            4,
            5,
            8,
            "indicator_exit",
        )

    def test_the_session_exit_closes_at_the_first_bar_outside_the_window(self) -> None:
        window = {"clock": "utc", "start": "08:00", "end": "08:40"}
        bars = bars_from([*warm(), UP, *[FLAT] * 10])  # 08:00 .. 09:10 UTC, entry at 08:20
        t = first(
            engine.run(
                spec(session_exit=window, max_bars=None), bars, GOLD, engine.Costs(slippage=0.05)
            )
        )
        assert t.exit_time == datetime(2026, 11, 2, 8, 40, tzinfo=UTC).isoformat()
        assert t.reason == "session_exit" and t.exit_price == pytest.approx(100.0 - 0.05)

    def test_max_bars_comes_first_at_the_same_open(self) -> None:
        rule = {"buy": [{"op": "lt", "left": "close", "right": "open"}]}
        bars = bars_from([*warm(), UP, (100.0, 100.5, 99.8, 99.9), FLAT, FLAT])
        t = first(engine.run(spec(exit_when=rule, max_bars=1), bars, GOLD, engine.Costs()))
        assert (t.exit_index, t.reason) == (5, "time")

    def test_an_indicator_exit_across_a_partial_bucket_fills_at_its_first_source_bar(self) -> None:
        # M15 decision bars; the bar after the exit decision is a PARTIAL bucket (gap policy source_minutes/1)
        rule = {"buy": [{"op": "lt", "left": "close", "right": "open"}]}
        doc = json.loads(spec(exit_when=rule).canonical())
        doc["timeframe"] = "M15"
        m15 = load(doc)
        step = timedelta(minutes=15)
        rows = [*warm(), UP, (100.0, 100.5, 99.8, 99.9)]
        bars = [
            engine.Bar(MONDAY + step * i, o, h, lo, c, SPREAD)
            for i, (o, h, lo, c) in enumerate(rows)
        ]
        at = MONDAY + step * len(rows)
        src = (engine.Bar(at, 99.7, 99.9, 99.6, 99.8, SPREAD), engine.Bar(at + timedelta(minutes=5), 99.8, 99.9,
                                                                           99.7, 99.8, SPREAD))  # fmt: skip
        bars.append(engine.Bar(at, 99.7, 99.9, 99.6, 99.8, SPREAD, partial=True, source=src))
        bars.append(engine.Bar(at + step, 99.8, 100.0, 99.7, 99.9, SPREAD))
        t = first(engine.run(m15, bars, GOLD, engine.Costs(slippage=0.05), gap_policy=engine.GAP_POLICY_SOURCE,
                             source_minutes=5))  # fmt: skip
        assert t.reason == "indicator_exit" and t.exit_time == at.isoformat()
        assert t.exit_price == pytest.approx(99.7 - 0.05)


# ============================================================================ mechanisms the grammar expresses
def mechanism(name: str) -> dict[str, Any]:
    head = {"format": FORMAT_V3, "strategy_id": f"SF-WSB1-{name.upper().replace('_', '-')}", "version": "0.1", "status": "RESEARCH",
            "engine": "agent_quant_mt5", "instrument": "XAUUSD", "timeframe": "M5", "type": name,
            "risk": {"risk_per_trade": 0.005, "max_positions": 1, "cooldown_bars": 2}}  # fmt: skip
    atr = {"atr14": {"kind": "atr", "period": 14}}
    if name == "mean_reversion":  # z-score / Bollinger fade with a mean exit
        return {**head, "indicators": {**atr, "z20": {"kind": "zscore", "period": 20},
                                       "bb_lo": {"kind": "bollinger", "period": 20, "band": "lower", "k": 2.0},
                                       "bb_up": {"kind": "bollinger", "period": 20, "band": "upper", "k": 2.0}},
                "entries": [{"side": "buy", "all": [{"op": "lt", "left": "z20", "right": -2.0},
                                                    {"op": "lt", "left": "close", "right": "bb_lo"}]},
                            {"side": "sell", "all": [{"op": "gt", "left": "z20", "right": 2.0},
                                                     {"op": "gt", "left": "close", "right": "bb_up"}]}],
                "exits": {"atr": "atr14", "stop_loss_atr": 2.0, "max_bars": 48,
                          "exit_when": {"buy": [{"op": "cross_above", "left": "z20", "right": 0.0}],
                                        "sell": [{"op": "cross_below", "left": "z20", "right": 0.0}]}}}  # fmt: skip
    if name == "range":  # ADX low + band fade, mid-band exit, breakeven
        return {**head, "indicators": {**atr, "adx14": {"kind": "adx", "period": 14},
                                       "bb_lo": {"kind": "bollinger", "period": 20, "band": "lower", "k": 1.5},
                                       "bb_mid": {"kind": "bollinger", "period": 20, "band": "mid"}},
                "entries": [{"side": "buy", "all": [{"op": "lt", "left": "adx14", "right": 25.0},
                                                    {"op": "cross_above", "left": "close", "right": "bb_lo"}]}],
                "exits": {"atr": "atr14", "stop_loss_atr": 1.5, "max_bars": 36,
                          "breakeven": {"trigger_atr": 1.0, "offset_atr": 0.1},
                          "exit_when": {"buy": [{"op": "ge", "left": "close", "right": "bb_mid"}]}}}  # fmt: skip
    if (
        name == "session_breakout"
    ):  # break of the Asian range after it closed, with a retest, flat by 17:00 UTC
        return {**head, "indicators": {**atr, "asia_hi": {"kind": "session_high", "period": 1, "clock": "utc",
                                                          "start": "00:00", "end": "06:00"},
                                       "retest": {"kind": "retest", "period": 1, "level": "asia_hi",
                                                  "direction": "above"}},
                "entries": [{"side": "buy", "all": [{"op": "ge", "left": "retest", "right": 1.0}]}],
                "exits": {"atr": "atr14", "stop_loss_atr": 3.0, "take_profit_r": 3.0,
                          "trailing_atr": {"multiple": 4.0, "activation_atr": 2.0},
                          "session_exit": {"clock": "utc", "start": "06:00", "end": "17:00"}},
                "filters": {"time_window": [{"clock": "utc", "start": "06:00", "end": "16:00"}]}}  # fmt: skip
    assert name == "volatility_breakout"  # volatility expansion + band break, ATR trail
    return {**head, "indicators": {**atr, "sd20": {"kind": "stdev", "period": 20},
                                   "sd100": {"kind": "stdev", "period": 100},
                                   "bb_up": {"kind": "bollinger", "period": 20, "band": "upper", "k": 2.0},
                                   "pdi": {"kind": "plus_di", "period": 14}, "mdi": {"kind": "minus_di", "period": 14},
                                   "prev_hi": {"kind": "prev_day_high", "period": 1, "clock": "server"}},
            "entries": [{"side": "buy", "all": [{"op": "gt", "left": "sd20", "right": {"factor": 1.2, "of": "sd100"}},
                                                {"op": "cross_above", "left": "close", "right": "bb_up"},
                                                {"op": "gt", "left": "pdi", "right": "mdi"}]}],
            "exits": {"atr": "atr14", "stop_loss_atr": 2.0, "trailing_atr": {"multiple": 3.0}, "max_bars": 96}}  # fmt: skip


MECHANISMS = ("mean_reversion", "range", "session_breakout", "volatility_breakout")


@pytest.mark.parametrize("name", MECHANISMS)
def test_each_mechanism_runs_deterministically(name: str) -> None:
    strategy = load(mechanism(name))
    assert strategy.format == FORMAT_V3 and strategy.v3_features()
    engine.check_supported(strategy)
    bars = support.synthetic_bars(5, 15, seed=11)
    a = engine.run(strategy, bars, support.GOLD, support.costs(modeled=True))
    b = engine.run(strategy, bars, support.GOLD, support.costs(modeled=True))
    assert a.trades and a.digest() == b.digest()
    reasons = {t.reason for t in a.trades}
    assert reasons <= {"stop", "stop_gap", "target", "time", "boundary", "indicator_exit", "session_exit",
                       "trailing_stop", "trailing_stop_gap", "breakeven_stop", "breakeven_stop_gap"}  # fmt: skip


def test_the_mechanisms_use_their_new_exits() -> None:
    bars = support.synthetic_bars(5, 15, seed=11)
    seen: set[str] = set()
    for name in MECHANISMS:
        seen |= {t.reason or "" for t in engine.run(load(mechanism(name)), bars, support.GOLD,
                                                     support.costs(modeled=True)).trades}  # fmt: skip
    assert {"indicator_exit", "session_exit", "trailing_stop"} <= seen


def test_session_breakout_entries_are_retests_after_the_range_closed() -> None:
    strategy = load(mechanism("session_breakout"))
    bars = support.synthetic_bars(5, 15, seed=11)
    values, _ = engine.compute_indicators(strategy, bars, support.RULE)
    for t in engine.run(strategy, bars, support.GOLD, support.costs(modeled=True)).trades:
        k = t.signal_index
        assert (
            values["retest"][k] == 1.0 and bars[k].time.hour >= 6
        )  # the Asian range (00:00-06:00) had closed
        assert bars[k].close > (values["asia_hi"][k] or 0)
        assert any(bars[j].close <= (values["asia_hi"][j] or 0) for j in range(k - 1, 0, -1)
                   if values["asia_hi"][j] == values["asia_hi"][k])  # fmt: skip


def test_an_unknown_v3_element_is_refused_never_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    strategy = load(mechanism("range"))
    monkeypatch.setattr(type(strategy), "v3_features", lambda self: ["exits.partial_close"])
    with pytest.raises(engine.UnsupportedFeature, match=r"exits\.partial_close"):
        engine.check_supported(strategy)


# ============================================================================ the runner (integration)
def test_a_v3_job_runs_through_the_runner_bound_to_the_identity() -> None:
    from . import test_research_engine_external as ext

    strategy = load(mechanism("mean_reversion"))
    i = ext.job_for(ext.thirdparty_bytes(ext.START, n=2500), ext.costs_v2(), spec=strategy)
    out = ext.run(i)
    assert out["strategy_version"] == strategy.version_id()
    assert out["engine_sha256"] == runner.engine_source_sha256()
    again = ext.run(copy.deepcopy(i))
    assert again["result_digest"] == out["result_digest"]
    assert asdict(engine.Trade("buy", 0, 1, "", 1.0, 1.0, 0.0, None)).keys() >= {"stop", "reason"}

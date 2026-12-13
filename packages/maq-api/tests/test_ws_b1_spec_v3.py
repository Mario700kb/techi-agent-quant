"""WS-B1: the techi-strategy/3 grammar (closed, validated, superset of /2), the operand classes, the native refusal
and the D-6 interpreter source root. SYNTHETIC specifications only; no market data, no database."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from maq_api.factory import campaign as factory_campaign
from maq_api.factory import candidates
from maq_api.factory.spec import FORMAT, FORMAT_V2, FORMAT_V3, FORMATS, StrategySpec, load
from maq_api.research import native
from maq_api.research import native_interpreter as interp

ROOT = Path(__file__).resolve().parents[3]


def base(**over: Any) -> dict[str, Any]:
    """A minimal SYNTHETIC techi-strategy/3 document (M5, ATR stop, max_bars)."""
    doc: dict[str, Any] = {
        "format": FORMAT_V3, "strategy_id": "SF-WSB1-TEST", "version": "0.1", "status": "RESEARCH",
        "engine": "agent_quant_mt5", "instrument": "XAUUSD", "timeframe": "M5", "type": "test",
        "indicators": {"atr14": {"kind": "atr", "period": 14}, "ema20": {"kind": "ema", "period": 20}},
        "entries": [{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "ema20"}]}],
        "exits": {"atr": "atr14", "stop_loss_atr": 1.5, "max_bars": 12},
        "risk": {"risk_per_trade": 0.005, "max_positions": 1},
    }  # fmt: skip
    doc.update(over)
    return doc


def with_indicators(**extra: dict[str, Any]) -> dict[str, Any]:
    doc = base()
    doc["indicators"] = {**doc["indicators"], **extra}
    return doc


def with_entry(*conds: dict[str, Any], side: str = "buy") -> dict[str, Any]:
    doc = base()
    doc["entries"] = [{"side": side, "all": list(conds)}]
    return doc


MEAN_REVERSION = {
    **base(),
    "indicators": {"atr14": {"kind": "atr", "period": 14},
                   "z20": {"kind": "zscore", "period": 20},
                   "bb_lo": {"kind": "bollinger", "period": 20, "band": "lower", "k": 2.0},
                   "bb_mid": {"kind": "bollinger", "period": 20, "band": "mid"}},
    "entries": [{"side": "buy", "all": [{"op": "lt", "left": "z20", "right": -2.0},
                                        {"op": "lt", "left": "close", "right": "bb_lo"}]}],
    "exits": {"atr": "atr14", "stop_loss_atr": 2.0, "max_bars": 48,
              "exit_when": {"buy": [{"op": "cross_above", "left": "z20", "right": 0.0}]}},
}  # fmt: skip


# ============================================================================ format and backward compatibility
class TestFormat:
    def test_formats(self) -> None:
        # Market Intelligence P1 added techi-strategy/4 (causal regime indicators); /1-/3 are unchanged
        assert FORMATS == ("techi-strategy/1", "techi-strategy/2", "techi-strategy/3", "techi-strategy/4")
        spec = load(MEAN_REVERSION)
        assert spec.format == FORMAT_V3 and spec.v2_features() == []
        assert spec.v3_features() == [
            "exits.exit_when", "exits.exit_when.buy[0]: op cross_above", "indicators.bb_lo: band",
            "indicators.bb_lo: k", "indicators.bb_lo: kind bollinger", "indicators.bb_mid: band",
            "indicators.bb_mid: kind bollinger", "indicators.z20: kind zscore",
        ]  # fmt: skip

    @pytest.mark.parametrize("older", [FORMAT, FORMAT_V2])
    def test_every_v3_element_is_refused_in_older_formats(self, older: str) -> None:
        docs = [
            with_indicators(sd={"kind": "stdev", "period": 20}),
            with_indicators(adx={"kind": "adx", "period": 14}),
            with_indicators(s={"kind": "session_high", "period": 1, "clock": "utc", "start": "00:00", "end": "07:00"}),
            with_indicators(d={"kind": "prev_day_low", "period": 1, "clock": "server"}),
            with_entry({"op": "cross_above", "left": "close", "right": "ema20"}),
            {**base(), "exits": {**base()["exits"], "trailing_atr": {"multiple": 2.0}}},
            {**base(), "exits": {**base()["exits"], "breakeven": {"trigger_atr": 1.0}}},
            {**base(), "exits": {**base()["exits"], "session_exit": {"clock": "utc", "start": "07:00",
                                                                      "end": "16:00"}}},
            {**base(), "exits": {**base()["exits"],
                                 "exit_when": {"buy": [{"op": "lt", "left": "close", "right": "ema20"}]}}},
        ]  # fmt: skip
        for doc in docs:
            assert load(doc).format == FORMAT_V3  # valid as /3
            with pytest.raises(ValidationError, match=f"does not allow .*use {FORMAT_V3}"):
                load({**doc, "format": older})

    def test_a_v2_document_still_loads_as_v3_with_the_same_content(self) -> None:
        rel = "docs/phase-3/b3/strategies/SF-XAU-B3-H3-SPB.v0.1.yaml"
        data = yaml.safe_load((ROOT / rel).read_text(encoding="utf-8"))
        v2, v3 = load(data), load({**data, "format": FORMAT_V3})
        assert (
            v2.format == FORMAT_V2
            and v3.v3_features() == []
            and v3.v2_features() == v2.v2_features()
        )
        assert v3.version_id() != v2.version_id()  # another format is another version

    def test_absent_v3_fields_never_reach_any_dump(self) -> None:
        spec = load(base(format=FORMAT))
        for dump in (
            spec.model_dump(),
            spec.model_dump(mode="json"),
            json.loads(spec.model_dump_json()),
        ):
            for indicator in dump["indicators"].values():
                assert not set(indicator) & {"band", "k", "start", "end", "level", "direction"}
            assert not set(dump["exits"]) & {
                "trailing_atr",
                "breakeven",
                "exit_when",
                "session_exit",
            }

    def test_v3_fields_serialize_when_used(self) -> None:
        canonical = json.loads(load(MEAN_REVERSION).canonical())
        assert canonical["indicators"]["bb_lo"] == {"band": "lower", "exclude_current": False, "k": 2.0,
                                                    "kind": "bollinger", "period": 20, "source": "close"}  # fmt: skip
        assert canonical["exits"]["exit_when"] == {
            "buy": [{"left": "z20", "op": "cross_above", "right": 0.0}]
        }
        assert (
            load(json.loads(load(MEAN_REVERSION).canonical())).version_id()
            == load(MEAN_REVERSION).version_id()
        )


# ============================================================================ indicator shapes
class TestIndicatorShapes:
    @pytest.mark.parametrize("bad", [
        {"kind": "stdev", "period": 1},
        {"kind": "stdev", "period": 20, "source": "ema20"},
        {"kind": "stdev", "period": 20, "exclude_current": True},
        {"kind": "stdev", "period": 20, "timeframe": "H1"},
        {"kind": "bollinger", "period": 20, "band": "upper"},
        {"kind": "bollinger", "period": 20, "band": "mid", "k": 2.0},
        {"kind": "bollinger", "period": 20, "k": 2.0},
        {"kind": "bollinger", "period": 20, "band": "upper", "k": 0},
        {"kind": "zscore", "period": 20, "band": "mid"},
        {"kind": "adx", "period": 14, "source": "high"},
        {"kind": "adx", "period": 1},
        {"kind": "session_high", "period": 1, "clock": "utc", "start": "07:00"},
        {"kind": "session_high", "period": 1, "clock": "utc", "start": "09:00", "end": "07:00"},
        {"kind": "session_high", "period": 2, "clock": "utc", "start": "07:00", "end": "09:00"},
        {"kind": "session_high", "period": 1, "start": "07:00", "end": "09:00"},
        {"kind": "session_low", "period": 1, "clock": "utc", "at": "07:00", "start": "07:00", "end": "09:00"},
        {"kind": "prev_day_high", "period": 1},
        {"kind": "prev_day_high", "period": 1, "clock": "utc", "start": "00:00", "end": "01:00"},
        {"kind": "retest", "period": 1, "level": "ema20"},
        {"kind": "retest", "period": 1, "direction": "above"},
        {"kind": "ema", "period": 20, "band": "upper"},
    ])  # fmt: skip
    def test_refused_shapes(self, bad: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            load(with_indicators(x=bad))

    def test_clock_windows_need_an_intraday_bar_grid(self) -> None:
        window = {
            "kind": "session_high",
            "period": 1,
            "clock": "utc",
            "start": "07:00",
            "end": "09:30",
        }
        assert load(with_indicators(s=window)).indicators["s"].end == "09:30"
        with pytest.raises(ValidationError, match="not on the H1 bar grid"):
            load({**with_indicators(s=window), "timeframe": "H1"})
        with pytest.raises(ValidationError, match="intraday timeframe"):
            load(
                {
                    **with_indicators(d={"kind": "prev_day_high", "period": 1, "clock": "utc"}),
                    "timeframe": "D1",
                }
            )
        with pytest.raises(ValidationError, match="not on the M15 bar grid"):
            load({**base(timeframe="M15"), "exits": {**base()["exits"], "session_exit": {
                "clock": "london", "start": "07:00", "end": "16:05"}}})  # fmt: skip

    def test_retest_level_is_a_price_class_indicator(self) -> None:
        sess = {
            "kind": "session_high",
            "period": 1,
            "clock": "utc",
            "start": "00:00",
            "end": "07:00",
        }
        ok = with_indicators(
            asia=sess, rt={"kind": "retest", "period": 1, "level": "asia", "direction": "above"}
        )
        assert load(ok).operand_class("rt") == "flag"
        with pytest.raises(ValidationError, match="price-class"):
            load(
                with_indicators(
                    rt={"kind": "retest", "period": 1, "level": "atr14", "direction": "above"}
                )
            )
        with pytest.raises(ValidationError, match="unknown level"):
            load(
                with_indicators(
                    rt={"kind": "retest", "period": 1, "level": "nope", "direction": "above"}
                )
            )
        with pytest.raises(ValidationError, match="reads itself"):
            load(
                with_indicators(
                    rt={"kind": "retest", "period": 1, "level": "rt", "direction": "above"}
                )
            )

    def test_requires_session_clock(self) -> None:
        assert load(MEAN_REVERSION).requires_session_clock() is False
        sess = {
            "kind": "session_low",
            "period": 1,
            "clock": "london",
            "start": "07:00",
            "end": "08:00",
        }
        assert load(with_indicators(s=sess)).requires_session_clock() is True
        assert load(
            with_indicators(d={"kind": "prev_day_high", "period": 1, "clock": "utc"})
        ).requires_session_clock()
        exit_doc = {**base(), "exits": {**base()["exits"],
                                        "session_exit": {"clock": "utc", "start": "07:00", "end": "16:00"}}}  # fmt: skip
        assert load(exit_doc).requires_session_clock() is True


# ============================================================================ operand classes
class TestOperandClasses:
    def test_classes(self) -> None:
        doc = with_indicators(
            sd={"kind": "stdev", "period": 20}, z={"kind": "zscore", "period": 20},
            up={"kind": "bollinger", "period": 20, "band": "upper", "k": 2.0}, adx={"kind": "adx", "period": 14},
            pdi={"kind": "plus_di", "period": 14}, rsi={"kind": "rsi", "period": 14},
            atr_avg={"kind": "sma", "period": 50, "source": "atr14"},
            d={"kind": "prev_day_high", "period": 1, "clock": "utc"},
        )  # fmt: skip
        spec = load(doc)
        assert {n: spec.operand_class(n) for n in ("close", "ema20", "up", "d", "atr14", "sd", "atr_avg", "adx",
                                                   "pdi", "rsi", "z", "missing")} == {
            "close": "price", "ema20": "price", "up": "price", "d": "price", "atr14": "distance", "sd": "distance",
            "atr_avg": "distance", "adx": "oscillator", "pdi": "oscillator", "rsi": "oscillator", "z": "unitless",
            "missing": "other"}  # fmt: skip

    @pytest.mark.parametrize("cond", [
        {"op": "lt", "left": "adx", "right": 20.0},
        {"op": "between", "left": "adx", "low": 10.0, "high": 25.0, "bounds": "inclusive"},
        {"op": "gt", "left": "pdi", "right": "adx"},
        {"op": "cross_above", "left": "pdi", "right": "mdi"},
        {"op": "lt", "left": "z", "right": -2.0},
        {"op": "gt", "left": "close", "right": "up"},
        {"op": "gt", "left": "sd", "right": {"factor": 1.5, "of": "atr14"}},
        {"op": "cross_below", "left": "close", "right": "ema20"},
        {"op": "gt", "left": "sd", "right": 1.5},
    ])  # fmt: skip
    def test_accepted_conditions(self, cond: dict[str, Any]) -> None:
        load(self._doc(cond))

    @pytest.mark.parametrize("cond", [
        {"op": "lt", "left": "adx", "right": 120.0},
        {"op": "gt", "left": "close", "right": "adx"},
        {"op": "gt", "left": "z", "right": "sd"},
        {"op": "gt", "left": "up", "right": 2000.0},
        {"op": "lt", "left": "z", "right": -11.0},
        {"op": "between", "left": "up", "low": 1.0, "high": 2.0, "bounds": "inclusive"},
        {"op": "cross_above", "left": "close", "right": "atr14"},
        {"op": "cross_above", "left": "close", "right": 2000.0},
        {"op": "gt", "left": "sd", "right": {"factor": -1.0, "of": "atr14"}},
        {"op": "cross_above", "left": "close"},
        {"op": "ge", "left": "rt", "right": 0.5},
        {"op": "gt", "left": "close", "right": "nope"},
    ])  # fmt: skip
    def test_refused_conditions(self, cond: dict[str, Any]) -> None:
        with pytest.raises(ValidationError):
            load(self._doc(cond))

    def test_the_class_check_never_touches_v1_style_conditions(self) -> None:
        # /1-style comparisons keep their /2 meaning inside /3 (no class check without a /3 element)
        load(with_entry({"op": "gt", "left": "close", "right": 2000.0}))
        load(with_entry({"op": "gt", "left": "close", "right": "atr14"}))

    def test_exit_when_rules(self) -> None:
        good = copy.deepcopy(MEAN_REVERSION)
        good["exits"]["exit_when"]["sell"] = [{"op": "gt", "left": "close", "right": "bb_mid"}]
        with pytest.raises(ValidationError, match="no sell entry"):
            load(good)
        bad = copy.deepcopy(MEAN_REVERSION)
        bad["exits"]["exit_when"] = {"buy": [{"op": "gt", "left": "nope", "right": 0.0}]}
        with pytest.raises(ValidationError, match="unknown references"):
            load(bad)
        bad["exits"]["exit_when"] = {}
        with pytest.raises(ValidationError, match="buy and / or sell"):
            load(bad)

    def test_exit_shapes(self) -> None:
        ex = base()["exits"]
        assert (
            load({**base(), "exits": {**ex, "breakeven": {"trigger_atr": 1.0}}}).exits.breakeven
            is not None
        )
        for bad in ({"breakeven": {"trigger_atr": 1.0, "offset_atr": 1.0}}, {"trailing_atr": {"multiple": 0}},
                    {"trailing_atr": {"multiple": 2.0, "activation_atr": 0}},
                    {"session_exit": {"clock": "utc", "start": "16:00", "end": "07:00"}}):  # fmt: skip
            with pytest.raises(ValidationError):
                load({**base(), "exits": {**ex, **bad}})
        bare = {"atr": "atr14", "stop_loss_atr": 1.5}
        with pytest.raises(ValidationError, match="exits need a target"):
            load({**base(), "exits": bare})
        assert (
            load({**base(), "exits": {**bare, "trailing_atr": {"multiple": 3.0}}}).exits.max_bars
            is None
        )

    @staticmethod
    def _doc(cond: dict[str, Any]) -> dict[str, Any]:
        doc = with_indicators(
            sd={"kind": "stdev", "period": 20}, z={"kind": "zscore", "period": 20},
            up={"kind": "bollinger", "period": 20, "band": "upper", "k": 2.0}, adx={"kind": "adx", "period": 14},
            pdi={"kind": "plus_di", "period": 14}, mdi={"kind": "minus_di", "period": 14},
            asia={"kind": "session_high", "period": 1, "clock": "utc", "start": "00:00", "end": "07:00"},
            rt={"kind": "retest", "period": 1, "level": "asia", "direction": "above"},
        )  # fmt: skip
        doc["entries"] = [{"side": "buy", "all": [cond]}]
        return doc


# ============================================================================ native: Python only
class TestNative:
    def test_the_interpreter_refuses_v3_with_its_format_code(self) -> None:
        gaps = interp.unsupported(MEAN_REVERSION)
        assert [g["code"] for g in gaps] == ["unsupported:format"]
        assert interp.native_refusal(MEAN_REVERSION) == "unsupported:format"

    def test_mql5_parity_and_capability_report_say_research_engine_only(self) -> None:
        parity = candidates.mql5_parity(MEAN_REVERSION, factory_campaign.PARITY_INDICATORS)
        assert parity["capability"] == "research_engine_only" and not parity["verified"]
        assert any("techi-strategy/3" in r for r in parity["reasons"])
        report = native.capability_report(MEAN_REVERSION)
        assert report["status"] == native.RESEARCH_ENGINE_ONLY and report["native_package"] is False
        assert report["executor"] is None and report["spec_format"] == FORMAT_V3

    def test_the_interpreter_sources_are_unchanged(self) -> None:
        # the accepted H8 EX5 was compiled from this tree: WS-B1 changes no MQL5 source
        assert interp.source_manifest()["source_tree"].startswith("93d1af0e")


# ============================================================================ D-6: the interpreter source root
class TestSourceRoot:
    def test_explicit_project_root_wins_and_fails_closed(self, tmp_path: Path) -> None:
        got = interp.resolve_source_root({"MAQ_PROJECT_ROOT": str(tmp_path)})
        assert got == tmp_path / "tools" / "mt5" / "research" / "MQL5"
        with pytest.raises(interp.InterpreterError, match="missing interpreter source"):
            interp.source_files(got)  # a wrong explicit root never falls back

    def test_the_checkout_path_in_a_repository(self) -> None:
        assert interp.resolve_source_root({}) == ROOT / "tools" / "mt5" / "research" / "MQL5"
        assert interp.SOURCE_ROOT == ROOT / "tools" / "mt5" / "research" / "MQL5"

    def test_an_installed_package_finds_the_image_root(self, tmp_path: Path) -> None:
        # production image (D-6): the module sits under the virtualenv, the sources under /app
        here = (
            tmp_path
            / "opt/venv/lib/python3.13/site-packages/maq_api/research/native_interpreter.py"
        )
        app = tmp_path / "app"
        (app / "tools/mt5/research/MQL5").mkdir(parents=True)
        assert (
            interp.resolve_source_root({}, here=here, known=(app,))
            == app / "tools/mt5/research/MQL5"
        )
        # nothing exists: the checkout path (reading it reports the missing sources)
        assert interp.resolve_source_root({}, here=here, known=(tmp_path / "none",)) == (
            tmp_path / "opt/venv/tools/mt5/research/MQL5"
        )  # the D-6 path: reading it reports the gap

    def test_the_image_root_gives_the_same_source_identity(self, tmp_path: Path) -> None:
        app = tmp_path / "app"
        for rel, data in interp.source_files().items():
            path = app / "tools/mt5/research/MQL5" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        here = (
            tmp_path
            / "opt/venv/lib/python3.13/site-packages/maq_api/research/native_interpreter.py"
        )
        root = interp.resolve_source_root({}, here=here, known=(app,))
        assert interp.source_manifest(root) == interp.source_manifest()


def test_strategy_spec_is_the_loader() -> None:
    assert isinstance(load(MEAN_REVERSION), StrategySpec)

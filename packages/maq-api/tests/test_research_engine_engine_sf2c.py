"""SF-2C engine (local, synthetic only): execution spread from a frozen profile, session rollover
filter, swap at server midnight by the D-SF-9 rule, conservative margin check, benchmark costs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maq_api.factory.spec import SpreadScenario, StrategySpec
from research_engine import engine, protocol

from .test_research_engine_engine import FLAT, GOLD, UP, simple_spec, warm

RULE = "gmt2_gmt3_us_dst"  # November 2026: server = UTC + 2
GOLD_M = engine.Contract(tick_size=0.01, tick_value=1.0, volume_min=0.01, volume_step=0.01,
                         point=0.01, contract_size=100)  # fmt: skip
PROFILE: dict[str, Any] = {
    "break": {"close": "23:59", "open": "01:02", "close_minute": 1439, "open_minute": 62},
    "windows": {"pre_break": {"window_minutes": 20, "p50": 0.40, "p95": 0.40},
                "post_open": {"window_minutes": 60, "p50": 0.09, "p95": 0.14}},
    "hours": {f"{h:02d}": {"p50": 0.08, "p95": 0.12} for h in range(1, 24) if h != 14},  # 14 missing
}  # fmt: skip


def model(
    name: str = "profile_base", rule: str = "bucket_p50", value: float | None = None
) -> engine.SpreadModel:
    return engine.SpreadModel.from_profile(
        PROFILE, "f" * 64, SpreadScenario(name=name, rule=rule, value=value), RULE
    )


def bars_at(start: datetime, ohlc: list[tuple[float, float, float, float]]) -> list[engine.Bar]:
    # the bar column is the observed MINIMUM: 0.0 here, so any cost seen comes from the model
    return [
        engine.Bar(start + timedelta(minutes=5 * i), o, h, lo, c, 0.0)
        for i, (o, h, lo, c) in enumerate(ohlc)
    ]


DAY = datetime(2026, 11, 3, 8, 0, tzinfo=UTC)  # Tuesday 10:00 server
SEQ = [*warm(), UP, FLAT, FLAT, FLAT, FLAT]


class TestFillSpread:
    @pytest.mark.parametrize(("scenario", "rule", "value", "paid"), [
        ("profile_base", "bucket_p50", None, 0.08),
        ("profile_stress", "bucket_p95", None, 0.12),
        ("flat_0.20", "flat", 0.20, 0.20),
    ])  # fmt: skip
    def test_the_fill_pays_the_profile_never_the_bar_column(self, scenario: str, rule: str,
                                                            value: float | None, paid: float) -> None:  # fmt: skip
        r = engine.run(
            simple_spec(),
            bars_at(DAY, SEQ),
            GOLD,
            engine.Costs(spread_model=model(scenario, rule, value)),
        )
        t = r.trades[0]
        assert t.entry_price == pytest.approx(100.0 + paid)  # BUY at bid + modeled spread, once
        assert r.label == "modeled_execution_spread"
        assert r.settings["spread_model"] == {
            "scenario": scenario,
            "rule": RULE,
            "profile_sha256": "f" * 64,
        }
        legacy = engine.run(simple_spec(), bars_at(DAY, SEQ), GOLD, engine.Costs())
        assert (
            legacy.trades[0].entry_price == pytest.approx(100.0)
            and legacy.label == "modeled_spread"
        )

    def test_inside_the_break_windows_every_scenario_pays_at_least_the_window_p95(self) -> None:
        late = datetime(
            2026, 11, 3, 21, 20, tzinfo=UTC
        )  # server 23:20; the entry bar opens 23:40 (window from 23:39)
        r = engine.run(
            simple_spec(),
            bars_at(late, SEQ),
            GOLD,
            engine.Costs(spread_model=model("flat_0.15", "flat", 0.15)),
        )
        assert r.trades[0].entry_time.startswith("2026-11-03T21:40")
        assert r.trades[0].entry_price == pytest.approx(100.0 + 0.40)
        assert model().at(datetime(2026, 11, 3, 23, 30, tzinfo=UTC))[0] == pytest.approx(
            0.14
        )  # 01:30 server

    def test_a_missing_hour_pays_the_larger_neighbour_p95_and_is_counted(self) -> None:
        noon = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)  # server 14:00, missing from the profile
        r = engine.run(simple_spec(), bars_at(noon, SEQ), GOLD, engine.Costs(spread_model=model()))
        assert r.trades[0].entry_price == pytest.approx(100.0 + 0.12)
        assert r.skipped["missing_bucket_fills"] >= 1

    def test_the_random_benchmark_pays_the_same_spread(self) -> None:
        bars = bars_at(DAY, [FLAT] * 300)
        res = engine.run(simple_spec(), bars_at(DAY, [*warm(), *([UP, FLAT, FLAT, FLAT] * 20)]), GOLD,
                         engine.Costs(spread_model=model("flat_0.20", "flat", 0.20)))  # fmt: skip
        with_model = protocol.benchmark(bars, res, GOLD, engine.Costs(spread_model=model("flat_0.20", "flat", 0.20)),
                                        start=0, end=300, seeds=20)  # fmt: skip
        without = protocol.benchmark(bars, res, GOLD, engine.Costs(), start=0, end=300, seeds=20)
        assert all(
            a < b for a, b in zip(with_model, without, strict=True)
        )  # flat prices: only costs differ


def session_spec() -> StrategySpec:
    base = simple_spec().model_dump(mode="json", exclude_none=True)
    base["costs"] = {"execution_spread": {"account_type": "standard",
                     "calibration": {"source": "mt5_tick_export", "min_trading_days": 5, "min_minutes_per_hour": 55},
                     "session_windows": {"pre_break_minutes": 20, "post_open_minutes": 60},
                     "scenarios": [{"name": "profile_base", "rule": "bucket_p50"}]}}  # fmt: skip
    base["filters"] = {
        "rollover": {
            "rule": "server_session_window",
            "before_break_minutes": 30,
            "after_open_minutes": 15,
        }
    }
    return StrategySpec.model_validate(base)


class TestSessionFilter:
    def test_no_entry_near_the_daily_break_and_none_without_a_session(self) -> None:
        near = datetime(
            2026, 11, 3, 21, 15, tzinfo=UTC
        )  # signal bar 23:30 server, entry 23:35: blocked
        r = engine.run(session_spec(), bars_at(near, SEQ), GOLD, engine.Costs(spread_model=model()))
        assert r.trades == [] and r.skipped["rollover_window"] >= 1
        ok = engine.run(session_spec(), bars_at(DAY, SEQ), GOLD, engine.Costs(spread_model=model()))
        assert len(ok.trades) == 1
        none = engine.run(session_spec(), bars_at(DAY, SEQ), GOLD, engine.Costs())
        assert none.trades == [] and none.skipped["no_session"] >= 1


class TestSwapAndMargin:
    def _crossing(self, start: datetime, **costs: Any) -> engine.Trade:
        spec = simple_spec(exits={"atr": "atr2", "stop_loss_atr": 20.0, "max_bars": 6})
        r = engine.run(spec, bars_at(start, [*warm(), UP, *[FLAT] * 8]), GOLD,
                       engine.Costs(swap_long_points=-50.0, **costs))  # fmt: skip
        return r.trades[0]

    def test_swap_is_charged_at_server_midnight_by_the_rule(self) -> None:
        # entry 21:40 UTC, exit 30 min later: crosses 22:00 UTC = server midnight in November
        t = self._crossing(datetime(2026, 11, 3, 21, 20, tzinfo=UTC), timezone_rule=RULE)
        assert t.swap == pytest.approx(-50.0 * 0.01 * 100 * t.volume)  # 1 point = 1 USD per lot
        # the same clock time in July: server midnight was 21:00 UTC, already passed: no swap
        assert (
            self._crossing(datetime(2026, 7, 7, 21, 20, tzinfo=UTC), timezone_rule=RULE).swap == 0.0
        )
        # Wednesday's rollover (server midnight Wed -> Thu) is triple
        wed = self._crossing(datetime(2026, 11, 4, 21, 20, tzinfo=UTC), timezone_rule=RULE)
        assert wed.swap == pytest.approx(3 * -50.0 * 0.01 * 100 * wed.volume)
        # without a rule (and no rollover time) the swap is not modelled
        assert self._crossing(datetime(2026, 11, 3, 21, 20, tzinfo=UTC)).swap == 0.0

    def test_the_margin_check_refuses_an_entry_the_balance_cannot_carry(self) -> None:
        ok = engine.run(simple_spec(), bars_at(DAY, SEQ), GOLD_M, engine.Costs(margin_leverage=200))
        assert len(ok.trades) == 1
        # 1 % risk at a 1.0 stop sizes 0.01 x balance / 100 lots: margin = balance / leverage
        refused = engine.run(
            simple_spec(), bars_at(DAY, SEQ), GOLD_M, engine.Costs(margin_leverage=0.9)
        )
        assert refused.trades == [] and refused.skipped["insufficient_margin"] == 1

"""Multi-asset research (LAB): register, periods, money, financing, plan, shared risk, answers across markets.

Synthetic bars and hand-computed amounts only; no broker history, no server."""

from __future__ import annotations

import functools
import hashlib
import itertools
import json
import random
import subprocess
import sys
import tempfile
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz
from maq_api.factory.registry import read_file
from maq_api.factory.spec import StrategySpec
from maq_api.research import (
    campaigns,
    cross_market,
    datasets,
    firewall,
    instrument_spans,
    instruments,
    lab_looks,
    multi_asset,
    portfolio,
    spans,
)
from research_engine import engine, market, market_run, multi_asset_study, runner

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools" / "research"))
import history_export  # noqa: E402

RULE = instruments.TIMEZONE_RULE
OTHERS = tuple(s for s in instruments.SYMBOLS if s != instruments.GOLD)
LEDGER = multi_asset.LEDGER  # the real one, before a test replaces it


@pytest.fixture(autouse=True)
def record(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty record of LAB trials: a new line in the real one must not move a synthetic result."""
    place = tmp_path_factory.mktemp("ledger")
    (place / lab_looks.FILE).write_text("")
    monkeypatch.setattr(multi_asset, "LEDGER", place)
    return place


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)  # type: ignore[misc, arg-type]


def rates(currency: str, usd: float, at: datetime | None = None) -> market.RateSeries:
    """One known rate per hour over the test year."""
    first = at or utc(2019, 1, 1)
    times = tuple(first + timedelta(hours=k) for k in range(24 * 366))
    return market.RateSeries(currency, times, (usd,) * len(times), "f" * 64)


def of(symbol: str, rows: tuple[market.FinancingRow, ...] = (), **usd: float) -> market.Market:
    return market.Market(instruments.get(symbol), {c: rates(c, v) for c, v in usd.items()}, market.Financing(rows))


def year(long: float, short: float) -> market.FinancingRow:
    return market.FinancingRow(date(2019, 1, 1), date(2019, 12, 31), long, short, "modelled", "test")


# ------------------------------------------------------------------------------------------------ the register
def test_six_instruments_and_no_default() -> None:
    assert instruments.SYMBOLS == ("XAUUSD", "EURUSD", "USDJPY", "US500", "DE40", "XTIUSD")
    for name in ("GBPUSD", "EURUSD.r", "", None):
        with pytest.raises(instruments.InstrumentRefused, match="instrument_unregistered"):
            instruments.symbol_of(name)
    gold = instruments.get("XAUUSD")
    for symbol in OTHERS:
        row = instruments.get(symbol)
        assert (row.spread, row.slippage, row.swap, row.sessions) != (gold.spread, gold.slippage, gold.swap, gold.sessions)
        assert row.spread.value != gold.spread.value and row.slippage.value > 0 and row.spread.source


def test_the_register_agrees_with_the_terminals_tick_value() -> None:
    """contract size x tick size x rate = the tick value the terminal stated in dollars on the day of the snapshot."""
    for row in instruments.REGISTRY:
        per_tick = row.contract_size * row.tick_size
        rate = row.tick_value_snapshot / per_tick
        if row.profit_currency == "USD":
            assert rate == pytest.approx(1.0)
        else:
            low, high = {"JPY": (1 / 200, 1 / 100), "EUR": (0.9, 1.3)}[row.profit_currency]
            assert low < rate < high


def test_a_published_average_never_starts_a_run() -> None:
    for row in instruments.REGISTRY:
        assert row.spread.basis == "measured" and "June 2026" in row.spread.source
        published = replace(row, spread=replace(row.spread, basis="indicative"), sessions=replace(row.sessions, history="unverified"))
        assert instruments.run_blockers(published) == ["spread_not_measured", "sessions_of_the_past_not_checked"]
    assert instruments.CARRY_RELEASED is False


def test_holidays_and_home_hours() -> None:
    ny, xetra = instruments.get("US500").home[0], instruments.get("DE40").home[0]
    assert not instruments.home_market_open(ny, date(2024, 7, 4)) and instruments.home_market_open(xetra, date(2024, 7, 4))
    assert not instruments.home_market_open(xetra, date(2024, 5, 1)) and instruments.home_market_open(ny, date(2024, 5, 1))
    assert not instruments.home_market_open(ny, date(2024, 3, 29)) and not instruments.home_market_open(xetra, date(2024, 3, 29))


# ------------------------------------------------------------------------------------------------ periods
def test_each_new_instrument_has_its_own_periods_and_gold_keeps_its_register() -> None:
    assert spans.REGISTER_SHA256.startswith("74811b4a5e18")
    for symbol in OTHERS:
        assert instrument_spans.assert_window(utc(2019, 1, 2), utc(2019, 6, 1), instrument=symbol)["span_class"] == "D"
        for a, b, code in ((utc(2023, 1, 2), utc(2023, 2, 1), "validation_span_refused"), (utc(2025, 10, 1), utc(2025, 11, 1), "exposed_span_refused"),
                           (utc(2026, 8, 1), utc(2026, 8, 11), "holdout_refused"), (utc(2021, 12, 1), utc(2022, 2, 1), "validation_span_refused"),
                           (utc(1999, 1, 1), utc(1999, 2, 1), "unclassified_refused")):  # fmt: skip
            with pytest.raises(spans.SpanRefused, match=code):
                instrument_spans.assert_window(a, b, instrument=symbol)
    with pytest.raises(instruments.InstrumentRefused):
        instrument_spans.classify(utc(2019, 1, 2), utc(2019, 2, 1), "GBPUSD")
    now, before = instrument_spans.classify(utc(2019, 1, 2), utc(2019, 2, 1), "XAUUSD"), spans.classify(utc(2019, 1, 2), utc(2019, 2, 1))
    assert now["register_sha256"] == before["register_sha256"] and now["span_class"] == before["span_class"]


# ------------------------------------------------------------------------------------------------ money
@pytest.mark.parametrize(("symbol", "usd", "price", "move", "volume", "expected"), [
    ("XAUUSD", {}, 1300.0, 2.0, 0.10, 20.0),  # 100 oz x 0.10 x 2.00
    ("EURUSD", {}, 1.12, 0.0010, 0.50, 50.0),  # 100 000 x 0.50 x 0.0010
    ("USDJPY", {"JPY": 1 / 110.0}, 110.0, 0.10, 0.50, 5000.0 / 110.0),  # 5 000 yen
    ("US500", {}, 2900.0, 10.0, 0.5, 5.0),  # 1 x 0.5 x 10
    ("DE40", {"EUR": 1.10}, 12000.0, 10.0, 0.5, 5.5),  # 5 euro at 1.10
    ("XTIUSD", {}, 60.0, 0.50, 0.20, 10.0),  # 100 barrels x 0.20 x 0.50
])  # fmt: skip
def test_a_price_move_in_dollars(symbol: str, usd: dict[str, float], price: float, move: float, volume: float, expected: float) -> None:
    m = of(symbol, **usd)
    assert price > move and move * m.contract().value_per_price * volume * m.rate(utc(2019, 3, 5, 12)) == pytest.approx(expected)


def test_a_rate_is_never_read_before_it_is_known_or_when_it_is_old() -> None:
    bars = [engine.Bar(utc(2019, 3, 5, h), 1.0, 1.0, 1.0, 100.0 + h, 0.0) for h in range(3)]
    jpy = market.RateSeries.from_bars("USDJPY", bars, timedelta(hours=1), "a" * 64)
    assert jpy.at(utc(2019, 3, 5, 2, 59)) == pytest.approx(1 / 101)  # the 02:00 bar closes at 03:00
    assert jpy.at(utc(2019, 3, 5, 3)) == pytest.approx(1 / 102)
    for when in (utc(2019, 3, 5, 0, 30), utc(2019, 3, 9, 4)):
        with pytest.raises(market.MarketError, match="rate_unavailable"):
            jpy.at(when)
    with pytest.raises(market.MarketError, match="rate_missing"):
        market.Market(instruments.get("DE40"))


# ------------------------------------------------------------------------------------------------ financing
def test_a_night_without_a_dated_rate_stops_the_run_and_todays_rate_is_no_answer() -> None:
    m = of("EURUSD")
    assert m.swap("buy", 1.0, utc(2019, 3, 5, 8), utc(2019, 3, 5, 15)) == 0.0  # no midnight crossed
    with pytest.raises(market.FinancingUnavailable):
        m.swap("buy", 1.0, utc(2019, 3, 5, 8), utc(2019, 3, 6, 8))
    with pytest.raises(market.MarketError, match="invalid_financing"):
        market.Financing((year(1, 1), year(2, 2)))


@pytest.mark.parametrize(("symbol", "usd", "night"), [
    ("EURUSD", {}, 2.0),  # 2 points x 0.00001 x 100 000
    ("USDJPY", {"JPY": 1 / 110.0}, 200.0 / 110.0),  # 2 points = 200 yen
    ("US500", {}, 2.0),  # dollars per lot
    ("DE40", {"EUR": 1.10}, 2.2),  # euro per lot
    ("XTIUSD", {}, 0.2),  # 2 points x 0.001 x 100
])  # fmt: skip
def test_a_night_in_each_swap_unit_and_the_triple_day(symbol: str, usd: dict[str, float], night: float) -> None:
    m = of(symbol, (year(2.0, -2.0),), **usd)
    tuesday, monday = utc(2019, 3, 5, 12), utc(2019, 3, 4, 12)
    assert m.swap("buy", 1.0, monday, tuesday) == pytest.approx(night)
    assert m.swap("sell", 0.5, monday, tuesday) == pytest.approx(-night / 2)
    # a whole week = 7 nights on every instrument, wherever the triple day is; Saturday and Sunday are inside it
    assert m.swap("buy", 1.0, monday, monday + timedelta(days=7)) == pytest.approx(7 * night)
    friday = utc(2019, 3, 8, 12)
    triple_on_friday = instruments.get(symbol).swap.triple_weekday == 4
    assert m.swap("buy", 1.0, friday, friday + timedelta(days=3)) == pytest.approx(night * (3 if triple_on_friday else 1))


# ------------------------------------------------------------------------------------------------ calendar and bars
STEPS = 30


def session_bars(m: market.Market, first: date, days: int, minutes: int, seed: int = 7) -> list[engine.Bar]:
    """Bars for every minute the instrument's own sessions are open."""
    rng, out = random.Random(seed), []
    price = {"XAUUSD": 1300.0, "EURUSD": 1.12, "USDJPY": 110.0, "US500": 2900.0, "DE40": 12000.0, "XTIUSD": 60.0}[m.instrument.symbol]
    size, step = price * 0.0006, timedelta(minutes=minutes)
    for k in range(days):
        day = first + timedelta(days=k)
        for a, b in m.instrument.sessions.of(day.weekday()):
            for minute in range(a // minutes * minutes, b, minutes):
                start = tz.to_utc(RULE, datetime(day.year, day.month, day.day) + timedelta(minutes=minute))
                # a walk INSIDE the bar: made-up wicks would favour stop fills and look like an edge
                path = list(itertools.accumulate((rng.gauss(0, size / STEPS**0.5) for _ in range(STEPS)), initial=price))
                out.append(engine.Bar(start, price, max(path), min(path), path[-1], 0.0))
                price = path[-1]
    assert all(b.time - a.time >= step for a, b in itertools.pairwise(out))
    return out


@pytest.mark.parametrize("symbol", instruments.SYMBOLS)
def test_an_instruments_own_calendar_has_no_false_gap_and_a_missing_hour_is_one(symbol: str) -> None:
    m = of(symbol, JPY=1 / 110, EUR=1.1)
    bars = session_bars(m, date(2019, 3, 4), 12, 15)  # over the DST change of 10 March
    step = timedelta(minutes=15)
    assert engine.unsupported_gaps(bars, step, market=m) == {}
    k = next(i for i, b in enumerate(bars) if b.time >= utc(2019, 3, 6, 10))
    assert set(engine.unsupported_gaps(bars[:k] + bars[k + 8 :], step, market=m).values()) == {120.0}


def test_golds_closed_day_does_not_hide_a_hole_of_another_instrument() -> None:
    """Good Friday: gold's calendar would excuse the hole; the other five have no documented closure."""
    m = of("US500")
    bars = [b for b in session_bars(m, date(2019, 4, 15), 8, 60) if tz.to_server(RULE, b.time).date() != date(2019, 4, 19)]
    assert sum(engine.unsupported_gaps(bars, timedelta(hours=1), market=m).values()) > 20 * 60


def test_h4_and_daily_bars_follow_the_server_day_and_an_incomplete_one_is_dropped() -> None:
    m = of("XAUUSD")
    bars = session_bars(m, date(2019, 3, 4), 5, 60)
    days, made = market.aggregate(bars, 60, 1440, m)
    assert [tz.to_server(RULE, b.time).hour for b in days] == [1] * 5 and made["dropped_incomplete"] == 0
    assert days[0].open == bars[0].open and days[0].high == max(b.high for b in bars[:23]) and days[0].close == bars[22].close
    h4, _ = market.aggregate(bars, 60, 240, m)
    assert [tz.to_server(RULE, b.time).hour for b in h4[:6]] == [1, 4, 8, 12, 16, 20]
    fewer, made = market.aggregate(bars[:5] + bars[6:], 60, 1440, m)
    assert len(fewer) == 4 and made["dropped_incomplete"] == 1
    with pytest.raises(market.MarketError, match="timeframe_mismatch"):
        market.aggregate(bars, 60, 15, m)


# ------------------------------------------------------------------------------------------------ the engine
def template() -> StrategySpec:
    return read_file(REPO / "config", "SF-XAU-H1-MOM-001.v0.5.yaml")


def simple(symbol: str, timeframe: str = "H1", max_bars: int = 3) -> StrategySpec:
    """Buy above, sell below the 5-bar average: many trades, all in the market's own units."""
    body = template().model_dump(mode="json", exclude_none=True)
    body.update(indicators={"atr5": {"kind": "atr", "period": 5}, "avg": {"kind": "sma", "period": 5}},
                entries=[{"side": "buy", "all": [{"op": "gt", "left": "close", "right": "avg"}]}, {"side": "sell", "all": [{"op": "lt", "left": "close", "right": "avg"}]}],
                exits={"atr": "atr5", "stop_loss_atr": 2.0, "take_profit_atr": 2.0, "max_bars": max_bars}, timeframe=timeframe, strategy_id="SF-XAU-TEST-001", filters=None)  # fmt: skip
    return multi_asset.on_instrument(StrategySpec.model_validate(body), symbol)


def cost_file(symbol: str, **changes: Any) -> bytes:
    row = instruments.get(symbol)
    body = {"format": market_run.COSTS_FORMAT, "instrument": symbol, "registry_sha256": instruments.REGISTRY_SHA256,
            "spread": {"basis": "measured", "measured": ["2026-06-01", "2026-06-30"], "source_sha256": "b" * 64, "hours": {str(h): [row.spread.value, row.spread.value * 2] for h in range(24)}},
            "slippage": {"value": row.slippage.value, "basis": "assumption", "source": "test"},
            "commission": {"value": 0.0, "basis": "documented", "source": "test"},
            "scenarios": {"base": {"spread_multiplier": 1, "slippage_multiplier": 1, "commission_add": 0},
                          "stress": {"spread_multiplier": 2, "slippage_multiplier": 2, "commission_add": 1}},
            "financing": [{"first": f"2019-{q}-01", "last": f"2019-{z}", "long": row.swap.long * 1.1, "short": row.swap.short * 1.1, "basis": "modelled", "source": "test"}
                          for q, z in (("01", "03-31"), ("04", "06-30"), ("07", "09-30"), ("10", "12-31"))],
            **changes}  # fmt: skip
    return json.dumps(body).encode()


def test_gold_is_byte_identical_without_a_market() -> None:
    """The optional hook changes nothing: a market that says exactly what gold's constants say gives the same trades."""
    m = of("XAUUSD")
    bars = session_bars(m, date(2019, 3, 4), 26, 60)
    costs = engine.Costs(slippage=0.1, commission_per_lot=0.0)
    spec = simple("XAUUSD")
    assert spec.instrument == "XAUUSD"
    plain = engine.run(spec, bars, m.contract(), costs)

    class AsGold:
        def rate(self, when: datetime) -> float:
            return 1.0

        def swap(self, *a: Any) -> float:
            return 0.0

        def closed(self, lo: datetime, hi: datetime) -> list[tuple[datetime, datetime]]:
            return engine._closed_intervals(lo, hi, ())

    assert len(plain.trades) > 50 and engine.run(spec, bars, m.contract(), costs, market=AsGold()).digest() == plain.digest()


@pytest.mark.parametrize("symbol", instruments.SYMBOLS)
def test_every_trade_is_sized_and_paid_in_dollars(symbol: str) -> None:
    m = of(symbol, (year(-3.0, 1.0),), JPY=1 / 110, EUR=1.1)
    bars = session_bars(m, date(2019, 3, 4), 26, 60)
    row, spec = m.instrument, simple(symbol)
    costs = market_run.engine_costs(market_run.load_costs(cost_file(symbol), row), "base", row, m)
    result = engine.run(spec, bars, m.contract(), costs, reject_unsupported_gaps=True, clock_rule=RULE, market=m)
    done = [t for t in result.trades if t.exit_index is not None]
    assert len(done) > 30
    rate = {"JPY": 1 / 110, "EUR": 1.1}.get(row.profit_currency, 1.0)
    for t in done:
        sign = 1 if t.side == "buy" else -1
        assert t.gross == pytest.approx(sign * (t.exit_price - t.entry_price) * row.contract_size * t.volume * rate)
        risked = abs(t.entry_price - t.stop) * row.contract_size * t.volume * rate
        assert risked <= 10_600 * spec.risk.risk_per_trade * 1.001  # 0.25 % of the balance, never above it
        assert t.volume >= row.volume_min and abs(t.volume / row.volume_step - round(t.volume / row.volume_step)) < 1e-6
    if symbol not in ("US500", "DE40"):  # at 0.1 lot steps the smallest index size already uses most of 25 dollars
        assert max(abs(t.entry_price - t.stop) * row.contract_size * t.volume * rate for t in done) > 15


def test_a_market_run_accepts_no_second_calendar_or_swap() -> None:
    m, spec = of("EURUSD"), simple("EURUSD")
    with pytest.raises(ValueError, match="its own calendar"):
        engine.run(spec, session_bars(m, date(2019, 3, 4), 5, 60), m.contract(), engine.Costs(timezone_rule=RULE), market=m)


# ------------------------------------------------------------------------------------------------ gold's path stays gold's
def test_the_gold_runner_refuses_another_instrument() -> None:
    with pytest.raises(runner.RunError, match="instrument_not_gold"):
        runner.check_strategy_source(simple("EURUSD"), False, {})
    runner.check_strategy_source(template(), False, {})


def test_a_campaign_refuses_a_dataset_of_another_instrument() -> None:
    window = (utc(2019, 1, 2), utc(2019, 6, 1))
    problem = campaigns._span_problem("development", "a" * 64, window, {"symbol": "EURUSD", "timeframe": "PERIOD_H1"})
    assert problem is not None and "XAUUSD only" in problem
    assert campaigns._span_problem("development", "a" * 64, window, {"symbol": "XAUUSD", "timeframe": "PERIOD_H1"}) is None


def test_a_dataset_is_classed_by_its_own_instruments_periods() -> None:
    used = [{"kind": "trial", "ref": "x", "start": utc(2019, 1, 1), "end": utc(2020, 1, 1)}]
    window = (utc(2019, 1, 2), utc(2019, 6, 1))
    assert datasets.classify_proposal(*window, used)["proposed_class"] == "C"  # gold's record
    assert datasets.classify_proposal(*window, used, "EURUSD")["proposed_class"] == "D"  # says nothing about the euro
    assert datasets.classify_proposal(utc(2023, 1, 2), utc(2023, 6, 1), [], "EURUSD")["proposed_class"] == "V"
    assert datasets.classify_proposal(utc(2021, 6, 1), utc(2022, 6, 1), [], "EURUSD")["proposed_class"] == "U"
    assert datasets.classify_proposal(*window, [], "GBPUSD")["proposed_class"] == "U"


def test_no_gold_value_moves_to_another_market() -> None:
    moved = multi_asset.on_instrument(template(), "USDJPY")
    text = json.dumps(moved.model_dump(mode="json", exclude_none=True))
    assert moved.instrument == "USDJPY" and moved.version_id() != template().version_id()
    assert "flat_0" not in text and "slippage_scenarios" not in text and "broker_verified" not in text and not moved.conventions
    assert moved.entries == template().entries and moved.exits == template().exits
    body = template().model_dump(mode="json", exclude_none=True)
    body["entries"][0]["all"].append({"op": "gt", "left": "close", "right": 1500.0})
    with pytest.raises(multi_asset.PlanRefused, match="rule_bound_to_a_market"):
        multi_asset.on_instrument(StrategySpec.model_validate(body), "EURUSD")
    body = template().model_dump(mode="json", exclude_none=True)
    body["format"], body["exits"]["min_stop_distance"] = "techi-strategy/2", 1.5
    with pytest.raises(multi_asset.PlanRefused, match="min_stop_distance"):
        multi_asset.on_instrument(StrategySpec.model_validate(body), "EURUSD")


# ------------------------------------------------------------------------------------------------ the plan
WINDOW = ("2019-03-04T00:00:00+00:00", "2019-06-29T00:00:00+00:00")


SHA = "c" * 64
SMALL = {"dataset": SHA, "costs": SHA, "rates": {}}


def a_plan(specs: list[StrategySpec], inputs: dict[str, Any] | None = None, **changes: Any) -> dict[str, Any]:
    units = [{"mechanism": "m1", "instrument": s.instrument, "timeframe": s.timeframe, "strategy_version": s.version_id(), "windows": ["first"]} for s in specs]
    body = multi_asset.template("lab-test", [{"id": "m1", "kind": "trend", "why": "a test"}], units, {"first": WINDOW}, ["base", "stress"],
                                {"go": "x", "no_go": "y"}, market_run.engine_sha256(),
                                {k: {"first": v} for k, v in (inputs or {s.instrument: {"dataset": SHA, "costs": SHA, "rates": {}} for s in specs}).items()}, ["trend_up", "range"])  # fmt: skip
    return {**body, **changes}


def test_a_plan_counts_every_unit_and_the_total_only_grows(tmp_path: Path) -> None:
    plan = a_plan([simple("EURUSD"), simple("DE40")])
    assert multi_asset.validate(plan) == {"units": 2, "executions": 4}  # without the marks no total is claimed
    assert multi_asset.validate(plan, marks=tmp_path) == {"units": 2, "executions": 4, "earlier_units": 0, "programme_units": 4789, "programme_executions": 5781}
    for change, code in (({"windows": {"first": ["2023-01-02T00:00:00+00:00", "2023-02-01T00:00:00+00:00"]}}, "validation_span_refused"),
                         ({"windows": {"first": ["2026-08-01T00:00:00+00:00", "2026-08-12T00:00:00+00:00"]}}, "holdout_refused"),
                         ({"mechanisms": [{"id": "m1", "kind": "carry", "why": "a test"}]}, "carry_locked"),
                         ({"registry_sha256": "0" * 64}, "register_changed"), ({"criteria": {}}, "no_criteria"),
                         ({"units": plan["units"] * 2}, "unit_twice"), ({"scenarios": ["stress"]}, "invalid_scenarios"), ({"scenarios": ["base"]}, "invalid_scenarios"),
                         ({"windows": {"first": WINDOW, "again": WINDOW}}, "invalid_window"), ({"days": "some"}, "invalid_days"),
                         ({"units": [{**u, "windows": ["first", "again"]} for u in plan["units"]], "windows": {"first": WINDOW, "again": WINDOW},
                           "inputs": {s: dict.fromkeys(("first", "again"), SMALL) for s in plan["inputs"]}}, "windows_overlap"),
                         ({"units": [{**u, "windows": []} for u in plan["units"]]}, "invalid_unit"), ({"regimes": ["warmup"]}, "invalid_regimes"),
                         ({"inputs": {}}, "invalid_inputs"), ({"inputs": {**plan["inputs"], "EURUSD": {"first": {**SMALL, "dataset": "x"}}}}, "invalid_inputs")):  # fmt: skip
        with pytest.raises(ValueError, match=code):
            multi_asset.validate({**plan, **change})


def test_a_plan_starts_once_and_only_as_approved(tmp_path: Path) -> None:
    plan, sha = a_plan([simple("EURUSD")]), market_run.engine_sha256()
    with pytest.raises(multi_asset.PlanRefused, match="not_authorized"):
        multi_asset.open_run(plan, authorization="0" * 64, marks=tmp_path, engine_sha256=sha)
    approved = multi_asset.plan_sha256(plan)
    with pytest.raises(multi_asset.PlanRefused, match="engine_changed"):
        multi_asset.open_run(plan, authorization=approved, marks=tmp_path, engine_sha256="0" * 64)
    assert not multi_asset.marked(approved, tmp_path)
    multi_asset.open_run(plan, authorization=approved, marks=tmp_path, engine_sha256=sha)
    with pytest.raises(multi_asset.PlanRefused, match="already_run"):
        multi_asset.open_run(plan, authorization=approved, marks=tmp_path, engine_sha256=sha)
    # the next plan counts on top of it
    other = a_plan([simple("DE40"), simple("US500")])
    counted = multi_asset.open_run(other, authorization=multi_asset.plan_sha256(other), marks=tmp_path, engine_sha256=sha)
    assert (counted["earlier_units"], counted["programme_units"], counted["programme_executions"]) == (1, 4790, 5783)


def look(plan_sha: str, units: int, runs: int, study: str = "techi-other-study/1", hypothesis: str = "whole_plan") -> str:
    return json.dumps({"format": lab_looks.FORMAT, "at": "2026-12-28", "study": study, "plan_sha256": plan_sha, "commit": "abc", "hypothesis": hypothesis,
                       "verdict": "NO-GO", "span": "development", "n_sel": units, "n_raw": runs, "in_production_ledger": False}) + "\n"  # fmt: skip


def test_the_trials_of_every_other_study_count_for_the_next_plan(tmp_path: Path, record: Path) -> None:
    """L5: only the marks of multi-asset plans were counted, so the units of the volatility check were missing."""
    sha, book = market_run.engine_sha256(), record / lab_looks.FILE
    first, plan = a_plan([simple("EURUSD")]), a_plan([simple("DE40"), simple("US500")])
    multi_asset.open_run(first, authorization=multi_asset.plan_sha256(first), marks=tmp_path, engine_sha256=sha)

    def counted() -> tuple[int, int, int]:
        n = multi_asset.validate(plan, marks=tmp_path)
        return n["earlier_units"], n["programme_units"], n["programme_executions"]

    assert counted() == (1, 4790, 5783)
    book.write_text(look("a" * 64, 7, 19))
    assert counted() == (8, 4797, 5802)
    book.write_text(book.read_text() + look(multi_asset.plan_sha256(first), 1, 2))  # its line is written later: still one plan
    assert counted() == (8, 4797, 5802)
    book.write_text(book.read_text() + look("b" * 64, 1, 3, hypothesis="A") + look("b" * 64, 2, 4, hypothesis="B"))  # two lines of one plan
    assert counted() == (11, 4800, 5809)
    book.write_text(book.read_text() + look(min(multi_asset.PRIOR_PLANS), 9, 9))  # inside PRIOR already
    assert counted() == (11, 4800, 5809)
    # the plan itself is no earlier plan, neither by its mark nor by its line
    approved = multi_asset.plan_sha256(plan)
    assert multi_asset.open_run(plan, authorization=approved, marks=tmp_path, engine_sha256=sha)["earlier_units"] == 11
    book.write_text(book.read_text() + look(approved, 2, 4))
    assert counted() == (11, 4800, 5809)


def test_a_plan_does_not_start_beside_a_trial_nobody_counted(tmp_path: Path, record: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = a_plan([simple("EURUSD")])
    approved = multi_asset.plan_sha256(plan)

    def start() -> None:
        multi_asset.open_run(plan, authorization=approved, marks=tmp_path, engine_sha256=market_run.engine_sha256())

    for place, name in ((tmp_path, "volatility_check_{}.started.json"), (record, "tick_order_{}.started.jsonl"), (tmp_path, "comex_edge_{}.started")):
        mark = place / name.format("a" * 64)
        mark.touch()
        (record / lab_looks.FILE).write_text("")
        with pytest.raises(multi_asset.PlanRefused, match="uncounted_plan"):
            start()
        (record / lab_looks.FILE).write_text(look("a" * 64, 7, 19))
        assert multi_asset.validate(plan, marks=tmp_path)["earlier_units"] == 7
        mark.unlink()
    (record / lab_looks.FILE).write_text("no line\n")
    with pytest.raises(multi_asset.PlanRefused, match="no_record_of_trials"):
        start()
    monkeypatch.setattr(multi_asset, "LEDGER", tmp_path / "nowhere")
    with pytest.raises(multi_asset.PlanRefused, match="no_record_of_trials"):
        start()
    assert not multi_asset.marked(approved, tmp_path)


def test_a_started_plan_keeps_the_count_of_its_start(tmp_path: Path, record: Path) -> None:
    """A study that begins, or a line written, while a plan runs must not lock the plan out of its own judgement."""
    given = {"US500": (0.14, 0.14)}
    plan = a_plan([simple("US500")])
    sha, book = multi_asset.plan_sha256(plan), record / lab_looks.FILE
    results = started(plan, given, tmp_path)
    before = cross_market.study(plan, results, RETURNS, tmp_path)
    (tmp_path / f"volatility_check_{'a' * 64}.started.json").touch()  # another study starts
    assert cross_market.study(plan, results, RETURNS, tmp_path) == before and multi_asset.earlier_units(tmp_path, sha) == 0
    book.write_text(look("a" * 64, 23, 81))  # and is recorded
    assert cross_market.study(plan, results, RETURNS, tmp_path) == before and multi_asset.earlier_units(tmp_path, sha) == 0
    assert multi_asset.validate(a_plan([simple("DE40")]), marks=tmp_path)["earlier_units"] == multi_asset.earlier_units(tmp_path) == 24


def test_a_line_never_lowers_the_count_and_a_broken_mark_is_noticed(tmp_path: Path, record: Path) -> None:
    three, plan = a_plan([simple("EURUSD"), simple("DE40"), simple("US500")]), a_plan([simple("XTIUSD")])
    sha, book = multi_asset.plan_sha256(three), record / lab_looks.FILE
    multi_asset.open_run(three, authorization=sha, marks=tmp_path, engine_sha256=market_run.engine_sha256())
    for units in (0, 1, 3):  # an unfinished record of the same plan
        book.write_text(look(sha, units, units))
        assert multi_asset.validate(plan, marks=tmp_path)["earlier_units"] == 3
    # a mark beside the record counts like one in the folder; a second copy counts once
    mark = tmp_path / f"multi_asset_{sha}.started.json"
    (record / mark.name).write_text(mark.read_text())
    assert multi_asset.validate(plan, marks=tmp_path)["programme_executions"] == 5777 + 2 + 6
    mark.unlink()
    assert multi_asset.validate(plan, marks=tmp_path)["earlier_units"] == 3
    with pytest.raises(multi_asset.PlanRefused, match="already_run"):  # another folder is no second start
        multi_asset.open_run(three, authorization=sha, marks=tmp_path, engine_sha256=market_run.engine_sha256())
    # a start that broke while its mark was written: unknown until a line names it
    for text in ("", "[]", "{}", json.dumps({"plan_sha256": "c" * 64})):
        (tmp_path / f"multi_asset_{'c' * 64}.started.json").write_text(text)
        with pytest.raises(multi_asset.PlanRefused, match="uncounted_plan"):
            multi_asset.validate(plan, marks=tmp_path)
    book.write_text(look("c" * 64, 5, 10))
    assert multi_asset.validate(plan, marks=tmp_path)["earlier_units"] == 8


def test_the_real_record_holds_the_prior_and_every_study_after_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = lab_looks.read((LEDGER / lab_looks.FILE).read_text().splitlines())
    prior = [r for r in rows if r["plan_sha256"] in multi_asset.PRIOR_PLANS]
    assert {r["plan_sha256"] for r in prior} == multi_asset.PRIOR_PLANS
    production = {"n_sel": 4681, "n_raw": 5581}  # the production ledger of 2026-12-25 (SF_COMEX_EDGE.md)
    assert lab_looks.programme(production, prior)["programme"] == {"n_sel": multi_asset.PRIOR["units"], "n_raw": multi_asset.PRIOR["executions"]}
    monkeypatch.setattr(multi_asset, "LEDGER", LEDGER)
    found = {m["plan_sha256"][:8]: (m["trials"]["units"], m["trials"]["executions"]) for m in multi_asset.started(tmp_path)}
    assert {k: found[k] for k in ("444138f8", "948acd91", "fcd95177")} == {"444138f8": (12, 58), "948acd91": (7, 19), "fcd95177": (4, 4)}
    assert not {p[:8] for p in multi_asset.PRIOR_PLANS} & set(found) and multi_asset.uncounted(tmp_path) == []


# ------------------------------------------------------------------------------------------------ a whole run on synthetic bars
def export_file(m: market.Market, bars: list[engine.Bar], timeframe: str, **changes: str) -> bytes:
    row, stamp = m.instrument, "%Y.%m.%d %H:%M:%S"
    server = [tz.to_server(RULE, b.time) for b in bars]
    head = {"format": mt5_export.FORMAT, "company": "x", "server": instruments.SERVER, "account_kind": "demo", "symbol": row.symbol,
            "timeframe": f"PERIOD_{timeframe}", "digits": "5", "point": repr(row.point), "contract_size": repr(row.contract_size),
            "tick_size": repr(row.tick_size), "tick_value": repr(row.tick_value_snapshot), "volume_min": repr(row.volume_min),
            "volume_step": repr(row.volume_step), "currency_profit": row.profit_currency, "server_minus_gmt_seconds_at_export": "7200",
            "exported_gmt": "2026.12.28 10:00:00", "time_basis": "broker_server_time", "first_bar": server[0].strftime(stamp),
            "last_bar": server[-1].strftime(stamp), "rows": str(len(bars)), **changes}  # fmt: skip
    lines = [f"# {k}={v}" for k, v in head.items()] + [",".join(mt5_export.COLUMNS)]
    lines += [f"{t.strftime(stamp)},{b.open:.5f},{b.high:.5f},{b.low:.5f},{b.close:.5f},1,0,0,,,," for t, b in zip(server, bars, strict=True)]
    return ("\n".join(lines) + "\n").encode()


@pytest.fixture
def ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(market_run, "CONTROL_SEEDS", 20)


def euro_file() -> bytes:
    euro = of("EURUSD")
    return export_file(euro, session_bars(euro, date(2019, 2, 25), 120, 60), "H1")


def one_run(symbol: str, tmp_path: Path, scenario: str = "base", spec: StrategySpec | None = None, raw: bytes | None = None,
            costs: bytes | None = None, planned: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:  # fmt: skip
    """Approves and starts a plan for exactly these files, then runs it. ``planned``: other files than those given to the run."""
    m, spec = of(symbol, JPY=1 / 110, EUR=1.1), spec or simple(symbol)
    raw = raw or export_file(m, session_bars(m, date(2019, 2, 25), 120, 60), "H1")
    costs, rates = costs or cost_file(symbol), more.pop("rate_files", {"EURUSD": euro_file()} if symbol == "DE40" else {})
    inputs = {"dataset": runner.sha256(raw), "costs": runner.sha256(costs), "rates": {k: runner.sha256(v) for k, v in rates.items()}, **(planned or {})}
    plan = a_plan([spec], {symbol: inputs})
    sha = multi_asset.plan_sha256(plan)
    if not multi_asset.marked(sha, tmp_path):
        multi_asset.open_run(plan, authorization=sha, marks=tmp_path, engine_sha256=market_run.engine_sha256())
    call: dict[str, Any] = {"plan": plan, "authorization": sha, "marks": tmp_path, "scenario": scenario, "rate_files": rates,
                            "window": (datetime.fromisoformat(WINDOW[0]), datetime.fromisoformat(WINDOW[1])), **more}  # fmt: skip
    return market_run.run(json.dumps(spec.model_dump(mode="json", exclude_none=True)).encode(), raw, costs, **call)


@pytest.mark.parametrize("symbol", instruments.SYMBOLS)
@pytest.mark.usefixtures("ready")
def test_a_planned_run_of_each_instrument(symbol: str, tmp_path: Path) -> None:
    base, again = one_run(symbol, tmp_path), one_run(symbol, tmp_path)
    assert base == again and base["format"] == "techi-research-result/3" and base["standing"].startswith("LAB")
    assert base["instrument"] == symbol and base["trades"] > 100 and base["net_r"]["n"] == base["trades"] == len(base["trade_list"])
    assert set(base["rates"]) == ({"JPY"} if symbol == "USDJPY" else {"EUR"} if symbol == "DE40" else set())
    assert all(t["entry_time"] >= WINDOW[0] and t["exit_time"] <= WINDOW[1] for t in base["trade_list"])
    # a coin toss pays its costs: a random walk shows no edge, and a stress is never cheaper
    assert base["net_r"]["mean"] < 0 and base["control"]["p"] > 0.01
    assert base["financing"]["basis"] == ["modelled"] and base["registry_sha256"] == instruments.REGISTRY_SHA256
    assert multi_asset.recorded(base, tmp_path) and not multi_asset.recorded({**base, "net": 1.0}, tmp_path)
    changed = {**base, "net": 1.0}
    with pytest.raises(multi_asset.PlanRefused, match="another_result"):
        multi_asset.record_result(changed, tmp_path)
    assert one_run(symbol, tmp_path, "stress")["net_r"]["mean"] < base["net_r"]["mean"]


@pytest.mark.usefixtures("ready")
def test_daily_bars_need_a_rate_for_every_night(tmp_path: Path) -> None:
    m = of("EURUSD")
    raw = export_file(m, session_bars(m, date(2019, 1, 7), 170, 60), "H1")
    spec = simple("EURUSD", "D1", 2)
    done = one_run("EURUSD", tmp_path, spec=spec, raw=raw)
    assert done["timeframe"] == "D1" and done["swap"] != 0 and done["bars"]["aggregation"]["dropped_incomplete"] == 0
    with pytest.raises(market.FinancingUnavailable):
        one_run("EURUSD", tmp_path, spec=spec, raw=raw, costs=cost_file("EURUSD", financing=[]))


def night(first: str, last: str, long: float, short: float, basis: str = "modelled") -> list[dict[str, Any]]:
    return [{"first": first, "last": last, "long": long, "short": short, "basis": basis, "source": "test"}]


@pytest.mark.usefixtures("ready")
def test_nothing_runs_unplanned_unmeasured_or_with_another_instruments_data(tmp_path: Path) -> None:
    gold, euro = of("XAUUSD"), of("EURUSD")
    week = session_bars(euro, date(2019, 3, 4), 5, 60)
    held = export_file(euro, session_bars(euro, date(2022, 3, 7), 5, 60), "H1")
    unread = held.split(b"mt5_atr14")[0] + b"mt5_atr14\nno,price,is,read\n"  # refused from its header alone
    base = {"spread_multiplier": 1, "slippage_multiplier": 1, "commission_add": 0}
    snap = instruments.get("EURUSD").swap
    cases: list[tuple[str, dict[str, Any]]] = [
        ("not_authorized", {"authorization": "0" * 64}),
        ("run_not_planned", {"scenario": "worst"}),
        ("run_not_planned", {"window": (utc(2019, 3, 4), utc(2019, 5, 1))}),
        ("another_file", {"planned": {"costs": SHA}}),
        ("another_file", {"planned": {"dataset": SHA}}),
        ("contract_changed", {"raw": export_file(gold, session_bars(gold, date(2019, 3, 4), 5, 60), "H1")}),
        ("contract_changed", {"raw": export_file(euro, week, "H1", contract_size="1000.0")}),
        ("wrong_source", {"raw": export_file(euro, week, "H1", server="Other-Demo")}),
        ("holdout_refused", {"raw": export_file(euro, week, "H1", last_bar="2026.08.10 03:00:00")}),
        ("validation_span_refused", {"raw": held}),
        ("validation_span_refused", {"raw": unread}),
        ("costs_of_another_instrument", {"costs": cost_file("XAUUSD")}),
        ("spread_not_measured", {"costs": cost_file("EURUSD", spread={"basis": "indicative", "measured": ["2026-06-01", "2026-06-30"], "source_sha256": "b" * 64, "hours": {"1": [1, 1]}})}),
        ("no spread for the server hours", {"costs": cost_file("EURUSD", spread={"basis": "measured", "measured": ["2026-06-01", "2026-06-30"], "source_sha256": "b" * 64, "hours": {"1": [1, 1]}})}),
        ("a stress never lowers", {"costs": cost_file("EURUSD", scenarios={"base": base, "stress": {**base, "spread_multiplier": 0.5}})}),
        ("is no stress", {"costs": cost_file("EURUSD", scenarios={"base": base, "stress": base})}),
        ("financing_not_recorded", {"costs": cost_file("EURUSD", financing=night("2019-03-04", "2019-03-29", -5.0, 1.0, "recorded"))}),
        ("financing_is_the_snapshot", {"costs": cost_file("EURUSD", financing=night("2019-03-04", "2019-03-29", snap.long, snap.short))}),
        ("financing_free", {"costs": cost_file("EURUSD", financing=night("2019-03-04", "2019-03-29", 0, 0))}),
        ("financing_too_long", {"costs": cost_file("EURUSD", financing=night("2019-01-01", "2019-12-31", -5.0, 1.0))}),
    ]  # fmt: skip
    for code, change in cases:
        with pytest.raises(ValueError, match=code):
            one_run("EURUSD", tmp_path, **change)
    with pytest.raises(ValueError, match="rate_missing"):
        one_run("DE40", tmp_path, rate_files={})
    with pytest.raises(ValueError, match="unit_not_planned"):
        multi_asset.check_unit(a_plan([simple("EURUSD")]), simple("DE40"), window=(utc(2019, 3, 4), utc(2019, 6, 29)), scenario="base")


def test_an_instrument_whose_past_sessions_nobody_checked_starts_no_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert not [instruments.run_blockers(r) for r in instruments.REGISTRY if instruments.run_blockers(r)]
    rows = tuple(replace(r, sessions=replace(r.sessions, history="unverified")) for r in instruments.REGISTRY)
    monkeypatch.setattr(instruments, "REGISTRY", rows)
    monkeypatch.setattr(instruments, "REGISTRY_SHA256", instruments.sha256_of(rows))
    with pytest.raises(ValueError, match="instrument_not_ready"):
        one_run("EURUSD", tmp_path)


# ------------------------------------------------------------------------------------------------ the control
def test_the_control_finds_a_planted_edge_and_not_a_trend(tmp_path: Path) -> None:
    """A market that rises every hour: buying it earns, and the part without the market's own move is nothing."""
    m = of("US500")
    bars = [engine.Bar(b.time, 2900 + k, 2900 + k + 1.2, 2900 + k - 0.2, 2900 + k + 1, 0.0) for k, b in enumerate(session_bars(m, date(2019, 3, 4), 60, 60))]
    costs = engine.Costs()
    result = engine.run(simple("US500"), bars, m.contract(), costs, clock_rule=RULE, market=of("US500", (year(0.0, 0.0),)))
    rows = market_run.rows_of(result, bars, 0, m, costs)
    net, own = market_run.stat([r.net_r for r in rows], [r.day for r in rows]), market_run.stat([r.own_r for r in rows], [r.day for r in rows])
    assert net["mean"] > 0.1 and abs(own["mean"]) < 0.35 * net["mean"]  # type: ignore[operator]


def coin(bars: list[engine.Bar], wild: set[date], size: float, seed: int) -> list[market_run.Row]:
    """A coin toss at 12:00 on the wild days only, its stop as wide as those days need: no edge by construction."""
    rng, rows = random.Random(seed), []
    for i, b in enumerate(bars[:-4]):
        s = tz.to_server(RULE, b.time)
        if s.hour == 12 and s.date() in wild:
            sign, x = rng.choice((1, -1)), bars[i + 4]
            t = engine.Trade("buy" if sign > 0 else "sell", i - 1, i, b.time.isoformat(), b.open, 1.0, b.open - sign * size, None, i + 4, x.time.isoformat(), x.open, "time")
            t.gross = t.net = sign * (x.open - b.open)
            rows.append(market_run.Row(t, size, t.net / size, t.net / size, s.date()))
    return rows


def test_trading_on_wild_days_is_no_edge_and_a_short_day_or_an_empty_pool_no_answer() -> None:
    m = of("US500")
    times = [b.time for b in session_bars(m, date(2019, 1, 7), 130, 60)]
    low = 0
    for seed in range(40):
        rng, price, wild, bars = random.Random(seed), 2900.0, set(), []
        days = sorted({tz.to_server(RULE, t).date() for t in times})
        wild = {d for d in days if rng.random() < 0.2}
        for t in times:
            close = price + rng.gauss(0, 10.0 if tz.to_server(RULE, t).date() in wild else 2.0)
            bars.append(engine.Bar(t, price, max(price, close), min(price, close), close, 0.0))
            price = close
        low += market_run.control(coin(bars, wild, 30.0, seed), bars, 0, m, engine.Costs(), 60)["p"] <= 0.05
    assert low <= 6  # 2 expected of 40; the uncorrected control gave about 9
    cut = [b for b in bars if tz.to_server(RULE, b.time) < datetime(2019, 3, 6, 14) or tz.to_server(RULE, b.time) > datetime(2019, 3, 7)]
    assert market_run.control(coin(cut, {date(2019, 2, 13)}, 30.0, 1), cut, 0, m, engine.Costs(), 20)["trades"] == 1
    week = bars[:92]
    assert market_run.control(coin(week, {date(2019, 1, 9)}, 30.0, 1), week, 0, m, engine.Costs(), 20)["p"] is None


def test_a_trade_is_measured_against_the_average_double_of_its_own_hour() -> None:
    m = of("US500")
    bars = session_bars(m, date(2019, 3, 4), 40, 60)
    rows = coin(bars, {date(2019, 3, 20), date(2019, 3, 21), date(2019, 4, 2)}, 30.0, 1)
    made = market_run.doubles(rows, bars, 0, m, engine.Costs())
    assert set(made) == {0, 1, 2} and [len(gross) for gross, _ in made.values()] == [5, 5, 5]
    assert market_run.control(rows, bars, 0, m, engine.Costs(), 20, made=made) == market_run.control(rows, bars, 0, m, engine.Costs(), 20)


def test_a_day_is_used_only_when_the_home_market_is_open_all_day_and_no_bar_is_missing() -> None:
    m = of("US500")
    bars = session_bars(m, date(2019, 4, 15), 12, 15)
    cut = [b for b in bars if not datetime(2019, 4, 24, 12) <= tz.to_server(RULE, b.time) < datetime(2019, 4, 24, 12, 30)]
    one = [b for b in cut if tz.to_server(RULE, b.time) != datetime(2019, 4, 25, 12)]  # one bar alone
    keep, out = market_run.usable_days(one, 15, m)
    assert out == {"home_market_closed_or_short": ["2019-04-19"], "bars_missing": ["2019-04-24", "2019-04-25"]} and date(2019, 4, 26) in keep
    held = market_run.Read(bars, 15, SHA, {})
    with pytest.raises(market_run.RunRefused, match="gap_open_position"):  # a strategy that stays overnight cannot use the rule
        market_run.simulate(simple("US500", "M15", 200), held, of("US500", (year(-1.0, -1.0),)), engine.Costs(), (utc(2019, 4, 15), utc(2019, 4, 27)), "home_market_full_days")


@pytest.mark.parametrize("timeframe", ["M15", "H1"])
def test_one_missing_source_bar_leaves_its_day_out_and_never_stops_the_run(timeframe: str) -> None:
    m, spec = of("XAUUSD"), multi_asset_study.opening_range("XAUUSD", timeframe)
    window = (utc(2019, 3, 4), utc(2019, 4, 12))
    bars = session_bars(m, date(2019, 3, 4), 40, 5)
    whole = market_run.simulate(spec, market_run.Read(bars, 5, SHA, {}), m, engine.Costs(), window, "home_market_full_days")
    held = next(t for t in whole["trade_list"] if datetime.fromisoformat(t["exit_time"]) - datetime.fromisoformat(t["entry_time"]) >= timedelta(hours=2))
    hole = datetime.fromisoformat(held["entry_time"]) + timedelta(minutes=70)
    cut = market_run.simulate(spec, market_run.Read([b for b in bars if b.time != hole], 5, SHA, {}), m, engine.Costs(), window, "home_market_full_days")
    assert cut["days_left_out"]["bars_missing"] == [held["day"]] and held["day"] not in {t["day"] for t in cut["trade_list"]}


def test_no_stop_is_too_wide_for_the_smallest_lot() -> None:
    m, spec = of("XAUUSD"), multi_asset_study.opening_range("XAUUSD", "H1")
    wild = [engine.Bar(b.time, *(1300 + (x - 1300) * 12 for x in (b.open, b.high, b.low, b.close)), b.spread) for b in session_bars(m, date(2019, 3, 4), 40, 60)]
    out = market_run.simulate(spec, market_run.Read(wild, 60, SHA, {}), m, engine.Costs(), (utc(2019, 3, 4), utc(2019, 4, 12)), "home_market_full_days")
    assert out["trades"] > 10 and not out["skipped"].get("below_min_volume")


def test_a_double_of_the_german_market_starts_at_the_same_german_hour() -> None:
    m = of("DE40", EUR=1.1)
    bars = session_bars(m, date(2019, 2, 18), 50, 60)
    berlin = ZoneInfo("Europe/Berlin")
    rows = list(coin(bars, {date(2019, 3, 19)}, 30.0, 1))  # America has changed its clock, Germany has not
    entry = bars[rows[0].trade.entry_index].time.astimezone(berlin)
    same = [b for b in bars if (b.time.astimezone(berlin).weekday(), b.time.astimezone(berlin).hour) == (entry.weekday(), entry.hour)]
    (gross, _), = market_run.doubles(rows, bars, 0, m, engine.Costs()).values()
    assert len(same) - 3 <= len(gross) <= len(same) - 1


def test_a_spread_measured_later_is_a_model_of_the_past() -> None:
    costs = json.loads(cost_file("EURUSD"))
    assert market_run.spread_basis(costs, (utc(2026, 6, 1), utc(2026, 7, 1))) == "measured"
    assert market_run.spread_basis(costs, (utc(2019, 3, 4), utc(2019, 6, 29))).startswith("modelled: measured 2026-06-01")


# ------------------------------------------------------------------------------------------------ the first study
def test_the_first_study_is_one_rule_for_every_market() -> None:
    made = multi_asset_study.units()
    assert len(made) == 12 and sum(len(w) for *_, w in made) * len(multi_asset_study.SCENARIOS) == 58
    clock_free = set()
    for _, spec, windows in made:
        body = spec.model_dump(mode="json", exclude_none=True)
        assert not multi_asset.market_bound(spec) and body["risk"]["max_trades_per_day"] == 1 and spec.exits.at_time is not None
        assert all(a <= b for a, b in itertools.pairwise(windows))
        # the same rule everywhere: only the published hours differ
        for name in ("range_high", "range_low"):
            for k in ("clock", "start", "end"):
                body["indicators"][name].pop(k)
        body["exits"].pop("at_time"), body["filters"].pop("time_window")
        clock_free.add(json.dumps({k: body[k] for k in ("indicators", "entries", "exits", "risk", "filters")}, sort_keys=True))
    assert len(clock_free) == 1


@pytest.mark.parametrize("symbol", instruments.SYMBOLS)
def test_the_opening_range_trades_once_a_day_after_the_range_and_is_flat_at_the_home_close(symbol: str) -> None:
    clock, hours = multi_asset_study.OPENING[symbol]
    zone = ZoneInfo({"new_york": "America/New_York", "london": "Europe/London"}[clock])
    m = of(symbol, JPY=1 / 110, EUR=1.1)
    # over the weeks when only America has changed its clock
    read = market_run.Read(session_bars(m, date(2019, 3, 4), 40, 15), 15, SHA, {})
    out = market_run.simulate(multi_asset_study.opening_range(symbol, "M15"), read, m, engine.Costs(), (utc(2019, 3, 4), utc(2019, 4, 12)), "home_market_full_days")
    start, end, last, close = hours["M15"]
    days = [t["day"] for t in out["trade_list"]]
    assert len(days) > 15 and len(set(days)) == len(days) and out["swap"] == 0
    for t in out["trade_list"]:
        a, b = (datetime.fromisoformat(t[k]).astimezone(zone) for k in ("entry_time", "exit_time"))
        assert end <= a.strftime("%H:%M") < last and a.date() == b.date() and b.strftime("%H:%M") <= close
        assert t["reason"] != "at_time" or b.strftime("%H:%M") == close
        assert start < end


def measurement(symbol: str) -> bytes:
    point = instruments.get(symbol).point
    hours = {str(h): [[10, 900], [30, 100]] for h in range(24)}
    return json.dumps({"symbol": symbol, "point": point, "days": {"2026-06-02": {"ticks": 9, "hours": hours}, "2026-06-03": {"ticks": 0, "hours": {}}}}).encode()


def test_a_cost_file_comes_from_the_measurement_of_its_own_market() -> None:
    d = json.loads(multi_asset_study.cost_file(measurement("EURUSD"), "EURUSD"))
    assert d["spread"]["hours"]["9"] == pytest.approx([18e-5, 38e-5]) and d["spread"]["measured"] == ["2026-06-02", "2026-06-02"]
    assert json.loads(multi_asset_study.cost_file(measurement("US500"), "US500"))["spread"]["hours"]["9"] == pytest.approx([0.1, 0.3])
    with pytest.raises(ValueError, match="a measurement of"):
        multi_asset_study.cost_file(measurement("US500"), "DE40")


@pytest.mark.usefixtures("ready")
def test_the_whole_study_runs_once_as_approved_on_synthetic_bars(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    short = {"m15_2024": ("2024-03-04", "2024-03-23"), "m15_2025": ("2025-03-03", "2025-03-22"), "h1_2016_2018": ("2016-08-01", "2016-08-27"),
             "h1_2019_2021": ("2019-08-05", "2019-08-31"), "h1_2019_2020": ("2019-08-05", "2019-08-31"), "h1_2024_2025": ("2024-03-04", "2024-03-23")}  # fmt: skip
    monkeypatch.setattr(multi_asset_study, "WINDOWS", short)
    data, costs, marks = tmp_path / "data", tmp_path / "costs", tmp_path / "marks"
    for folder in (data, costs, marks):
        folder.mkdir()
    for symbol in instruments.SYMBOLS:
        m = of(symbol, JPY=1 / 110, EUR=1.1)
        (costs / f"{symbol}.json").write_bytes(multi_asset_study.cost_file(measurement(symbol), symbol))
        for name, (first, _) in short.items():
            if name not in (("m15_2024", "m15_2025", "h1_2019_2020") if symbol == "XAUUSD" else set(short) - {"h1_2019_2020"}):
                continue
            frame = "M5" if symbol == "XAUUSD" else name.split("_")[0].upper()
            minutes = {"M5": 5, "M15": 15, "H1": 60}[frame]
            (data / f"{symbol}_{name}.csv").write_bytes(export_file(m, session_bars(m, date.fromisoformat(first), 24, minutes), frame))
    (data / "euro_rates_2025.csv").write_bytes(export_file(of("EURUSD"), session_bars(of("EURUSD"), date(2025, 3, 3), 24, 60), "H1"))
    files = multi_asset_study.catalogue([data])
    plan = multi_asset_study.build_plan(files, costs, multi_asset_study.earlier_units(marks))
    assert multi_asset.plan_sha256(multi_asset_study.build_plan(files, costs, 7)) != multi_asset.plan_sha256(plan)  # another count, another plan
    assert multi_asset.validate(plan)["executions"] == 58 and plan["criteria"]["study_sha256"] == multi_asset_study.study_sha256()
    with pytest.raises(multi_asset.PlanRefused, match="not_authorized"):
        multi_asset_study.run(files, costs, marks, "0" * 64)
    assert not list(marks.iterdir())
    done = multi_asset_study.run(files, costs, marks, multi_asset.plan_sha256(plan))
    assert len(done["results"]) == 58 and done["study"]["mechanisms"][0]["class"] in ("not_shown", "insufficient")
    assert {p["timeframe"] for p in done["study"]["together"]} <= {"M15", "H1"} and all(r["swap"] == 0 for r in done["results"])
    assert all(r["spread_basis"].startswith("modelled") for r in done["results"]) and len(done["study"]["spread_basis"]) == 1
    again = multi_asset_study.run(files, costs, marks, multi_asset.plan_sha256(plan))  # after an interruption: the same plan, the same results
    assert again["study"] == done["study"]


def test_the_plan_binds_every_module_that_can_move_a_result() -> None:
    """A module the run loads is in the engine's identity, in the study's, or named here with the reason it decides nothing."""
    idle = {"maq_api.factory.evidence", "maq_api.factory.reads", "maq_api.research.evidence", "maq_api.research.jobs", "maq_api.research.qualification",
            "maq_api.research.resolution", "maq_api.research.scalp_study",  # what the gold runner imports for its own jobs
            "maq_api.research.lab_looks"}  # reads the count of earlier units, and that number is written in the plan  # fmt: skip
    code = ("import sys; from research_engine import multi_asset_study as s; s.units(); "
            "print(*[k for k in sys.modules if k.startswith(('maq_api.factory.', 'maq_api.research.')) and k.count('.') == 2])")  # fmt: skip
    loaded = set(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split())
    bound = {m.__name__ for m in multi_asset_study.JUDGES} | {"maq_api.factory.timeframes", "maq_api.factory.indicators_ext"}
    assert loaded - bound - idle - {"maq_api.research.acquisition"} == set()


def test_a_file_must_cover_its_window(tmp_path: Path) -> None:
    files = {("EURUSD", "M15"): [("2024-01-02", "2024-11-01", tmp_path)], ("XTIUSD", "H1"): [("2016-07-01", "2018-12-31", tmp_path)]}
    with pytest.raises(ValueError, match="0 files cover"):
        multi_asset_study.find(files, "EURUSD", "m15_2024")
    assert multi_asset_study.find(files, "XTIUSD", "h1_2016_2018") == tmp_path


# ------------------------------------------------------------------------------------------------ shared risk
def moves(seed: int, base: list[float] | None = None, sign: int = 1) -> dict[date, float]:
    rng = random.Random(seed)
    own = [rng.gauss(0, 1) for _ in range(120)]
    return {date(2019, 1, 1) + timedelta(days=k): (sign * base[k] + 0.2 * own[k] if base else own[k]) for k in range(120)}


_SHARED = random.Random(3)
FACTOR = [_SHARED.gauss(0, 1) for _ in range(120)]
RETURNS = {"EURUSD": moves(1, FACTOR), "USDJPY": moves(2, FACTOR, -1), "US500": moves(4), "DE40": moves(5), "XTIUSD": moves(6), "XAUUSD": moves(8)}
LATER = date(2019, 6, 1)


def trade(symbol: str, side: str = "buy", hour: int = 10, hours: int = 5, net_r: float = 1.0, version: str = "v") -> portfolio.Planned:
    start = utc(2019, 6, 3, hour)
    return portfolio.Planned(symbol, version, side, start, start + timedelta(hours=hours), net_r)


def test_instruments_that_move_together_are_one_group() -> None:
    assert portfolio.groups(instruments.SYMBOLS, RETURNS, LATER) == [["DE40", "US500"], ["EURUSD", "USDJPY", "XAUUSD"], ["XTIUSD"]]
    # independence is measured, never assumed: without 60 EARLIER days everything is one group
    assert portfolio.groups(("US500", "XTIUSD"), RETURNS, date(2019, 2, 1)) == [["US500", "XTIUSD"]]
    assert portfolio.groups(("US500", "XTIUSD"), {}, LATER) == [["US500", "XTIUSD"]]
    assert portfolio.correlation(RETURNS["US500"], RETURNS["DE40"], date(2019, 1, 31)) is None


def test_the_shared_risk_caps_and_every_refusal_is_counted() -> None:
    # two bets against the dollar fill the 0.5 % cap; a third one is refused, a bet on another factor is not
    out = portfolio.replay([trade("EURUSD"), trade("USDJPY", "sell", 11), trade("XAUUSD", "buy", 12), trade("XTIUSD", "buy", 12)], RETURNS)
    assert (out["taken"], out["refused"]) == (3, {"factor_risk": 1}) and out["most_factor_risk"]["usd"] == pytest.approx(0.005)
    # opposite sides of one group are no hedge
    out = portfolio.replay([trade("EURUSD"), trade("USDJPY", "buy", 11), trade("EURUSD", "buy", 12, version="w")], RETURNS)
    assert out["refused"] == {"group_risk": 1}
    out = portfolio.replay([trade(s, hour=10 + k, version=v) for k, s in enumerate(("US500", "DE40", "XTIUSD")) for v in "ab"], RETURNS)
    assert out["refused"] == {"factor_risk": 2} or out["refused"] == {"factor_risk": 1, "total_risk": 1}
    assert out["most_open_risk"] <= 0.01 + 1e-9
    assert portfolio.replay([trade("US500"), trade("US500", hour=11)], RETURNS)["refused"] == {"already_open": 1}


def test_a_booked_result_neither_closes_nor_opens_a_place() -> None:
    """L6: the caps followed the balance and the open trades did not, so one booked loss closed the last permitted place."""
    held = [trade("US500", version="a"), trade("US500", version="b"), trade("XTIUSD", version="a")]
    fourth = trade("XTIUSD", hour=12, version="b")
    for net_r in (-1.0, 0.0, 1.0, 200.0):  # EURUSD ends at 11:00 and gives its place back
        ended = trade("EURUSD", hours=1, net_r=net_r)
        out = portfolio.replay([*held, ended, fourth], RETURNS)
        assert (out["taken"], out["refused"]) == (5, {}), net_r
        # one more than the cap allows stays refused, however much was won before
        assert portfolio.replay([*held, ended, fourth, trade("EURUSD", hour=13)], RETURNS)["refused"] == {"total_risk": 1}, net_r
        # the same for the second place of a factor
        two = [trade("US500", version="a"), ended, trade("US500", hour=12, version="b")]
        assert portfolio.replay(two, RETURNS)["refused"] == {}
        assert portfolio.replay([*two, trade("US500", hour=13, version="c")], RETURNS)["refused"] == {"factor_risk": 1}
    after_loss = portfolio.replay([*held, trade("EURUSD", hours=1, net_r=-1.0), fourth], RETURNS)
    assert after_loss["most_open_risk"] == pytest.approx((3 * 25 + 24.9375) / 9975, abs=1e-6) and after_loss["most_open_risk"] > 0.01  # said, not hidden


def test_who_enters_never_depends_on_the_results() -> None:
    rng = random.Random(7)
    for _ in range(40):
        plan = [(rng.choice(instruments.SYMBOLS), rng.choice(("buy", "sell")), rng.randrange(20), rng.randrange(1, 12), v) for v in "abcdefghijkl"]
        seen = set()
        for _ in range(4):
            out = portfolio.replay([trade(s, side, h, n, rng.gauss(0, 2), v) for s, side, h, n, v in plan], RETURNS)
            seen.add(json.dumps([out["taken"], out["refused"], out["per_instrument"]]))
        assert len(seen) == 1


def test_a_loss_is_booked_before_the_next_size() -> None:
    out = portfolio.replay([trade("US500", net_r=-1.0, hours=1), trade("US500", hour=12, net_r=-1.0)], RETURNS)
    assert out["net_share"] == pytest.approx(0.9975**2 - 1, abs=1e-6) and out["closed_drawdown"] == pytest.approx(1 - 0.9975**2, abs=1e-6)
    with pytest.raises(ValueError, match="limits"):
        portfolio.Limits(per_trade=0.01, per_factor=0.005)


# ------------------------------------------------------------------------------------------------ across markets
SAME = ""  # a test that sets it gives every market the same good and bad days


def cell(plan: dict[str, Any], unit: dict[str, str], scenario: str, own: float, net: float, n: int = 200, regimes: dict[str, float] | None = None) -> dict[str, Any]:
    stat = lambda mean, k=n: {"n": k, "mean": mean, "se": 0.05, "days": k // 2}  # noqa: E731
    out = {**unit, "plan_sha256": multi_asset.plan_sha256(plan), "scenario": scenario, "window": list(WINDOW), "without_market_r": stat(own),
           "net_r": stat(net if scenario == "base" else net - 0.02), "control": {"p": 0.005 if own > 0.1 else 0.5, "trades": n},
           "by_regime": {k: stat(v, 60) for k, v in (regimes or {}).items()}, "trade_list": []}  # fmt: skip
    # two trades a day, both 0.5 R above or below the mean: a standard error of 0.05 with 200 trades, its own days for every market
    signs = [1, -1] * (n // 4)
    random.Random(SAME or unit["instrument"]).shuffle(signs)
    for k, sign in enumerate(signs):
        day, net_r = (date(2019, 3, 4) + timedelta(days=k)).isoformat(), out["net_r"]["mean"]
        out["trade_list"] += [{"day": day, "own_r": own + 0.5 * sign, "net_r": net_r + 0.5 * sign, "above_random_r": own + 0.5 * sign}] * 2
    return {**out, "sha256": multi_asset.result_sha256(out)}


def started(plan: dict[str, Any], given: dict[str, tuple[Any, ...]], marks: Path) -> list[dict[str, Any]]:
    multi_asset.open_run(plan, authorization=multi_asset.plan_sha256(plan), marks=marks, engine_sha256=plan["engine_sha256"])
    results = [cell(plan, u, s, *given[u["instrument"]]) for u in plan["units"] for s in plan["scenarios"]]
    for r in results:
        multi_asset.record_result(r, marks)
    return results


def answer(given: dict[str, tuple[Any, ...]], returns: Any = None, marks: Path | None = None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as folder:
        plan, at = a_plan([simple(s) for s in given]), marks or Path(folder)
        return cross_market.study(plan, started(plan, given, at), RETURNS if returns is None else returns, at)["mechanisms"][0]


def test_the_five_answers_are_kept_apart() -> None:
    good, flat = (0.3, 0.3), (0.0, -0.1)
    several = answer({"US500": good, "XTIUSD": good, "DE40": flat})
    assert several["class"] == "works_in_several" and several["independent_markets"] == 2
    assert answer({"US500": good, "XTIUSD": good}, {})["class"] == "works_in_one"  # nothing measured, nothing independent
    one = answer({"US500": good, "XTIUSD": flat, "DE40": (0.3, 0.3, 12)})
    assert one["class"] == "works_in_one" and one["untested_elsewhere"] == ["DE40"]
    # the euro and the yen are one bet against the dollar: two rows, one market
    assert answer({"EURUSD": good, "USDJPY": good})["class"] == "works_in_one"
    assert answer({"US500": (0.01, 0.3), "XTIUSD": flat})["class"] == "trend_only"
    assert answer({"US500": (0.05, 0.05, 200, {"trend_up": 0.4, "range": -0.1})})["class"] == "regime_dependent"
    # a state the plan does not name is not looked at
    assert answer({"US500": (0.05, 0.05, 200, {"trend_down": 0.4, "warmup": 0.4})})["class"] == "not_shown"
    assert answer({"US500": flat, "XTIUSD": flat})["class"] == "not_shown"
    assert answer({"US500": (0.3, 0.3, 12)})["class"] == "insufficient"


def test_many_small_edges_are_read_together_and_a_day_counts_once(monkeypatch: pytest.MonkeyPatch) -> None:
    small = dict.fromkeys(("EURUSD", "USDJPY", "US500", "DE40", "XTIUSD"), (0.08, 0.08))
    found = answer(small)
    assert found["class"] == "works_together" and found["together"] == {"H1": "shown"} and not found["markets"]["shown"]
    # one market carries it: without that market nothing is left
    assert answer({"US500": (0.4, 0.4), "XTIUSD": (0.0, 0.0), "EURUSD": (0.0, 0.0)})["together"] == {"H1": "not_shown"}
    # it does not survive its costs
    assert answer(dict.fromkeys(small, (0.08, 0.01)))["class"] == "not_shown"
    # markets that are one bet have no "together"
    assert answer({"EURUSD": (0.08, 0.08), "USDJPY": (0.08, 0.08)})["together"] == {}
    # five markets with the same good and bad days are one proof, not five
    monkeypatch.setitem(globals(), "SAME", "all")
    assert answer(small)["class"] == "not_shown"


def test_windows_that_overlap_are_one_period() -> None:
    spells = [(utc(2019, 1, 1), utc(2021, 12, 31)), (utc(2016, 1, 4), utc(2019, 1, 1)), (utc(2019, 1, 10), utc(2020, 12, 1))]
    assert cross_market._periods(spells) == [("2016-01-04", "2019-01-01"), ("2019-01-01", "2021-12-31")]


def test_a_study_is_read_whole_and_as_recorded_or_not_at_all(tmp_path: Path) -> None:
    given = {"US500": (0.0, 0.0), "XTIUSD": (0.0, 0.0)}
    plan = a_plan([simple(s) for s in given])
    results = started(plan, given, tmp_path)
    better = cell(plan, plan["units"][0], "base", 0.3, 0.3)  # a result nobody's run recorded
    for wrong in (results[:-1], [*results, results[0]], [*results[:-1], {**results[-1], "plan_sha256": "0" * 64}], [better, *results[1:]]):
        with pytest.raises(cross_market.StudyIncomplete):
            cross_market.study(plan, wrong, RETURNS, tmp_path)
    for days, code in ((date(2022, 3, 1), "validation_span_refused"), (date(2026, 9, 1), "holdout_refused"), (date(2019, 9, 2), "after the study")):
        with pytest.raises(ValueError, match=code):
            cross_market.study(plan, results, {"US500": {days: 0.01}}, tmp_path)
    assert len(cross_market.study(plan, results, RETURNS, tmp_path)["returns_sha256"]) == 64


def test_a_chance_result_among_many_is_corrected_also_over_earlier_plans(tmp_path: Path) -> None:
    lucky = (0.14, 0.14)  # p = 0.003 alone
    assert answer({"US500": lucky})["class"] == "works_in_one"
    assert answer({s: (lucky if s == "US500" else (0.0, -0.1)) for s in instruments.SYMBOLS}, {})["class"] == "works_in_one"
    for s in (*OTHERS, "XAUUSD"):  # seven small plans before it: the same luck is worth less
        if s != "US500":
            answer({s: (0.0, -0.1)}, marks=tmp_path)
    more = a_plan([simple(s, max_bars=4) for s in OTHERS])
    started(more, dict.fromkeys(OTHERS, (0.0, -0.1)), tmp_path)
    assert answer({"US500": lucky}, marks=tmp_path)["class"] == "not_shown"


def test_the_trials_of_another_study_make_the_same_luck_worth_less(record: Path) -> None:
    lucky = {"US500": (0.14, 0.14)}
    assert answer(lucky)["class"] == "works_in_one"
    (record / lab_looks.FILE).write_text(look("a" * 64, 23, 81))
    assert answer(lucky)["class"] == "not_shown"
    assert answer({"US500": (0.3, 0.3)})["class"] == "works_in_one"  # a clear effect stays


def test_the_lessons_hold_no_figure_and_reach_no_generator(tmp_path: Path) -> None:
    plan = a_plan([simple("US500")])
    result = cross_market.study(plan, started(plan, {"US500": (0.3, 0.3)}, tmp_path), RETURNS, tmp_path)
    out = cross_market.lessons(result)
    assert "0.3" not in json.dumps(out) and firewall.check(out, "generator")["checked"] > 0
    with pytest.raises(PermissionError):
        cross_market.for_generator(result)


# ------------------------------------------------------------------------------------------------ the history export
def test_the_export_plan_leaves_validation_and_everything_later_out() -> None:
    plan = history_export.plan()
    assert {f["symbol"] for f in plan["files"]} == set(OTHERS) and len(plan["files"]) == 15
    for f in plan["files"]:
        assert f["end_server_day"] <= "2021-12-31" or (f["first_server_day"] >= "2024-01-02" and f["end_server_day"] <= "2025-09-25")
    assert plan["terminal_disk"]["first_download"] == ["USDJPY", "DE40"]
    # the decision opened plan 8daa50ff and nothing else: the register changed since, so the export is closed again
    assert "8daa50ff" in str(history_export.HISTORY_RELEASE) and history_export.sha256(plan)[:8] not in str(history_export.HISTORY_RELEASE)


@functools.lru_cache(maxsize=4)
def grid(symbol: str, first: date, days: int, minutes: int) -> tuple[engine.Bar, ...]:
    """Every bar of a long range at one flat price: only times matter here."""
    m, price = of(symbol, JPY=1 / 110, EUR=1.1), 100.0
    out = []
    for k in range(days):
        day = first + timedelta(days=k)
        for a, b in m.instrument.sessions.of(day.weekday()):
            for minute in range(a // minutes * minutes, b, minutes):
                out.append(engine.Bar(tz.to_utc(RULE, datetime(day.year, day.month, day.day) + timedelta(minutes=minute)), price, price, price, price, 0.0))
    return tuple(out)


def sent(m: market.Market, f: dict[str, Any], days: int | None = None, **changes: str) -> str:
    first = date.fromisoformat(f["first_server_day"])
    days = days or (date.fromisoformat(f["end_server_day"]) - first).days
    raw = export_file(m, list(grid(m.instrument.symbol, first, days, history_export.MINUTES[f["timeframe"]])), f["timeframe"], **changes).decode()
    body = "\n".join(line for line in raw.strip().split("\n") if "server_minus_gmt" not in line)
    return f"{body}\nEND {hashlib.sha256(body.encode()).hexdigest()}\n"


def test_the_export_needs_a_release_and_keeps_only_whole_planned_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    short = [{**f, "first_server_day": "2025-08-04", "bars_at_most": f["bars_at_most"] // 12} for f in history_export.plan()["files"] if f["first_server_day"] == "2024-01-02"]
    monkeypatch.setattr(history_export, "plan", lambda: {"files": short})  # seven weeks instead of years
    sha, asked = history_export.sha256(history_export.plan()), []

    def fake(_: str, args: list[str]) -> str:
        asked.append(args)
        f = next(f for f in history_export.plan()["files"] if [f["symbol"], f["timeframe"], f["first_server_day"], f["end_server_day"]] == args[:4])
        return sent(of(f["symbol"], JPY=1 / 110, EUR=1.1), f).replace("\n", "\r\n")

    release = f"test {sha[:8]}"
    for closed in (None, "a decision about plan 12345678"):
        with pytest.raises(history_export.ExportRefused, match="closed"):
            history_export.export(sha, tmp_path / "x", fake, closed)
    with pytest.raises(history_export.ExportRefused, match="another plan"):
        history_export.export("0" * 64, tmp_path / "x", fake, release)
    with pytest.raises(history_export.ExportRefused, match="outside the repository"):
        history_export.export(sha, REPO / "data", fake, release)
    assert not asked and not (tmp_path / "x").exists()
    done = history_export.export(sha, tmp_path / "x", fake, release)
    assert done["complete"] and len(asked) == 10 and {a[4] for a in asked} == {"3500"}
    one = done["files"][0]
    data = (tmp_path / "x" / one["file"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == one["sha256"] and market_run.read_bars(data, one["symbol"]).minutes == 60
    history_export.export(sha, tmp_path / "x", fake, release)
    assert len(asked) == 10  # a kept file is never asked again


def test_a_bad_transfer_is_never_kept() -> None:
    f = {**history_export.plan()["files"][1], "first_server_day": "2025-08-04", "bars_at_most": 900}
    m = of(f["symbol"])
    good = sent(m, f)
    assert history_export.received(good, f)
    for text, reason in ((good.replace(",1,0,0", ",2,0,0", 1), "incomplete"), ("STOP disk\r\n", "stopped: disk"),
                         (sent(m, f, contract_size="1.0"), "planned contract"), (sent(m, f, rows="3"), "planned range"),
                         (sent(m, {**f, "first_server_day": "2025-07-28"}), "planned range"),
                         (sent(m, f, days=5), "whole history")):  # fmt: skip
        with pytest.raises(history_export.ExportRefused, match=reason):
            history_export.received(text, f)
    with pytest.raises(datasets.DatasetRefused, match="holdout_refused"):
        history_export.received(sent(m, f, last_bar="2026.08.11 00:00:00"), f)


def test_nothing_live_imports_the_lab() -> None:
    lab = ("multi_asset", "cross_market", "portfolio")
    for path in (REPO / "packages" / "maq-api" / "src").rglob("*.py"):
        if path.stem in lab:
            continue
        for line in path.read_text().splitlines():
            if line.startswith(("from maq_api.research", "import maq_api.research")):
                assert not any(name in line.replace(",", " ").split() for name in lab), path


def test_the_registry_change_is_a_new_register() -> None:
    row = replace(instruments.REGISTRY[1], volume_step=0.1)
    assert instruments.sha256_of((instruments.REGISTRY[0], row, *instruments.REGISTRY[2:])) != instruments.REGISTRY_SHA256

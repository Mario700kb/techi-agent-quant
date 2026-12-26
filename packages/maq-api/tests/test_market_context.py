# ruff: noqa: F811 - pytest fixtures imported from the other test modules
"""The market context of the gold analysis: every item on synthetic bars, and the request without it unchanged."""

from __future__ import annotations

import asyncio
import inspect
import json
import math
import random
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from maq_api.db.models import AnalysisRun
from maq_api.features import crossasset
from maq_api.fusion2 import results
from maq_api.research import econ_calendar
from maq_api.services import market_context as mc
from maq_api.services.analysis import ENTRY_RULES_EPOCH, request_epoch
from maq_api.settings import ApiSettings

from .test_phase25_analysis import Factory, FakeAgent, build, db, run_research  # noqa: F401

NOW = datetime(2027, 1, 13, 14, 5, tzinfo=UTC)  # a Wednesday; US consumer prices came at 13:30 UTC
PAIRS = {"EURUSD": 1.1, "GBPUSD": 1.3, "USDJPY": 150.0, "USDCHF": 0.9, "XAGUSD": 60.0}


def bars(minutes: int, count: int, price: float = 4000.0, step: float = 0.0, seed: int = 1, until: datetime = NOW) -> list[Any]:
    """Completed bars up to ``until`` while the market was open; ``step``: the drift of one bar as a share of the price."""
    r, size, out = random.Random(seed), timedelta(minutes=minutes), []
    at = until.replace(minute=0, hour=until.hour // max(1, minutes // 60) * max(1, minutes // 60)) if minutes >= 60 else until
    at = at.replace(minute=at.minute // 15 * 15) - size
    while len(out) < count:
        if mc._closure(at).state == "open":
            out.append(at)
        at -= size
    made = []
    for when in reversed(out):
        close = price * (1 + step + r.gauss(0, 0.0004))
        high, low = max(price, close) * 1.0002, min(price, close) * 0.9998
        made.append(SimpleNamespace(time=when, open=price, high=high, low=low, close=close, tick_volume=1))
        price = close
    return made


def reads(**drift: float) -> dict[str, Any]:
    got = {("XAUUSD", "M15"): bars(15, 200, step=drift.get("XAUUSD", 0.0)), ("XAUUSD", "H1"): bars(60, mc.CROSS_BARS, step=0.0),
           ("XAUUSD", "H4"): bars(240, 200, step=-0.002)}  # fmt: skip
    for k, (name, price) in enumerate(PAIRS.items()):
        got[(name, "H1")] = bars(60, mc.CROSS_BARS, price, drift.get(name, 0.0), seed=k + 10)
    return {"bars": got, "errors": {}}


@pytest.fixture(scope="module")
def full() -> dict[str, Any]:
    return mc.build(reads(XAUUSD=0.002), NOW)


def test_every_item_names_its_status_and_the_section_is_small(full: dict[str, Any]) -> None:
    assert mc.statuses(full) == dict.fromkeys(
        ("sessions", "dollar", "silver", "events", "trend_M15", "trend_H1", "trend_H4"), "ok")  # fmt: skip
    text = json.dumps(full)
    assert len(text) < 3500 and "rates" not in full
    assert not {"actual", "consensus", "forecast", "previous"} & set(json.dumps(full["events"]).split('"'))


def test_the_trend_is_read_from_completed_bars_only(full: dict[str, Any]) -> None:
    trend = full["trend"]
    assert trend["M15"]["state"] == "trend_up" and trend["H4"]["state"] == "trend_down"
    assert trend["M15"]["as_of"] == "2027-01-13T14:00:00+00:00" and trend["H4"]["as_of"] == "2027-01-13T12:00:00+00:00"
    got = reads(XAUUSD=0.002)
    last = got["bars"][("XAUUSD", "M15")][-1]
    forming = SimpleNamespace(time=last.time + timedelta(minutes=15), open=1.0, high=9e9, low=0.1, close=9e9, tick_volume=1)
    got["bars"][("XAUUSD", "M15")].append(forming)
    assert mc.build(got, NOW)["trend"]["M15"] == trend["M15"]


@pytest.mark.parametrize(("name", "drift", "sign"), [("EURUSD", 0.001, -1), ("USDJPY", 0.001, 1), ("GBPUSD", -0.001, 1)])
def test_a_stronger_dollar_is_positive_whichever_side_it_stands_on(name: str, drift: float, sign: int) -> None:
    got = mc.build(reads(**{name: drift}), NOW)["dollar"]
    want = crossasset.WEIGHTS[name] * 24 * 0.001 * 100 * sign
    assert got["change_24_bars_pct"] == pytest.approx(want, abs=0.35) and got["change_24_bars_pct"] * sign > 0
    assert got["change_in_usual_changes"] * sign > 0 and "DXY" not in got["source"]


def test_silver_is_compared_with_gold() -> None:
    got = mc.build(reads(XAGUSD=0.001), NOW)["silver"]
    assert got["change_24_bars_pct"] > 1.5 and got["gold_minus_silver_pct"] < -1.5 and abs(got["correlation_120_bars"]) < 0.4


def test_a_missing_series_is_said_to_be_missing_and_touches_nothing_else(full: dict[str, Any]) -> None:
    got = reads(XAUUSD=0.002)
    del got["bars"][("USDJPY", "H1")]
    got["errors"][("USDJPY", "H1")] = "not offered by the broker"
    out = mc.build(got, NOW)
    assert out["dollar"] == {"status": "unavailable", "reason": "USDJPY: not offered by the broker"}
    assert out["silver"] == full["silver"] and out["trend"] == full["trend"]
    del got["bars"][("XAUUSD", "H1")]
    out = mc.build(got, NOW)
    assert out["dollar"]["status"] == out["silver"]["status"] == out["trend"]["H1"]["status"] == "unavailable"
    assert out["trend"]["M15"]["status"] == "ok"


def test_old_bars_are_stale_and_show_no_value() -> None:
    got = reads()
    got["bars"][("XAUUSD", "M15")] = bars(15, 200, until=NOW - timedelta(hours=2))
    got["bars"][("XAGUSD", "H1")] = bars(60, mc.CROSS_BARS, 60.0, until=NOW - timedelta(hours=3))
    out = mc.build(got, NOW)
    for item in (out["trend"]["M15"], out["silver"]):
        assert item["status"] == "stale" and not {"state", "adx14", "change_24_bars_pct"} & set(item)
    assert out["dollar"]["status"] == "ok"
    got["bars"][("XAUUSD", "H1")] = bars(60, mc.CROSS_BARS, until=NOW - timedelta(hours=5))
    out = mc.build(got, NOW)
    assert out["dollar"]["status"] == out["silver"]["status"] == "stale"  # nothing to compare them with


def test_one_missing_bar_is_already_old() -> None:
    late = NOW + timedelta(minutes=10)  # 14:15: the bar of 14:00 to 14:15 may still be on its way, the one before may not
    assert mc.build(reads(), late)["trend"]["M15"]["status"] == "ok"
    assert mc.build(reads(), NOW + timedelta(minutes=20))["trend"]["M15"]["status"] == "stale"
    got = reads()
    got["bars"][("EURUSD", "H1")].pop()
    built = mc.build(got, NOW)
    assert built["dollar"]["status"] == "stale" and "EURUSD" in built["dollar"]["reason"] and built["silver"]["status"] == "ok"


def test_no_session_opens_on_a_holiday() -> None:
    found = mc.sessions(datetime(2026, 12, 31, 18, 0, tzinfo=UTC))
    assert found["next"]["opens_in_minutes"] > 24 * 60  # not Tokyo's morning of 1 January


def test_the_last_bar_before_a_weekend_is_not_old_on_monday() -> None:
    monday = datetime(2027, 1, 10, 23, 40, tzinfo=UTC)  # the market opened at 23:00 on Sunday
    friday = bars(240, 200, until=datetime(2027, 1, 8, 20, tzinfo=UTC))
    assert mc.trend(friday, "H4", monday, None)["status"] == "ok"
    assert mc.trend(friday, "H4", monday + timedelta(hours=9), None)["status"] == "stale"


def test_a_series_that_cannot_be_read_leaves_the_others(full: dict[str, Any]) -> None:
    got = reads(XAUUSD=0.002)
    got["bars"][("XAGUSD", "H1")] = [SimpleNamespace(time=None)]
    out = mc.build(got, NOW)
    assert out["silver"]["status"] == "unavailable" and out["dollar"] == full["dollar"] and out["trend"] == full["trend"]


def test_a_fault_of_one_item_never_stops_the_run(monkeypatch: pytest.MonkeyPatch, full: dict[str, Any]) -> None:
    monkeypatch.setattr(mc.crossasset, "compute", lambda *a: 1 / 0)
    monkeypatch.setattr(mc, "sessions", lambda *a: 1 / 0)
    out = mc.build(reads(XAUUSD=0.002), NOW)
    assert out["dollar"] == out["silver"] == out["sessions"] == {"status": "unavailable", "reason": "not computed (ZeroDivisionError)"}
    assert out["trend"] == full["trend"]


# --------------------------------------------------------------------------- the clock
@pytest.mark.parametrize(("when", "active", "following"), [
    (datetime(2027, 1, 13, 3, tzinfo=UTC), ["asia"], ("london", 300)),
    (datetime(2027, 1, 13, 14, 5, tzinfo=UTC), ["london", "new_york"], ("asia", 595)),
    (datetime(2027, 7, 14, 7, 30, tzinfo=UTC), ["asia", "london"], ("new_york", 270)),  # summer time in both cities
    (datetime(2027, 3, 17, 12, 30, tzinfo=UTC), ["london", "new_york"], ("asia", 690)),  # only New York has changed its clocks
    (datetime(2027, 1, 16, 12, tzinfo=UTC), [], ("asia", 2160)),
])  # fmt: skip
def test_the_sessions_follow_the_clock_of_each_city(when: datetime, active: list[str], following: tuple[str, int]) -> None:
    got = mc.sessions(when)
    assert list(got["active"]) == active and (got["next"]["session"], got["next"]["opens_in_minutes"]) == following


def test_the_next_break_of_the_market_is_named() -> None:
    assert mc.sessions(NOW)["market_closes"] == {"in_minutes": 475, "for": "daily_break"}
    friday = mc.sessions(datetime(2027, 1, 15, 20, tzinfo=UTC))
    assert friday["market_closes"] == {"in_minutes": 120, "for": "weekend"}
    closed = mc.sessions(datetime(2027, 1, 16, 12, tzinfo=UTC))
    assert (closed["market"], closed["closed_for"], closed["active"]) == ("closed", "weekend", {}) and "market_closes" not in closed


def test_the_first_hour_after_a_weekend_reads_the_last_bar_before_it() -> None:
    """Gold opens on Sunday at 18:00 New York, the currencies at 17:00: that hour has no gold bar and makes nothing old."""
    opened = datetime(2026, 12, 27, 23, 20, tzinfo=UTC)
    friday = bars(60, 200, until=datetime(2026, 12, 24, 18, tzinfo=UTC))
    assert mc.trend(friday, "H1", opened, None)["status"] == "ok"
    assert mc.trend(friday, "H1", opened + timedelta(hours=2), None)["status"] == "stale"
    before = mc.sessions(datetime(2026, 12, 27, 22, 30, tzinfo=UTC))
    assert (before["market"], before["closed_for"]) == ("closed", "weekend") and mc.sessions(opened)["market"] == "open"
    assert mc._closure(datetime(2026, 12, 27, 22, 30, tzinfo=UTC)).opens_at == datetime(2026, 12, 27, 23, tzinfo=UTC)


# --------------------------------------------------------------------------- the calendar
def test_the_list_says_what_it_can_hold_in_every_state() -> None:
    for when in (NOW, datetime(2027, 1, 2, tzinfo=UTC), datetime(2028, 1, 2, tzinfo=UTC)):
        covers = mc.events(when)["covers"]
        assert len(covers["releases"]) == 7 == len(econ_calendar.LIVE_KINDS) and "never that nothing" in covers["reading"]
    decision = mc.events(datetime(2027, 1, 26, 12, tzinfo=UTC))
    assert {e["kind"] for e in decision["upcoming"] if e.get("tentative")} == {"FOMC"}
    assert "seven US releases" in mc.NOTE


def test_the_calendar_starts_with_the_trading_day() -> None:
    assert mc.events(datetime(2026, 12, 27, 21, 59, tzinfo=UTC))["status"] == "unavailable"
    assert mc.events(datetime(2026, 12, 27, 23, 0, tzinfo=UTC))["status"] == "ok"  # Monday's session opens


def test_the_2027_calendar_is_complete_and_holds_no_value() -> None:
    live = econ_calendar.live()
    count = {k: sum(e["kind"] == k for e in live["events"]) for k in econ_calendar.LIVE_KINDS}
    assert count == {"CPI": 12, "NFP": 12, "FOMC": 7, "PPI": 12, "PCE": 12, "GDP": 12, "RETAIL": 12} and live["gaps"]
    assert all(e["source_url"].startswith("https://") for e in live["events"])
    times = {k: {e["local_time"] for e in live["events"] if e["kind"] == k} for k in ("CPI", "NFP", "FOMC")}
    assert times == {"CPI": {"08:30"}, "NFP": {"08:30"}, "FOMC": {"14:00"}}
    with pytest.raises(econ_calendar.CalendarError, match="value fields"):
        econ_calendar._event({"kind": "CPI", "actual": 1}, econ_calendar.LIVE_KINDS)
    assert econ_calendar.completeness()["complete"] and {e["kind"] for e in econ_calendar.events()} == {"CPI", "NFP", "FOMC"}


def test_events_before_and_after_now() -> None:
    got = mc.events(NOW)
    assert [(e["kind"], e["minutes_ago"]) for e in got["recent"]] == [("CPI", 35)]
    assert got["upcoming"][0]["kind"] == "PPI" and got["upcoming"][0]["in_minutes"] == 23 * 60 + 25 and "warning" not in got
    at = datetime(2027, 1, 13, 13, 30, tzinfo=UTC)
    assert mc.events(at)["recent"][0]["minutes_ago"] == 0
    assert mc.events(at - timedelta(minutes=1))["upcoming"][0]["in_minutes"] == 1
    assert mc.events(at + mc.RECENT + timedelta(minutes=1))["recent"] == []


def test_a_date_outside_the_calendar_is_unavailable_and_never_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    for when in (datetime(2026, 12, 27, tzinfo=UTC), datetime(2028, 1, 2, tzinfo=UTC)):
        got = mc.events(when)
        assert got["status"] == "unavailable" and "upcoming" not in got
    late = mc.events(datetime(2027, 12, 30, 15, tzinfo=UTC))
    assert late["covers_until"].startswith("2028-01-01T05:00") and "days ago" in late["warning"]  # not a whole week ahead
    econ_calendar.live.cache_clear()
    monkeypatch.setattr(econ_calendar, "LIVE_SHA256", "0" * 64)
    assert mc.events(NOW)["status"] == "unavailable"
    monkeypatch.undo()
    econ_calendar.live.cache_clear()
    assert date.fromisoformat(econ_calendar.live()["covers_from"]) == date(2026, 12, 28)


# --------------------------------------------------------------------------- the reads
class Broker:
    def __init__(self, slow: str = "", broken: str = "") -> None:
        self.asked: list[tuple[str, str, int]] = []
        self.slow, self.broken = slow, broken

    async def bars(self, symbol: str, timeframe: Any, count: int) -> list[Any]:
        self.asked.append((symbol, timeframe.value, count))
        if symbol == self.slow:
            await asyncio.sleep(5)
        if symbol == self.broken:
            raise RuntimeError("no history")
        return [symbol]


NAMES = ["XAUUSD.r", "EURUSD.r", "GBPUSD.r", "USDJPY.r", "USDCHF.r", "XAGUSD.r"]


async def test_the_reads_use_the_brokers_names_and_never_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    broker = Broker(broken="GBPUSD.r")
    got = await mc.read(broker, NAMES[:-1], {}, "XAUUSD.r")
    assert [a[:2] for a in broker.asked[:3]] == [("XAUUSD.r", "M15"), ("XAUUSD.r", "H1"), ("XAUUSD.r", "H4")]
    assert got["errors"] == {("GBPUSD", "H1"): "not read (RuntimeError)", ("XAGUSD", "H1"): "not offered by the broker"}
    monkeypatch.setattr(mc, "READ_SECONDS", 0.05)
    got = await mc.read(Broker(slow="USDJPY.r"), NAMES, {}, "XAUUSD.r")
    assert ("EURUSD", "H1") in got["bars"] and got["errors"][("USDJPY", "H1")] == "not read in time"
    assert set(got["bars"]) | set(got["errors"]) == {("XAUUSD", t) for t in mc.MINUTES} | {(n, "H1") for n in PAIRS}


# --------------------------------------------------------------------------- the request
async def test_after_one_slow_failure_nothing_more_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mc, "SLOW_SECONDS", 0.01)
    asked: list[str] = []

    class Hanging:
        async def bars(self, symbol: str, timeframe: Any, count: int) -> list[Any]:
            asked.append(symbol)
            await asyncio.sleep(0.03)
            raise RuntimeError("the terminal did not answer")

    got = await mc.read(Hanging(), NAMES, {}, "XAUUSD.r")
    assert asked == ["XAUUSD.r"] and len(got["errors"]) == 8 and not got["bars"]


async def test_the_context_is_read_last_and_its_faults_leave_the_analysis_its_data(monkeypatch: pytest.MonkeyPatch) -> None:
    from maq_api.services.analysis import AnalysisService

    here = SimpleNamespace(same_account=lambda other: other is here)
    around = {"bars": {("XAUUSD", "H1"): [1]}, "errors": {}}

    async def after(tick: Any, account: Any) -> Any:
        async def ask(_: str) -> Any:
            if tick is None:
                raise RuntimeError("no answer")
            return tick

        async def identity() -> Any:
            return account

        service = SimpleNamespace(monitor=SimpleNamespace(read_identity=identity))
        return await AnalysisService._after_context(service, SimpleNamespace(tick=ask), "X", "first", around, here)  # type: ignore[arg-type]

    assert await after("newer", here) == ("newer", around)
    for tick, account in ((None, here), ("newer", None), ("newer", SimpleNamespace(same_account=lambda other: False))):
        kept, left = await after(tick, account)
        assert kept == "first" and not left["bars"] and "confirmed" in left["errors"][("XAUUSD", "H1")]
    monkeypatch.setattr(mc, "CONFIRM_SECONDS", 0.02)
    hang = SimpleNamespace(tick=lambda _: asyncio.sleep(5))
    service = SimpleNamespace(monitor=SimpleNamespace(read_identity=None))
    kept, left = await AnalysisService._after_context(service, hang, "X", "first", around, here)  # type: ignore[arg-type]
    assert kept == "first" and not left["bars"]  # a terminal that does not answer holds the analysis for seconds only
    source = inspect.getsource(AnalysisService)
    assert source.index("await broker.symbol_spec(") < source.index("await self._fresh_extras(") < source.index("await self._context_reads(")


def test_without_the_setting_nothing_is_read_and_only_gold_gets_it(monkeypatch: pytest.MonkeyPatch, client: Any) -> None:
    service = client.app.state.context.analysis
    assert service.with_market_context is False
    assert ApiSettings.from_env({}).market_context is False
    assert ApiSettings.from_env({"MAQ_API_MARKET_CONTEXT": "1"}).market_context is True
    broker = Broker()
    assert asyncio.run(service._context_reads(broker, "XAUUSD", "XAUUSD", NAMES)) is None
    service.with_market_context = True
    assert asyncio.run(service._context_reads(broker, "EURUSD", "EURUSD", NAMES)) is None and broker.asked == []
    assert asyncio.run(service._context_reads(broker, "XAUUSD", "XAUUSD.r", NAMES))["bars"]


def test_the_run_carries_the_context_and_its_own_epoch(build: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    client = build(Factory(gpt=FakeAgent("gpt", "HOLD"), claude=FakeAgent("claude", "HOLD")))
    seen: list[dict[str, Any]] = []
    real = FakeAgent.generate_signal
    monkeypatch.setattr(FakeAgent, "generate_signal", lambda self, snap: seen.append(snap) or real(self, snap))
    plain = run_research(client)
    service = client.app.state.context.analysis
    monkeypatch.setattr(mc, "INSTRUMENT", "EURUSD")  # the instrument of the fake terminal
    service.with_market_context = True
    done = run_research(client)
    before, after = seen[0], seen[-1]
    assert "market_context" not in before and set(after) - set(before) == {"market_context"}
    assert after["market_context"]["schema"] == mc.SCHEMA and after["entry_rules"] == before["entry_rules"]
    epoch = {r["run_id"]: client.get(f"/api/v1/analysis-runs/{r['run_id']}").json()["provenance"] for r in (plain, done)}
    assert epoch[plain["run_id"]]["request_epoch"] == ENTRY_RULES_EPOCH == request_epoch({})
    assert epoch[done["run_id"]]["request_epoch"] == f"{ENTRY_RULES_EPOCH}+market-context/2"


def test_the_pairs_in_use_are_those_of_the_latest_gold_request(client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    at = datetime(2027, 1, 5, tzinfo=UTC)
    chosen: list[str] = []
    real = results.select
    with db(client).session() as session:
        for i, (epoch, name, simulated) in enumerate([("a", "XAUUSD", False), ("b", "XAUUSD", False), ("c", "BTCUSDT", False),
                                                      ("d", "XAUUSD", True)]):  # fmt: skip
            session.add(AnalysisRun(source_key=f"m{i}", source="operator", data_origin="demo", instrument=name, timeframe="M15",
                                    started_at=at + timedelta(hours=i), status="completed", simulated=simulated,
                                    provenance={"request_epoch": epoch}))  # fmt: skip
        session.flush()
        scalar = session.scalar
        monkeypatch.setattr(session, "scalar", lambda q: chosen.append(scalar(q)) or chosen[-1])
        assert results.entry_rules_pairs(session, "none", current=True) == frozenset() and real is results.select
        session.rollback()
    assert chosen == ["b"]


def test_the_bars_used_here_rise_by_the_drift_given() -> None:
    made = bars(60, 200, 100.0, 0.001)
    assert math.log(made[-1].close / 100) == pytest.approx(0.2, abs=0.03)

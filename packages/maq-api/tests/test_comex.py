"""COMEX order flow in LAB: synthetic trades only."""

from __future__ import annotations

import importlib.util
import itertools
import math
import random
import urllib.error
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from maq_api.factory.spec import load
from maq_api.features import orderflow as of
from maq_api.features.multiseries import Series
from maq_api.intelligence import comex_replay as cr
from maq_api.intelligence import comex_value as cv
from maq_api.intelligence.scorecard import Decision, Vote
from maq_api.research import comex, rule_screen

from .test_generator_v9 import BOTH, HOURS, _rules

ROOT = Path(__file__).resolve().parents[3]
T0 = datetime(2024, 6, 4, 13, 0, tzinfo=UTC)
NO = timedelta(0)


def trade(seconds: float, side: int, price: float = 2350.0, size: int = 1, contract: str = "GCQ4", late: float = 0.001, n: int = 0) -> of.Trade:
    at = T0 + timedelta(seconds=seconds)
    return of.Trade(at, at + timedelta(seconds=late), contract, side, price, size, n)


def cell(minute: int, buy: int, sell: int, lo: float = 2350.0, hi: float = 2351.0, close: float = 2350.5, open_: float = 2350.5,
         contract: str = "GCQ4", unnamed: int = 0) -> of.Cell:  # fmt: skip
    c = of.Cell(T0 + timedelta(minutes=minute), 1, contract, open_, hi, lo, close, buy, sell, unnamed, 1)
    c.profile[round(close / of.TICK)] += c.volume
    return c


FRONT = {date(2024, 6, 4): "GCQ4"}


def test_cells_split_the_aggressor_volume_and_keep_the_profile() -> None:
    rows = [trade(1, 1, 2350.0, 3), trade(2, -1, 2350.1, 2), trade(59, 0, 2349.9, 1), trade(61, 1, 2350.2, 4)]
    a, b = of.cells(rows, 1, FRONT)
    assert (a.buy, a.sell, a.unnamed, a.delta, a.volume) == (3, 2, 1, 1, 6)
    assert (a.open, a.high, a.low, a.close) == (2350.0, 2350.1, 2349.9, 2349.9)
    assert sum(a.profile.values()) == a.volume and of.cvd([a, b]) == [1, 5]
    with pytest.raises(ValueError):
        of.cells(rows, 7, FRONT)


def test_a_cell_is_known_only_after_its_last_trade_arrived() -> None:
    late = of.cells([trade(1, 1), trade(59, 1, late=40)], 1, FRONT)
    end = T0 + timedelta(minutes=1)
    assert of.known(late, end, NO) == [] and of.known(late, end + timedelta(seconds=39), NO) == late
    on_time = of.cells([trade(1, 1)], 1, FRONT)
    assert of.known(on_time, end, NO) == on_time and of.known(on_time, end, timedelta(seconds=2)) == []


def test_no_later_trade_changes_a_view() -> None:
    rng = random.Random(1)
    rows = [trade(s, rng.choice((1, -1)), round(2350 + rng.random(), 1), rng.randint(1, 5), n=s) for s in range(0, 7200, 7)]
    at, delay = T0 + timedelta(minutes=70), timedelta(seconds=2)
    before = of.view(of.cells([t for t in rows if t.at < at], 1, FRONT), at, delay=delay, window=5)
    assert before["status"] == "ok" and before == of.view(of.cells(rows, 1, FRONT), at, delay=delay, window=5)


def test_contract_names_and_expiry() -> None:
    assert of.expiry_key("GCZ4", date(2024, 6, 4)) == (2024, 12)
    assert of.expiry_key("GCG5", date(2024, 6, 4)) == (2025, 2)
    assert of.expiry_key("GCG4", date(2024, 6, 4)) == (2034, 2)  # the one of 2024 has expired
    assert of.expiry_key("GCG0", date(2019, 12, 4)) == (2020, 2)
    assert of.expiry_key("GCZ24", date(2024, 6, 4)) == (2024, 12)
    assert of.expiry_key("GCQ4-GCZ4", date(2024, 6, 4)) is None and of.expiry_key("SIZ4", date(2024, 6, 4)) is None


def test_the_front_contract_comes_from_the_session_before_and_never_goes_back() -> None:
    d = [date(2024, 7, day) for day in (22, 23, 24, 25)]
    volume = {d[0]: {"GCQ4": 100, "GCZ4": 60}, d[1]: {"GCQ4": 50, "GCZ4": 90}, d[2]: {"GCQ4": 95, "GCZ4": 90}, d[3]: {"GCZ4": 1}}
    assert of.fronts(volume) == {d[1]: "GCQ4", d[2]: "GCZ4", d[3]: "GCZ4"}


def test_a_window_never_crosses_a_change_of_contract() -> None:
    run = [cell(i, 5, 1) for i in range(10)] + [cell(i, 5, 1, contract="GCZ4") for i in range(10, 13)]
    at = T0 + timedelta(minutes=13)
    assert of.view(run, at, delay=NO, window=5)["status"] == "unavailable"
    assert of.view(run, at, delay=NO, window=3)["contract"] == "GCZ4"
    assert of.view(run, at, delay=NO, window=3)["session_net_volume"] == 12


def test_a_window_is_time_and_an_interval_still_missing_makes_the_sum_unknown() -> None:
    at = T0 + timedelta(minutes=10)
    quiet = [cell(i, 9, 1) for i in (0, 1, 7, 8, 9)]
    found = of.view(quiet, at, delay=NO, window=5)
    assert (found["buy"], found["window_minutes"], found["session_net_volume"]) == (27, 5, 40)  # minutes 5 and 6 had no trade
    full = [cell(i, 9, 1) for i in range(10)]
    full[6].received = at + timedelta(seconds=1)
    assert of.view(full, at, delay=NO, window=5)["status"] == "unavailable"
    assert of.view(full, at + timedelta(seconds=1), delay=NO, window=5)["status"] == "ok"
    with pytest.raises(ValueError, match="hour"):
        of.cells([], 240, {})


def test_stale_missing_and_unnamed_flow_give_no_side() -> None:
    run = [cell(i, 9, 1) for i in range(5)]
    assert of.side(of.view(run, T0 + timedelta(minutes=5), delay=NO, window=5)) == 1
    old = of.view(run, T0 + timedelta(minutes=20), delay=NO, window=5)
    assert old["status"] == "stale" and of.side(old) == 0
    assert of.view([], T0, delay=NO, window=5)["status"] == "unavailable"
    unnamed = of.view([cell(i, 9, 1, unnamed=10) for i in range(5)], T0 + timedelta(minutes=5), delay=NO, window=5)
    assert unnamed["imbalance"] is None and unnamed["status"] == "unavailable" and of.side(unnamed) == 0
    weak = of.view([cell(i, 11, 9) for i in range(5)], T0 + timedelta(minutes=5), delay=NO, window=5)
    assert weak["status"] == "ok" and of.side(weak) == 0


def test_profile_finds_the_busiest_price_and_seventy_percent() -> None:
    c = cell(0, 0, 0)
    c.profile.clear()
    c.profile.update({100: 5, 101: 10, 102: 50, 103: 20, 104: 10, 105: 5})
    assert of.profile([c]) == {"point_of_control": 10.2, "value_low": 10.2, "value_high": 10.3}
    assert of.profile([]) is None


def quiet(n: int = 40) -> list[of.Cell]:
    return [cell(i, 10 + i % 3, 10 + (i + 1) % 3) for i in range(n)]


def test_absorption_needs_strong_flow_without_a_move() -> None:
    assert of.absorption([*quiet(), cell(40, 5, 60, close=2350.5)]) == 1  # sold hard, did not fall
    assert of.absorption([*quiet(), cell(40, 60, 5, close=2350.5)]) == -1
    assert of.absorption([*quiet(), cell(40, 5, 60, lo=2348.0, close=2348.2)]) == 0  # it fell
    assert of.absorption([*quiet(), cell(40, 11, 10)]) == 0
    assert of.absorption([*quiet(20), cell(20, 5, 60)]) == 0  # too little history


def test_exhaustion_is_a_new_extreme_without_flow() -> None:
    assert of.exhaustion([*quiet(), cell(40, 5, 9, hi=2353.0)]) == -1
    assert of.exhaustion([*quiet(), cell(40, 9, 5, hi=2353.0)]) == 0
    assert of.exhaustion([*quiet(), cell(40, 9, 5, lo=2347.0)]) == 1
    assert of.exhaustion([*quiet(), cell(40, 9, 5, lo=2347.0, hi=2353.0)]) == 0


def test_a_flow_absorbed_against_it_is_silent() -> None:
    found = {"status": "ok", "imbalance": 0.6, "absorption": -1, "exhaustion": 0}
    assert of.side(found) == 0 and of.side({**found, "absorption": 1}) == 1 and of.side({**found, "exhaustion": -1}) == 0


def spot(prices: list[float]) -> Series:
    rows = tuple((T0 + timedelta(minutes=i), p, p, p, p) for i, p in enumerate(prices))
    return Series("XAUUSD", 1, rows)


def test_divergence_compares_both_markets_at_the_same_moment() -> None:
    rng = random.Random(4)
    base = [2350 + rng.gauss(0, 0.05) for _ in range(60)]
    gc = [cell(i, 5, 5, close=p + 20 + (3.0 if i >= 50 else 0.0)) for i, p in enumerate(base)]
    at = T0 + timedelta(minutes=60)
    found = of.divergence(gc, spot(base), at)
    assert found is not None and 0.1 < found["gc_minus_xau_pct"] < 0.15
    assert of.divergence(gc, spot(base[:50]), at) is None  # the broker's prices stop
    assert of.divergence(gc[:30], spot(base), at) is None


def test_quality_names_what_is_wrong() -> None:
    good = [trade(i, 1 if i % 2 else -1, n=i) for i in range(200)]
    assert of.quality(good)["usable"] is True and of.quality(good)["delay_ms"]["median"] == pytest.approx(1.0, abs=0.01)
    assert of.quality([])["usable"] is False
    twice = of.quality([*good[:9], good[8], *good[9:]])  # one order that traded twice at one price: two trades, no duplicate
    assert twice["usable"] is True and (twice["repeated_prints"], twice["duplicates"]) == (1, 0)
    for rows, name in (([*good, good[0]], "duplicates"), ([*good, trade(300, 1, late=-1, n=999)], "received_before_event"),
                       ([*good, trade(300, 1, 2350.03, n=999)], "off_the_price_step"), ([*good, trade(300, 1, size=0, n=999)], "not_positive"),
                       ([trade(i, 0, n=i) for i in range(50)], "unnamed_side"), ([trade(i, 1, late=5, n=i) for i in range(50)], "late")):  # fmt: skip
        assert name in of.quality(rows)["problems"], name


def test_a_wrong_broker_clock_is_found() -> None:
    rng, price, gc = random.Random(9), 2350.0, []
    for i in range(1500):
        price += rng.gauss(0, 0.3)
        gc.append((T0 + timedelta(seconds=10 * i), price))
    same = [(t + timedelta(milliseconds=300), p - 20 + rng.gauss(0, 0.05)) for t, p in gc]
    assert of.clock_shift(gc, same)["clocks_agree"] is True
    behind = of.clock_shift(gc, [(t + timedelta(seconds=120), p) for t, p in same])
    assert behind["clocks_agree"] is False and abs(behind["shift_seconds"] - 120) <= 10
    ahead = of.clock_shift(gc, [(t - timedelta(seconds=120), p) for t, p in same])
    assert abs(ahead["shift_seconds"] + 120) <= 10
    assert of.clock_shift(gc[:50], same)["available"] is False


# --------------------------------------------------------------------------- file and licence
HEAD = "ts_recv,ts_event,rtype,publisher_id,instrument_id,action,side,depth,price,size,flags,ts_in_delta,sequence,symbol"
WINDOW = {"start": datetime(2024, 6, 4, tzinfo=UTC), "end": datetime(2024, 6, 5, tzinfo=UTC)}


def line(side: str = "B", price: str = "2350100000000", symbol: str = "GCQ4", flags: int = 0, action: str = "T", at: datetime = T0) -> str:
    ns = int(at.timestamp()) * 10**9 + 123456789
    return f"{ns + 5_000_000},{ns},0,1,42,{action},{side},0,{price},2,{flags},100,7,{symbol}"


def test_parse_reads_both_csv_forms() -> None:
    first = next(comex.parse([HEAD, line()], source="synthetic", **WINDOW))
    assert (first.side, first.price, first.size, first.contract) == (1, 2350.1, 2, "GCQ4")
    assert first.at == T0 + timedelta(microseconds=123456) and first.received - first.at == timedelta(milliseconds=5)
    iso = "2024-06-04T13:00:00.128456789Z,2024-06-04 13:00:00.123456789+00:00,0,1,42,T,A,0,2350.1,2,0,100,7,GCQ4"
    second = next(comex.parse([HEAD, iso], source="synthetic", **WINDOW))
    assert (second.side, second.price, second.at, second.received) == (-1, first.price, first.at, first.received)


def test_parse_leaves_out_and_counts_what_is_no_outright_trade() -> None:
    left: dict[str, int] = {}
    rows = [HEAD, line(), line(symbol="GCQ4-GCZ4"), line(action="C"), line(flags=8), line(flags=4), line("N")]
    kept = list(comex.parse(rows, source="synthetic", skipped=left, **WINDOW))
    assert [t.side for t in kept] == [1, 0] and left == {"spread": 1, "not_a_trade": 1, "unreliable": 2}


def test_the_window_is_that_of_the_capture_and_a_continuous_name_is_no_contract() -> None:
    left: dict[str, int] = {}
    start = WINDOW["start"]
    ns = int(start.timestamp()) * 10**9
    edge = f"{ns + 100_000},{ns - 100_000},0,1,42,T,B,0,2350100000000,2,0,100,7,GCQ4"  # matched before midnight, captured after it
    kept = list(comex.parse([HEAD, edge, line(), line(symbol="GC.v.0")], source="synthetic", skipped=left, **WINDOW))
    assert len(kept) == 1 and left == {"before_the_window": 1, "not_a_contract": 1}
    named = list(comex.parse([HEAD, line(symbol="GC.v.0")], source="synthetic", names={"42": "GCQ4"}, **WINDOW))
    assert [t.contract for t in named] == ["GCQ4"] and list(comex.parse([HEAD, line()], source="synthetic", names={}, **WINDOW)) == []
    # such a file holds one contract at a time: no choice is needed, and two in one interval are refused
    assert [c.contract for c in of.cells([trade(1, 1), trade(61, 1, contract="GCZ4")], 1, None)] == ["GCQ4", "GCZ4"]
    with pytest.raises(ValueError, match="two contracts"):
        of.cells([trade(1, 1), trade(2, 1, contract="GCZ4")], 1, None)


def test_synthetic_is_a_word_and_opens_no_protected_or_used_date() -> None:
    for start in (datetime(2026, 9, 1, tzinfo=UTC), datetime(2025, 11, 3, tzinfo=UTC)):
        with pytest.raises(comex.DataGateClosed):
            comex.check_window(start, start + timedelta(days=1), source="synthetic")


def test_a_row_outside_the_declared_window_refuses_the_file() -> None:
    with pytest.raises(comex.ComexClosed):
        list(comex.parse([HEAD, line(), line(at=datetime(2026, 9, 1, tzinfo=UTC))], source="synthetic", **WINDOW))
    with pytest.raises(ValueError, match="missing"):
        list(comex.parse(["a,b", "1,2"], source="synthetic", **WINDOW))


def test_real_data_are_closed_and_stay_inside_the_periods(monkeypatch: pytest.MonkeyPatch) -> None:
    open_uses = {k for k, v in comex.GRANTS.items() if v is not None}
    assert open_uses == {"internal_backtest", "local_storage"} and "internal business purposes" in comex.LICENCE
    monkeypatch.setitem(comex.GRANTS, "internal_backtest", None)
    ask = {"source": "authorized_dev", "authorization_ref": "x"}
    day = timedelta(days=1)
    with pytest.raises(comex.ComexClosed, match="written confirmation"):
        list(comex.parse([HEAD, line()], **ask, **WINDOW))
    monkeypatch.setitem(comex.GRANTS, "internal_backtest", "letter")
    monkeypatch.setitem(comex.GRANTS, "local_storage", "letter")
    comex.check_window(WINDOW["start"], WINDOW["end"], **ask)
    comex.check_window(datetime(2019, 3, 1, tzinfo=UTC), datetime(2020, 3, 1, tzinfo=UTC), **ask)
    # not the operator's periods; the burned and the protected windows
    for start in (datetime(2022, 3, 1, tzinfo=UTC), datetime(2025, 11, 3, tzinfo=UTC), datetime(2026, 9, 1, tzinfo=UTC)):
        with pytest.raises(comex.DataGateClosed):
            comex.check_window(start, start + day, **ask)
    with pytest.raises(comex.DataGateClosed):
        comex.check_window(WINDOW["start"], WINDOW["end"], source="authorized_dev")
    with pytest.raises(comex.DataGateClosed):
        comex.check_window(WINDOW["start"], WINDOW["end"], source="other", authorization_ref="x")


def test_nothing_goes_to_a_hosted_model_without_its_own_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    found = of.view([cell(i, 9, 1) for i in range(5)], T0 + timedelta(minutes=5), delay=NO, window=5)
    item = comex.context_item(found, source="synthetic")
    assert item["imbalance"] == 0.8 and not {"buy", "sell", "profile", "contract"} & set(item)
    monkeypatch.setitem(comex.GRANTS, "derived_figures", "letter")
    with pytest.raises(comex.ComexClosed, match="hosted_ai"):
        comex.context_item(found, source="authorized_dev")
    with pytest.raises(comex.ComexClosed):
        comex.require("resale", source="synthetic")


def test_no_live_module_reads_comex() -> None:
    allowed = {"features/orderflow.py", "research/comex.py", "intelligence/comex_value.py", "routes/market_context.py", "features/external.py",
               "intelligence/comex_replay.py", "intelligence/flow_filter.py", "intelligence/flow_rules.py"}  # fmt: skip
    source = ROOT / "packages/maq-api/src/maq_api"
    users = {str(p.relative_to(source)) for p in source.rglob("*.py")
             if any(w in p.read_text() for w in ("features.orderflow", "import orderflow", "research.comex", "import comex", "comex_value", "comex_replay"))}
    assert users <= allowed


# --------------------------------------------------------------------------- added value
def system(knowledge: float, sessions: int = 60, seed: int = 3) -> list[Decision]:
    """A system without an edge; with ``knowledge`` the flow knows that share of the coming moves."""
    rng, out = random.Random(seed), []
    for s in range(sessions):
        for k in range(16):
            t0 = datetime(2024, 1, 2, 8, 0, tzinfo=UTC) + timedelta(days=s, minutes=30 * k)
            move = rng.gauss(0, 1.0)
            flow = (1 if move > 0 else -1) if rng.random() < knowledge else rng.choice((1, -1))
            exits = {h: (2000 + move * math.sqrt(h / 60), 2000.3 + move * math.sqrt(h / 60)) for h in (15, 60)}
            out.append(Decision(f"{s}-{k}", t0, 2000.0, 2000.3, 1.0, {"system": Vote("ok", rng.choice(("BUY", "SELL")))}, exits))
            out[-1] = cv.with_flow([out[-1]], {out[-1].run_id: flow})[0]
    return out


def test_a_flow_that_knows_something_adds_value_and_noise_does_not() -> None:
    knows = cv.evaluate(system(0.5), "intraday", resamples=1000)
    assert knows["tests"]["veto:60"]["verdict"] == "adds_value" and knows["tests"]["confirm:60"]["verdict"] == "adds_value"
    noise = cv.evaluate(system(0.0), "intraday", resamples=1000)
    assert {t["verdict"] for t in noise["tests"].values()} == {"no_added_value_shown"}


def test_trading_less_is_not_mistaken_for_information() -> None:
    """The system loses its costs on every trade: leaving out ANY trade gains. Those kept are no better, so nothing is added."""
    out = cv.evaluate(system(0.0, sessions=200), "intraday", resamples=1000)["tests"]["veto:15"]
    assert out["gain_per_trade_atr"]["estimate"] > 0.1 and out["verdict"] == "no_added_value_shown"


def related(knowledge: float, against: float, seed: int, sessions: int = 100) -> list[Decision]:
    """The flow stands against the system's side in ``against`` of the cases that know nothing; the system has no edge."""
    rng, out = random.Random(seed), []
    for d in system(0.0, sessions=sessions, seed=seed):
        mine = 1 if d.votes["system"].action == "BUY" else -1
        move = 1 if d.exits[60][0] > d.bid else -1  # type: ignore[index]
        out.append(cv.with_flow([d], {d.run_id: move if rng.random() < knowledge else -mine if rng.random() < against else mine})[0])
    return out


def test_a_flow_related_to_the_system_is_judged_by_what_it_knows() -> None:
    """How often the flow opposes the system decides how many trades are left out, and says nothing about knowledge."""
    noise = [cv.evaluate(related(0.0, share, seed), "intraday", resamples=400) for share in (0.65, 0.3) for seed in range(3)]
    assert {t["verdict"] for n in noise for t in n["tests"].values()} == {"no_added_value_shown"}
    knows = cv.evaluate(related(0.4, 0.2, 5), "intraday", resamples=400)["tests"]["veto:60"]
    assert knows["verdict"] == "adds_value" and knows["kept_net_atr"] > knows["system_net_atr"]


def test_few_changes_give_no_verdict_and_rules_never_open_a_trade() -> None:
    few = cv.evaluate(system(0.5, sessions=10), "intraday", resamples=200)
    assert {t["verdict"] for t in few["tests"].values()} == {"not_enough_changes"}
    assert [cv.keeps("veto", 1, f) for f in (1, 0, -1)] == [True, True, False]
    assert [cv.keeps("confirm", 1, f) for f in (1, 0, -1)] == [True, False, False]
    silent = [cv.with_flow([d], {})[0] for d in system(0.5, sessions=50)]
    assert cv.evaluate(silent, "intraday", resamples=200)["tests"]["veto:15"]["changed"] == 0


# --------------------------------------------------------------------------- a factory rule replayed beside the flow
def market(knowledge: float, days: int = 124, seed: int = 4) -> tuple[rule_screen.Frame, list[of.Cell]]:
    """Five-minute gold bars of a random walk, and one-minute flow that knows the share ``knowledge`` of the next hour's moves."""
    rng, price, start = random.Random(seed), 2000.0, datetime(2024, 2, 5, tzinfo=UTC)
    times = [t for n in range(days * 288) if (t := start + timedelta(minutes=5 * n)).weekday() < 5]
    rows = []
    for _ in times:
        path = [price, *(price + rng.gauss(0, 1) for _ in range(3))]
        rows.append({"open": price, "high": max(path), "low": min(path), "close": path[-1]})
        price = path[-1]
    frame = rule_screen.Frame("M5", 5, "fixed_utc", times, {k: [r[k] for r in rows] for k in rule_screen.PRICES})
    made = []
    for i in range(1, len(times) - 12):  # the flow of the five minutes BEFORE a bar knows the hour after its open
        up = (rows[i + 12]["open"] > rows[i]["open"]) if rng.random() < knowledge else rng.random() < 0.5
        for m in range(5):
            made.append(of.Cell(times[i - 1] + timedelta(minutes=m), 1, "GCJ4", 2000, 2000, 2000, 2000, *((9, 1) if up else (1, 9)), trades=2))
    return frame, made


def replay(knowledge: float, cut: float = 1.0, days: int = 124) -> dict:  # type: ignore[type-arg]
    bars, flow = market(knowledge, days)
    start, end = bars.times[0], bars.times[-1]
    found = cr.decisions(load(_rules(BOTH, filters=HOURS)), bars, bars, start, end, lambda _: 0.2, "intraday")
    assert found == sorted(found, key=lambda d: d.t0) and all(b.t0 - a.t0 >= timedelta(hours=1) for a, b in itertools.pairwise(found))
    first = found[0]
    i = bars.times.index(first.t0)
    assert first.bid == bars.prices["open"][i] and first.exits[15] == (bars.prices["open"][i + 3], bars.prices["open"][i + 3] + 0.2)
    return cr.evaluate(found, [c for c in flow if (c.start.day * 7 + c.start.hour) % 100 < 100 * cut], "intraday", source="synthetic",
                       start=start, end=end, resamples=300)  # fmt: skip


def test_a_factory_rule_is_judged_beside_the_flow() -> None:
    knows, noise = replay(0.7), replay(0.0)
    assert knows["verdicts"]["veto:60"] == "adds_value" and min(knows["coverage"]) >= cr.MIN_COVERAGE
    assert set(noise["verdicts"].values()) == {"no_added_value_shown"}
    assert not any(knows["restrictions"].values()) and knows["delays_seconds"] == [2.0, 4.0]


def test_missing_flow_gives_no_verdict_and_real_data_need_the_operators_reference() -> None:
    assert set(replay(0.7, cut=0.5)["verdicts"].values()) == {"not_enough_coverage"}
    ask = {"start": WINDOW["start"], "end": WINDOW["end"], "source": "authorized_dev"}
    with pytest.raises(comex.DataGateClosed):
        cr.evaluate([], [], "intraday", **ask)
    with pytest.raises(comex.ComexClosed, match="outside the declared window"):
        cr.evaluate([], [cell(3000, 1, 1)], "intraday", authorization_ref="x", **ask)


# --------------------------------------------------------------------------- cost command
def tool():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("databento_cost", ROOT / "tools/research/databento_cost.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_cost_command_can_only_ask(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    t = tool()
    assert all(c.startswith("metadata.") for c in t.CALLS)
    with pytest.raises(ValueError):
        t.send("timeseries.get_range", {}, "db-x")
    assert t.main([]) == 0 and '"sent": false' in capsys.readouterr().out
    asked: list[tuple[str, str]] = []

    def sender(call: str, fields: dict[str, str], key: str) -> object:
        asked.append((call, fields.get("schema", "")))
        if call == "metadata.get_dataset_condition":
            return [{"date": fields["start_date"], "condition": "available"}, {"date": fields["end_date"], "condition": "degraded"}]
        if fields.get("start") == "2024-06-03":
            raise urllib.error.HTTPError("u", 422, "no", None, None)  # type: ignore[arg-type]
        return 2.5

    rows = t.ask(t.plan(("trades",)), "db-secret", sender)
    week = [r for r in rows if r["start"] == "2024-06-03"]
    assert len(rows) == 14 and rows[0]["usd"] == 2.5 and {r["error"] for r in week} == {"HTTP 422"} and "db-secret" not in str(rows)
    assert [(r["period"], r["symbols"]) for r in rows] == [(r["period"], r["symbols"]) for r in t.plan(("trades",))]  # the order of the plan
    exists = t.available("db-secret", sender)
    assert exists["days 2019-01-01 to 2020-12-31"] == {"days": 2, "not_available": [{"date": "2020-12-31", "condition": "degraded"}]}
    assert {c for c, _ in asked} <= set(t.CALLS) and {s for _, s in asked} == {"trades", ""}
    for _, start, end in t.PERIODS:  # nothing outside the operator's periods is even priced
        comex.check_window(*(datetime.fromisoformat(d).replace(tzinfo=UTC) for d in (start, end)), source="synthetic")
    assert t._NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere") is None
    key = tmp_path / "key"
    key.write_text("db-secret")
    key.chmod(0o644)
    with pytest.raises(SystemExit):
        t.read_key(key)
    key.chmod(0o600)
    assert t.read_key(key) == "db-secret"

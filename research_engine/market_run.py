"""One LAB run of a planned strategy on one instrument (``techi-research-result/3``). The factory's engine, format and export
parser; the instrument's own contract, sessions, currency, periods and costs. Never evidence of the factory: no gate reads it.

Order of checks, each before anything later is read: the plan is approved, started and names this run -> the header of every
file (protected period, server, DEMO, contract) -> the periods of every bar read, the currency pair's included -> costs that
were measured -> the run. Nothing here chooses, tunes or repeats.
"""

from __future__ import annotations

import itertools
import json
import math
import random
import statistics
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo

from maq_api.factory import mt5_export
from maq_api.factory import timezone as tz
from maq_api.factory.spec import StrategySpec
from maq_api.research import datasets, instrument_spans, instruments, multi_asset
from maq_api.research import regimes as rg
from research_engine import backtest, engine, market, runner

RESULT_FORMAT: Final = "techi-research-result/3"
COSTS_FORMAT: Final = "techi-research-costs/3"
MODULES: Final = ("market.py", "market_run.py")
CONTROL_SEEDS: Final = 200
CONTROL: Final = ("200 seeded sets of doubles: each trade's side, holding time, weekday and minute of entry on another day of the window, "
                  "its own costs, its stop in units of the market's range at that moment")  # fmt: skip
#: for ``multi_asset.CLOCK_KINDS``. Each double pays the trade's own round trip measured on the middle: between hours with another spread a
#: bid-to-bid move is no move
OTHER_HOURS: Final = ("200 seeded sets of doubles: each trade's side, holding time and weekday at the other times of day that do not touch its own "
                      "window, its own costs, its stop in units of the market's range at that moment")  # fmt: skip
#: per trade, its own seeded draw of the possible starts: one draw for all trades would be one small sample, compared a thousand times
MAX_DOUBLES: Final = 400
#: a rule that is a time of day trades at nearly every one of them; one that leaves days out is an event and belongs to its own hour
IS_AN_HOUR: Final = 0.9
#: the clocks a rule can be written in (``candidates.TIME_CLOCKS``), beside the market's own
RULE_CLOCKS: Final = ("UTC", "Europe/London", "America/New_York")
COST_KEYS: Final = frozenset({"format", "instrument", "registry_sha256", "spread", "slippage", "commission", "scenarios", "financing"})
SCENARIO_KEYS: Final = frozenset({"spread_multiplier", "slippage_multiplier", "commission_add"})
#: results are in R: large enough that no stop is too wide for the smallest lot (10 000 skipped gold's wild days)
BALANCE: Final = 1_000_000.0
MAX_FINANCING_DAYS: Final = 92  # policy rates move; a quarter is the longest honest step
PAIR_OF: Final = {"EUR": "EURUSD", "JPY": "USDJPY"}


class RunRefused(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


def engine_sha256() -> str:
    """The factory engine's identity plus the two modules that only a market run uses."""
    here = Path(__file__).resolve().parent
    return runner.sha256(b"".join([runner.engine_source_sha256().encode(), *(name.encode() + (here / name).read_bytes() for name in MODULES)]))


# --------------------------------------------------------------------------- costs
def _number(value: Any, low: float) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and low <= value < 1e9


def load_costs(raw: bytes, row: instruments.Instrument) -> dict[str, Any]:
    """The closed cost file of ONE instrument: a spread measured per server hour (p50 and p95) with the days it was measured on, never a
    published average, never another instrument's; a stress never lowers a cost; financing rows are dated."""
    try:
        d = json.loads(raw)
    except ValueError as error:
        raise RunRefused("invalid_costs", "not JSON") from error
    if not isinstance(d, dict) or set(d) != COST_KEYS or d["format"] != COSTS_FORMAT:
        raise RunRefused("invalid_costs", f"exactly {', '.join(sorted(COST_KEYS))}")
    if d["instrument"] != row.symbol or d["registry_sha256"] != instruments.REGISTRY_SHA256:
        raise RunRefused("costs_of_another_instrument", f"{d['instrument']} for {row.symbol}")
    s = d["spread"]
    if not isinstance(s, dict) or set(s) != {"basis", "measured", "source_sha256", "hours"} or s["basis"] != "measured":
        raise RunRefused("spread_not_measured", "the spread comes from ticks, with the first and last day they were taken")
    try:
        first, last = (date.fromisoformat(x) for x in s["measured"])
    except (TypeError, ValueError) as error:
        raise RunRefused("invalid_costs", "spread measured: [first day, last day]") from error
    if last < first:
        raise RunRefused("invalid_costs", "spread measured: [first day, last day]")
    hours = s["hours"]
    if not isinstance(hours, dict) or not hours or any(
            not k.isdigit() or int(k) > 23 or not isinstance(v, list) or len(v) != 2 or not all(_number(x, 1e-12) for x in v) or v[1] < v[0]
            for k, v in hours.items()):  # fmt: skip
        raise RunRefused("invalid_costs", "spread hours: server hour -> [p50, p95] in price units")
    for name, low in (("slippage", 1e-12), ("commission", 0.0)):
        c = d[name]
        if not isinstance(c, dict) or set(c) != {"value", "basis", "source"} or not _number(c["value"], low) or not c["source"]:
            raise RunRefused("invalid_costs", f"{name}: value, basis, source")
    if not isinstance(d["scenarios"], dict) or d["scenarios"].get("base") != {"spread_multiplier": 1, "slippage_multiplier": 1, "commission_add": 0}:
        raise RunRefused("invalid_costs", "scenario base is unstressed")
    for sc in d["scenarios"].values():
        if set(sc) != SCENARIO_KEYS or not (_number(sc["spread_multiplier"], 1) and _number(sc["slippage_multiplier"], 1) and _number(sc["commission_add"], 0)):
            raise RunRefused("invalid_costs", "a stress never lowers a cost")
    if any(name != "base" and not (sc["spread_multiplier"] > 1 or sc["slippage_multiplier"] > 1 or sc["commission_add"] > 0) for name, sc in d["scenarios"].items()):
        raise RunRefused("invalid_costs", "a stress that costs nothing more is no stress")
    trading = {m // 60 for day in range(5) for a, b in row.sessions.of(day) for m in range(a, b)}
    if trading - {int(k) for k in hours}:
        raise RunRefused("spread_not_measured", f"no spread for the server hours {sorted(trading - {int(k) for k in hours})}")
    _check_financing(d, row)
    return d


def _check_financing(d: Mapping[str, Any], row: instruments.Instrument) -> None:
    """Rates of their own time: never today's over the past, never none at all, never one row for years."""
    since = instruments.SWAP_RECORDED_SINCE
    for r in financing_of(d).rows:
        if r.basis == "recorded" and (since is None or r.first < since):
            raise RunRefused("financing_not_recorded", f"nothing was recorded on {r.first.isoformat()}")
        if r.long == row.swap.long or r.short == row.swap.short:
            raise RunRefused("financing_is_the_snapshot", f"the rate of {row.swap.captured} on other days")
        if r.long == 0 and r.short == 0:
            raise RunRefused("financing_free", "no night is free")
        if (r.last - r.first).days >= MAX_FINANCING_DAYS:
            raise RunRefused("financing_too_long", f"one rate holds at most {MAX_FINANCING_DAYS} days")


def financing_of(costs: Mapping[str, Any]) -> market.Financing:
    try:
        return market.Financing(tuple(market.FinancingRow(date.fromisoformat(r["first"]), date.fromisoformat(r["last"]), float(r["long"]),
                                                          float(r["short"]), r["basis"], r["source"]) for r in costs["financing"]))  # fmt: skip
    except (KeyError, TypeError, ValueError) as error:
        raise RunRefused("invalid_costs", f"financing: {error}") from error


def spread_basis(costs: Mapping[str, Any], window: tuple[datetime, datetime]) -> str:
    """``measured`` only for days the ticks were taken on; before or after them the same figures are a model of that time."""
    first, last = (date.fromisoformat(x) for x in costs["spread"]["measured"])
    inside = first <= window[0].date() and window[1] <= datetime(last.year, last.month, last.day, tzinfo=UTC) + timedelta(days=1)
    return "measured" if inside else f"modelled: measured {first} to {last}, applied to other days"


def engine_costs(costs: Mapping[str, Any], scenario: str, row: instruments.Instrument, m: market.Market) -> engine.Costs:
    sc = costs["scenarios"].get(scenario)
    if sc is None:
        raise RunRefused("unknown_scenario", scenario)
    close, open_ = m.daily_break()
    hours = {int(h): (v[0] * sc["spread_multiplier"], v[1] * sc["spread_multiplier"]) for h, v in costs["spread"]["hours"].items()}
    model = engine.SpreadModel(rule=m.rule, scenario=scenario, kind="bucket_p50", value=None, hours=hours, pre_break=(0, 0, 0.0),
                               post_open=(0, 0, 0.0), close_minute=close, open_minute=open_, profile_sha256=costs["spread"]["source_sha256"])  # fmt: skip
    return engine.Costs(slippage=costs["slippage"]["value"] * sc["slippage_multiplier"],
                        commission_per_lot=costs["commission"]["value"] + sc["commission_add"], spread_model=model,
                        margin_leverage=row.margin_leverage)  # fmt: skip


# --------------------------------------------------------------------------- bars
@dataclass(frozen=True)
class Read:
    bars: list[engine.Bar]
    minutes: int
    sha256: str
    span: dict[str, Any]


def read_bars(raw: bytes, symbol: str) -> Read:
    """One broker export: the header alone refuses a file outside the development spans, before a price is read; then every bar
    is checked again."""
    row, meta = instruments.get(symbol), datasets.header(raw)
    datasets.holdout_guard(meta)
    try:
        said = [tz.to_utc(instruments.TIMEZONE_RULE, datetime.strptime(meta[k], "%Y.%m.%d %H:%M:%S")) for k in ("first_bar", "last_bar")]
    except (KeyError, ValueError) as error:
        raise RunRefused("wrong_source", "the header names no first and last bar") from error
    instrument_spans.assert_window(said[0], said[1] + timedelta(minutes=1), instrument=symbol)
    if meta.get("format") != mt5_export.FORMAT or meta.get("server") != instruments.SERVER:
        raise RunRefused("wrong_source", f"a {mt5_export.FORMAT} file of {instruments.SERVER}")
    wrong = instruments.check_specification(row, meta)
    if wrong:
        raise RunRefused("contract_changed", "; ".join(wrong))
    export = mt5_export.parse(raw)
    bars = backtest.load_bars(export, instruments.TIMEZONE_RULE)
    step = timedelta(minutes=export.timeframe_minutes)
    span = instrument_spans.assert_window(bars[0].time, bars[-1].time + step, instrument=symbol)
    return Read(bars, export.timeframe_minutes, export.sha256, span)


def rates_for(row: instruments.Instrument, files: Mapping[str, bytes], own: Read | None = None) -> dict[str, market.RateSeries]:
    """The dated conversion of the profit currency. USDJPY converts itself with its own bars."""
    if row.profit_currency == instruments.ACCOUNT_CURRENCY:
        return {}
    pair = PAIR_OF.get(row.profit_currency, "")
    if own is not None and row.symbol == pair:
        read = own
    elif pair in files:
        read = read_bars(files[pair], pair)
    else:
        raise RunRefused("rate_missing", f"{row.symbol} needs the bars of {pair or row.profit_currency}")
    return {row.profit_currency: market.RateSeries.from_bars(pair, read.bars, timedelta(minutes=read.minutes), read.sha256)}


def daily_returns(read: Read, rule: str = instruments.TIMEZONE_RULE) -> dict[date, float]:
    """Close to close per server day, from bars that passed ``read_bars``: which instruments move together."""
    last: dict[date, float] = {}
    for b in read.bars:
        last[tz.to_server(rule, b.time).date()] = b.close
    return {d: last[d] / last[c] - 1 for c, d in itertools.pairwise(last)}


# --------------------------------------------------------------------------- measures
def stat(values: Sequence[float], days: Sequence[date]) -> dict[str, float | int | None]:
    """Mean and a standard error that counts a DAY's trades as one draw (they move together)."""
    n = len(values)
    if not n:
        return {"n": 0, "mean": None, "se": None, "days": 0}
    mean = statistics.fmean(values)
    by: dict[date, float] = defaultdict(float)
    for x, d in zip(values, days, strict=True):
        by[d] += x - mean
    g = len(by)
    se = (sum(x * x for x in by.values()) * g / (g - 1)) ** 0.5 / n if g > 1 else None
    return {"n": n, "mean": round(mean, 6), "se": None if se is None else round(se, 6), "days": g}


@dataclass(frozen=True)
class Row:
    trade: engine.Trade
    risk: float
    net_r: float
    own_r: float  # the net without the market's own move
    day: date


def rows_of(result: engine.Result, bars: Sequence[engine.Bar], start: int, m: market.Market, costs: engine.Costs) -> list[Row]:
    """Each trade in units of what it risked. The market's own move is one straight line over the window, per OPEN minute."""
    span = m.open_minutes(bars[start].time, bars[-1].time)
    drift = (bars[-1].close - bars[start].open) / span if span > 0 else 0.0
    out = []
    for t in result.trades:
        if t.exit_index is None or t.exit_time is None:
            continue
        entry, exit_ = datetime.fromisoformat(t.entry_time), datetime.fromisoformat(t.exit_time)
        unit = m.instrument.contract_size * t.volume
        risk = abs(t.entry_price - t.stop) * unit * m.rate(entry) + costs.commission_per_lot * t.volume
        carried = (1 if t.side == "buy" else -1) * drift * m.open_minutes(entry, exit_) * unit * m.rate(exit_)
        out.append(Row(t, risk, t.net / risk, (t.net - carried) / risk, tz.to_server(m.rule, entry).date()))
    return out


def ranges(bars: Sequence[engine.Bar], period: int = 14) -> list[float | None]:
    """The mean true range of the ``period`` closed bars up to each bar: how much the market moves THEN."""
    true = [bars[0].high - bars[0].low, *(max(b.high, a.close) - min(b.low, a.close) for a, b in itertools.pairwise(bars))]
    total, out = 0.0, []
    for i, x in enumerate(true):
        total += x - (true[i - period] if i >= period else 0.0)
        out.append(total / period if i >= period - 1 and total > 0 else None)
    return out


def is_an_hour(entries: Sequence[int], bars: Sequence[engine.Bar], clocks: Sequence[Callable[[int], tuple[int, int]]]) -> bool:
    """On one of the clocks nearly every trade falls on a weekday and time at which the rule trades nearly every week. A single late
    entry changes nothing; a price that picks the day or the hour ends it."""
    taken = set(entries)
    for clock in clocks:
        held: dict[tuple[int, int], list[bool]] = defaultdict(list)
        for i in range(min(taken), max(taken) + 1):
            held[clock(i)].append(i in taken)
        kept = sum(sum(x) for x in held.values() if sum(x) >= IS_AN_HOUR * len(x))
        if kept >= IS_AN_HOUR * len(taken):
            return True
    return False


def doubles(rows: Sequence[Row], bars: Sequence[engine.Bar], start: int, m: market.Market, costs: engine.Costs,
            other_hours: bool = False, error: dict[date, float] | None = None) -> dict[int, tuple[list[float], float]]:  # fmt: skip
    """``{index of a row: (the gross of every possible double in R, the trade's own costs in R)}``. Does the entry say more than its hour of the week? The double of a trade starts on another day at the same time of the market's clock and
    runs the same time over the same clock hours, so it has the same nights and no hole. It pays the trade's OWN costs, in the
    trade's own units, and its stop is as far away in units of the market's range at that moment: a strategy that trades on wild
    days is compared with a double that is neither calmer nor cheaper. A trade without a double is left out on both sides.
    ``other_hours``: the question of a rule that is a time of day. Does its time say more than the others (``OTHER_HOURS``)? A rule
    that is none (``is_an_hour``) gets no doubles, so nothing is shown. ``error`` is filled with what each day adds to the sum of the
    leads through the doubles: long windows share their hours, and their mean is less sure than their number says."""
    atr = ranges(bars)

    # the market's own clock where it has one: Frankfurt and the server (which follows New York) change time on different days
    zones = {h.timezone for h in m.instrument.home}
    zone = ZoneInfo(zones.pop()) if len(zones) == 1 else None

    def clock(i: int) -> tuple[int, int]:
        s = tz.to_server(m.rule, bars[i].time) if zone is None else bars[i].time.astimezone(zone)
        return s.weekday(), s.hour * 60 + s.minute

    slots: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i in range(max(start, 1), len(bars)):
        if atr[i - 1] is not None:
            slots[clock(i)].append(i)
    pools: dict[tuple[tuple[int, int], int, timedelta], list[int]] = {}

    def apart(when: tuple[int, int], hold: int, took: timedelta) -> list[int]:
        """Starts on the same weekday whose window does not touch the trade's own time of day."""
        if (when, hold, took) not in pools:
            length, day = took / timedelta(minutes=1), 24 * 60
            pools[when, hold, took] = [i for (weekday, minute), found in sorted(slots.items()) if weekday == when[0]
                   and (minute - when[1]) % day >= length and (when[1] - minute) % day >= length
                   for i in found if i + hold < len(bars) and bars[i + hold].time - bars[i].time == took]  # fmt: skip
        far = pools[when, hold, took]
        draw = random.Random(k)  # noqa: S311 - a seeded, reproducible draw, not a secret
        return far if len(far) <= MAX_DOUBLES else draw.sample(far, MAX_DOUBLES)

    def middle(i: int) -> float:
        return bars[i].open + engine.fill_spread(bars, i, costs) / 2

    pairs: dict[int, tuple[list[float], float]] = {}
    if other_hours and rows:
        def on(name: str) -> Callable[[int], tuple[int, int]]:
            z = ZoneInfo(name)
            return lambda i: ((s := bars[i].time.astimezone(z)).weekday(), s.hour * 60 + s.minute)

        if not is_an_hour([r.trade.entry_index for r in rows], bars, [clock, *map(on, RULE_CLOCKS)]):
            return {}
    for k, r in enumerate(rows):
        t, hold = r.trade, max(1, (r.trade.exit_index or r.trade.entry_index) - r.trade.entry_index)
        now, own = t.entry_index, atr[t.entry_index - 1] if t.entry_index else None
        if own is None or now + hold >= len(bars):
            continue
        took = bars[now + hold].time - bars[now].time
        pool = apart(clock(now), hold, took) if other_hours else [
            i for i in slots[clock(now)] if i != now and i + hold < len(bars) and bars[i + hold].time - bars[i].time == took]  # fmt: skip
        if not pool:
            continue
        sign = 1 if t.side == "buy" else -1
        unit = m.instrument.contract_size * t.volume * m.rate(bars[now].time)
        # a target is a limit: the trade paid no slippage there, so its double pays none either
        spread = engine.fill_spread(bars, now if sign > 0 else now + hold, costs)
        price: Callable[[int], float] = lambda i: bars[i].open  # noqa: E731
        if other_hours:
            spread, price = (engine.fill_spread(bars, now, costs) + engine.fill_spread(bars, now + hold, costs)) / 2, middle
        paid = spread + (1 if t.reason == "target" else 2) * costs.slippage
        cost = (paid * unit + costs.commission_per_lot * t.volume - t.swap) / r.risk
        gross = [sign * (price(i + hold) - price(i)) * own / (atr[i - 1] or own) * unit / r.risk for i in pool]
        pairs[k] = (gross, cost)
        if error is not None:
            usual = statistics.fmean(gross)
            for i, x in zip(pool, gross, strict=True):
                day = tz.to_server(m.rule, bars[i].time).date()
                error[day] = error.get(day, 0.0) - (x - usual) / len(gross)
    return pairs


def control(rows: Sequence[Row], bars: Sequence[engine.Bar], start: int, m: market.Market, costs: engine.Costs, seeds: int | None = None,
            made: Mapping[int, tuple[list[float], float]] | None = None, other_hours: bool = False,
            error: Mapping[date, float] | None = None) -> dict[str, Any]:  # fmt: skip
    """The mean of the trades beside the means of seeded sets of doubles. ``error`` belongs to ``made`` (``doubles``)."""
    if made is None:
        scatter: dict[date, float] = {}
        made, error = doubles(rows, bars, start, m, costs, other_hours, scatter), scatter
    pairs = made
    method = OTHER_HOURS if other_hours else CONTROL
    used = [rows[k] for k in pairs]
    seeds = CONTROL_SEEDS if seeds is None else seeds
    if not used:
        return {"method": method, "seeds": 0, "trades": 0, "median": None, "p": None}
    means = []
    for seed in range(seeds):
        rng = random.Random(seed)  # noqa: S311 - a seeded, reproducible control, not a secret
        means.append(statistics.fmean(gross[rng.randrange(len(gross))] - cost for gross, cost in pairs.values()))
    mean = statistics.fmean(r.net_r for r in used)
    p = (1 + sum(1 for x in means if x >= mean)) / (1 + len(means))
    if other_hours:  # the other hours may be calmer: their scatter is not that of the trades
        lead = [rows[k].net_r - (statistics.fmean(gross) - cost) for k, (gross, cost) in pairs.items()]
        ahead, by = statistics.fmean(lead), defaultdict(float, error or {})
        days = {r.day for r in used}
        for x, r in zip(lead, used, strict=True):
            by[r.day] += x - ahead
        sums = [by[d] for d in sorted(by)]
        # a window over midnight ties a day to the next one: it may only widen the error
        spread = math.fsum(x * x for x in sums) + 2 * max(0.0, math.fsum(a * b for a, b in itertools.pairwise(sums)))
        se = math.sqrt(spread * len(days) / (len(days) - 1)) / len(lead) if len(days) > 1 else 0.0
        p = max(p, 1 - statistics.NormalDist().cdf(ahead / se)) if se > 0 else 1.0
    return {"method": method, "seeds": seeds, "trades": len(used), "median": round(statistics.median(means), 6), "p": round(p, 6)}


def by_regime(rows: Sequence[Row], bars: Sequence[engine.Bar]) -> dict[str, Any]:
    """The net without the market's move per trend state at the DECISION bar (``techi-regime/1``, causal)."""
    try:
        states = rg.causal_features(rg.Bars(time=[b.time for b in bars], open=[b.open for b in bars], high=[b.high for b in bars],
                                            low=[b.low for b in bars], close=[b.close for b in bars], clock="utc")).trend_state  # fmt: skip
    except rg.RegimeError:
        return {}
    groups: dict[str, list[Row]] = defaultdict(list)
    for r in rows:
        groups[states[r.trade.signal_index]].append(r)
    return {k: stat([r.own_r for r in v], [r.day for r in v]) for k, v in sorted(groups.items())}


# --------------------------------------------------------------------------- the run
def run(strategy_raw: bytes, dataset_raw: bytes, costs_raw: bytes, *, plan: Mapping[str, Any], authorization: str, marks: Path,
        window: tuple[datetime, datetime], scenario: str, rate_files: Mapping[str, bytes] | None = None) -> dict[str, Any]:  # fmt: skip
    """A run needs the register's blockers gone, except the spread, which the cost file measures."""
    strategy = runner.load_strategy_bytes(strategy_raw)
    runner.check_engine_support(strategy)
    row = instruments.get(instruments.symbol_of(strategy.instrument))
    sha = multi_asset.plan_sha256(plan)
    if authorization != sha or not multi_asset.marked(sha, marks):
        raise RunRefused("not_authorized", "the plan is approved by its sha256 and started once (multi_asset.open_run)")
    multi_asset.validate(plan, engine_sha256=engine_sha256())
    mechanism, name = multi_asset.check_unit(plan, strategy, window=window, scenario=scenario)
    planned = plan["inputs"][row.symbol][name]
    given = {"dataset": runner.sha256(dataset_raw), "costs": runner.sha256(costs_raw), "rates": {k: runner.sha256(v) for k, v in (rate_files or {}).items()}}
    if given != planned:
        raise RunRefused("another_file", "the plan names the dataset, the costs and the rates of every instrument and window")
    blockers = [b for b in instruments.run_blockers(row) if b != "spread_not_measured"]
    if blockers:
        raise RunRefused("instrument_not_ready", f"{row.symbol}: {', '.join(blockers)}")
    instrument_spans.assert_window(*window, instrument=row.symbol)
    costs = load_costs(costs_raw, row)
    read = read_bars(dataset_raw, row.symbol)
    m = market.Market(row, rates_for(row, rate_files or {}, read), financing_of(costs))
    kind = next(x["kind"] for x in plan["mechanisms"] if x["id"] == mechanism)
    body = simulate(strategy, read, m, engine_costs(costs, scenario, row, m), window, plan["days"], other_hours=kind in multi_asset.CLOCK_KINDS)
    out = {"format": RESULT_FORMAT, "standing": "LAB: exploratory development data, never evidence of the factory, never a gate",
           "plan_sha256": sha, "mechanism": mechanism, "instrument": row.symbol, "timeframe": strategy.timeframe,
           "strategy_version": strategy.version_id(), "scenario": scenario, "window": [w.isoformat() for w in window],
           "dataset": read.sha256, "costs": runner.sha256(costs_raw), "spread_basis": spread_basis(costs, window), "rates": {c: s.source_sha256 for c, s in m.rates.items()},
           "financing": m.financing.view(), "registry_sha256": instruments.REGISTRY_SHA256, "span": {k: read.span[k] for k in ("span_class", "spans", "register_sha256")},
           "engine_sha256": engine_sha256(), "currency": instruments.ACCOUNT_CURRENCY, **body}  # fmt: skip
    out["sha256"] = multi_asset.result_sha256(out)
    multi_asset.record_result(out, marks)
    return out


def usable_days(bars: Sequence[engine.Bar], step: int, m: market.Market) -> tuple[set[date], dict[str, list[str]]]:
    """``home_market_full_days``: the server days on which every home market of the instrument is open all day and no bar of the
    strategy's OWN timeframe (``step`` minutes) is missing. Read from the calendar and the TIMES of the bars, never from a price; a day
    left out is left out for the trades and for their doubles alike, and it is named."""
    present: dict[date, set[int]] = defaultdict(set)
    for b in bars:
        s = tz.to_server(m.rule, b.time)
        present[s.date()].add(s.hour * 60 + s.minute)
    closed, missing = [], []
    for day, minutes in sorted(present.items()):
        week = m.instrument.sessions.of(day.weekday())
        wanted = {k for a, b in week for k in range(a // step * step, b, step)}
        if not all(instruments.home_market_open(h, day) for h in m.instrument.home):
            closed.append(day)
        elif wanted - minutes:
            missing.append(day)
    left_out = {"home_market_closed_or_short": [d.isoformat() for d in closed], "bars_missing": [d.isoformat() for d in missing]}
    return set(present) - set(closed) - set(missing), left_out


def simulate(strategy: StrategySpec, read: Read, m: market.Market, costs: engine.Costs, window: tuple[datetime, datetime], days_rule: str = "all",
             other_hours: bool = False) -> dict[str, Any]:  # fmt: skip
    """The factory's engine on the instrument's bars inside ``window``; the bars before it only warm the indicators. A position held into a
    day that is left out rejects the run: the day rule is for strategies that end every day flat."""
    minutes = engine.bar_step_minutes(strategy)
    step, bars, made = timedelta(minutes=minutes), read.bars, None
    left_out: dict[str, list[str]] = {}
    if minutes != read.minutes:
        bars, made = market.aggregate(bars, read.minutes, minutes, m)
    if days_rule != "all":  # after the aggregation: a bucket dropped for one missing source bar is a missing bar
        keep, left_out = usable_days(bars, minutes, m)
        bars = [b for b in bars if tz.to_server(m.rule, b.time).date() in keep]
    used = [b for b in bars if b.time + step <= window[1]]
    start = next((i for i, b in enumerate(used) if b.time >= window[0]), None)
    if start is None:
        raise RunRefused("empty_window", "no bar inside the window")
    try:
        result = engine.run(strategy, used, m.contract(), costs, balance=BALANCE, start=start, reject_unsupported_gaps=True, clock_rule=m.rule, market=m)
    except engine.GapRejected as error:
        raise RunRefused("gap_open_position", str(error)) from error
    rows = rows_of(result, used, start, m, costs)
    days = [r.day for r in rows]
    scatter: dict[date, float] = {}
    made_doubles = doubles(rows, used, start, m, costs, other_hours, scatter)
    # what a trade earned above the average double of its own hour (a rule that is an hour: of the other hours), side and holding time
    above = {k: rows[k].net_r - (statistics.fmean(gross) - cost) for k, (gross, cost) in made_doubles.items()}
    inside = {k: sum(window[0].date().isoformat() <= d < window[1].date().isoformat() for d in v) for k, v in left_out.items()}
    gaps = engine.unsupported_gaps(used, step, market=m)
    return {
        "bars": {"count": len(used), "warmup": start, "first": used[0].time.isoformat(), "last": used[-1].time.isoformat(), "aggregation": made},
        "data_gaps": {"read": len(gaps), "in_window": sum(1 for i in gaps if i >= start), "entries_blocked": int(result.skipped.get("gap_blocked_entries", 0))},
        "days_left_out": {"rule": days_rule, "in_window": inside, **left_out},
        "trades": len(rows), "net": round(sum(r.trade.net for r in rows), 2), "swap": round(sum(r.trade.swap for r in rows), 2),
        "skipped": result.skipped, "result_digest": result.digest(),
        "net_r": stat([r.net_r for r in rows], days), "without_market_r": stat([r.own_r for r in rows], days),
        "by_side": {s: stat([r.own_r for r in rows if r.trade.side == s], [r.day for r in rows if r.trade.side == s]) for s in ("buy", "sell")},
        "by_regime": by_regime(rows, used), "control": control(rows, used, start, m, costs, made=made_doubles, other_hours=other_hours, error=scatter),
        "trade_list": [{"side": r.trade.side, "entry_time": r.trade.entry_time, "exit_time": r.trade.exit_time, "entry_price": r.trade.entry_price,
                        "exit_price": r.trade.exit_price, "volume": r.trade.volume, "reason": r.trade.reason, "net": round(r.trade.net, 2),
                        "net_r": round(r.net_r, 6), "own_r": round(r.own_r, 6), "above_random_r": None if k not in above else round(above[k], 6),
                        "day": r.day.isoformat(), "risk": round(r.risk, 2)} for k, r in enumerate(rows)],
    }  # fmt: skip


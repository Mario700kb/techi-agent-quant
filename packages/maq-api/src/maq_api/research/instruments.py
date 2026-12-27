"""Multi-asset research (LAB): the instrument register ``techi-instrument-registry/1``.

ONE reviewed constant for the six research instruments, read from the DEMO Standard terminal on 2026-12-27 (specification
fields only) and from the broker's public pages. Rules:

* No instrument has a default, and gold is no default for another one: an unregistered symbol is refused (``get``).
* Every cost says where it comes from. ``indicative`` (a published average, a value worked out from one) is good for a
  feasibility estimate only; a run needs ``measured`` (ticks of the same account type). ``run_blockers`` names what is missing.
* The swap here is ONE DAY's snapshot (``SwapSnapshot.captured``). It is never applied to another day: financing comes from
  dated rows (``research_engine.market.Financing``) or a position may not be open at a server midnight.
* The tick value of MT5 is a snapshot too (it moves with the profit currency). The register keeps the contract in the PROFIT
  currency (contract size x tick size), and the engine converts by a dated rate.
* Sessions are the broker's current ones; ``Sessions.history`` says whether they were checked for the past: ``checked`` = the bars of every
  year from 2016 to 2021 and of 2024-01 to 2025-09 fill them on a normal day (earlier years were open longer, never shorter).
* Home-market holidays are computed by rule. Days that are closed in some years only are listed as closed for all: a
  mechanism that needs the exchange open skips them. The broker's own closures of its contracts are NOT documented for the
  five new instruments, so a missing stretch of bars stays a gap (no entry, and no position may be open across it).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date, time, timedelta
from typing import Any, Final, Literal

FORMAT: Final = "techi-instrument-registry/1"
SERVER: Final = "ICMarketsSC-Demo"
CAPTURED: Final = "2026-12-27"
ACCOUNT_CURRENCY: Final = "USD"
#: the same trade server as the gold exports: its recorded D-SF-9 rule
TIMEZONE_RULE: Final = "gmt2_gmt3_us_dst"
GOLD: Final = "XAUUSD"
#: strategies that earn the financing itself stay closed until dated historical rates exist (operator, 2026-12-27)
CARRY_RELEASED: Final = False
#: the first server day whose swap was recorded by us; None = recording has not begun, so no row can claim ``recorded``
SWAP_RECORDED_SINCE: Final[date | None] = None
#: Intraday first; H4 / D1 are supported but every night needs a dated financing row
PRIORITY_TIMEFRAMES: Final = ("M15", "H1")
SUPPORTED_TIMEFRAMES: Final = ("M15", "H1", "H4", "D1")

AssetClass = Literal["metal", "currency", "index", "energy"]
Basis = Literal["measured", "documented", "indicative", "assumption"]
SwapUnit = Literal["points", "base_currency", "margin_currency"]
#: MT5 ``SYMBOL_SWAP_MODE``: only the modes the six instruments use
SWAP_UNITS: Final[Mapping[int, SwapUnit]] = {1: "points", 2: "base_currency", 3: "margin_currency"}

_SPEC = f"DEMO terminal, symbol specification, {CAPTURED}"
_SPREADS = "https://ic.com/global/en/trading-pricing/spreads"
_HOURS = "https://ic.com/global/en/trading-pricing/trading-hours"


class InstrumentRefused(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Cost:
    value: float
    unit: str
    basis: Basis
    source: str


@dataclass(frozen=True)
class SwapSnapshot:
    """The rates of ONE day. ``triple_weekday``: Monday = 0, the server day whose end charges three nights."""

    unit: SwapUnit
    long: float
    short: float
    triple_weekday: int
    captured: str = CAPTURED


@dataclass(frozen=True)
class Sessions:
    """Open stretches per server weekday (Monday = 0) as ``(open minute, close minute)`` of the server day."""

    week: tuple[tuple[int, tuple[tuple[int, int], ...]], ...]
    source: str
    history: Literal["documented", "checked", "unverified"]

    def of(self, weekday: int) -> tuple[tuple[int, int], ...]:
        return dict(self.week).get(weekday, ())


@dataclass(frozen=True)
class HomeMarket:
    """The exchange or the working hours that set the instrument's day (its own clock, never the server's)."""

    name: str
    timezone: str
    open: str
    close: str
    holidays: Literal["nyse", "xetra", "none"]


@dataclass(frozen=True)
class Instrument:
    symbol: str
    asset_class: AssetClass
    base_currency: str
    profit_currency: str
    margin_currency: str
    contract_size: float
    point: float
    tick_size: float
    tick_value_snapshot: float  # account currency on the capture day: a check, never used for a past trade
    volume_min: float
    volume_step: float
    volume_max: float
    spread: Cost  # price units
    commission: Cost  # account currency per lot, round turn
    slippage: Cost  # price units per fill
    swap: SwapSnapshot
    sessions: Sessions
    home: tuple[HomeMarket, ...]
    #: +1 / -1: what a LONG position is exposed to (portfolio caps); a price in dollars alone is not a dollar bet
    factors: tuple[tuple[str, int], ...]
    margin_leverage: float  # a conservative assumption, not the account's 1:500
    broker_closures: Literal["documented", "undocumented"]
    history: str

    @property
    def value_per_price(self) -> float:
        """Profit currency per 1.0 price move and lot."""
        return self.contract_size

    def factor(self, name: str) -> int:
        return dict(self.factors).get(name, 0)


def _hm(text: str) -> int:
    t = time.fromisoformat(text)
    return t.hour * 60 + t.minute


def _week(open_: str, close: str, friday: str, *, monday: str | None = None) -> tuple[tuple[int, tuple[tuple[int, int], ...]], ...]:
    out = [(d, ((_hm(open_), _hm(close)),)) for d in range(4)]
    if monday is not None:
        out[0] = (0, ((_hm(monday), _hm(close)),))
    return (*out, (4, ((_hm(open_), _hm(friday)),)))


_NY = HomeMarket("New York cash session", "America/New_York", "09:30", "16:00", "nyse")
_XETRA = HomeMarket("Xetra cash session", "Europe/Berlin", "09:00", "17:30", "xetra")
#: June 2026, 22 days, time weighted, terminal 361. The broker's tick history begins in April 2026 and holds the RAW price of a currency pair
#: and of gold: the Standard account pays more (0.8 pip stated by the broker for currencies; both terminals showed 0.8 pip and, for gold, 10 points at one
#: instant on 2026-12-27)
_TICKS = "median of the tick history of June 2026, DEMO terminal; no spread of an earlier year exists"
_COMMISSION = Cost(0.0, "USD per lot, round turn", "documented", f"{_SPREADS}: Standard account, cost in the spread")


def _slip(value: float) -> Cost:
    return Cost(value, "price", "assumption", "one tenth to one half of the usual spread per fill; never measured")


REGISTRY: Final[tuple[Instrument, ...]] = (
    Instrument("XAUUSD", "metal", "XAU", "USD", "XAU", 100.0, 0.01, 0.01, 1.0, 0.01, 0.01, 100.0,
               Cost(0.20, "price", "measured", f"{_TICKS}; 0.10 plus the 0.10 the Standard quote showed above the Raw one. The gold factory keeps its registered profile"),
               _COMMISSION, _slip(0.10), SwapSnapshot("points", -52.316, 35.586, 2),
               Sessions(_week("01:02", "23:59", "23:57"), _HOURS, "documented"), (_NY,),
               (("metal", 1), ("usd", -1)), 200.0, "documented", "gold keeps its own register, datasets and factory path"),
    Instrument("EURUSD", "currency", "EUR", "USD", "EUR", 100_000.0, 1e-05, 1e-05, 1.0, 0.01, 0.01, 200.0,
               Cost(0.00009, "price", "measured", f"{_TICKS}; 0.1 pip plus the Standard mark-up of 0.8 pip"),
               _COMMISSION, _slip(0.00002), SwapSnapshot("points", -7.645, 1.017, 2),
               Sessions(_week("00:01", "23:59", "23:57"), _HOURS, "checked"),
               (HomeMarket("European working hours", "Europe/Berlin", "08:00", "17:00", "none"),
                HomeMarket("US working hours", "America/New_York", "08:00", "17:00", "none")),
               (("eur", 1), ("usd", -1)), 200.0, "undocumented", "H1 from 2016 read; D1 from 2001"),
    Instrument("USDJPY", "currency", "USD", "JPY", "USD", 100_000.0, 0.001, 0.001, 0.6174783419471561, 0.01, 0.01, 200.0,
               Cost(0.009, "price", "measured", f"{_TICKS}; 0.1 pip plus the Standard mark-up of 0.8 pip"),
               _COMMISSION, _slip(0.002), SwapSnapshot("points", 8.226, -17.006, 2),
               Sessions(_week("00:01", "23:59", "23:57"), _HOURS, "checked"),
               (HomeMarket("Tokyo working hours", "Asia/Tokyo", "09:00", "18:00", "none"),
                HomeMarket("US working hours", "America/New_York", "08:00", "17:00", "none")),
               (("jpy", -1), ("usd", 1)), 200.0, "undocumented", "not read yet"),
    Instrument("US500", "index", "USD", "USD", "USD", 1.0, 0.01, 0.01, 0.01, 0.1, 0.1, 250.0,
               Cost(0.50, "price", "measured", _TICKS),
               _COMMISSION, _slip(0.10), SwapSnapshot("base_currency", -2.036, -0.189, 4),
               Sessions(_week("01:00", "23:59", "23:55"), _HOURS, "checked"), (_NY,),
               (("equity", 1),), 100.0, "undocumented", "H1 from 2016 read; D1 from 2012-08"),
    Instrument("DE40", "index", "USD", "EUR", "EUR", 1.0, 0.01, 0.01, 0.0107004, 0.1, 0.1, 250.0,
               Cost(0.80, "price", "measured", _TICKS),
               _COMMISSION, _slip(0.30), SwapSnapshot("margin_currency", -6.004, -2.055, 4),
               Sessions(_week("01:05", "23:59", "22:59"), _HOURS, "checked"), (_XETRA,),
               (("equity", 1),), 100.0, "undocumented", "not read yet"),
    Instrument("XTIUSD", "energy", "XTI", "USD", "XTI", 100.0, 0.001, 0.001, 0.1, 0.01, 0.01, 50.0,
               Cost(0.020, "price", "measured", _TICKS),
               _COMMISSION, _slip(0.01), SwapSnapshot("points", 4.5, -25.5, 4),
               Sessions(_week("01:00", "23:59", "23:57"), _HOURS, "checked"), (_NY,),
               (("energy", 1),), 100.0, "undocumented", "H1 from 2016-06-30 read"),
)  # fmt: skip


def view(row: Instrument) -> dict[str, Any]:
    return {**asdict(row), "server": SERVER, "timezone_rule": TIMEZONE_RULE, "captured": CAPTURED, "specification": _SPEC}


def sha256_of(rows: tuple[Instrument, ...]) -> str:
    body = {"format": FORMAT, "account_currency": ACCOUNT_CURRENCY, "instruments": [view(r) for r in rows]}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


REGISTRY_SHA256: Final = sha256_of(REGISTRY)
SYMBOLS: Final = tuple(r.symbol for r in REGISTRY)


def symbol_of(name: str | None) -> str:
    """The register's symbol for a dataset or strategy symbol. The exact name: a suffix is another contract."""
    value = str(name or "").strip()
    if value not in SYMBOLS:
        raise InstrumentRefused("instrument_unregistered", value or "no symbol")
    return value


def get(symbol: str) -> Instrument:
    found = next((r for r in REGISTRY if r.symbol == symbol), None)
    if found is None:
        raise InstrumentRefused("instrument_unregistered", symbol)
    return found


def check_specification(row: Instrument, spec: Mapping[str, Any]) -> list[str]:
    """The differences between an export's header and the register (a changed contract is a new register, never a guess). The
    tick value is compared only where the profit currency is the account's: elsewhere it moves every day."""
    wanted = {"point": row.point, "contract_size": row.contract_size, "tick_size": row.tick_size,
              "volume_min": row.volume_min, "volume_step": row.volume_step}  # fmt: skip
    if row.profit_currency == ACCOUNT_CURRENCY:
        wanted["tick_value"] = row.tick_value_snapshot
    out = []
    for key, value in wanted.items():
        try:
            given = float(spec[key])
        except (KeyError, TypeError, ValueError):
            out.append(f"{key}: missing")
            continue
        if abs(given - value) > 1e-9 * max(1.0, abs(value)):
            out.append(f"{key}: {given} is not {value}")
    if spec.get("symbol") != row.symbol:
        out.append(f"symbol: {spec.get('symbol')} is not {row.symbol}")
    if spec.get("currency_profit") != row.profit_currency:
        out.append(f"currency_profit: {spec.get('currency_profit')} is not {row.profit_currency}")
    return out


def run_blockers(row: Instrument) -> list[str]:
    """What the register still lacks before a run on real history (empty = nothing). It never says a strategy is good."""
    out = []
    if row.spread.basis != "measured":
        out.append("spread_not_measured")
    if row.slippage.basis not in ("measured", "assumption"):
        out.append("slippage_without_basis")
    if row.sessions.history not in ("documented", "checked"):
        out.append("sessions_of_the_past_not_checked")
    return out


# ---------------------------------------------------------------------------- home-market holidays
def _nth(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    j, k = divmod(c, 4)
    m = (a + 11 * h) // 319
    r = (2 * e + 2 * j - k - h + m + 32) % 7
    month = (h - m + r + 90) // 25
    return date(year, month, (h - m + r + month + 19) % 32)


#: closures outside the rules (days of mourning for a former president)
NYSE_SPECIAL: Final = (date(2018, 12, 5), date(2025, 1, 9))


def _nyse(year: int) -> set[date]:
    last_monday_may = max(d for n in (4, 5) if (d := _nth(year, 5, 0, n)).month == 5)
    out = {_nth(year, 1, 0, 3), _nth(year, 2, 0, 3), easter(year) - timedelta(days=2), last_monday_may,
           _nth(year, 9, 0, 1), _nth(year, 11, 3, 4)}  # fmt: skip
    fixed = [date(year, 1, 1), date(year, 7, 4), date(year, 12, 25)] + ([date(year, 6, 19)] if year >= 2022 else [])
    for day in fixed:
        if day.weekday() == 6:
            out.add(day + timedelta(days=1))
        elif day.weekday() == 5:
            if (day.month, day.day) != (1, 1):  # New Year's Day on a Saturday is not moved
                out.add(day - timedelta(days=1))
        else:
            out.add(day)
    return out | {d for d in NYSE_SPECIAL if d.year == year}


def nyse_early_close(day: date) -> bool:
    """13:00 closes: the day after Thanksgiving, 24 December and 3 July when they are trading weekdays."""
    if day.weekday() > 4 or day in _nyse(day.year):
        return False
    return day == _nth(day.year, 11, 3, 4) + timedelta(days=1) or (day.month, day.day) in ((12, 24), (7, 3))


def _xetra(year: int) -> set[date]:
    e = easter(year)
    out = {date(year, 1, 1), e - timedelta(days=2), e + timedelta(days=1), date(year, 5, 1),
           date(year, 12, 24), date(year, 12, 25), date(year, 12, 26), date(year, 12, 31)}  # fmt: skip
    if year < 2023:  # closed in some earlier years and open in others: left out for all of them (never used as a normal day)
        out |= {e + timedelta(days=50), date(year, 10, 3)}
    return out


def home_market_open(home: HomeMarket, day: date) -> bool:
    """Is ``day`` (the home market's own date) a full normal day? A shortened day is not one."""
    if day.weekday() > 4:
        return False
    if home.holidays == "nyse":
        return day not in _nyse(day.year) and not nyse_early_close(day)
    if home.holidays == "xetra":
        return day not in _xetra(day.year)
    return (day.month, day.day) not in ((1, 1), (12, 25))

"""Strategy Factory SF-1: the declarative, versioned strategy format.

A strategy is data, never code: a closed set of indicators, comparisons, exits, risk limits and
execution rules. The canonical JSON of a specification hashes (SHA-256) to its **version id**;
the same content always gives the same id and any change gives a new one, so a registered
version can never change underneath a result.

Open points are explicit: every ``Convention`` names the fields it affects (``affects``), the
options and the value written in the specification (the *proposal*). While a convention is
``unresolved`` the version is not ready for a backtest (``blockers``); nothing fills such a
point silently. SF-1 registers versions only: no backtest, no PAPER, no order.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from maq_core.config.limits import HARD_LIMITS

FORMAT: Final = "techi-strategy/1"
PRICE_FIELDS = ("open", "high", "low", "close")
IDENT = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Indicator(_Model):
    """One value per closed bar ``t``, computed from closed bars only."""

    kind: Literal["ema", "sma", "rsi", "atr", "highest", "lowest"]
    period: Annotated[int, Field(ge=1, le=1000)]
    # a price field or the id of another indicator (e.g. the SMA of an ATR); unused by "atr"
    source: str = "close"
    # True: the window ends at t-1 (a breakout level that excludes the signal bar)
    exclude_current: bool = False


class Scaled(_Model):
    factor: float
    of: str


Operand = float | str | Scaled


class Condition(_Model):
    op: Literal["gt", "lt", "ge", "le", "between"]
    left: str
    right: Operand | None = None  # gt / lt / ge / le
    low: float | None = None  # between
    high: float | None = None
    bounds: Literal["inclusive", "exclusive"] | None = None  # between

    @model_validator(mode="after")
    def _shape(self) -> Condition:
        if self.op == "between":
            if (
                self.low is None
                or self.high is None
                or self.bounds is None
                or self.right is not None
            ):
                raise ValueError("between needs low, high and bounds (and no right)")
            if self.low >= self.high:
                raise ValueError("between needs low < high")
        elif self.right is None or self.low is not None or self.high is not None:
            raise ValueError(f"{self.op} needs right (and no low/high)")
        return self


class Entry(_Model):
    side: Literal["buy", "sell"]
    all: Annotated[list[Condition], Field(min_length=1, max_length=20)]


class Exits(_Model):
    atr: str  # the indicator the distances are measured in (at the signal bar)
    stop_loss_atr: Annotated[float, Field(gt=0, le=20)]
    take_profit_atr: Annotated[float, Field(gt=0, le=50)] | None = None
    max_bars: Annotated[int, Field(ge=1, le=10_000)] | None = None
    trailing: Literal["none"] = "none"


class Risk(_Model):
    risk_per_trade: Annotated[float, Field(gt=0)]
    max_positions: Annotated[int, Field(ge=1, le=10)]
    max_trades_per_day: Annotated[int, Field(ge=1, le=500)] | None = None
    max_daily_loss: Annotated[float, Field(gt=0)] | None = None
    cooldown_bars: Annotated[int, Field(ge=0, le=10_000)] = 0
    # what the daily loss counts, and what reaching it does (optional: absent in older versions)
    daily_loss_basis: Literal["realized", "realized_and_unrealized"] | None = None
    on_daily_loss: Literal["block_new_entries", "close_and_block"] | None = None

    @model_validator(mode="after")
    def _hard_limits(self) -> Risk:
        if self.risk_per_trade > HARD_LIMITS.max_per_trade_risk:
            raise ValueError(
                f"risk_per_trade above the hard limit {HARD_LIMITS.max_per_trade_risk}"
            )
        if (
            self.max_daily_loss is not None
            and self.max_daily_loss > HARD_LIMITS.max_daily_loss_limit
        ):
            raise ValueError(
                f"max_daily_loss above the hard limit {HARD_LIMITS.max_daily_loss_limit}"
            )
        return self


class SidePrices(_Model):
    entry: Literal["ask", "bid"]
    exit: Literal["ask", "bid"]


class VetoExecution(_Model):
    """The variant with the AI veto: entry at the first executable quote after the answer."""

    deadline_seconds: Annotated[int, Field(ge=1, le=600)]  # counted from the close of bar t
    entry: Literal["first_executable_after_response"] = "first_executable_after_response"
    on_late: Literal["skip"] = "skip"


class Execution(_Model):
    closed_bars_only: Literal[True] = True
    entry: Literal["next_executable_price"] = "next_executable_price"
    buy: SidePrices = SidePrices(entry="ask", exit="bid")
    sell: SidePrices = SidePrices(entry="bid", exit="ask")
    intrabar_conflict: Literal["sl_first"] = "sl_first"
    # a level crossed by a gap fills at the first executable price after it, never at the level
    gap_fill: Literal["first_executable_price"] | None = None
    veto: VetoExecution | None = None

    @model_validator(mode="after")
    def _sides(self) -> Execution:
        if (self.buy.entry, self.buy.exit, self.sell.entry, self.sell.exit) != (
            "ask",
            "bid",
            "bid",
            "ask",
        ):
            raise ValueError("BUY enters at the ask and exits at the bid; SELL the reverse")
        return self


class SpreadStatistics(_Model):
    """Point in time, never from the future: in a backtest the hourly statistics at a decision use
    only the bars of the ``trailing_days`` before it; live (PAPER) uses the latest stored
    representative profile, which is also measured before the decision."""

    history: Literal["trailing_bar_spreads"] = "trailing_bar_spreads"
    trailing_days: Annotated[int, Field(ge=5, le=365)]
    live: Literal["latest_representative_profile"] = "latest_representative_profile"


class SpreadScenario(_Model):
    """One execution-spread scenario (SF-2C): the profile bucket's median or p95, or a flat value.
    Inside the rollover windows every scenario pays at least the window's p95."""

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.]{0,31}$")]
    rule: Literal["bucket_p50", "bucket_p95", "flat"]
    value: Annotated[float, Field(gt=0, le=50)] | None = None  # flat only, price units

    @model_validator(mode="after")
    def _value(self) -> SpreadScenario:
        if (self.rule == "flat") != (self.value is not None):
            raise ValueError(
                f"scenario {self.name}: a flat scenario needs a value, the others none"
            )
        return self


class SpreadCalibration(_Model):
    """Where the execution-spread profile comes from and what it must cover (SF-2C, C-16)."""

    source: Literal["mt5_tick_export", "live_quote_log"]
    min_trading_days: Annotated[int, Field(ge=5, le=60)]
    min_minutes_per_hour: Annotated[int, Field(ge=30, le=60)]
    statistic_base: Literal["time_weighted_p50"] = "time_weighted_p50"
    statistic_stress: Literal["time_weighted_p95"] = "time_weighted_p95"
    # the evidence must say the quotes are the account type's executable prices
    representativeness: Literal["operator_confirmed"] = "operator_confirmed"


class SessionWindows(_Model):
    """Minutes around the broker's daily break (server clock, measured in the profile)."""

    pre_break_minutes: Annotated[int, Field(ge=1, le=180)]
    post_open_minutes: Annotated[int, Field(ge=1, le=180)]


class ExecutionSpread(_Model):
    """SF-2C: what a fill pays (ask = bid + this), from a recorded profile of ONE broker server and
    account type (never shared across brokers). A cost assumption, never a signal or filter input;
    results carry ``modeled_execution_spread``. The bar history's spread column is not used."""

    model: Literal["broker_account_profile"] = "broker_account_profile"
    account_type: Literal["standard", "raw"]
    calibration: SpreadCalibration
    session_windows: SessionWindows
    missing_bucket: Literal["max_neighbour_p95_flagged"] = "max_neighbour_p95_flagged"
    scenarios: Annotated[list[SpreadScenario], Field(min_length=1, max_length=8)]
    # the scenarios the performance gates are judged on (an operator decision, see conventions)
    gate_scenarios: Annotated[list[str], Field(min_length=1, max_length=8)] | None = None
    label: Literal["modeled_execution_spread"] = "modeled_execution_spread"

    @model_validator(mode="after")
    def _names(self) -> ExecutionSpread:
        names = [x.name for x in self.scenarios]
        if len(set(names)) != len(names):
            raise ValueError("scenario names must be unique")
        unknown = sorted(set(self.gate_scenarios or []) - set(names))
        if unknown:
            raise ValueError(f"gate scenarios not among the scenarios: {unknown}")
        return self


class Costs(_Model):
    """Every cost the model must include; the values come from SF-2 cost sources."""

    spread: Literal["required"] = "required"
    commission: Literal["required"] = "required"
    slippage: Literal["required"] = "required"
    swap: Literal["required"] = "required"
    # "at_time": the spread at the moment of the fill (a recorded quote when one exists)
    spread_model: Literal["at_time"] | None = None
    # in a bar history: the bar's own recorded spread only (no later information); the results
    # carry the label ``modeled_spread`` (an approximation, not a measured cost)
    # SF-2C: "bar_min_spread_observed": the MT5 bar column is the MINIMUM spread inside the bar
    # (measured); it may feed point-in-time filters only, never the execution cost
    history_spread: Literal["bar_spread_point_in_time", "bar_min_spread_observed"] | None = None
    history_label: Literal["modeled_spread", "observed_min_bar_spread"] | None = None
    spread_stress: Literal["hour_p95"] | None = None
    # where hourly medians / p95 come from (spread stress, rollover hours, spread gate)
    spread_statistics: SpreadStatistics | None = None
    # adverse slippage per fill in price units; 0 is a technical baseline only
    slippage_scenarios: (
        Annotated[list[Annotated[float, Field(ge=0, le=50)]], Field(min_length=1, max_length=6)]
        | None
    ) = None
    performance_scenarios_exclude_zero_slippage: bool | None = None
    commission_source: Literal["broker_verified"] | None = None
    swap_source: Literal["broker_verified"] | None = None
    # SF-2C: the fill spread model, swap timing and the margin check
    execution_spread: ExecutionSpread | None = None
    swap_timing: Literal["server_midnight_by_timezone_rule"] | None = None
    swap_label: Literal["current_rate_applied_retroactively"] | None = None
    margin_check: Literal["conservative_hmr_leverage"] | None = None


class RolloverFilter(_Model):
    """No new entry in the hours whose median spread exceeds ``multiple`` x the overall median,
    both taken from ``costs.spread_statistics`` (point in time)."""

    rule: Literal["median_spread_above_multiple"]
    multiple: Annotated[float, Field(gt=1, le=20)]
    source: Literal["spread_statistics"] = "spread_statistics"


class SessionRolloverFilter(_Model):
    """SF-2C: no new entry from ``before_break_minutes`` before the broker's daily break until
    ``after_open_minutes`` after the reopen (server clock; the session comes from the broker, not
    from spread data, so it never reads the future). Replaces the hourly-median rule, which
    cannot see a 20-minute rollover inside an hour."""

    rule: Literal["server_session_window"]
    before_break_minutes: Annotated[int, Field(ge=1, le=180)]
    after_open_minutes: Annotated[int, Field(ge=1, le=180)]
    source: Literal["broker_session"] = "broker_session"


class Filters(_Model):
    rollover: (
        Annotated[RolloverFilter | SessionRolloverFilter, Field(discriminator="rule")] | None
    ) = None
    weekend_close_buffer_minutes: Annotated[int, Field(ge=1, le=600)] | None = None
    spread_gate: Literal["above_hour_p95"] | None = None  # no entry when the spread is above it


class Convention(_Model):
    id: Annotated[str, Field(pattern=r"^C-\d{2}$")]
    topic: Annotated[str, Field(min_length=3, max_length=120)]
    question: Annotated[str, Field(min_length=3, max_length=600)]
    options: Annotated[list[Annotated[str, Field(max_length=300)]], Field(max_length=6)] = []
    proposal: Annotated[str, Field(max_length=600)] | None = None
    affects: Annotated[list[str], Field(max_length=12)] = []
    status: Literal["unresolved", "resolved"] = "unresolved"
    decision: Annotated[str, Field(max_length=900)] | None = None
    # evidence SF-2 must record before a backtest (a resolved decision can still need it)
    requires: Annotated[list[Annotated[str, Field(max_length=300)]], Field(max_length=6)] | None = (
        None
    )

    @model_validator(mode="after")
    def _decided(self) -> Convention:
        if self.status == "resolved" and not self.decision:
            raise ValueError(f"{self.id}: a resolved convention needs its decision")
        return self


class StrategySpec(_Model):
    format: Literal["techi-strategy/1"] = "techi-strategy/1"
    strategy_id: Annotated[str, Field(pattern=r"^SF-[A-Z0-9]+(-[A-Z0-9]+)*$", max_length=48)]
    version: Annotated[str, Field(pattern=r"^\d+\.\d+(\.\d+)?$")]
    status: Literal["RESEARCH", "CANDIDATE", "APPROVED_PAPER", "RETIRED", "REJECTED"]
    engine: Literal["agent_quant_mt5", "gold_bot", "binance_spot"]
    instrument: Annotated[str, Field(pattern=r"^[A-Z0-9._]{3,16}$")]
    timeframe: Literal["M1", "M5", "M15", "M30", "H1", "H4", "D1"]
    type: Annotated[str, Field(max_length=64)]
    description: Annotated[str, Field(max_length=2000)] = ""
    indicators: Annotated[dict[str, Indicator], Field(min_length=1, max_length=30)]
    entries: Annotated[list[Entry], Field(min_length=1, max_length=2)]
    exits: Exits
    risk: Risk
    execution: Execution = Execution()
    costs: Costs = Costs()
    filters: Filters | None = None
    optimisation: Literal["none"] = "none"
    conventions: Annotated[list[Convention], Field(max_length=40)] = []

    @field_validator("indicators")
    @classmethod
    def _ids(cls, value: dict[str, Indicator]) -> dict[str, Indicator]:
        bad = [k for k in value if not IDENT.match(k) or k in PRICE_FIELDS]
        if bad:
            raise ValueError(f"indicator ids must be lower_snake_case and not a price field: {bad}")
        return value

    @model_validator(mode="after")
    def _references(self) -> StrategySpec:
        names = set(self.indicators) | set(PRICE_FIELDS)
        for name, ind in self.indicators.items():
            if ind.kind != "atr" and ind.source not in names:
                raise ValueError(f"indicator {name}: unknown source {ind.source!r}")
            if ind.source == name:
                raise ValueError(f"indicator {name} reads itself")
        self._no_cycles()
        refs: list[str] = [self.exits.atr]
        for entry in self.entries:
            for cond in entry.all:
                refs.append(cond.left)
                if isinstance(cond.right, str):
                    refs.append(cond.right)
                elif isinstance(cond.right, Scaled):
                    refs.append(cond.right.of)
        unknown = sorted({r for r in refs if r not in names})
        if unknown:
            raise ValueError(f"unknown references: {unknown}")
        atr = self.indicators.get(self.exits.atr)
        if atr is None or atr.kind != "atr":
            raise ValueError("exits.atr must name an atr indicator")
        sides = [e.side for e in self.entries]
        if len(set(sides)) != len(sides):
            raise ValueError("one entry per side")
        if self.engine == "binance_spot" and "sell" in sides:
            raise ValueError("binance_spot is long only")
        needs_stats = self.costs.spread_stress is not None or (
            self.filters is not None
            and (
                isinstance(self.filters.rollover, RolloverFilter)
                or self.filters.spread_gate is not None
            )
        )
        if needs_stats and self.costs.spread_statistics is None:
            raise ValueError(
                "spread stress, the rollover filter and the spread gate need costs.spread_statistics"
            )
        labels = {"bar_spread_point_in_time": "modeled_spread",
                  "bar_min_spread_observed": "observed_min_bar_spread"}  # fmt: skip
        if (
            self.costs.history_spread is not None
            and self.costs.history_label != labels[self.costs.history_spread]
        ):
            raise ValueError(
                f"history_spread {self.costs.history_spread} must be labelled "
                f"{labels[self.costs.history_spread]}"
            )
        if (
            self.costs.history_spread == "bar_min_spread_observed"
            and self.costs.execution_spread is None
        ):
            raise ValueError(
                "an observed bar-minimum history needs costs.execution_spread for fills"
            )
        if (
            self.filters is not None
            and isinstance(self.filters.rollover, SessionRolloverFilter)
            and self.costs.execution_spread is None
        ):
            raise ValueError(
                "the server session window needs the broker profile (costs.execution_spread)"
            )
        ids = [c.id for c in self.conventions]
        if len(set(ids)) != len(ids):
            raise ValueError("convention ids must be unique")
        return self

    def _no_cycles(self) -> None:
        for start in self.indicators:
            seen, node = {start}, self.indicators[start].source
            while node in self.indicators and self.indicators[node].kind != "atr":
                if node in seen:
                    raise ValueError(f"indicator sources form a cycle at {start}")
                seen.add(node)
                node = self.indicators[node].source

    # ------------------------------------------------------------------ identity and readiness
    def canonical(self) -> str:
        """Sorted-key JSON without absent (None) fields, so an optional field added to the format
        later does not change the id of a version that does not use it."""
        return json.dumps(self.model_dump(mode="json", exclude_none=True), sort_keys=True,
                          separators=(",", ":"), ensure_ascii=False)  # fmt: skip

    def version_id(self) -> str:
        return hashlib.sha256(self.canonical().encode("utf-8")).hexdigest()

    def blockers(self) -> list[str]:
        """Why this version may not be backtested yet (empty = ready)."""
        out = [
            f"{c.id} unresolved: {c.topic}" for c in self.conventions if c.status == "unresolved"
        ]
        out += [f"{c.id} needs evidence: {r}" for c in self.conventions for r in (c.requires or [])]
        if self.status in ("RETIRED", "REJECTED"):
            out.append(f"status {self.status}")
        return out


def load(data: dict[str, Any]) -> StrategySpec:
    return StrategySpec.model_validate(data)

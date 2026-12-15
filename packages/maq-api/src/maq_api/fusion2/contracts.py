"""Separate, versioned decision contracts: entry intelligence and position intelligence.

* Entry (no position): BUY / SELL / WATCH / HOLD. Only BUY and SELL can become a plan.
* Position (an identified open position): KEEP / CLOSE / PROTECT / INVALIDATE.

The two never translate into each other: a legacy HOLD vote is not KEEP, a legacy opposite vote is not CLOSE,
and CLOSE never authorises a position in the other direction (``REVERSE`` does not exist here: a new entry needs
its own plan and risk decision). Free text (reason, invalidation) is evidence for the reader, never a command.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ENTRY_PLAN: Final = "techi-entry-plan/1"
POSITION_CONTEXT: Final = "techi-position-context/1"
POSITION_INTELLIGENCE: Final = "techi-position-intelligence/1"
INSTRUMENT: Final = "XAUUSD"
MAX_RECOMMENDATION_VALIDITY: Final = timedelta(minutes=60)

EntryDecision = Literal["BUY", "SELL", "WATCH", "HOLD"]
ManagementAction = Literal["KEEP", "CLOSE", "PROTECT", "INVALIDATE"]
MANAGEMENT_ACTIONS: Final[tuple[str, ...]] = ("KEEP", "CLOSE", "PROTECT", "INVALIDATE")


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("a timestamp needs a time zone")
    return value.astimezone(UTC)


class Protection(Closed):
    """A proposed stop change. Only the deterministic manager decides whether and where the stop moves."""

    kind: Literal["breakeven", "trail", "stop"]
    distance: float | None = Field(default=None, gt=0, allow_inf_nan=False)  # trail: price distance
    price: float | None = Field(default=None, gt=0, allow_inf_nan=False)  # stop: the tighter level

    @model_validator(mode="after")
    def _shape(self) -> Protection:
        if (self.kind == "trail") != (self.distance is not None) or (self.kind == "stop") != (
            self.price is not None
        ):
            raise ValueError("a trail needs a distance, a stop needs a price, breakeven takes neither")
        return self


class ManagementRecommendation(Closed):
    """One agent's recommendation for one position at one state version."""

    contract: Literal["techi-position-intelligence/1"]
    agent: str = Field(min_length=1, max_length=64)
    position_id: str = Field(min_length=1, max_length=64)
    expected_state_version: int = Field(ge=1)
    action: ManagementAction
    decided_at: datetime
    valid_until: datetime
    reason: str = Field(min_length=1, max_length=2000)
    invalidation: tuple[str, ...] = Field(default=(), max_length=10)
    # the model's own number: not a probability, never calibrated here
    model_score: float = Field(ge=0, le=1, allow_inf_nan=False)
    protection: Protection | None = None

    @field_validator("decided_at", "valid_until")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def _consistent(self) -> ManagementRecommendation:
        if not timedelta(0) < self.valid_until - self.decided_at <= MAX_RECOMMENDATION_VALIDITY:
            raise ValueError("the validity must be positive and at most 60 minutes")
        if (self.action == "PROTECT") != (self.protection is not None):
            raise ValueError("PROTECT, and only PROTECT, carries a protection proposal")
        return self


class EntryPlan(Closed):
    """A complete conditional entry. WATCH and HOLD have no plan (``plan_from_decision`` returns the reason)."""

    contract: Literal["techi-entry-plan/1"] = "techi-entry-plan/1"
    analysis_id: str
    run_id: str
    fusion_decision_id: str | None = None
    instrument: Literal["XAUUSD"]
    profile: Literal["SCALPING", "INTRADAY", "SWING"]
    side: Literal["BUY", "SELL"]
    entry_type: Literal["MARKET", "LIMIT"]
    entry_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    valid_from: datetime
    valid_until: datetime
    stop_loss_pips: float = Field(gt=0, allow_inf_nan=False)
    take_profit_pips: float = Field(gt=0, allow_inf_nan=False)
    position_ttl_minutes: int = Field(ge=1, le=1440)
    max_risk_fraction: float = Field(gt=0, le=0.01, allow_inf_nan=False)
    max_spread: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    invalidation_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    atr_at_decision: float = Field(gt=0, allow_inf_nan=False)
    commission_per_lot: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    min_reward_risk: float = Field(default=1.0, ge=1.0, allow_inf_nan=False)
    invalidation_notes: tuple[str, ...] = ()
    config_identity: dict[str, Any] = Field(default_factory=dict)

    @field_validator("valid_from", "valid_until")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        return utc(value)

    @model_validator(mode="after")
    def _consistent(self) -> EntryPlan:
        if self.valid_until <= self.valid_from:
            raise ValueError("the plan expires before it starts")
        if (self.entry_type == "LIMIT") != (self.entry_price is not None):
            raise ValueError("a LIMIT plan needs an entry price and a MARKET plan has none")
        if self.invalidation_price is not None and self.entry_price is not None:
            beyond = self.entry_price - self.invalidation_price
            if (beyond if self.side == "BUY" else -beyond) <= 0:
                raise ValueError("the invalidation price is on the wrong side of the entry")
        return self


def finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)

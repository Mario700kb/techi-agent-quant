"""The experimental configuration: the operator's own values.

Defaults (operator decision 2026-12-19, AQ #31): USD 10,000 virtual, 0.25 % risk per position, at most 5 positions, 1.25 %
aggregate stop risk, 3 % daily equity drawdown, at most 15 minutes, reward/risk of at least 1 after costs. Until protocol 4
those were also the hard limits (``APPROVED_BOUNDS``, part of each of these frozen protocols). Operator decision 2026-12-23
(OD-49): from protocol 5 on the operator chooses the risk values freely. What stays bounded is what keeps a result honest or
what the ledger can store: the cost floors, the age of a quote, reward/risk of at least 1 and the 5 slots.
A configuration is identified by its sha256; a running experiment never changes its configuration.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy.orm import Session

from maq_api.services import config_versions as cv

INSTRUMENT: Final = "XAUUSD"
INITIAL_BALANCE: Final = 10_000.0
MAX_SLOTS: Final = 5  # also a CHECK and a partial unique index in the database
KIND: Final = "scalping_config"
KEY: Final = "paper"


class ScalpingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    risk_per_position: float = Field(default=0.0025, gt=0, le=1.0)
    max_positions: int = Field(default=5, ge=1, le=MAX_SLOTS)
    max_aggregate_risk: float = Field(default=0.0125, gt=0, le=1.0)
    daily_drawdown_limit: float = Field(default=0.03, gt=0, le=1.0)
    max_holding_seconds: int = Field(default=900, ge=30, le=43_200)
    min_reward_risk: float = Field(default=1.0, ge=1.0, le=5.0)
    # anti-churn: a safety limit, not a daily trade quota
    entry_cooldown_seconds: int = Field(default=30, ge=1, le=86_400)
    max_entries_per_minute: int = Field(default=2, ge=1, le=60)
    strategy_loss_cooldown_seconds: int = Field(default=300, ge=1, le=86_400)
    entry_spacing_atr: float = Field(default=0.5, ge=0.01, le=50.0)
    # market data
    max_quote_age_seconds: float = Field(default=5.0, ge=1.0, le=5.0)
    max_spread: float = Field(default=0.40, gt=0, le=10.0)
    intent_validity_seconds: int = Field(default=10, ge=4, le=15)
    # modelled costs: assumptions, never below the recorded ones (SQ-XAU-SCALP-01)
    commission_per_lot: float = Field(default=7.0, ge=7.0, le=50.0)
    slippage_per_side: float = Field(default=0.10, ge=0.10, le=2.0)
    # entries only inside these UTC hours; both ends leave the daily break and the weekend out
    session_start_hour: int = Field(default=7, ge=1, le=19)
    session_end_hour: int = Field(default=20, ge=2, le=20)

    @model_validator(mode="after")
    def _consistent(self) -> ScalpingConfig:
        if self.session_end_hour <= self.session_start_hour:
            raise ValueError("the session ends before it starts")
        if self.max_aggregate_risk < self.risk_per_position:
            raise ValueError("the aggregate risk cap is below the risk of one position")
        return self


def content(config: ScalpingConfig) -> dict[str, Any]:
    return config.model_dump(mode="json")


def sha256(config: ScalpingConfig) -> str:
    return cv.sha256(content(config))


def validated(value: Mapping[str, Any]) -> ScalpingConfig:
    """The configuration, or a ``VersionError`` that names the first wrong field."""
    try:
        return ScalpingConfig.model_validate(value)
    except ValidationError as error:
        first = error.errors()[0]
        field = ".".join(str(p) for p in first["loc"]) or None
        raise cv.VersionError(422, "invalid_scalping_config", f"{field or 'configuration'}: {first['msg']}",
                              field) from None  # fmt: skip


def _validate(value: dict[str, Any], _: Session) -> dict[str, Any]:
    return content(validated(value))


cv.register(cv.KindSpec(KIND, mode="single", validate=_validate, label="Scalping Experimental PAPER"))


def stored(db: Session) -> ScalpingConfig:
    """The saved configuration, else the approved defaults. An unreadable one raises: the caller fails closed."""
    value = cv.active_content(db, KIND, KEY)
    return ScalpingConfig() if value is None else ScalpingConfig.model_validate(value)


def for_protection(value: Any) -> ScalpingConfig:
    """Only for closing positions of an experiment whose configuration this release cannot use: its own costs, never lower than
    the approved ones. Nothing may be opened with it."""
    stored = value if isinstance(value, dict) else {}
    base = content(ScalpingConfig())
    for name in ("commission_per_lot", "slippage_per_side"):
        cost = stored.get(name)
        if isinstance(cost, int | float) and not isinstance(cost, bool) and math.isfinite(cost):
            base[name] = max(base[name], float(cost))
    return ScalpingConfig.model_construct(**base)


#: The hard limits of protocols 1 to 4. Part of their frozen text: never changed.
APPROVED_BOUNDS: Final[dict[str, dict[str, float]]] = {
    "risk_per_position": {"min": 0, "max": 0.0025, "default": 0.0025},
    "max_positions": {"min": 1, "max": 5, "default": 5},
    "max_aggregate_risk": {"min": 0, "max": 0.0125, "default": 0.0125},
    "daily_drawdown_limit": {"min": 0, "max": 0.03, "default": 0.03},
    "max_holding_seconds": {"min": 30, "max": 900, "default": 900},
    "min_reward_risk": {"min": 1.0, "max": 5.0, "default": 1.0},
    "entry_cooldown_seconds": {"min": 10, "max": 3600, "default": 30},
    "max_entries_per_minute": {"min": 1, "max": 3, "default": 2},
    "strategy_loss_cooldown_seconds": {"min": 60, "max": 3600, "default": 300},
    "entry_spacing_atr": {"min": 0.25, "max": 5.0, "default": 0.5},
    "max_quote_age_seconds": {"min": 1.0, "max": 5.0, "default": 5.0},
    "max_spread": {"min": 0, "max": 0.4, "default": 0.4},
    "intent_validity_seconds": {"min": 4, "max": 15, "default": 10},
    "commission_per_lot": {"min": 7.0, "max": 50.0, "default": 7.0},
    "slippage_per_side": {"min": 0.1, "max": 2.0, "default": 0.1},
    "session_start_hour": {"min": 1, "max": 19, "default": 7},
    "session_end_hour": {"min": 2, "max": 20, "default": 20},
}


def outside(config: ScalpingConfig, limits: Mapping[str, Mapping[str, float]]) -> list[str]:
    """The fields of ``config`` that a protocol with these hard limits does not allow."""
    values = content(config)
    return [k for k, b in limits.items() if not b["min"] <= values[k] <= b["max"]]


def bounds() -> dict[str, dict[str, float]]:
    """The hard bounds for the operator form, read from the model itself."""
    out: dict[str, dict[str, float]] = {}
    for name, info in ScalpingConfig.model_json_schema()["properties"].items():
        low = info.get("minimum", info.get("exclusiveMinimum"))
        out[name] = {"min": low, "max": info["maximum"], "default": info["default"]}
    return out


HISTORY: Final = 10


def history(db: Session, experiments: list[tuple[str, Any, str]]) -> list[dict[str, Any]]:
    """The newest ``HISTORY`` versions, newest first: who saved it and when, its status (``active`` = the configuration of
    the next activation), the fields it changed against the version before it and the experiments that ran with it: an
    experiment belongs to the version that was in force when it was activated (and carries that version's sha256), never
    to a later version with the same content (a rollback or a repeated save)."""
    from datetime import UTC

    from sqlalchemy import select

    from maq_api.db.models import ConfigVersion

    rows = list(db.scalars(select(ConfigVersion).where(ConfigVersion.kind == KIND, ConfigVersion.doc_key == KEY)
                           .order_by(ConfigVersion.version.desc()).limit(HISTORY + 1)))  # fmt: skip

    def aware(at: Any) -> Any:
        return at if at is None or at.tzinfo else at.replace(tzinfo=UTC)

    # a version is saved and activated in one transaction (``control.save_config``, rollback): its creation time is when it
    # came into force (``decided_at`` of a superseded version is the time it was superseded)
    def in_force(at: Any) -> ConfigVersion | None:  # the newest version in force before ``at``
        decided = [r for r in rows if r.created_at is not None and r.status in ("active", "superseded")
                   and aware(r.created_at) <= aware(at)]  # fmt: skip
        return max(decided, key=lambda r: r.version) if decided else None

    ran: dict[int, list[str]] = {}
    for eid, at, sha in experiments:
        found = in_force(at) if at is not None else None
        if found is not None and found.content_sha256 == sha:
            ran.setdefault(found.version, []).append(eid)
    out = []
    for n, row in enumerate(rows[:HISTORY]):
        before = rows[n + 1].content if n + 1 < len(rows) else content(ScalpingConfig())
        out.append({**cv.view(row, with_content=False),
                    "changes": [{"field": d["path"], "old": d["old"], "new": d["new"]} for d in cv.diff(before, row.content)],
                    "experiments": ran.get(row.version, [])})  # fmt: skip
    return out


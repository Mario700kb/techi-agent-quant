"""Synthetic building blocks for the scalping tests: no broker, no provider, no market data."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from maq_api import market_source
from maq_api.db.models import (
    BrokerAccount,
    ScalpAccount,
    ScalpExperiment,
    TerminalAccountBinding,
    TradingTerminal,
)
from maq_api.market_source import EA_SCALPING
from maq_api.scalping import ledger, protocol
from maq_api.scalping.config import ScalpingConfig, content, sha256
from maq_api.scalping.risk import Approved, Candidate, Limits, Market, decide

NOW = datetime(2031, 3, 5, 10, 0, tzinfo=UTC)  # a synthetic Wednesday inside the session
CONFIG = ScalpingConfig()
VALUE = 100.0  # money of a 1.0 price move for one lot
SPEC: dict[str, Any] = {"symbol": "XAUUSD", "digits": 2, "point": 0.01, "tick_size": 0.01, "tick_value": 1.0,
                        "contract_size": 100.0, "currency_base": "XAU", "currency_profit": "USD", "volume_min": 0.01,
                        "volume_max": 100.0, "volume_step": 0.01, "stops_level": 0}  # fmt: skip


def market(bid: float, at: datetime, spread: float = 0.2) -> Market:
    return Market(bid, bid + spread, at, at)


def candidate(name: str, side: Any = "BUY", strategy: str | None = None, stop: float = 2.0, target: float = 4.0,
              atr: float = 1.0, **facts: float) -> Candidate:  # fmt: skip
    return Candidate(signal_id=f"signal-{name}", strategy=strategy or f"s-{name}", side=side, stop_distance=stop,
                     target_distance=target, atr=atr, bar_time=NOW, facts=dict(facts))  # fmt: skip


SOURCE = {"terminal_id": EA_SCALPING, "broker_server": "Synthetic-Demo", "account_type": "raw_spread", "account_login_masked": "*****870"}


def activate(db: Session, config: ScalpingConfig = CONFIG, at: datetime = NOW,
             protocol_sha256: str = protocol.PROTOCOL_SHA256) -> ScalpAccount:  # fmt: skip
    """A running account without the operator route (the route has its own tests)."""
    row = ledger.account(db) or ledger.create_account(db, at)
    made = ScalpExperiment(protocol={}, protocol_sha256=protocol_sha256, config=content(config), config_sha256=sha256(config),
                           eligibility={"source": SOURCE}, data_use_reference="synthetic test data", activated_by=None, activated_at=at)  # fmt: skip
    db.add(made)
    db.flush()
    row.experiment_id = made.id
    ledger.set_status(db, row, "running", "synthetic", at, flatten=False)
    return row


def bind_terminal(db: Session, account_type: str | None = "raw_spread", server: str = "Synthetic-Demo") -> BrokerAccount:
    """The scalping terminal with its own bound account, as the operator's dashboard leaves them (synthetic)."""
    bound = market_source.bound_account(db, EA_SCALPING)
    if bound is not None:
        return bound
    if db.get(TradingTerminal, EA_SCALPING) is None:
        db.add(TradingTerminal(id=EA_SCALPING, role="ea_scalping", label="synthetic", environment="demo", installed=True, created_at=NOW))
    account = BrokerAccount(label="synthetic raw", server=server, login="99990870", account_kind="demo", account_type=account_type)
    db.add(account)
    db.flush()
    db.add(TerminalAccountBinding(terminal_id=EA_SCALPING, account_id=account.id, bound_at=NOW - timedelta(days=3650), reason="synthetic"))
    db.flush()
    return account


def attempt(db: Session, signal: Candidate, quote: Market, now: datetime, config: ScalpingConfig = CONFIG,
            limits: Limits | None = None) -> str:  # fmt: skip
    """One entry decision exactly as the engine takes it: lock, read, decide, reserve. Returns "reserved" or the code."""
    row = ledger.lock(db)
    assert row is not None
    active = ledger.active_positions(db)
    ledger.verify(db, row, active)
    if ledger.known_signal(db, signal.signal_id):
        return "duplicate_signal"
    state = ledger.portfolio(db, row, active, quote, config, now)
    assert state is not None
    state = ledger.ensure_day(db, state, now)
    result = decide(config, limits or Limits(), state, signal, quote, SPEC, VALUE, now)
    if not isinstance(result, Approved):
        return result.code
    ledger.reserve(db, row, active, signal, result, quote, 10.0, config, now)
    return "reserved"


def fill_all(db: Session, quote: Market, now: datetime, config: ScalpingConfig = CONFIG) -> None:
    ledger.lock(db)
    for p in ledger.active_positions(db):
        if p.status == "reserved":
            ledger.fill(db, p, quote, config, now)


def open_ladder(db: Session, count: int, start: float = 1000.0) -> tuple[float, datetime]:
    """``count`` independent BUY positions, each entered higher than the one before it."""
    now, price = NOW, start
    for n in range(count):
        assert attempt(db, candidate(f"{start:g}-{n}"), market(price, now), now) == "reserved"
        fill_all(db, market(price, now + timedelta(seconds=2)), now + timedelta(seconds=2))
        now, price = now + timedelta(seconds=40), price + 1.5
    return price, now

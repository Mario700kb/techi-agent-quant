"""Import EA telemetry and closed virtual trades from the gateway (v03.5.0; protocol §5).

Every ``MAQ_EA_IMPORT_SECONDS`` (default 10; 0 = off) the importer reads ``GET /ea/status`` and, for
each known portfolio, ``GET /ea/ledger/{portfolio}?after_seq=<last imported>``:

* **Idempotent.** A trade is stored once per ``(portfolio_id, trade_seq)`` (unique constraint; a
  repeat or an overlap is skipped); every line is re-validated with the protocol rules.
* **Live view in memory.** The latest status of every portfolio is kept in memory for the dashboard
  (GET handlers only read it); the database keeps a throttled history (``ea_status_snapshots``: a
  new row when the content changed and either the state, the manifest/command seq, the trade count
  or the open positions changed, or ``SNAPSHOT_EVERY`` passed).
* **Separate ledger.** Nothing here writes ``signal_paper`` (AI Fusion PAPER) or a ``factory_*`` table.
* Portfolios the database does not know are counted, never created.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from maq_api.db.models import EaPortfolio, EaStatusSnapshot, EaTrade
from maq_api.db.session import Database
from maq_api.ea.gateway import EaGateway
from maq_core import ea_protocol as protocol

log = logging.getLogger(__name__)
SNAPSHOT_EVERY: Final = timedelta(seconds=60)
MAX_PAGES: Final = 20


@dataclass
class ImportResult:
    ok: bool
    portfolios: int = 0
    unknown_portfolios: int = 0
    snapshots: int = 0
    trades: int = 0
    skipped_trades: int = 0
    invalid_trades: int = 0
    errors: list[str] = field(default_factory=list)


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _signature(status: dict[str, Any]) -> tuple[Any, ...]:
    ledger, manifest = _dict(status.get("ledger")), _dict(status.get("manifest"))
    command = _dict(status.get("last_command"))
    found = ledger.get("open_positions")
    positions: list[Any] = found if isinstance(found, list) else []
    return (status.get("state"), manifest.get("seq"), command.get("seq"), ledger.get("last_trade_seq"),
            len(positions), tuple(sorted(str(p.get("ticket")) for p in positions if isinstance(p, dict))))  # fmt: skip


class EaImporter:
    def __init__(self, database: Database, gateway: EaGateway) -> None:
        self.database = database
        self.gateway = gateway
        self.latest: dict[str, dict[str, Any]] = {}
        self.bridge: dict[str, Any] | None = None
        self.last_run_at: datetime | None = None
        self.last_ok_at: datetime | None = None
        self.last_error: str | None = None
        self._last_signature: dict[str, tuple[Any, ...]] = {}

    def view(self) -> dict[str, Any]:
        return {"configured": self.gateway.readable, "writable": self.gateway.writable,
                "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
                "last_ok_at": self.last_ok_at.isoformat() if self.last_ok_at else None,
                "last_error": self.last_error, "bridge": self.bridge}  # fmt: skip

    def run_once(self, now: datetime | None = None) -> ImportResult:
        now = now or datetime.now(UTC)
        self.last_run_at = now
        if not self.gateway.readable:
            self.last_error = "the gateway is not configured"
            return ImportResult(False, errors=[self.last_error])
        answer = self.gateway.status()
        if not answer.ok:
            self.last_error = f"GET /ea/status: {answer.status or 'unreachable'} {answer.body.get('error') or ''}".strip()
            return ImportResult(False, errors=[self.last_error])
        bridge = answer.body.get("bridge")
        self.bridge = bridge if isinstance(bridge, dict) else None
        entries = answer.body.get("portfolios")
        entries = entries if isinstance(entries, list) else []
        result = ImportResult(True)
        with self.database.session() as db:
            known = set(db.scalars(select(EaPortfolio.id)))
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(entry.get("portfolio_id"), str):
                    continue
                pid = entry["portfolio_id"]
                if pid not in known:
                    result.unknown_portfolios += 1
                    continue
                result.portfolios += 1
                status = entry.get("status")
                if isinstance(status, dict):
                    try:
                        protocol.validate_status(status, pid)
                    except protocol.ProtocolError as error:
                        status, entry = None, {**entry, "status_error": f"api:{error.code}"}
                self.latest[pid] = {"received_at": now.isoformat(), "status": status,
                                    "status_error": entry.get("status_error"), "manifest": entry.get("manifest"),
                                    "command": entry.get("command"),
                                    "file_modified_at": entry.get("file_modified_at")}  # fmt: skip
                if isinstance(status, dict) and self._store_snapshot(db, pid, status, now):
                    result.snapshots += 1
        for pid in sorted(known):
            self._import_ledger(pid, result)
        self.last_ok_at, self.last_error = (
            (now, None) if not result.errors else (self.last_ok_at, result.errors[0])
        )
        return result

    def _store_snapshot(self, db: Any, pid: str, status: dict[str, Any], now: datetime) -> bool:
        digest = hashlib.sha256(protocol.canonical_bytes(status)).hexdigest()
        last = db.scalars(select(EaStatusSnapshot).where(EaStatusSnapshot.portfolio_id == pid)
                          .order_by(EaStatusSnapshot.id.desc()).limit(1)).first()  # fmt: skip
        signature = _signature(status)
        if last is not None:
            if last.digest == digest:
                return False
            previous = self._last_signature.get(pid) or _signature(last.body or {})
            if previous == signature and now - last.received_at < SNAPSHOT_EVERY:
                return False
        heartbeat = protocol.parse_stamp(status["heartbeat_at"], "heartbeat_at")
        db.add(EaStatusSnapshot(portfolio_id=pid, received_at=now, heartbeat_at=heartbeat,
                                state=str(status.get("state"))[:24], digest=digest, body=status))  # fmt: skip
        self._last_signature[pid] = signature
        return True

    def _import_ledger(self, pid: str, result: ImportResult) -> None:
        with self.database.session() as db:
            after = int(
                db.scalar(select(func.max(EaTrade.trade_seq)).where(EaTrade.portfolio_id == pid))
                or 0
            )
        for _ in range(MAX_PAGES):
            answer = self.gateway.ledger(pid, after)
            if not answer.ok:
                result.errors.append(f"GET /ea/ledger/{pid}: {answer.status or 'unreachable'}")
                return
            trades = answer.body.get("trades")
            trades = trades if isinstance(trades, list) else []
            if not trades:
                return
            with self.database.session() as db:
                for raw in trades:
                    try:
                        trade = protocol.validate_ledger_line(raw)
                    except protocol.ProtocolError:
                        result.invalid_trades += 1
                        continue
                    seq = int(trade["trade_seq"])
                    after = max(after, seq)
                    if db.scalar(select(EaTrade.id).where(EaTrade.portfolio_id == pid,
                                                          EaTrade.trade_seq == seq)) is not None:  # fmt: skip
                        result.skipped_trades += 1
                        continue
                    try:
                        with db.begin_nested():
                            db.add(_trade_row(pid, trade))
                        result.trades += 1
                    except IntegrityError:  # a concurrent import stored it first
                        result.skipped_trades += 1
            if not answer.body.get("more"):
                return


def _trade_row(pid: str, t: dict[str, Any]) -> EaTrade:
    stamp = protocol.parse_stamp
    return EaTrade(portfolio_id=pid, trade_seq=int(t["trade_seq"]), ticket=t["ticket"], side=t["side"],
                   volume=float(t["volume"]), entry_price=float(t["entry_price"]),
                   entry_time=stamp(t["entry_time"]), exit_price=float(t["exit_price"]),
                   exit_time=stamp(t["exit_time"]), exit_reason=t["exit_reason"], gross=float(t["gross"]),
                   commission=float(t["commission"]), swap=float(t["swap"]),
                   slippage_cost=float(t["slippage_cost"]), net=float(t["net"]),
                   balance_after=float(t["balance_after"]), manifest_id=t["manifest_id"],
                   version_id=t["version_id"], bar_open_time=stamp(t["bar_open_time"]), raw=dict(t),
                   magic=t["magic"] if isinstance(t.get("magic"), int) and not isinstance(t.get("magic"), bool)
                   else None)  # fmt: skip  # 0021: only what the EA reports; terminal / account stay NULL

"""F10 (wave 4 fusion plan, P2-06 views first): ONE read model of every PAPER and DEMO result, ``techi-paper-demo-ledger/1``.

Rows are read from the existing tables on request (no migration, no copy, no write) and tagged with their ``mode`` and
``source`` table:

* ``exploratory_paper``: the latest ``config_versions`` version of each ``exploratory_paper`` enrollment (C3; its
  ``state`` is a full deterministic replay, so the latest version holds every virtual trade); closed trades and the open
  virtual position;
* ``ea_experimental_paper`` / ``ea_qualified_paper``: ``ea_trades`` (closed VIRTUAL trades of the EA ledger) by the kind
  of their ``ea_portfolios`` row;
* ``ai_signal_paper``: ``signal_paper_trades`` of the MT5 ledger (engine ``mt5``), open and closed;
* ``demo``: ``execution_deals`` with environment ``demo`` (multi-terminal, broker-executed deals).

Not included, and listed in ``excluded_sources`` with a coded label: the legacy ``paper_*`` mirror and the crypto PAPER
ledgers (decision D8 pending), EA trades of ``demo`` portfolios (broker-executed results come from ``execution_deals``
only, so nothing is counted twice) and ``lab`` deals.

Rules: a value that is not recorded is ``null``, never estimated or derived from another source. Totals are computed
PER MODE only, over every row that matches the filters (not only the page); simulated PAPER and broker-executed DEMO
amounts are never added together in any field. Logins are never read; ``account_id`` is not exposed. Bounded: at most
``MAX_LIMIT`` rows per page, keyset pagination over (time, source, id), newest first.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Final

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Session

from maq_api import messages
from maq_api.db.models import EaPortfolio, EaTrade, ExecutionDeal, SignalPaperTrade
from maq_api.research import exploratory_paper as xp
from maq_api.services import config_versions as cv

FORMAT: Final = "techi-paper-demo-ledger/1"
MODES: Final = (
    "exploratory_paper",
    "ea_experimental_paper",
    "ea_qualified_paper",
    "ai_signal_paper",
    "demo",
)
SIMULATED: Final = "simulated"
BROKER: Final = "broker"
BASIS: Final = {"exploratory_paper": SIMULATED, "ea_experimental_paper": SIMULATED, "ea_qualified_paper": SIMULATED,
                "ai_signal_paper": SIMULATED, "demo": BROKER}  # fmt: skip
EA_MODE: Final = {
    "experimental_paper": "ea_experimental_paper",
    "qualified_paper": "ea_qualified_paper",
}
SRC_XP: Final = "config_versions:exploratory_paper"
SRC_EA: Final = "ea_trades"
SRC_AI: Final = "signal_paper_trades"
SRC_DEMO: Final = "execution_deals"
SOURCES: Final = (SRC_XP, SRC_EA, SRC_AI, SRC_DEMO)
NUMERIC_SOURCES: Final = (
    SRC_EA,
    SRC_DEMO,
)  # integer primary keys: compared as numbers, never as strings
AI_ENGINE: Final = "mt5"
CRYPTO_ENGINES: Final = ("binance_spot", "binance_rule", "binance_veto")
DEFAULT_LIMIT: Final = 50
MAX_LIMIT: Final = 200


class CursorError(ValueError):
    pass


@dataclass(frozen=True)
class Filters:
    mode: str | None = None
    strategy_version: str | None = None
    terminal: str | None = None

    def wants(self, mode: str) -> bool:
        return self.mode is None or self.mode == mode


@dataclass(frozen=True)
class Cursor:
    """The (time, source, id) key of the last row of the previous page; the next page holds the keys below it."""

    at: datetime
    source: str
    id: str

    def encode(self) -> str:
        raw = json.dumps(
            [self.at.isoformat(), self.source, self.id], separators=(",", ":")
        ).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    @classmethod
    def decode(cls, text: str) -> Cursor:
        try:
            raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            at, source, id_ = json.loads(raw)
            parsed = datetime.fromisoformat(at)
        except (binascii.Error, ValueError, TypeError, UnicodeDecodeError) as error:
            raise CursorError("cursor is not readable") from error
        if (
            source not in SOURCES
            or not isinstance(id_, str)
            or parsed.tzinfo is None
            or len(id_) > 128
        ):
            raise CursorError("cursor is not readable")
        if source in NUMERIC_SOURCES and not (id_.isascii() and id_.isdigit()):
            raise CursorError("cursor is not readable")
        return cls(parsed, source, id_)

    def key(self) -> tuple[datetime, str, tuple[int, str]]:
        return self.at, self.source, _ident(self.source, self.id)


def _ident(source: str, id_: str) -> tuple[int, str]:
    """The id part of the ONE (time, source, id) ordering used by the SQL keyset and the in-memory merge: numeric
    sources compare by integer value ("9" < "10"), the others by code point (string ids)."""
    return (int(id_), "") if source in NUMERIC_SOURCES else (0, id_)


def _num(value: Any) -> float | None:
    if value is None:
        return None
    return round(float(value), 2) if isinstance(value, Decimal) else float(value)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _side(value: Any) -> str | None:
    return str(value).upper() if value not in (None, "") else None


def _row(*, source: str, id_: str, mode: str, at: datetime, strategy_version: str | None, terminal: str | None,
         portfolio: str | None, symbol: str | None, side: Any, volume: Any, opened_at: datetime | None,
         closed_at: datetime | None, status: str, net: Any, gross: Any, currency: str | None,
         deal_entry: str | None = None) -> dict[str, Any]:  # fmt: skip
    return {"id": f"{source}/{id_}", "source": source, "mode": mode, "basis": BASIS[mode],
            "strategy_version": strategy_version, "terminal": terminal, "portfolio": portfolio, "symbol": symbol,
            "side": _side(side), "volume": _num(volume), "opened_at": _iso(opened_at), "closed_at": _iso(closed_at),
            "status": status, "deal_entry": deal_entry, "net": _num(net), "gross": _num(gross),
            "currency": currency, "_key": (at, source, _ident(source, id_)), "_id": id_}  # fmt: skip


def _keyset(
    ts: Any, id_col: Any, source: str, cursor: Cursor | None, numeric: bool
) -> ColumnElement[bool] | None:
    """Rows of ``source`` strictly below the cursor in the (time, source, id) descending order."""
    if cursor is None:
        return None
    if source < cursor.source:
        return ts <= cursor.at  # type: ignore[no-any-return]
    if source > cursor.source:
        return ts < cursor.at  # type: ignore[no-any-return]
    ident: Any = int(cursor.id) if numeric else cursor.id
    return or_(ts < cursor.at, and_(ts == cursor.at, id_col < ident))


def _below(key: tuple[datetime, str, tuple[int, str]], cursor: Cursor | None) -> bool:
    """The same order as ``_keyset``: strictly below the cursor in (time, source, id)."""
    return cursor is None or key < cursor.key()


# --------------------------------------------------------------------------- exploratory PAPER (config_versions)
def _xp_rows(session: Session, f: Filters) -> list[dict[str, Any]]:
    if not f.wants("exploratory_paper") or f.terminal is not None:
        return []  # an exploratory replay runs on no terminal
    out: list[dict[str, Any]] = []
    for version in cv.latest_rows(session, xp.KIND):
        content = version.content if isinstance(version.content, dict) else {}
        strategy = content.get("strategy_version")
        if f.strategy_version is not None and strategy != f.strategy_version:
            continue
        raw_state = content.get("state")
        state: dict[str, Any] = raw_state if isinstance(raw_state, dict) else {}
        trades = [t for t in state.get("closed_trades") or [] if isinstance(t, dict)]
        common: dict[str, Any] = {"source": SRC_XP, "mode": "exploratory_paper", "strategy_version": strategy, "terminal": None,
                  "portfolio": version.doc_key, "symbol": content.get("symbol"), "currency": None}  # fmt: skip
        for n, t in enumerate(trades):
            opened, closed = _parse(t.get("entry_time")), _parse(t.get("exit_time"))
            at = closed or opened
            if at is None:
                continue
            out.append(_row(**common, id_=f"{version.doc_key}:{n:06d}", at=at, side=t.get("side"),
                            volume=t.get("volume"), opened_at=opened, closed_at=closed, status="closed",
                            net=t.get("net"), gross=None))  # fmt: skip
        position = state.get("open_position")
        if (
            isinstance(position, dict)
            and (opened := _parse(position.get("entry_time"))) is not None
        ):
            out.append(_row(**common, id_=f"{version.doc_key}:open", at=opened, side=position.get("side"),
                            volume=position.get("volume"), opened_at=opened, closed_at=None, status="open",
                            net=None, gross=None))  # fmt: skip
    return out


def _parse(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else None
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


# --------------------------------------------------------------------------- EA PAPER (ea_trades)
def _ea_modes(f: Filters) -> list[str]:
    return [kind for kind, mode in EA_MODE.items() if f.wants(mode)]


def _ea_where(f: Filters) -> list[ColumnElement[bool]]:
    where: list[ColumnElement[bool]] = [EaPortfolio.kind.in_(_ea_modes(f))]
    if f.strategy_version is not None:
        where.append(EaTrade.version_id == f.strategy_version)
    if f.terminal is not None:
        where.append(EaTrade.terminal_id == f.terminal)
    return where


def _ea_rows(
    session: Session, f: Filters, cursor: Cursor | None, limit: int
) -> list[dict[str, Any]]:
    if not _ea_modes(f):
        return []
    where = _ea_where(f)
    if (cond := _keyset(EaTrade.exit_time, EaTrade.id, SRC_EA, cursor, numeric=True)) is not None:
        where.append(cond)
    stmt = (select(EaTrade, EaPortfolio.kind, EaPortfolio.currency)
            .join(EaPortfolio, EaPortfolio.id == EaTrade.portfolio_id).where(*where)
            .order_by(EaTrade.exit_time.desc(), EaTrade.id.desc()).limit(limit))  # fmt: skip
    return [_row(source=SRC_EA, id_=str(t.id), mode=EA_MODE[kind], at=t.exit_time, strategy_version=t.version_id,
                 terminal=t.terminal_id, portfolio=t.portfolio_id, symbol=(t.raw or {}).get("symbol"), side=t.side,
                 volume=t.volume, opened_at=t.entry_time, closed_at=t.exit_time, status="closed", net=t.net,
                 gross=t.gross, currency=currency)
            for t, kind, currency in session.execute(stmt)]  # fmt: skip


# --------------------------------------------------------------------------- AI-signal PAPER (signal_paper_trades)
AI_TS = func.coalesce(SignalPaperTrade.closed_at, SignalPaperTrade.opened_at)


def _ai_where(f: Filters) -> list[ColumnElement[bool]] | None:
    if not f.wants("ai_signal_paper") or f.terminal is not None:
        return None  # the AI-signal PAPER ledger runs on no terminal
    where: list[ColumnElement[bool]] = [SignalPaperTrade.engine == AI_ENGINE]
    if f.strategy_version is not None:
        where.append(SignalPaperTrade.strategy_version_id == f.strategy_version)
    return where


def _ai_id(session: Session) -> Any:
    """The string id compared by code point, as the in-memory merge compares it: PostgreSQL would otherwise use the
    database collation (locale order); SQLite's default BINARY collation already is code-point order for UTF-8."""
    if session.get_bind().dialect.name == "postgresql":
        return SignalPaperTrade.id.collate("C")
    return SignalPaperTrade.id


def _ai_rows(
    session: Session, f: Filters, cursor: Cursor | None, limit: int
) -> list[dict[str, Any]]:
    where = _ai_where(f)
    if where is None:
        return []
    ident = _ai_id(session)
    if (cond := _keyset(AI_TS, ident, SRC_AI, cursor, numeric=False)) is not None:
        where.append(cond)
    stmt = select(SignalPaperTrade).where(*where).order_by(AI_TS.desc(), ident.desc()).limit(limit)
    out = []
    for t in session.scalars(stmt):
        closed = t.status == "closed"
        unknown = bool(
            (t.details or {}).get("profit_unknown")
        )  # stored as 0.0 with "no tick value": not recorded
        out.append(_row(source=SRC_AI, id_=t.id, mode="ai_signal_paper", at=t.closed_at or t.opened_at,
                        strategy_version=t.strategy_version_id, terminal=None, portfolio=None, symbol=t.instrument,
                        side=t.side, volume=t.volume, opened_at=t.opened_at, closed_at=t.closed_at,
                        status="closed" if closed else "open", net=t.profit if closed and not unknown else None,
                        gross=None, currency=None))  # fmt: skip
    return out


# --------------------------------------------------------------------------- DEMO (execution_deals)
def _demo_where(f: Filters) -> list[ColumnElement[bool]] | None:
    if not f.wants("demo"):
        return None
    where: list[ColumnElement[bool]] = [ExecutionDeal.environment == "demo"]
    if f.strategy_version is not None:
        where.append(ExecutionDeal.strategy_version_id == f.strategy_version)
    if f.terminal is not None:
        where.append(ExecutionDeal.terminal_id == f.terminal)
    return where


def _demo_rows(
    session: Session, f: Filters, cursor: Cursor | None, limit: int
) -> list[dict[str, Any]]:
    where = _demo_where(f)
    if where is None:
        return []
    if (
        cond := _keyset(ExecutionDeal.time_utc, ExecutionDeal.id, SRC_DEMO, cursor, numeric=True)
    ) is not None:
        where.append(cond)
    stmt = (select(ExecutionDeal).where(*where)
            .order_by(ExecutionDeal.time_utc.desc(), ExecutionDeal.id.desc()).limit(limit))  # fmt: skip
    out = []
    for d in session.scalars(stmt):
        opening = d.entry == "in"
        out.append(_row(source=SRC_DEMO, id_=str(d.id), mode="demo", at=d.time_utc,
                        strategy_version=d.strategy_version_id, terminal=d.terminal_id, portfolio=d.portfolio_id,
                        symbol=d.symbol, side=d.side, volume=d.volume, opened_at=d.time_utc if opening else None,
                        closed_at=None if opening else d.time_utc, status="deal", deal_entry=d.entry,
                        net=d.profit + d.commission + d.swap, gross=d.profit, currency=None))  # fmt: skip
    return out


# --------------------------------------------------------------------------- totals (per mode only)
def _total(mode: str) -> dict[str, Any]:
    # unknown: closed rows whose result is not recorded (never counted in a net)
    return {
        "mode": mode,
        "basis": BASIS[mode],
        "rows": 0,
        "open": 0,
        "closed": 0,
        "unknown": 0,
        "amounts": [],
    }


def _amount(currency: str | None, net: Any, gross: Any) -> dict[str, Any]:
    return {"currency": currency, "net": _num(net), "gross": _num(gross)}


def _totals(
    session: Session, f: Filters, xp_rows: Iterable[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    totals = {mode: _total(mode) for mode in MODES if f.wants(mode)}
    if "exploratory_paper" in totals:
        t = totals["exploratory_paper"]
        xp_list = list(xp_rows)
        xp_closed = [r for r in xp_list if r["status"] == "closed"]
        nets = [r["net"] for r in xp_closed if r["net"] is not None]
        t.update(rows=len(xp_list), closed=len(xp_closed), open=len(xp_list) - len(xp_closed),
                 unknown=len(xp_closed) - len(nets))  # fmt: skip
        if xp_closed:
            t["amounts"] = [_amount(None, round(sum(nets), 2) if nets else None, None)]
    if _ea_modes(f):
        stmt = (select(EaPortfolio.kind, EaPortfolio.currency, func.count(), func.sum(EaTrade.net),
                       func.sum(EaTrade.gross))
                .join(EaPortfolio, EaPortfolio.id == EaTrade.portfolio_id).where(*_ea_where(f))
                .group_by(EaPortfolio.kind, EaPortfolio.currency).order_by(EaPortfolio.kind, EaPortfolio.currency))  # fmt: skip
        for kind, currency, count, net, gross in session.execute(stmt):
            t = totals[EA_MODE[kind]]
            t["rows"] += count
            t["closed"] += count  # ea_trades holds closed virtual trades only
            t["amounts"].append(_amount(currency, round(net, 2), round(gross, 2)))
    if (where := _ai_where(f)) is not None:
        closed_case = SignalPaperTrade.status == "closed"
        # stored as 0.0 with details.profit_unknown ("no tick value"): not a recorded result
        unknown_case = SignalPaperTrade.details["profit_unknown"].as_string().is_not(None)
        known_case = and_(
            closed_case,
            or_(
                SignalPaperTrade.details.is_(None),
                SignalPaperTrade.details["profit_unknown"].as_string().is_(None),
            ),
        )
        ai_count, ai_closed, ai_unknown, ai_known, ai_net = session.execute(
            select(func.count(), func.count().filter(closed_case),
                   func.count().filter(and_(closed_case, unknown_case)), func.count().filter(known_case),
                   func.sum(SignalPaperTrade.profit).filter(known_case)).where(*where)
        ).one()  # fmt: skip
        t = totals["ai_signal_paper"]
        t.update(rows=ai_count, closed=ai_closed, open=ai_count - ai_closed, unknown=ai_unknown)
        if ai_closed:  # null when every closed row has an unknown result
            t["amounts"] = [
                _amount(None, round(float(ai_net or 0.0), 2) if ai_known else None, None)
            ]
    if (where := _demo_where(f)) is not None:
        deals, closing, deal_net, deal_gross = session.execute(
            select(func.count(), func.count().filter(ExecutionDeal.entry != "in"),
                   func.sum(ExecutionDeal.profit + ExecutionDeal.commission + ExecutionDeal.swap),
                   func.sum(ExecutionDeal.profit)).where(*where)
        ).one()  # fmt: skip
        t = totals["demo"]
        t.update(rows=deals, closed=closing, open=deals - closing)
        if deals:
            t["amounts"] = [_amount(None, deal_net, deal_gross)]
    return totals


# --------------------------------------------------------------------------- excluded sources (D8)
def excluded_sources() -> list[dict[str, Any]]:
    out = []
    entries: list[tuple[str, str, str | None, dict[str, Any]]] = [
        ("paper_orders, paper_fills, paper_equity_points", "ledger.excluded_legacy_paper", "D8",
         {"tables": "paper_orders, paper_fills, paper_equity_points"}),
        *((f"signal_paper_trades:{engine}", "ledger.excluded_crypto_paper", "D8", {"engine": engine})
          for engine in CRYPTO_ENGINES),
        ("ea_trades:demo", "ledger.excluded_ea_demo", None, {}),
        ("execution_deals:lab", "ledger.excluded_lab_deals", None, {}),
    ]  # fmt: skip
    for source, code, decision, params in entries:
        label, label_msg = messages.coded(code, **params)
        out.append({"source": source, "decision": decision, "label": label, "label_msg": label_msg})
    return out


# --------------------------------------------------------------------------- the read model
def read(session: Session, *, mode: str | None = None, strategy_version: str | None = None,
         terminal: str | None = None, limit: int = DEFAULT_LIMIT, cursor: str | None = None) -> dict[str, Any]:  # fmt: skip
    """One bounded page of every PAPER / DEMO row matching the filters, newest first, with totals per mode."""
    if mode is not None and mode not in MODES:
        raise ValueError(f"unknown mode {mode}")
    limit = max(1, min(int(limit), MAX_LIMIT))
    f = Filters(mode, strategy_version, terminal)
    after = Cursor.decode(cursor) if cursor else None
    xp_all = _xp_rows(session, f)
    rows = [r for r in xp_all if _below(r["_key"], after)]
    rows += _ea_rows(session, f, after, limit + 1)
    rows += _ai_rows(session, f, after, limit + 1)
    rows += _demo_rows(session, f, after, limit + 1)
    rows.sort(key=lambda r: r["_key"], reverse=True)
    page, more = rows[:limit], len(rows) > limit
    last = page[-1] if more and page else None
    next_cursor = Cursor(last["_key"][0], last["source"], last["_id"]).encode() if last else None
    notice, notice_msg = messages.coded("ledger.notice")
    return {
        "format": FORMAT,
        "filters": {"mode": mode, "strategy_version": strategy_version, "terminal": terminal},
        "limit": limit,
        "modes": list(MODES),
        "rows": [{k: v for k, v in r.items() if k not in ("_key", "_id")} for r in page],
        "next_cursor": next_cursor,
        "totals": _totals(session, f, xp_all),
        "excluded_sources": excluded_sources(),
        "notice": notice,
        "notice_msg": notice_msg,
    }

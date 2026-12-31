"""Read-only answers of the global assistant about whole periods: Scalping, Intraday, diagnostics, what waits, one session's pack.

``assistant.tools`` registers these functions; each has the shape of a tool (``Call``, validated arguments -> plain data).

* Bounded by time and rows, one short session per answer. A heavy read waits for one of the display slots (``ledger_cache.heavy_turn``)
  BEFORE it takes a connection; without a slot it is refused with ``busy``.
* An answer above ``MAX_BYTES`` loses rows, never figures: ``truncated`` is true and ``cut`` says how many of how many are shown.
* No price level, login, server, address or path. Recorded texts of the platform pass ``safe_text`` or are dropped.
* Results of two ledgers, experiments, protocols or evidence classes are never added up. A result belongs to the fused decision, never to
  an agent. The OD-07 scorecard is not read here.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from maq_api.assistant import config
from maq_api.db.models import (
    AgentOutput,
    AnalysisRequest,
    AnalysisRun,
    AssistantTask,
    ConfigVersion,
    FusionDecision,
    ResearchEvidence,
    ScalpPosition,
    Signal,
    SignalPaperTrade,
    SystemEvent,
)
from maq_api.scalping import period as sp
from maq_api.services import market_status

if TYPE_CHECKING:
    from maq_api.assistant.tools import Call, ToolRefused

log = logging.getLogger(__name__)

MAX_BYTES: Final = 45_000
MAX_ROWS: Final = 20_000  # recorded rows one answer reads
MAX_EVENTS: Final = 50_000
MAX_DAYS: Final = 92
MIN_SAMPLE: Final = 30  # below this a figure is shown and named as insufficient
GOLD: Final = "XAUUSD"
R_NOTE: Final = "realized R = net result / planned risk at the stop"
COST_NOTE: Final = ("commission is the configured tariff, spread the one paid at the entry, slippage a modelled assumption and no measurement; "
                    "all are already inside net")  # fmt: skip
#: OD-66: why the engine opens nothing and until when. ``entries_from`` null = not known
_MARKET: Final = ("state", "reason", "checked_at", "holiday", "published", "closes_at", "reopens_at", "basis", "entries_from",
                  "trade_allowed", "trade_checked_at", "quote_age_seconds")  # fmt: skip
APART: Final = "PAPER, monitoring only. Experiments, protocols and evidence classes are never added up."


# ---------------------------------------------------------------- arguments
def _iso_date(value: Any) -> Any:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("a date written as YYYY-MM-DD")
    return value


Day = Annotated[date, BeforeValidator(_iso_date), Field(ge=date(2020, 1, 1), le=date(2100, 1, 1))]
Side = Literal["BUY", "SELL"]
Page = Annotated[int, Field(ge=1, le=400, description="50 rows a page")]


class PeriodArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_session: Day | None = Field(default=None, description="First broker session, New York date of its close. Default: the latest with activity")
    to_session: Day | None = Field(default=None, description="Last broker session, at most 31 sessions in all")
    protocol: int | None = Field(default=None, ge=1, le=7, description="Only this protocol version")
    strategy: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,32}$")
    side: Side | None = None


class TradesArgs(PeriodArgs):
    outcome: Literal["all", "won", "lost"] = "all"
    evidence: Literal["reliable", "inconclusive", "administrative"] | None = None
    page: Page = 1


class SignalsArgs(PeriodArgs):
    pass


class ProtocolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int | None = Field(default=None, ge=1, le=7, description="Without it: all seven, short")


class IntradayArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    from_date: Day | None = Field(default=None, description="First UTC day. Default: 7 days up to to_date")
    to_date: Day | None = Field(default=None, description="Last UTC day, at most 92 days in all. Default: today")
    page: Page = 1


class DiagnosticsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hours: int = Field(default=24, ge=1, le=168)


class FusionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int = Field(default=90, ge=1, le=365, description="Decisions and trades opened in the last days")


class ReviewArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session: Day | None = Field(default=None, description="Broker session, New York date of its close. Default: the latest finished one")


# ---------------------------------------------------------------- shared
def _refuse(code: str, message: str) -> ToolRefused:
    from maq_api.assistant.tools import ToolRefused

    return ToolRefused(code, message)


@contextmanager
def _heavy(call: Call) -> Iterator[None]:
    """One of the heavy display slots; waited for without a connection."""
    from maq_api.research import ledger_cache

    try:
        with ledger_cache.heavy_turn():
            call.still_wanted()
            yield
    except ledger_cache.DisplayBusy:
        raise _refuse("busy", "the server is computing other heavy reads: try again in a minute") from None


def _period(db: Session, args: PeriodArgs) -> list[sp.Span]:
    try:
        return sp.chosen(db, args.from_session, args.to_session, datetime.now(UTC))
    except sp.PeriodRefused as error:
        raise _refuse("invalid_period", str(error)) from None


def _covers(period: Sequence[sp.Span]) -> dict[str, Any]:
    return {"from_session": period[0].day.isoformat(), "to_session": period[-1].day.isoformat(), "starts_at": period[0].start.isoformat(),
            "ends_at": period[-1].end.isoformat(), "finished": period[-1].end <= datetime.now(UTC),
            "rule": "a session ends at 17:00 New York time and has that date; a position belongs to the session it was closed in"}  # fmt: skip


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _size(body: Any) -> int:
    return len(json.dumps(body, default=str).encode())


def fit(body: dict[str, Any], lists: Sequence[str], limit: int = MAX_BYTES) -> dict[str, Any]:
    """``body`` with its lists shortened from the end, in the given order, until it is small enough. Never silently."""
    body["truncated"] = False
    for name in lists:
        whole = body.get(name)
        if not isinstance(whole, list):
            continue
        while body[name] and _size(body) > limit:
            body[name] = body[name][: len(body[name]) * 4 // 5]
            body["truncated"] = True
            body.setdefault("cut", {})[name] = {"shown": len(body[name]), "of": len(whole)}
    return body


#: what a recorded text may never hold: long digit runs (logins, prices, times), addresses, names of machines, paths, secrets
_UNSAFE: Final = re.compile(
    r"\d{4,}|\d,\d{3}|\*{2,}|@|/|\\|[A-Za-z0-9-]+\.[A-Za-z]{2,}|\d+\.\d+\.\d+|[A-Za-z][\w-]*:\d+|[0-9a-f]*::|[0-9A-Fa-f]{12,}|[\w+=-]{28,}"
    r"|\w-(?:demo|live|real|server|mt5|gateway|db)\b|\b(?:host(?:name)?|localhost|server|address|login|account|user(?:name)?|password|token|secret|key|dsn)\b"
    r"|[^\x20-\x7e]", re.I)  # fmt: skip


def safe_text(text: Any) -> str | None:
    """A recorded text only when nothing in it looks like a login, a price, a machine, a path or a secret; else nothing at all."""
    if not isinstance(text, str) or not text.strip() or len(text) > 200 or _UNSAFE.search(text):
        return None
    return text


def _code(value: Any) -> str | None:
    """A server's own short code; anything else is not repeated."""
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]{0,63}", value) and not re.search(r"\d{4,}", value) else None


def _gold_market(view: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The state of the market without the raw text of a connection error: that may name a machine."""
    return None if view is None else {**{k: view[k] for k in _MARKET}, "detail": safe_text(view["detail"])}


def _counted(values: Mapping[Any, int] | Counter[Any], name: str = "code") -> list[dict[str, Any]]:
    """Counts as rows: a code is a value of the answer, never one of its keys."""
    return [{name: k, "n": int(n)} for k, n in sorted(values.items(), key=lambda i: (-i[1], str(i[0]))) if n]


def _part(out: dict[str, Any], name: str, read: Callable[[], Any], db: Session | None = None) -> None:
    """One part of an answer. A failure says ``unavailable`` for this part and never stops the others."""
    from maq_api.assistant.tools import ToolRefused
    from maq_api.research import firewall

    try:
        if db is None:
            value = read()
        else:
            with db.begin_nested():
                value = read()
        out[name] = value if firewall.licensed(value) is None else {"unavailable": "licensed_data"}
    except ToolRefused as error:
        out[name] = {"unavailable": error.code}
    except Exception:
        log.exception("assistant read: part %s failed", name)
        out[name] = {"unavailable": "read_failed"}


# ---------------------------------------------------------------- 1. Scalping now
def _delays(value: Any) -> Any:
    return {k: value.get(k) for k in ("n", "min", "p50", "p95", "p99", "max") if k in value} if isinstance(value, Mapping) else None


def _ticks(ctx: Any, now: datetime) -> dict[str, Any]:
    """The live stream's health: no source, server or price."""
    feed = getattr(ctx, "tick_feed", None)
    if feed is None:
        return {"followed": False}
    body, until = feed.view(), getattr(ctx.scalping, "overload_until", None)
    hour = body.get("hour") or {}
    problem = body.get("problem")
    return {
        "followed": True, "connected": bool(body.get("connected")), "problem": None if problem is None else safe_text(problem) or "not shown",
        "ticks": body.get("ticks"), "reconnections": body.get("reconnections"), "longest_outage_s": body.get("longest_outage_s"),
        "losses": _counted({_code(k) or "other": int(n) for k, n in (body.get("losses") or {}).items()}, "reason"),
        "overloaded_now": bool(until is not None and now < until),
        "this_hour": {**{k: hour.get(k) for k in ("ticks", "open_seconds", "alive_seconds", "losses", "reconnections", "longest_outage_s")},
                      **{k: _delays(hour.get(k)) for k in ("gateway_to_decision_ms", "gateway_to_api_ms", "broker_to_api_ms")}},
    }  # fmt: skip


_POSITION: Final = ("strategy", "side", "status", "opened_at", "closed_at", "close_reason", "net", "held_seconds", "risk_money", "reward_risk",
                    "evidence")  # fmt: skip


def scalping_status(call: Call, _: Any) -> Any:
    from fastapi.encoders import jsonable_encoder

    from maq_api.assistant.tools import pick
    from maq_api.scalping import ledger
    from maq_api.scalping.view import view

    now, p = datetime.now(UTC), ScalpPosition
    with call.ctx.database.session() as db:
        body = jsonable_encoder(view(db, call.ctx, now))
        known, row = sp.experiments(db), ledger.account(db)
        began = call.ctx.scalping.reader(db, row).day_began(now)
        # the day of the running protocol: a broker session or a UTC date
        closed = sp.totals(sp.groups(db, [sp.Span(now.date(), began, now + timedelta(minutes=1))], known), lambda g: (g.experiment_id, g.evidence))
        opened = db.execute(select(p.experiment_id, func.count()).where(p.reserved_at >= began - timedelta(minutes=5), p.opened_at >= began)
                            .group_by(p.experiment_id)).all()  # fmt: skip
        current = known.get(row.experiment_id or "") if row is not None else None

    def name(experiment_id: str) -> dict[str, Any]:
        e = known.get(experiment_id)
        return {**sp.named(known, experiment_id), "experiment_id": experiment_id, "protocol_key": e.key if e else None,
                "protocol_version": e.version if e else None}  # fmt: skip

    def position(value: Mapping[str, Any]) -> dict[str, Any]:
        return {**sp.named(known, value["experiment_id"]), **{k: value.get(k) for k in _POSITION}}

    out: dict[str, Any] = pick(body, {
        "notice": True, "server_allowed": True, "status": True, "status_at": True, "closing_all": True, "problem": True,
        "blockers": True, "last_tick_at": True, "eligible": True, "gates": [{"key": True, "label": True, "ok": True, "note": True}],
        "quote": {"freshness": True, "usable": True, "age_seconds": True, "spread": True},
        "account": {"initial_balance": True, "balance": True, "equity": True},
        "risk": {"positions": True, "max_positions": True, "open_risk": True, "day_loss": True, "day_limit": True, "day_remaining": True,
                 "breaker_at": True}})  # fmt: skip
    out |= {
        "status_reason": body.get("status_reason"), "as_of": now.isoformat(), "tick_stream": _ticks(call.ctx, now), "market": _gold_market(body.get("market")),
        "followed_protocol": None if current is None else {**current.view(), "running": body.get("status") == "running",
                                                           "trading_days": (body.get("experiment") or {}).get("trading_days")},
        "offered_protocol": {"protocol_key": body["protocol"]["key"], "protocol_version": sp.VERSION_OF.get(body["protocol"]["sha256"]),
                             "protocol_sha": body["protocol"]["sha256"][:12]},
        "today": {"since": began.isoformat(), "closed": [{**name(e), "evidence": q, **sums.view()} for (e, q), sums in closed.items()],
                  "opened": [{**sp.named(known, e), "n": int(n)} for e, n in opened]},
        "active": [position(v) for v in body["active"]],
        "results": sorted(({**name(r["experiment_id"]), **{k: r[k] for k in ("evidence", "reason", "n", "net", "commission")}} for r in body["results"]),
                          key=lambda r: known[r["experiment_id"]].activated_at if r["experiment_id"] in known else now, reverse=True),
        "refusals_24h": _counted(body["refusals_24h"]),
        "decisions": pick(body["decisions"], [{"at": True, "event": True, "code": True, "strategy": True, "side": True}]),
        "recent": [position(v) for v in body["recent"]],
        "note": f"{APART} recent holds the last closed positions only: whole sessions are in the period read.",
    }  # fmt: skip
    return fit(out, ("decisions", "recent", "results"))


# ---------------------------------------------------------------- 2. Scalping, whole sessions
def _scalping_period(db: Session, period: Sequence[sp.Span], args: PeriodArgs) -> dict[str, Any]:
    known = sp.experiments(db)
    found = sp.groups(db, period, known, version=args.protocol, strategy=args.strategy, side=args.side)

    def table(names: tuple[str, ...], key: Callable[[sp.Group], tuple[Any, ...]]) -> list[dict[str, Any]]:
        return [{**sp.named(known, k[0]), "evidence": k[1], **dict(zip(names, k[2:], strict=True)), **s.view()}
                for k, s in sp.totals(found, lambda g: (g.experiment_id, g.evidence, *key(g))).items()]  # fmt: skip

    used = {g.experiment_id for g in found}
    return {
        "period": _covers(period), "filters": {"protocol": args.protocol, "strategy": args.strategy, "side": args.side},
        "coverage": sp.coverage(db, period, found), "experiments": [e.view() for e in known.values() if e.id in used],
        "totals": table((), lambda g: ()), "by_strategy_side": table(("strategy", "side"), lambda g: (g.strategy, g.side)),
        "by_exit": table(("exit_reason",), lambda g: (g.reason,)), "by_session": table(("session",), lambda g: (g.session.isoformat(),)),
        "rows": [{"session": g.session.isoformat(), **sp.named(known, g.experiment_id), "evidence": g.evidence, "strategy": g.strategy, "side": g.side,
                  "exit_reason": g.reason, **g.sums.view()} for g in found],
        "entry_fills": sp.fills(db, period, known, version=args.protocol, strategy=args.strategy, side=args.side),
        "note": f"{APART} Every closed position of the period is counted. {R_NOTE}. Costs: {COST_NOTE}. entry_fills: protocols 1 to 6 model no order "
                "time, so a fill at a quote from before the decision (quote_before_decision) is one a real order would hardly have had. The quote "
                "carries the broker's clock and the decision the server's: a difference of the clocks moves this count, so read it with "
                "quote_after_decision_s_avg and never as exact. moved_against is what the price moved between signal and fill, more is worse.",
    }  # fmt: skip


def scalping_period(call: Call, args: PeriodArgs) -> Any:
    with _heavy(call), call.ctx.database.session() as db:
        out = _scalping_period(db, _period(db, args), args)
    return fit(out, ("rows", "by_session", "by_exit", "by_strategy_side"))


# ---------------------------------------------------------------- 3. Scalping, single positions
def scalping_trades(call: Call, args: TradesArgs) -> Any:
    with call.ctx.database.session() as db:
        period, known = _period(db, args), sp.experiments(db)
        total, rows = sp.trades(db, period, known, page=args.page, version=args.protocol, strategy=args.strategy, side=args.side,
                                evidence=args.evidence, outcome=args.outcome)  # fmt: skip
    return fit({"period": _covers(period), "total": total, "page": args.page, "pages": -(-total // sp.PAGE), "page_size": sp.PAGE, "trades": rows,
                "note": f"{APART} {R_NOTE}. Costs: {COST_NOTE}. entry_delay_s: from the signal to the virtual fill."}, ("trades",))  # fmt: skip


# ---------------------------------------------------------------- 4. Scalping, signals
def _signals(db: Session, period: Sequence[sp.Span], args: PeriodArgs) -> dict[str, Any]:
    from maq_api.assistant import improvements

    known = sp.experiments(db)
    found, since = sp.decisions(db, period, known, version=args.protocol, strategy=args.strategy, side=args.side)
    sums: dict[tuple[str | None, bool], int] = {}
    codes: dict[tuple[str | None, str | None], int] = {}
    for d in found:
        sums[(d.experiment_id, d.accepted)] = sums.get((d.experiment_id, d.accepted), 0) + d.n
        if not d.accepted:
            codes[(d.experiment_id, d.code)] = codes.get((d.experiment_id, d.code), 0) + d.n
    out: dict[str, Any] = {
        "period": _covers(period),
        "totals": [{**sp.named(known, e), "accepted": sums.get((e, True), 0), "refused": sums.get((e, False), 0)}
                   for e in sorted({k[0] for k in sums}, key=str)],
        "refused_by_code": [{**sp.named(known, e), "code": code, "n": n} for (e, code), n in sorted(codes.items(), key=lambda i: -i[1])],
        "not_filled": sp.cancelled(db, period, known, version=args.protocol, strategy=args.strategy, side=args.side),
        "rows": [{"session": d.session.isoformat(), **sp.named(known, d.experiment_id), "strategy": d.strategy, "side": d.side,
                  "decision": "accepted" if d.accepted else "refused", "code": d.code, "n": d.n} for d in found],
        "complete": since is None,
        **({} if args.protocol or args.strategy or args.side else {"technical_refusals": {
            "of": "refused signals and released intents together, every protocol, strategy and side",
            **improvements.technical_refusals(db, period[0].start, period[-1].end)}}),
        "note": "A decision is counted for the experiment active at its moment; a refusal has one code, the first that applied. not_filled: accepted "
                "signals that never became a position. A refused signal has no result: nobody knows how it would have ended.",
    }  # fmt: skip
    if since is not None:
        out["limit"] = {"decisions_read": sp.MAX_DECISIONS, "counted_since": since.isoformat(),
                        "note": "older decisions of the period are missing here: ask for fewer sessions"}  # fmt: skip
    return out


def scalping_signals(call: Call, args: SignalsArgs) -> Any:
    with _heavy(call), call.ctx.database.session() as db:
        out = _signals(db, _period(db, args), args)
    return fit(out, ("rows", "not_filled", "refused_by_code"))


# ---------------------------------------------------------------- 5. Scalping, the rules
_LABELS: Final = frozenset({"format", "key", "earlier_experiments"})


def _rules(value: Any) -> Any:
    """The recorded rule. An exit's name is a value here, never a key that reads like a price."""
    if isinstance(value, Mapping):
        if {"stop_loss", "take_profit"} & set(value):
            return [{"case": k, "rule": _rules(v)} for k, v in value.items()]
        return {str(k): _rules(v) for k, v in value.items()}
    return value


def scalping_protocols(call: Call, args: ProtocolArgs) -> Any:
    from maq_api.scalping import ledger, protocol

    with call.ctx.database.session() as db:
        row = ledger.account(db)
        found = ledger.experiment(db, row) if row is not None and row.status == "running" else None
        running = found.protocol_sha256 if found is not None else None
    offered = protocol.offered(call.ctx.settings).sha256

    def changed(version: int) -> list[str]:
        if version == 1:
            return []
        body, before = sp.PROTOCOLS[version][2], sp.PROTOCOLS[version - 1][2]
        return [k for k in body if k not in _LABELS and body[k] != before.get(k)]

    def head(version: int) -> dict[str, Any]:
        key, sha, body = sp.PROTOCOLS[version]
        return {"version": version, "protocol": f"P{version}", "key": key, "sha256": sha, "running": sha == running, "offered": sha == offered,
                "judged_on": "every tick" if sha in protocol.TICKED else "polled quotes, about every 2 s",
                "day": "broker session" if sha in protocol.SESSIONED else "UTC date",
                "risk_limits_from": "the activation's own configuration" if sha in protocol.OWN_LIMITS else "the approved profile and the shared limits",
                "question": body["question"], "changed_sections": changed(version)}  # fmt: skip

    note = "Recorded rules only, no result. A changed rule is a new protocol, and results of two protocols are never added up."
    if args.version is None:
        short = ("strategy", "order_time", "risk_limits", "coverage_gate", "live_conditions", "entry_check", "reading")
        return {"protocols": [{**head(v), "stated": {k: sp.PROTOCOLS[v][2][k] for k in changed(v) if k in short and isinstance(sp.PROTOCOLS[v][2][k], str)}}
                              for v in sp.PROTOCOLS], "note": f"{note} Ask for one version to read its full rules."}  # fmt: skip
    body = sp.PROTOCOLS[args.version][2]
    before = sp.PROTOCOLS[args.version - 1][2] if args.version > 1 else {}
    return {**head(args.version), "rules": {k: _rules(v) for k, v in body.items() if k not in ("format", "key")},
            "replaced": {k: _rules(before[k]) for k in changed(args.version) if k in before},
            "note": f"{note} replaced holds the previous version's text of the changed sections."}  # fmt: skip


# ---------------------------------------------------------------- 6. Intraday
#: what ``fusion2.costs.breakdown`` reads of a trade's record; the prices among them are used here and never answered
_COST_FACTS: Final = ("tick_size", "tick_value_used", "spread_at_entry", "exit_slippage", "fees", "commission_per_lot", "entry_semantics", "cost_model",
                      "profit_unknown", "exit_evidence")  # fmt: skip


def _intraday_trades(db: Session, start: datetime, end: datetime, page: int) -> dict[str, Any]:
    from maq_api.fusion2 import costs
    from maq_api.services.signal_paper import EXCLUDED_REASONS, MT5

    t = SignalPaperTrade
    mine = (t.engine == MT5, t.status == "closed", t.closed_at >= start, t.closed_at < end)
    rows = db.execute(select(t.id, t.instrument, t.side, t.volume, t.profit, t.risk_money, t.close_reason, t.opened_at, t.closed_at, t.entry_price,
                             *(t.details[k].label(f"f_{k}") for k in _COST_FACTS))
                      .where(*mine).order_by(t.closed_at.desc(), t.id).limit(MAX_ROWS).execution_options(yield_per=500))  # fmt: skip
    kept: list[tuple[str, str, str, float, dict[str, Any]]] = []
    listed: list[dict[str, Any]] = []
    excluded, read = 0, 0
    for r in rows:
        read += 1
        if r.close_reason in EXCLUDED_REASONS:
            excluded += 1
            continue
        facts = {k: v for k in _COST_FACTS if (v := getattr(r, f"f_{k}")) is not None}
        cost = costs.breakdown(side=r.side, volume=r.volume, profit=r.profit, risk_money=r.risk_money, close_reason=r.close_reason, details=facts,
                               opened_at=r.opened_at, closed_at=r.closed_at, entry_price=r.entry_price)  # fmt: skip
        held = (r.closed_at - r.opened_at).total_seconds() / 60
        if (page - 1) * sp.PAGE <= len(kept) < page * sp.PAGE:
            listed.append({"id": r.id, "instrument": r.instrument, "side": r.side, "opened_at": _iso(r.opened_at), "closed_at": _iso(r.closed_at),
                           "held_minutes": round(held, 1), "exit_reason": r.close_reason, "net": cost["net_recorded"], "r": cost["realized_r"],
                           "planned_risk": sp.number(r.risk_money), "costs": {k: cost[k] for k in (
                               "spread_cost_included", "exit_slippage_money", "recorded_costs", "commission_not_deducted")}})  # fmt: skip
        kept.append((r.side, r.instrument, str(r.close_reason or "unknown"), held, cost))

    def figures(part: Sequence[Any]) -> dict[str, Any]:
        net = [c["net_recorded"] for *_, c in part if c["net_recorded"] is not None]
        multiples = [c["realized_r"] for *_, c in part if c["realized_r"] is not None]
        return {"n": len(part), "won": sum(v > 0 for v in net), "lost": sum(v < 0 for v in net), "result_unknown": len(part) - len(net),
                "net": sp.number(sum(net)), "sum_r": sp.number(sum(multiples), 3), "expectancy_r": sp.number(sum(multiples) / len(multiples), 4) if multiples else None,
                "expectancy_money": sp.number(sum(net) / len(net)) if net else None}  # fmt: skip

    def split(at: int, name: str) -> list[dict[str, Any]]:
        return [{name: value, **figures([k for k in kept if k[at] == value])} for value in sorted({str(k[at]) for k in kept})]

    every = [c for *_, c in kept]

    def money(name: str) -> dict[str, Any]:
        have = [c[name] for c in every if c[name] is not None]
        return {"sum": sp.number(sum(have)) if have else None, "recorded_for": len(have)}

    covered = costs.coverage(every)
    open_now = db.scalar(select(func.count()).select_from(t).where(t.engine == MT5, t.status == "open")) or 0
    return {
        "results": {**figures(kept), "held_minutes_avg": sp.number(sum(k[3] for k in kept) / len(kept), 1) if kept else None,
                    "sample_ok": len(kept) >= MIN_SAMPLE},
        "by_exit": split(2, "exit_reason"), "by_side": split(0, "side"), "by_instrument": split(1, "instrument"),
        "costs": {"spread_inside_net": money("spread_cost_included"), "exit_slippage_inside_net": money("exit_slippage_money"),
                  "charged": money("recorded_costs"), "commission_not_deducted": money("commission_not_deducted"),
                  "stop_overrun": {"money": covered["stop_overrun_money"], "causes": _counted(covered["stop_overrun_causes"], "cause")}},
        "coverage": {"closed_in_period": read, "included": len(kept), "excluded_sizing_error": excluded, "open_now": int(open_now),
                     "complete": read < MAX_ROWS},
        "page": page, "pages": -(-len(kept) // sp.PAGE), "page_size": sp.PAGE, "trades": listed,
    }  # fmt: skip


def _runs(db: Session, start: datetime, end: datetime) -> dict[str, Any]:
    """How far each real gold analysis of the period went and what stopped it. No result."""
    from maq_api.services import paper_outcome
    from maq_api.services.ai_diagnostics import fused_hold_reason

    r, f, s, t = AnalysisRun, FusionDecision, Signal, SignalPaperTrade
    rows = db.execute(select(r.id, r.status, f.action, f.regime_ok, f.directional_score, f.details["counts"].label("counts"),
                             f.details["quorum"].label("quorum"), f.details["thresholds"].label("thresholds"), s.risk_outcome,
                             r.provenance["paper_trade"].label("paper"))
                      .outerjoin(f, f.run_id == r.id).outerjoin(s, s.run_id == r.id)
                      .where(r.started_at >= start, r.started_at < end, r.simulated.is_(False), r.instrument == GOLD)
                      .order_by(r.started_at.desc()).limit(MAX_ROWS)).all()  # fmt: skip
    traded = set(db.scalars(select(t.run_id).where(t.opened_at >= start, t.opened_at < end + timedelta(days=1), t.run_id.is_not(None)).limit(MAX_ROWS)))
    stages: Counter[str] = Counter()
    holds: Counter[str] = Counter()
    refused: Counter[str] = Counter()
    voters: Counter[int] = Counter()
    for row in rows:
        voters[sum(int(n) for n in row.counts.values() if isinstance(n, int)) if isinstance(row.counts, Mapping) else 0] += 1
        paper = row.paper if isinstance(row.paper, Mapping) else {}
        if row.action is None:
            stages["no_decision"] += 1
        elif row.action not in ("BUY", "SELL"):
            stages["fusion_hold"] += 1
            holds[fused_hold_reason(SimpleNamespace(details={"counts": row.counts, "quorum": row.quorum, "thresholds": row.thresholds},
                                                    regime_ok=row.regime_ok, directional_score=row.directional_score))] += 1  # fmt: skip
        elif row.risk_outcome is not None and row.risk_outcome != "approved":
            stages["risk_rejected"] += 1
        elif row.id in traded or paper.get("opened") is True:
            stages["opened"] += 1
        elif paper.get("opened") is False:
            stages["entry_refused"] += 1
            refused[_code(paper_outcome.refusal_code(paper)) or "entry_refused"] += 1
        else:
            stages["not_recorded"] += 1
    return {"population": "real XAUUSD analyses started in the period", "runs": len(rows), "complete": len(rows) < MAX_ROWS,
            "by_status": _counted(Counter(str(x.status) for x in rows), "status"), "by_stage": _counted(stages, "stage"),
            "holds": _counted(holds), "entry_refusals": _counted(refused), "by_valid_answers": _counted(voters, "valid_answers")}  # fmt: skip


INTRADAY_NOTE: Final = ("Baseline PAPER ledger of the AI signals, monitoring only. A result belongs to the fused decision, never to one agent. The period may "
                        "span several releases and configurations. Spread and exit slippage are inside net; a commission that was not deducted is shown "
                        f"apart; {R_NOTE}.")  # fmt: skip


def intraday_results(call: Call, args: IntradayArgs) -> Any:
    today = datetime.now(UTC).date()
    last = min(args.to_date or today, today)
    first = args.from_date or last - timedelta(days=6)
    if first > last:
        raise _refuse("invalid_period", "the period ends before it begins or lies in the future")
    if (last - first).days >= MAX_DAYS:
        raise _refuse("invalid_period", f"at most {MAX_DAYS} days in one answer")
    start, end = (datetime(d.year, d.month, d.day, tzinfo=UTC) for d in (first, last + timedelta(days=1)))
    with _heavy(call), call.ctx.database.session() as db:
        out = {"period": {"from_date": first.isoformat(), "to_date": last.isoformat(), "days": "UTC, by the time of the close"},
               **_intraday_trades(db, start, end, args.page), "analyses": _runs(db, start, end), "note": INTRADAY_NOTE}  # fmt: skip
    return fit(out, ("trades",))


# ---------------------------------------------------------------- 7. diagnostics
def _events(db: Session, start: datetime, end: datetime, rows: int = 80) -> dict[str, Any]:
    e = SystemEvent
    inner = select(e.id, e.ts, e.category, e.severity, e.source, e.code).where(e.ts >= start, e.ts < end).order_by(e.ts.desc()).limit(MAX_EVENTS).subquery()
    c = inner.c
    by = (c.severity, c.source, c.category, c.code)
    found = db.execute(select(*by, func.count(), func.min(c.ts), func.max(c.ts), func.max(c.id)).group_by(*by)).all()
    levels: Counter[str] = Counter()
    for severity, *_, n, _first, _last, _id in found:
        levels[str(severity)] += int(n)
    rank = {"critical": 0, "error": 1, "warning": 2}
    shown = sorted(found, key=lambda x: (rank.get(str(x[0]), 3), -x[4]))[:rows]
    texts: dict[int, str | None] = {}
    for i, message in db.execute(select(e.id, e.message).where(e.id.in_([x[7] for x in shown]))) if shown else ():
        texts[i] = message
    return {"by_level": _counted(levels, "level"), "kinds": len(found), "complete": sum(levels.values()) < MAX_EVENTS,
            "events": [{"level": severity, "source": _code(source), "category": category, "code": _code(code), "n": int(n), "first_at": _iso(first),
                        "last_at": _iso(last), "message": safe_text(texts.get(i))} for severity, source, category, code, n, first, last, i in shown]}  # fmt: skip


def _terminals(db: Session, ctx: Any, now: datetime) -> list[dict[str, Any]]:
    from maq_api import terminals
    from maq_api.market_source import PRIMARY

    out = []
    for t in terminals.view(db, getattr(ctx.monitor, "snapshot", None), monitors=getattr(ctx, "terminals", None), now=now)["terminals"]:
        monitor, tid = t["monitor"], t["terminal_id"]
        market = ctx.monitor if tid == PRIMARY else ctx.terminal_markets.get(tid)
        verdict = market.verdict(GOLD, now=now) if market is not None else None
        status = None  # Scalping's own answer, with its tick stream, is in the scalping read
        if market is not None and tid == PRIMARY:
            status = market_status.of_monitor(market, tid, GOLD, now)
        out.append({"terminal": tid, "role": t["role"], "installed": t["installed"], "state": monitor["state"], "identity": t["identity"]["status"],
                    "heartbeat_age_s": monitor["heartbeat_age_seconds"], "heartbeat_limit_s": monitor["heartbeat_max_age_seconds"],
                    "gateway_reachable": monitor["gateway_reachable"], "latency_ms": monitor["latency_ms"], "failures_in_a_row": monitor["consecutive_failures"],
                    "detail": safe_text(monitor["detail"]),
                    "gold_market": None if status is None else _gold_market(status.view()),
                    "quote": None if verdict is None else {"freshness": verdict.state.value, "reason": _code(verdict.reason), "age_s": sp.number(verdict.age_seconds, 1),
                                                           "limit_s": verdict.threshold_seconds, "market": verdict.session.state}})  # fmt: skip
    return out


def _scheduler(db: Session, ctx: Any, now: datetime) -> dict[str, Any]:
    from maq_api.routes import scheduler as page
    from maq_api.routes.control_state import scheduler_block
    from maq_api.scheduling import settings as modes
    from maq_api.services import analysis_schedule
    from maq_api.services.engine_guard import halted

    schedule, cfg, state = analysis_schedule.load(db), modes.load(db), modes.state(db)
    fixed = analysis_schedule._get(db, analysis_schedule.STATE_KEY)
    blocked = scheduler_block(master_switch=schedule["enabled"], paid_enabled=ctx.analysis.paid_enabled, worker_enabled=ctx.settings.background_tasks,
                              kill_switch_engaged=halted(analysis_schedule.MT5_PROFILE.name) is not None)  # fmt: skip
    quota = page._quota(db, ctx, schedule, cfg, state, now)
    return {"mode": cfg["mode"], "dry_run": bool(cfg["dry_run"]), "blocked_by": blocked,
            "quota": {k: quota[k] for k in ("runs_today", "max_runs_per_day", "planned_runs", "starts_last_hour", "max_cycles_per_hour", "cooldown_until")},
            "agent_calls": [{k: a[k] for k in ("agent", "used", "limit", "left", "selected")} for a in quota["accounts"]],
            "last_run_at": fixed.get("last_run_at"), "last_result": safe_text(fixed.get("last_result")),
            "next": [{k: v for k, v in a.items() if k in ("code", "at", "interval_minutes", "timeframe", "attempts")}
                     for a in page._next_actions(cfg, schedule, fixed, state, quota, now, blocked)]}  # fmt: skip


def _pool(ctx: Any) -> dict[str, Any]:
    found = ctx.database.pool_monitor.snapshot()
    return {k: found.get(k) for k in ("size", "checked_out", "overflow", "checkouts", "nested_checkouts", "acquisition_timeouts", "waits", "wait_avg_ms",
                                      "wait_max_ms", "slow_waits", "longest_held_s", "event_loop_checkouts", "event_loop_refusals", "request_refusals")}  # fmt: skip


def _checks(ctx: Any, now: datetime) -> dict[str, Any]:
    from maq_api.routes.host_health import read_report

    found = read_report(ctx.settings.host_health_file, now)
    return {"configured": found.configured, "available": found.available, "stale": found.stale, "age_s": found.age_seconds, "state": found.status,
            "checks": [{"name": c.name, "state": c.status} for c in found.checks]}  # fmt: skip


def _passes(ctx: Any) -> dict[str, Any]:
    """How long the Scalping engine's passes take, and the latest ones that paused its entries."""
    from maq_api.scalping import engine as e

    spent = sorted(getattr(ctx.scalping, "durations", ()))
    return {"last_passes": len(spent), "median_s": round(spent[len(spent) // 2], 3) if spent else None, "longest_s": round(spent[-1], 3) if spent else None,
            "limits": {"pass_seconds": e.SLOW_TICK_SECONDS, "between_passes": e.LATE_TICK_SECONDS, "pause_seconds": e.OVERLOAD_PAUSE.total_seconds()},
            "over_a_limit_since_start": list(getattr(ctx.scalping, "slow", ()))[-10:],
            "note": "spans: judging and commit of the two steps. A long commit with little cpu_seconds waits for the disk."}  # fmt: skip


def _backup(ctx: Any, now: datetime) -> dict[str, Any]:
    from maq_api.routes.backup_status import read_status

    found = read_status(ctx.settings.backup_status_file, now)
    done = found.backup.succeeded_at
    return {"state": found.backup.status, "reason": found.backup.reason, "integrity": found.backup.integrity, "encrypted": found.backup.encrypted,
            "succeeded_at": _iso(done), "age_hours": round((now - done).total_seconds() / 3600, 1) if done else None, "kept_sets": found.retained_sets,
            "cleanup": found.cleanup.status, "next_at": _iso(found.next_at), "scope": f"local copies only; {_restored()}"}  # fmt: skip


def _restored() -> str:
    from maq_api.assistant import improvements

    proof = improvements.load().restore_proof
    return "a restore was not tested" if proof is None else (
        f"the set {proof.set} was restored in isolation on {proof.verified_at}: {proof.tables} tables, schema {proof.revision}, audit chain verified")


def _release(ctx: Any, now: datetime) -> dict[str, Any]:
    return {"release": ctx.build.release, "commit": ctx.build.short_commit, "started_at": ctx.started_at.isoformat(),
            "uptime_hours": round((now - ctx.started_at).total_seconds() / 3600, 1)}  # fmt: skip


def diagnostics(call: Call, args: DiagnosticsArgs) -> Any:
    from maq_api.services import provider_failures
    from maq_api.views import components

    ctx, now = call.ctx, datetime.now(UTC)
    out: dict[str, Any] = {"as_of": now.isoformat(), "hours": args.hours}
    _part(out, "release", lambda: _release(ctx, now))
    _part(out, "tick_stream", lambda: _ticks(ctx, now))
    _part(out, "scalping_passes", lambda: _passes(ctx))
    _part(out, "db_pool", lambda: _pool(ctx))
    _part(out, "server_checks", lambda: _checks(ctx, now))
    _part(out, "backup", lambda: _backup(ctx, now))
    with ctx.database.session() as db:
        _part(out, "components", lambda: [{"name": c.name, "state": c.state, "latency_ms": sp.number(c.latency_ms, 1), "detail": safe_text(c.detail)}
                                          for c in components(ctx, db)], db)  # fmt: skip
        _part(out, "terminals", lambda: _terminals(db, ctx, now), db)
        _part(out, "scheduler", lambda: _scheduler(db, ctx, now), db)
        _part(out, "provider_failures", lambda: provider_failures.summary(db, now - timedelta(hours=args.hours)), db)
        _part(out, "system_events", lambda: _events(db, now - timedelta(hours=args.hours), now + timedelta(minutes=1)), db)
    out["note"] = "A detail or message is left out when it could name a machine, an account or a price. unavailable: this part was not read, not that it is fine."
    if _size(out) > MAX_BYTES and isinstance(out["system_events"], dict):
        out["system_events"] = fit(out["system_events"], ("events",), MAX_BYTES - _size({**out, "system_events": None}))
    return out


# ---------------------------------------------------------------- 8. fusion
def _blind(found: Any) -> dict[str, Any] | None:
    """A paired comparison of a shadow experiment: below the protocol's number of pairs only how many there are."""
    from maq_api.fusion2 import results

    if not isinstance(found, Mapping):
        return None
    pairs = int(found.get("evaluable_pairs") or 0)
    out = {"evaluable_pairs": pairs, "pairs_needed_to_show": results.MIN_PAIRS, "shown": pairs >= results.MIN_PAIRS}
    return {**out, **{k: found.get(k) for k in ("mean_difference_r", "interval_95", "status")}} if out["shown"] else out


def _experiments(db: Session, ctx: Any) -> list[dict[str, Any]]:
    from maq_api.fusion2 import flags, shadow

    out = []
    for item in shadow.report(db, flags.active(ctx.settings.fusion2_capabilities, db)):
        counts, evidence = item["counts"] or {}, item["evidence"] or {}
        out.append({"key": item["key"], "kind": item["kind"], "question": item["question"], "status": item["status"], "since": item["observation_start"],
                    "pairs": {k: counts.get(k) for k in ("pairs_reproduced", "pairs_evaluable", "pairs_not_evaluable", "pairs_mismatched", "excluded")},
                    "comparison": _blind(evidence.get("comparison")),
                    "later_epochs": [{"epoch": k, "comparison": _blind(evidence[k]["comparison"])} for k in (
                        "five_agent_epoch", "entry_rules_epoch", "entry_rules_five_agent_epoch") if evidence.get(k)]})  # fmt: skip
    return out


def fusion_diagnostics(call: Call, args: FusionArgs) -> Any:
    from maq_api.fusion2 import results
    from maq_api.services import ai_diagnostics as ai
    from maq_api.services import provider_failures

    now = datetime.now(UTC)
    since = now - timedelta(days=args.days)
    out: dict[str, Any] = {"as_of": now.isoformat(), "since": since.isoformat()}
    with _heavy(call), call.ctx.database.session() as db:
        cases = ai.load_cases(db, since=since)
        frequency, spent = ai.signal_frequency(db, since=since), ai.cost_diagnostics(db, since=since)
        out |= {
            "window": {"trades": len(cases), "limit": ai.MAX_TRADES, "min_sample": ai.MIN_SAMPLE, "result_unknown": ai.results_unknown(db, since=since)},
            "summary": ai.outcome(cases),
            "decisions": {k: v for k, v in frequency.items() if k not in ("agents", "by_epoch", "hold_reasons", "refused_entries")}
            | {"holds": _counted(frequency["hold_reasons"]), "entry_refusals": _counted(frequency["refused_entries"])},
            "agent_availability": [{k: a[k] for k in ("agent_id", "outputs", "failed", "left_out", "availability_rate", "validity_rate", "hold_share")}
                                   for a in frequency["agents"]],
            "agreement_of_pairs": ai.pairwise_agreement(db, since=since), "consensus": ai.consensus(cases), "confidence_of_the_signal": ai.calibration(cases),
            "plan": ai.plan_effectiveness(cases), "epochs": ai.epochs(cases)[:20], "decision_epochs": frequency["by_epoch"][:20],
            "costs": {k: v for k, v in spent.items() if k != "providers"},
        }  # fmt: skip
        _part(out, "experiments", lambda: _experiments(db, call.ctx), db)
        _part(out, "experiments_under_the_present_request", lambda: results.current_request(db), db)
        _part(out, "provider_failures", lambda: provider_failures.summary(db, since), db)
    out["note"] = ("PAPER, monitoring only, never evidence for a rule or a parameter. A result belongs to the fused decision; no figure here is a result, hit rate "
                   "or win rate of one agent. Epochs are different configurations and releases of the trades; the experiments do not follow them: their count begins again only with a "
                   "changed request. entry_refusals: not_recorded means that the run stored no reason. Shadow experiments show no result below their number of pairs.")  # fmt: skip
    return fit(out, ("decision_epochs", "epochs", "agreement_of_pairs"))


# ---------------------------------------------------------------- 9. what waits for the operator
def pending_approvals(call: Call, _: Any) -> Any:
    from maq_api.assistant import tasks
    from maq_api.services import operator_actions

    ctx, now = call.ctx, datetime.now(UTC)
    with ctx.database.session() as db:
        body = operator_actions.collect(db, ea_latest=dict(ctx.ea_importer.latest), promotion_enabled=bool(ctx.settings.promotion_enabled), now=now)
        waiting = [{"kind": t.kind, "title": t.title, "since": _iso(t.created_at), "expires_at": _iso(t.expires_at), "page": "assistant tasks"}
                   for t in db.scalars(select(AssistantTask).where(AssistantTask.status == tasks.OPEN, AssistantTask.expires_at > now)
                                       .order_by(AssistantTask.created_at).limit(tasks.MAX_OPEN))]  # fmt: skip
    return fit({
        "as_of": now.isoformat(), "waiting": body["count"] + len(waiting), "optional": body["optional_count"], "blocked": body["blocked_count"],
        "assistant_tasks": waiting,
        "actions": [{"kind": a["kind"], "gate": a["gate"], "title": a["title"], "since": a["since"], "page": a["link"], "urgency": a["severity"],
                     "done_by": a["performed_by"], "blocked": a["blocked"]} for a in body["actions"]],
        "sources_not_read": sorted(k for k, v in body["sources"].items() if v == "error"), "complete": not body["truncated"],
        "note": "The operator decides on the named page. Nothing here can be approved from the chat.",
    }, ("actions",))  # fmt: skip


# ---------------------------------------------------------------- 10. one session, for the review
def _availability(db: Session, start: datetime, end: datetime) -> dict[str, Any]:
    r, o = AnalysisRun, AgentOutput
    real = (r.started_at >= start, r.started_at < end, r.simulated.is_(False))
    rows = db.execute(select(o.agent_id, func.count(), func.sum(case((o.status == "ok", 1), else_=0))).join(r, r.id == o.run_id).where(*real)
                      .group_by(o.agent_id).order_by(o.agent_id)).all()  # fmt: skip
    missed: Counter[str] = Counter()
    for found in db.scalars(select(AnalysisRequest.provenance["agents_left_out"]).join(r, r.id == AnalysisRequest.run_id).where(*real).limit(2000)):
        missed.update(found if isinstance(found, Mapping | list) else [])
    seen = {str(a): (int(n), int(ok or 0)) for a, n, ok in rows}
    return {"agents": [{"agent": a, "asked": seen.get(a, (0, 0))[0], "usable_answers": seen.get(a, (0, 0))[1], "left_out": int(missed.get(a, 0))}
                       for a in sorted({*seen, *missed})], "note": "counts of answers, never results"}  # fmt: skip


def _research(db: Session, start: datetime, end: datetime) -> dict[str, Any]:
    from maq_api.research import campaigns

    c = ConfigVersion
    latest = select(c.doc_key, func.max(c.version).label("version")).where(c.kind == campaigns.KIND, c.created_at >= start, c.created_at < end) \
        .group_by(c.doc_key).subquery()  # fmt: skip
    rows = db.execute(select(c.doc_key, c.content["name"].as_string(), c.content["status"].as_string(), c.content[("outcome", "result")].as_string(),
                             c.content[("outcome", "evaluation")].as_string(), c.created_at)
                      .join(latest, (c.doc_key == latest.c.doc_key) & (c.version == latest.c.version)).where(c.kind == campaigns.KIND)
                      .order_by(c.created_at.desc()).limit(31)).all()  # fmt: skip
    e = ResearchEvidence
    new, eligible = db.execute(select(func.count(), func.count().filter(e.learning_eligible.is_(True))).where(
        e.imported_at >= start, e.imported_at < end, e.data_authorization != "synthetic")).one()  # fmt: skip
    return {"campaigns": [{"key": k, "name": name, "status": status, "outcome": result, "evaluation": evaluation, "finished": status in campaigns.TERMINAL,
                           "changed_at": _iso(at)} for k, name, status, result, evaluation, at in rows[:30]], "complete": len(rows) <= 30,
            "new_evidence": int(new), "new_learning_evidence": int(eligible),
            "note": "status and outcome at the last change inside the session. Lessons are built on read from evidence: new_learning_evidence counts the "
                    "records that can give one."}  # fmt: skip


def _calendar(day: sp.Span) -> dict[str, Any]:
    from maq_api.research import econ_calendar
    from maq_api.scalping.session import no_entry_date
    from maq_api.services.market_context import COVERS, EVENT_NAMES

    opens = datetime.combine(day.day - timedelta(days=1), time(18), sp.NEW_YORK).astimezone(UTC)
    rule = market_status.PUBLISHED.get(day.day)
    out: dict[str, Any] = {"holiday": no_entry_date(day.day), "broker_hours": rule if rule is None or isinstance(rule, str) else f"early close {rule:%H:%M} New York",
                           "holiday_note": "a holiday's date alone blocks no entry; the broker's hours and the live market decide", "opens_at": _iso(opens), "closes_at": _iso(day.end)}
    live = econ_calendar.live()
    if not date.fromisoformat(live["covers_from"]) <= day.day < date.fromisoformat(live["covers_until"]):
        return {**out, "releases": None, "releases_note": "the calendar does not cover this date"}
    found = [(datetime.fromisoformat(e["utc"]), e["kind"]) for e in live["events"]]
    return {**out, "releases": [{"name": EVENT_NAMES[k], "at": _iso(at)} for at, k in found if day.start <= at < day.end], "covers": COVERS["reading"]}


def session_review_pack(call: Call, args: ReviewArgs) -> Any:
    ctx, now = call.ctx, datetime.now(UTC)
    try:
        day = sp.span(args.session or sp.latest_finished(now))
    except sp.PeriodRefused as error:
        raise _refuse("invalid_period", str(error)) from None
    if day.start > now:
        raise _refuse("invalid_period", "the session lies in the future")
    whole, period = PeriodArgs(), [day]
    out: dict[str, Any] = {"session": _covers(period)}
    _part(out, "market", lambda: _calendar(day))
    with _heavy(call), ctx.database.session() as db:
        allowed = config.stored(db)[0].permissions  # the pack belongs to "trading"; these two parts belong to other modules
        _part(out, "scalping", lambda: _scalping_period(db, period, whole), db)
        _part(out, "scalping_signals", lambda: _signals(db, period, whole), db)
        _part(out, "intraday", lambda: _intraday_trades(db, day.start, day.end, 1), db)
        _part(out, "analyses", lambda: _runs(db, day.start, day.end), db)
        _part(out, "agents", lambda: _availability(db, day.start, day.end), db)
        if allowed.system == config.OFF:
            out["system_events"] = {"unavailable": "permission_off"}
        else:
            _part(out, "system_events", lambda: _events(db, day.start, day.end, 25), db)
        if allowed.record == config.OFF:
            out["research"] = {"unavailable": "permission_off"}
        else:
            _part(out, "research", lambda: _research(db, day.start, day.end), db)
    out["unavailable"] = [{"part": k, "code": v["unavailable"]} for k, v in out.items() if isinstance(v, dict) and set(v) == {"unavailable"}]
    out["insufficient"] = _insufficient(out)
    for name, dropped, lists in (("scalping", ("by_session", "note", "filters", "period"), ("rows", "by_exit", "by_strategy_side")),
                                 ("scalping_signals", ("period",), ("rows", "not_filled", "refused_by_code")),
                                 ("intraday", ("page", "pages", "page_size", "by_instrument"), ("trades",)),
                                 ("system_events", (), ("events",)), ("research", (), ("campaigns",))):  # fmt: skip
        if name not in {u["part"] for u in out["unavailable"]}:
            out[name] = fit({k: v for k, v in out[name].items() if k not in dropped}, lists, PACK_SHARE[name])
    out["note"] = (f"{APART} The two ledgers are never added up. {R_NOTE}. Scalping costs: {COST_NOTE}. A part named in insufficient supports no conclusion; one in "
                   "unavailable was not read.")  # fmt: skip
    return out


#: bytes of each long part; with the small ones the pack stays below 40 kB
PACK_SHARE: Final = {"scalping": 13_000, "scalping_signals": 6_000, "intraday": 7_000, "system_events": 5_000, "research": 4_000}


def _insufficient(out: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every part with fewer than ``MIN_SAMPLE`` observations, with the number."""
    found: list[tuple[str, int]] = []
    if "totals" in out["scalping"]:
        reliable = [t for t in out["scalping"]["totals"] if t["evidence"] == "reliable"]
        found += [(f"scalping {t['protocol']} {t['experiment']} reliable", t["n"]) for t in reliable] or [("scalping reliable", 0)]
    if "results" in out["intraday"]:
        found.append(("intraday trades", out["intraday"]["results"]["n"]))
    if "runs" in out["analyses"]:
        found.append(("analyses", out["analyses"]["runs"]))
    return [{"part": name, "n": n, "needed": MIN_SAMPLE} for name, n in found if n < MIN_SAMPLE]

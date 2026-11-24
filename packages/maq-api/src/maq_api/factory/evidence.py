"""Strategy Factory SF-2: datasets and evidence records (append-only, hash-chained trials).

Evidence is stored as ``factory_trials`` rows whose ``kind`` starts with ``evidence_``; they are
never counted as strategy trials (the deflated Sharpe counts ``backtest`` kinds only). A
convention's ``requires`` is satisfied by the latest evidence of its kind for that version:

* C-01, C-02, C-03  <- ``evidence_indicators`` PASS (ATR: PASS or DOCUMENTED, never hidden)
* C-07              <- ``evidence_bid_basis`` PASS
* C-18              <- ``evidence_broker_costs`` RECORDED (commission from the operator's broker
                       source, swap from the MT5 export)
* C-16              <- computed by the backtest engine per trial (SF-2b): stays open here
* D-SF-9            <- ``evidence_timezone`` RECORDED: the broker's time-zone rule, from a closed
                       set, with its named source. Until then every dataset is TIMEZONE_UNVERIFIED
                       and no backtest may run (no GMT+2/GMT+3 assumption)

IC-2a (2026-11-23): evidence is per broker server. Every evidence row belongs to one server (the
``server`` of its dataset's export header, or ``settings.server`` for rows without a dataset) and
``status`` satisfies a requirement only with evidence of the same server: nothing measured on one
broker is ever counted for another. C-07 compares an export only with quotes of its own server:
the recorded gateway quotes when the active gateway account is on that server, or a tick export
of that server; otherwise C-07 is INCONCLUSIVE.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, BinaryIO

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    BrokerAccount,
    ConfigAuditEvent,
    FactoryDataset,
    FactoryStrategyVersion,
    FactoryTrial,
    MarketSnapshot,
)
from maq_api.factory import mt5_export
from maq_api.factory.spec import StrategySpec, load

COVERS = {"evidence_indicators": ("C-01", "C-02", "C-03"), "evidence_bid_basis": ("C-07",),
          "evidence_broker_costs": ("C-18",), "evidence_spread_profile": ("C-16",)}  # fmt: skip
SATISFIED = {"evidence_indicators": ("PASS",), "evidence_bid_basis": ("PASS",),
             "evidence_broker_costs": ("RECORDED",), "evidence_spread_profile": ("PASS",)}  # fmt: skip
# a profile is recorded with the operator's statement whether its quotes are the account type's
# executable prices; only a confirmed, complete profile is a PASS (C-16)
REPRESENTATIVENESS = ("confirmed", "unconfirmed")


class EvidenceError(ValueError):
    pass


SOURCE_MAX = 300  # the stored source text; longer details go into a report referenced by its hash


def _source(source: str, what: str) -> str:
    """The source text as given: never cut silently (a cut source can lose its evidence hash)."""
    clean = source.strip()
    if len(clean) < 5:
        raise EvidenceError(f"name the source of the {what}")
    if len(clean) > SOURCE_MAX:
        raise EvidenceError(f"the source is {len(clean)} characters; the limit is {SOURCE_MAX}: "
                            "shorten it and put the details in a report referenced by its sha256")  # fmt: skip
    return clean


def _spec(row: FactoryStrategyVersion) -> StrategySpec:
    """The version's specification, or a refusal when it is in a newer format than this build."""
    try:
        return load(row.spec)
    except ValidationError:
        raise EvidenceError(
            f"this build cannot read version {row.id[:12]} (a newer specification format)"
        ) from None


def _version(session: Session, version_id: str) -> FactoryStrategyVersion:
    row = session.get(FactoryStrategyVersion, version_id)
    if row is None:
        raise EvidenceError("unknown strategy version (register it first)")
    return row


def dataset_server(dataset: FactoryDataset | None) -> str | None:
    """The broker server of a registered dataset (its export header)."""
    if dataset is None:
        return None
    meta = (dataset.quality or {}).get("meta") or {}
    server = meta.get("server")
    return str(server) if server else None


def trial_server(session: Session, trial: FactoryTrial) -> str | None:
    if trial.dataset_id is not None:
        return dataset_server(session.get(FactoryDataset, trial.dataset_id))
    server = (trial.settings or {}).get("server")
    return str(server) if server else None


def gateway_server(session: Session) -> tuple[str | None, datetime | None]:
    """The server of the active DEMO account (the gateway records the quotes of this server) and
    when that account was last activated: quotes observed earlier may belong to another server."""
    row = session.scalars(select(BrokerAccount).where(
        BrokerAccount.is_active.is_(True), BrokerAccount.deleted_at.is_(None))).first()  # fmt: skip
    if row is None:
        return None, None
    since = session.scalars(select(ConfigAuditEvent.ts).where(
        ConfigAuditEvent.action == "broker_account.activated", ConfigAuditEvent.target_id == row.id)
        .order_by(ConfigAuditEvent.ts.desc()).limit(1)).first()  # fmt: skip
    return row.server, since


def _known_server(session: Session, server: str) -> str:
    """A server named on the command line must be the server of a registered dataset."""
    clean = server.strip()
    if not clean:
        raise EvidenceError("name the broker server (--server, as in the export header)")
    if not any(dataset_server(d) == clean for d in session.scalars(select(FactoryDataset))):
        raise EvidenceError(f"no registered dataset of server {clean!r} (record its export first)")
    return clean


def register_dataset(
    session: Session, export: mt5_export.Export, operator: str | None
) -> tuple[FactoryDataset, bool]:
    existing = session.get(FactoryDataset, export.sha256)
    if existing is not None:
        return existing, False
    report = mt5_export.quality(export)
    utc = mt5_export.utc_times(export)
    tf = export.meta["timeframe"].removeprefix("PERIOD_")
    row = FactoryDataset(
        id=export.sha256, instrument=export.meta["symbol"], timeframe=tf,
        source=f"mt5-export:{export.meta.get('company', '?')[:24]}/{export.meta.get('server', '?')[:24]}",
        first_bar=utc[0], last_bar=utc[-1], rows=export.rows,
        quality={**report, "meta": export.meta,
                 "utc_note": "first/last bar: server time minus the offset at the export, an "
                             "approximation until the time-zone rule is verified (TIMEZONE_UNVERIFIED)"},
        registered_by=operator,
    )  # fmt: skip
    session.add(row)
    session.flush()
    return row, True


def append_trial(session: Session, *, version_id: str, dataset_id: str | None, kind: str,
                 settings: dict[str, Any], result: dict[str, Any] | None, verdict: str) -> FactoryTrial:  # fmt: skip
    last = session.scalars(select(FactoryTrial).order_by(FactoryTrial.id.desc()).limit(1)).first()
    prev = last.row_hash if last else None
    created = datetime.now(UTC)
    body = json.dumps({"prev": prev, "version": version_id, "dataset": dataset_id, "kind": kind,
                       "settings": settings, "result": result, "verdict": verdict,
                       "created_at": created.isoformat()}, sort_keys=True, separators=(",", ":"), default=str)  # fmt: skip
    row = FactoryTrial(strategy_version_id=version_id, dataset_id=dataset_id, kind=kind,
                       settings=settings, result=result, verdict=verdict, created_at=created,
                       prev_hash=prev, row_hash=hashlib.sha256(body.encode()).hexdigest())  # fmt: skip
    session.add(row)
    session.flush()
    return row


def mt5_evidence(session: Session, version_id: str, data: bytes, operator: str | None, *,
                 ticks: bytes | BinaryIO | None = None, ticks_server: str | None = None) -> dict[str, Any]:  # fmt: skip
    """Register the export as a dataset and record the C-01/02/03 and C-07 evidence of its server.

    C-07 quotes: a tick export (``ticks``; the operator names its server, which must be the
    export's), else the recorded gateway quotes, but only when the active gateway account is on
    the export's server. Quotes of another broker are never compared (INCONCLUSIVE instead)."""
    _version(session, version_id)
    export = mt5_export.parse(data)
    server = (export.meta.get("server") or "").strip()
    if not server:
        raise EvidenceError(
            "the export header names no server (export it again with TechiFactoryExport)"
        )
    if ticks is not None and (ticks_server or "").strip() != server:
        raise EvidenceError(f"the tick file must come from the export's server {server!r} "
                            "(name it with --ticks-server)")  # fmt: skip
    # a tick file is evaluated in one streamed pass before anything is recorded (no full load)
    streamed = None
    if ticks is not None:
        stream = io.BytesIO(ticks) if isinstance(ticks, bytes) else ticks
        streamed = mt5_export.bid_basis_from_ticks(export, stream)
    dataset, created = register_dataset(session, export, operator)
    indicators = mt5_export.indicator_evidence(export)
    utc = mt5_export.utc_times(export)
    gateway, since = gateway_server(session)
    quotes: list[tuple[datetime, float, float]] = []
    if streamed is not None:
        source: dict[str, Any] = {"quotes_source": "tick_export", "quotes_server": server,
                                  "quotes_server_basis": "named by the operator for the tick file",
                                  "ticks": streamed[1]}  # fmt: skip
    elif gateway == server:
        query = select(MarketSnapshot).where(MarketSnapshot.instrument == export.meta["symbol"],
                                             MarketSnapshot.source == "mt5-gateway",
                                             MarketSnapshot.quote_time >= utc[0])  # fmt: skip
        if since is not None:  # only quotes recorded since this account was activated
            query = query.where(MarketSnapshot.observed_at >= since)
        quotes = [(q.quote_time, q.bid, q.ask) for q in session.scalars(query)]
        source = {"quotes_source": "mt5-gateway", "quotes_server": server,
                  "quotes_server_basis": "server of the active gateway account",
                  "gateway_quotes_since": since.isoformat() if since else None}  # fmt: skip
    else:
        quotes = []
        source = {"quotes_source": None, "quotes_server": None, "gateway_server": gateway}
    bid = streamed[0] if streamed is not None else mt5_export.bid_basis_evidence(export, quotes)
    if not quotes and streamed is None and gateway != server:
        bid = {**bid, "verdict": "INCONCLUSIVE",
               "reason": f"no quotes of server {server!r}: the gateway records {gateway!r}; "
                         "give a tick export of this server (never another broker's quotes)"}  # fmt: skip
    bid = {**bid, **source}
    ind_row = append_trial(session, version_id=version_id, dataset_id=dataset.id, kind="evidence_indicators",
                           settings={"tolerance": mt5_export.TOLERANCE, "operator": operator, "server": server},
                           result=indicators, verdict=indicators["verdict"])  # fmt: skip
    bid_row = append_trial(session, version_id=version_id, dataset_id=dataset.id, kind="evidence_bid_basis",
                           settings={"recent_days": 14, "operator": operator, "server": server,
                                     "quotes_source": source["quotes_source"]},
                           result=bid, verdict=bid["verdict"])  # fmt: skip
    return {"server": server,
            "dataset": {"id": dataset.id, "created": created, "rows": dataset.rows, "quality": dataset.quality},
            "indicators": {"trial": ind_row.id, **indicators}, "bid_basis": {"trial": bid_row.id, **bid}}  # fmt: skip


def broker_costs(session: Session, version_id: str, *, server: str, commission_per_lot: float,
                 currency: str, source: str, operator: str | None) -> FactoryTrial:  # fmt: skip
    """C-18 of one server: the operator's verified commission; the swap comes from the latest MT5
    export of the same server (never from another broker's export)."""
    _version(session, version_id)
    clean = _known_server(session, server)  # never a row under a mistyped (phantom) server
    if commission_per_lot < 0 or commission_per_lot > 1000:
        raise EvidenceError("commission per lot (round trip) must be 0..1000")
    source = _source(source, "commission (document, page, statement)")
    latest = next((d for d in session.scalars(
        select(FactoryDataset).order_by(FactoryDataset.registered_at.desc()))
        if dataset_server(d) == clean), None)  # fmt: skip
    meta = ((latest.quality or {}).get("meta") or {}) if latest else {}
    swap = {k: meta.get(k) for k in ("swap_mode", "swap_long", "swap_short", "swap_rollover3days")}
    verdict = "RECORDED" if latest is not None and swap["swap_long"] is not None else "INCOMPLETE"
    return append_trial(session, version_id=version_id, dataset_id=latest.id if latest else None,
                        kind="evidence_broker_costs",
                        settings={"commission_per_lot_round_trip": commission_per_lot, "currency": currency,
                                  "source": source, "operator": operator, "server": clean},
                        result={"swap": swap, "swap_source": "mt5 export header" if latest else None},
                        verdict=verdict)  # fmt: skip


def spread_profile_evidence(session: Session, version_id: str, lines: Iterable[bytes], *, server: str,
                            account_type: str, representativeness: str, source: str,
                            operator: str | None, markup: tuple[bytes, bytes] | None = None) -> FactoryTrial:  # fmt: skip
    """SF-2C, C-16: the execution-spread profile of ONE server and account type, streamed from an
    MT5 tick export or a live quote log of that server (never another broker's quotes)."""
    row = _version(session, version_id)
    spec = _spec(row)
    es = spec.costs.execution_spread
    if es is None:
        raise EvidenceError("this version has no costs.execution_spread (a v0.3 file is needed)")
    if account_type != es.account_type:
        raise EvidenceError(f"the version models a {es.account_type} account, not {account_type!r}")
    clean = _known_server(session, server)
    if representativeness not in REPRESENTATIVENESS:
        raise EvidenceError(f"representativeness must be one of {', '.join(REPRESENTATIVENESS)}")
    source = _source(source, "quotes (terminal, account type, how exported)")
    from maq_api.factory import spread_profile

    try:
        built = spread_profile.build(
            lines, pre_break_minutes=es.session_windows.pre_break_minutes,
            post_open_minutes=es.session_windows.post_open_minutes,
            min_trading_days=es.calibration.min_trading_days,
            min_minutes_per_hour=es.calibration.min_minutes_per_hour,
        )  # fmt: skip
    except spread_profile.ProfileError as error:
        raise EvidenceError(str(error)) from None
    markup_files = None
    if markup is not None:
        # C-16 (operator decision 2026-11-24): the account type's profile = the base history profile
        # + the markup MEASURED between a live log of the account and the history of the same period
        live, history = markup
        markup_files = {"live_log_sha256": hashlib.sha256(live).hexdigest(),
                        "history_sha256": hashlib.sha256(history).hexdigest()}  # fmt: skip
        try:
            measured = spread_profile.measure_markup(io.BytesIO(live), io.BytesIO(history))
            built = spread_profile.apply_markup(built, measured)
        except spread_profile.ProfileError as error:
            raise EvidenceError(f"markup refused: {error}") from None
    if not built["complete"]:
        verdict = "FAIL"
    elif representativeness == "confirmed":
        verdict = "PASS"
    else:
        verdict = "RECORDED"  # complete, but not confirmed as the account's executable prices
    return append_trial(session, version_id=version_id, dataset_id=None, kind="evidence_spread_profile",
                        settings={"server": clean, "account_type": account_type,
                                  "representativeness": representativeness,
                                  "calibration_source": es.calibration.source,
                                  "markup_files": markup_files,
                                  "source": source, "operator": operator},
                        result=built, verdict=verdict)  # fmt: skip


def latest_spread_profile(session: Session, version_id: str, server: str) -> FactoryTrial | None:
    """The latest PASS profile of ``server`` for ``version_id`` (what an engine run may use)."""
    rows = session.scalars(select(FactoryTrial).where(
        FactoryTrial.strategy_version_id == version_id, FactoryTrial.kind == "evidence_spread_profile",
        FactoryTrial.verdict == "PASS").order_by(FactoryTrial.id.desc()))  # fmt: skip
    return next((r for r in rows if (r.settings or {}).get("server") == server), None)


# the broker server's rule: a fixed offset, or GMT+2 / GMT+3 switching on the US or EU DST dates
TIMEZONE_RULES = ("fixed_utc", *(f"fixed_{s}{h:02d}" for s in "+-" for h in range(1, 13)),
                  "gmt2_gmt3_us_dst", "gmt2_gmt3_eu_dst")  # fmt: skip


def timezone_rule(session: Session, version_id: str, *, server: str, rule: str, source: str,
                  operator: str | None) -> FactoryTrial:  # fmt: skip
    """D-SF-9 of one server: its time-zone rule with the source that states it."""
    _version(session, version_id)
    clean = _known_server(session, server)
    if rule not in TIMEZONE_RULES:
        raise EvidenceError(f"rule must be one of {', '.join(TIMEZONE_RULES)}")
    source = _source(source, "rule (broker document, support answer, date)")
    return append_trial(session, version_id=version_id, dataset_id=None, kind="evidence_timezone",
                        settings={"rule": rule, "source": source, "operator": operator,
                                  "server": clean},
                        result={"status": "TIMEZONE_VERIFIED"}, verdict="RECORDED")  # fmt: skip


def _scoped(spec: Any, trials: list[FactoryTrial]) -> dict[str, Any]:
    """The requirements of ``spec`` against the evidence rows of ONE server."""
    latest: dict[str, FactoryTrial] = {}
    for t in trials:
        latest[t.kind] = t
    satisfied: dict[str, dict[str, Any]] = {}
    for kind, ids in COVERS.items():
        found = latest.get(kind)
        if found is not None and found.verdict in SATISFIED[kind]:
            for cid in ids:
                satisfied[cid] = {"trial": found.id, "kind": kind, "verdict": found.verdict,
                                  "at": found.created_at.isoformat()}  # fmt: skip
    open_items = [f"{c.id} needs evidence: {r}" for c in spec.conventions for r in (c.requires or [])
                  if c.id not in satisfied]  # fmt: skip
    tz = latest.get("evidence_timezone")
    if tz is None or tz.verdict != "RECORDED":
        open_items.append(
            "D-SF-9 TIMEZONE_UNVERIFIED: the broker server time-zone rule is not recorded"
        )
    timezone = (
        {"status": "TIMEZONE_VERIFIED", "rule": tz.settings.get("rule"), "trial": tz.id}
        if (tz is not None and tz.verdict == "RECORDED")
        else {"status": "TIMEZONE_UNVERIFIED"}
    )
    return {"satisfied": satisfied, "open": open_items, "timezone": timezone}


def status(session: Session, version_id: str, server: str | None = None) -> dict[str, Any]:
    """Which ``requires`` are satisfied, per broker server, and what still blocks a backtest.

    ``by_server`` holds one entry per server with evidence. With ``server`` the top level is that
    server's status; without it the top level is the only server's status, and with several
    servers it satisfies nothing (evidence of different brokers is never merged)."""
    row = _version(session, version_id)
    spec = _spec(row)
    trials = list(session.scalars(select(FactoryTrial).where(
        FactoryTrial.strategy_version_id == version_id, FactoryTrial.kind.startswith("evidence_"))
        .order_by(FactoryTrial.id)))  # fmt: skip
    servers: dict[str | None, list[FactoryTrial]] = {}
    for t in trials:
        servers.setdefault(trial_server(session, t), []).append(t)
    unresolved = [
        f"{c.id} unresolved: {c.topic}" for c in spec.conventions if c.status == "unresolved"
    ]
    by_server = {s: {**_scoped(spec, ts), "evidence_rows": len(ts)}
                 for s, ts in servers.items() if s is not None}  # fmt: skip
    for scoped in by_server.values():
        scoped["backtest_ready"] = not unresolved and not scoped["open"]
    if server is not None:
        top = by_server.get(server) or _scoped(spec, [])
    elif len(by_server) == 1:
        server, top = next(iter(by_server.items()))
    elif not by_server:
        top = _scoped(spec, [])
    else:
        top = {"satisfied": {}, "timezone": {"status": "PER_SERVER"},
               "open": ["evidence is per broker server: see by_server"]}  # fmt: skip
    open_all = unresolved + top["open"]
    return {"version_id": version_id, "server": server, "satisfied": top["satisfied"],
            "open": open_all, "timezone": top["timezone"],
            "backtest_ready": not open_all,
            "ready_servers": sorted(s for s, v in by_server.items() if v["backtest_ready"]),
            "by_server": {s: {k: v[k] for k in ("satisfied", "open", "timezone", "backtest_ready", "evidence_rows")}
                          for s, v in sorted(by_server.items())},
            "unscoped_evidence_rows": len(servers.get(None, [])),
            "evidence": [{"trial": t.id, "kind": t.kind, "verdict": t.verdict, "dataset": t.dataset_id,
                          "server": trial_server(session, t), "at": t.created_at.isoformat()}
                         for t in trials]}  # fmt: skip

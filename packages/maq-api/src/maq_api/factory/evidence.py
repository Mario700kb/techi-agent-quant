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

import copy
import hashlib
import io
import json
import math
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, BinaryIO, Final

from pydantic import ValidationError
from sqlalchemy import select, text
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
from maq_api.factory.reads import Reads
from maq_api.factory.spec import StrategySpec, load
from maq_api.market_provenance import GATEWAY_SOURCE, server_clause
from maq_markets.backtest.metrics import deflated_sharpe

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


#: H1-D1 G2: the factory dataset's UTC bar times are approximate (server time minus the offset at the export, until
#: the time-zone rule is verified): the validation-span check widens the export by this margin on both sides
SPAN_MARGIN: Final = timedelta(hours=3)


def validation_span_guard(export: mt5_export.Export) -> None:
    """H1-D1 G2 (operator direction 2026-12-08): an export that touches a validation (V) span is never a factory
    dataset. Factory backtests and the market-research snapshot read its first 60 % as in-sample and the snapshot
    reaches the AI generator, so V data would become development data. Refused before anything is recorded."""
    from maq_api.research import spans

    if not export.time:
        return
    utc = mt5_export.utc_times(export)
    lo = utc[0] - SPAN_MARGIN
    hi = utc[-1] + timedelta(minutes=export.timeframe_minutes) + SPAN_MARGIN
    # the register's instrument, whatever the broker calls its symbol (fail closed: a suffixed symbol is still gold)
    touched = spans.validation_spans_touched(lo, hi, "XAUUSD")
    if touched:
        raise EvidenceError(
            f"the export ({utc[0].isoformat()} .. {utc[-1].isoformat()} UTC, +-3 h) touches the validation span "
            f"{', '.join(touched)} (OD-18, H1-D1): never a factory dataset; validation data are registered only "
            "through the A6 register (maq-api research-data)"
        )


def register_dataset(
    session: Session, export: mt5_export.Export, operator: str | None
) -> tuple[FactoryDataset, bool]:
    # H1-D1 G2: before the existing-row shortcut (the same bytes are refused too)
    validation_span_guard(export)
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


CHAIN_LOCK = 724_001  # PostgreSQL transaction-level advisory lock serialising chain appends
# v03.4.3: the JSON that is hashed must be exactly what PostgreSQL JSONB gives back. JSONB stores
# numbers as numeric, so -0.0 comes back as 0.0 and an integral float of magnitude >= 1e16 (written
# by Python as 1e+16) comes back as an integer (verified on PostgreSQL 18.7). Every other number,
# string, boolean and null round-trips unchanged. Non-finite numbers are refused (JSONB rejects them).
CANONICAL_NUMBERS = "techi-json-numbers/1"


def canonical(value: Any) -> Any:
    """The JSONB round-trip form of evidence data (applied before hashing AND storing)."""
    if isinstance(value, bool) or value is None or isinstance(value, int | str):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise EvidenceError("a non-finite number cannot be recorded as evidence")
        if value == 0.0:
            return 0.0  # also -0.0
        if abs(value) >= 1e16 and value.is_integer():
            return int(value)
        return value
    if isinstance(value, dict):
        return {str(k): canonical(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [canonical(v) for v in value]
    return value  # anything else is serialised with default=str, as before


def _iso(created: datetime) -> str:
    """created_at in UTC (a tz-aware value read back in another session time zone hashes the same)."""
    return (created.astimezone(UTC) if created.tzinfo else created).isoformat()


def append_trial(session: Session, *, version_id: str, dataset_id: str | None, kind: str,
                 settings: dict[str, Any], result: dict[str, Any] | None, verdict: str) -> FactoryTrial:  # fmt: skip
    if session.get_bind().dialect.name == "postgresql":
        # two concurrent writers would read the same head and fork the chain (N-4): the lock
        # makes the second wait until the first commits, then it reads the new head
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": CHAIN_LOCK})
    last = session.scalars(select(FactoryTrial).order_by(FactoryTrial.id.desc()).limit(1)).first()
    prev = last.row_hash if last else None
    created = datetime.now(UTC)
    settings, result = canonical(settings), canonical(result)  # stored == hashed (v03.4.3)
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
    validation_span_guard(export)  # H1-D1 G2: before a tick file or a quote is read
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
        # v03.4.8 F-02: only quotes whose recorded provenance is this server (rows of unknown
        # provenance, recorded before migration 0013, never count), and still only since the
        # account was activated
        query = select(MarketSnapshot).where(MarketSnapshot.instrument == export.meta["symbol"],
                                             MarketSnapshot.source == GATEWAY_SOURCE,
                                             server_clause(server),
                                             MarketSnapshot.quote_time >= utc[0])  # fmt: skip
        if since is not None:  # only quotes recorded since this account was activated
            query = query.where(MarketSnapshot.observed_at >= since)
        quotes = [(q.quote_time, q.bid, q.ask) for q in session.scalars(query)]
        source = {"quotes_source": "mt5-gateway", "quotes_server": server,
                  "quotes_server_basis": "server of the active gateway account",
                  "quotes_provenance": "market_snapshots.broker_server",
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


class _Inherited:
    """An INHERITED row seen as its source kind (Phase C): it satisfies exactly what its source
    satisfied, only because every applicability check of that row held."""

    def __init__(self, row: FactoryTrial) -> None:
        settings = row.settings or {}
        self.id, self.created_at = row.id, row.created_at
        self.kind = str(settings.get("source_kind"))
        self.verdict = settings.get("source_verdict")
        self.settings = {"rule": settings.get("rule"), "inherited_from": settings.get("source_row")}


def _scoped(spec: Any, trials: list[FactoryTrial]) -> dict[str, Any]:
    """The requirements of ``spec`` against the evidence rows of ONE server."""
    latest: dict[str, Any] = {}
    for t in trials:
        if t.kind == "evidence_inherited":
            if t.verdict == "INHERITED" and all(
                ((t.settings or {}).get("checks") or {"none": False}).values()
            ):
                proxy = _Inherited(t)
                latest[proxy.kind] = proxy
            continue  # a REFUSED inheritance satisfies nothing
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


def status(session: Session, version_id: str, server: str | None = None, reads: Reads | None = None) -> dict[str, Any]:
    """Which ``requires`` are satisfied, per broker server, and what still blocks a backtest.

    ``by_server`` holds one entry per server with evidence. With ``server`` the top level is that
    server's status; without it the top level is the only server's status, and with several
    servers it satisfies nothing (evidence of different brokers is never merged)."""
    row = _version(session, version_id)
    spec = _spec(row)
    trials = [t for t in reads.trials_of.get(version_id, []) if t.kind.startswith("evidence_")] if reads is not None else list(
        session.scalars(select(FactoryTrial).where(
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


# --------------------------------------------------------------------------- backtest trials
# A backtest trial (the JSON of ``backtest.run_trial`` + the runner's ``inputs``) is recorded once,
# verbatim, as a ``factory_trials`` row of kind ``backtest``: failures included, never rewritten.
# Every recorded run counts towards N of the deflated Sharpe of later trials of the same strategy.
BACKTEST_KIND = "backtest"
TRIAL_KEYS = ("version_id", "server", "dataset", "profile_sha256", "spec_sha256", "code_commit", "rule",
              "split", "runs", "verdict", "trials_counted", "label", "holdout", "inputs")  # fmt: skip
TRIAL_EVIDENCE = {"indicators": ("evidence_indicators", ("PASS",)),
                  "bid_basis": ("evidence_bid_basis", ("PASS",)),
                  "timezone": ("evidence_timezone", ("RECORDED",)),
                  "costs": ("evidence_broker_costs", ("RECORDED",)),
                  "spread_profile": ("evidence_spread_profile", ("PASS",))}  # fmt: skip
GATE_KEYS = ("G1_expectancy", "G2_benchmark", "G3_drawdown", "G4_dsr", "G5_trades")
MIN_DSR = 0.95  # G4; equal to protocol.GATES["min_dsr"] (pinned by a test on the engine branch)


def _body_hash(row: FactoryTrial, settings: Any, result: Any) -> str:
    body = json.dumps({"prev": row.prev_hash, "version": row.strategy_version_id, "dataset": row.dataset_id,
                       "kind": row.kind, "settings": settings, "result": result, "verdict": row.verdict,
                       "created_at": _iso(row.created_at)}, sort_keys=True, separators=(",", ":"), default=str)  # fmt: skip
    return hashlib.sha256(body.encode()).hexdigest()


def _row_hash(row: FactoryTrial) -> str:
    return _body_hash(row, row.settings, row.result)


# --------------------------------------------------------------------------- chain attestation (v03.4.3)
ATTESTATION_KIND = "chain_attestation"
ATTESTATION_METHOD = (
    "techi-chain-attestation/1: signed zero only. The attested row is recomputed with each listed path "
    "set back from the persisted 0.0 to the original -0.0 (and nothing else); the result must equal the "
    "row's stored row_hash. Bound to the official artifact by its sha256 (the row's settings.trial_sha256)."
)


def _differences(
    original: Any, stored: Any, path: tuple[Any, ...] = ()
) -> Iterable[tuple[tuple[Any, ...], Any, Any]]:
    if isinstance(original, dict) and isinstance(stored, dict):
        for key in sorted(set(original) | set(stored), key=str):
            yield from _differences(original.get(key), stored.get(key), (*path, key))
    elif isinstance(original, list) and isinstance(stored, list) and len(original) == len(stored):
        for i, (a, b) in enumerate(zip(original, stored, strict=True)):
            yield from _differences(a, b, (*path, i))
    elif (type(original) is not type(stored) or original != stored
          or (isinstance(original, float) and math.copysign(1.0, original) != math.copysign(1.0, stored))):  # fmt: skip
        yield path, original, stored


def _is_negative_zero(v: Any) -> bool:
    return isinstance(v, float) and v == 0.0 and math.copysign(1.0, v) < 0


def _is_positive_zero(v: Any) -> bool:
    return (
        isinstance(v, int | float)
        and not isinstance(v, bool)
        and v == 0
        and math.copysign(1.0, float(v)) > 0
    )


def _with_corrections(row: FactoryTrial, corrections: list[dict[str, Any]]) -> str | None:
    """The row hash with every attested signed-zero correction applied, or None if any is invalid."""
    parts = {"settings": copy.deepcopy(row.settings), "result": copy.deepcopy(row.result)}
    for c in corrections:
        path = c.get("path") or []
        if (
            c.get("original") != "-0.0"
            or c.get("persisted") != "0.0"
            or len(path) < 2
            or path[0] not in parts
        ):
            return None
        node: Any = parts[path[0]]
        try:
            for key in path[1:-1]:
                node = node[key]
            if not _is_positive_zero(node[path[-1]]):
                return None
            node[path[-1]] = -0.0
        except (KeyError, IndexError, TypeError):
            return None
    return _body_hash(row, parts["settings"], parts["result"])


def _attestation_matches(row: FactoryTrial, att: dict[str, Any]) -> bool:
    corrections = att.get("corrections") or []
    return bool(corrections and att.get("method") == ATTESTATION_METHOD and att.get("attested_row") == row.id
                and att.get("attested_row_hash") == row.row_hash and att.get("attested_prev_hash") == row.prev_hash
                and _with_corrections(row, corrections) == row.row_hash)  # fmt: skip


def verify_chain(
    session: Session, *, pending: dict[int, dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Every ``factory_trials`` row links to the one before it and still hashes to its
    ``row_hash`` (read-only). ``first_bad`` is the id of the first row that does not.

    v03.4.3: a row that does not recompute is accepted ONLY when a later ``chain_attestation`` row
    names it and the attested signed-zero corrections reproduce its stored hash exactly; such rows are
    listed under ``attested``. ``pending`` simulates an attestation before it is appended."""
    rows = list(session.scalars(select(FactoryTrial).order_by(FactoryTrial.id)))
    attestations: dict[int, tuple[float, dict[str, Any]]] = {}
    for row in rows:
        if row.kind == ATTESTATION_KIND:
            target = (row.settings or {}).get("attested_row")
            if not isinstance(target, int) or target in attestations:
                return {"rows": len(rows), "ok": False, "first_bad": row.id, "head": None}
            attestations[target] = (row.id, row.settings or {})
    for target, att in (pending or {}).items():
        attestations.setdefault(target, (math.inf, att))
    prev: str | None = None
    attested: list[int] = []
    for row in rows:
        if row.prev_hash != prev:
            return {"rows": len(rows), "ok": False, "first_bad": row.id, "head": None}
        if _row_hash(row) != row.row_hash:
            found = attestations.get(row.id)
            if found is None or found[0] <= row.id or not _attestation_matches(row, found[1]):
                return {"rows": len(rows), "ok": False, "first_bad": row.id, "head": None}
            attested.append(row.id)
        prev = row.row_hash
    out: dict[str, Any] = {"rows": len(rows), "ok": True, "first_bad": None, "head": prev}
    if attested:
        out["attested"] = attested
    return out


def attest_signed_zero(session: Session, row_id: int, artifact: bytes, *, artifact_sha256: str,
                       authorization: str, operator: str | None) -> dict[str, Any]:  # fmt: skip
    """Append ONE attestation for a row whose stored JSON lost the sign of a zero in PostgreSQL JSONB.

    Refused unless: the row exists and does not recompute; it carries the sha256 of an official
    artifact and the given artifact has exactly that sha; the ONLY differences between the artifact and
    the stored result are -0.0 (artifact) versus 0 (stored); those corrections reproduce the stored
    row_hash; the chain's first failure is this row and, with the attestation, the whole chain verifies;
    no attestation for the row exists; an explicit authorization text is given. The original row is
    never changed; the attestation is a new chain row (one transaction; any failure rolls back)."""
    if len(authorization.strip()) < 20:
        raise EvidenceError(
            "an explicit operator authorization text is required (at least 20 characters)"
        )
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": CHAIN_LOCK})
    row = session.get(FactoryTrial, row_id)
    if row is None:
        raise EvidenceError(f"no evidence row {row_id}")
    for other in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == ATTESTATION_KIND)):
        if (other.settings or {}).get("attested_row") == row_id:
            raise EvidenceError(f"row {row_id} is already attested (row {other.id})")
    if _row_hash(row) == row.row_hash:
        raise EvidenceError(f"row {row_id} recomputes to its stored hash: nothing to attest")
    sha = hashlib.sha256(artifact).hexdigest()
    bound = (row.settings or {}).get("trial_sha256")
    if not bound or sha != artifact_sha256.strip().lower() or sha != bound:
        raise EvidenceError(
            "the artifact is not the official artifact of this row (sha256 differs from the row's trial_sha256)"
        )
    try:
        original = json.loads(artifact)
    except ValueError:
        raise EvidenceError("the artifact is not JSON") from None
    corrections, unexpected = [], []
    for path, a, b in _differences(original, row.result):
        if _is_negative_zero(a) and _is_positive_zero(b):
            corrections.append({"path": ["result", *path], "original": "-0.0", "persisted": "0.0"})
        else:
            unexpected.append(["result", *path])
    if unexpected:
        raise EvidenceError(
            f"{len(unexpected)} difference(s) other than a signed zero, e.g. {unexpected[:3]}: not attestable"
        )
    if not corrections:
        raise EvidenceError(
            "the stored result equals the artifact: the mismatch is elsewhere, not attestable"
        )
    if _with_corrections(row, corrections) != row.row_hash:
        raise EvidenceError(
            "the signed-zero corrections do not reproduce the stored row_hash: not attestable"
        )
    before = verify_chain(session)
    if before["ok"] or before["first_bad"] != row_id:
        raise EvidenceError(f"the chain's first failure is {before['first_bad']}, not row {row_id}")
    settings = {"attested_row": row_id, "attested_row_hash": row.row_hash, "attested_prev_hash": row.prev_hash,
                "artifact_sha256": sha, "artifact_binding": "settings.trial_sha256 of the attested row",
                "corrections": corrections, "method": ATTESTATION_METHOD, "canonical_numbers": CANONICAL_NUMBERS,
                "verification": {"recomputed_as_stored": _row_hash(row), "recomputed_with_corrections": row.row_hash,
                                 "other_differences": 0},
                "authorization": authorization.strip()[:SOURCE_MAX], "recorded_by": operator}  # fmt: skip
    if not _attestation_matches(row, settings):
        raise EvidenceError("the attestation does not verify against the row")
    simulated = verify_chain(session, pending={row_id: settings})
    if not simulated["ok"]:
        raise EvidenceError(
            f"with the attestation the chain still fails at row {simulated['first_bad']}: not attestable"
        )
    new = append_trial(session, version_id=row.strategy_version_id, dataset_id=row.dataset_id,
                       kind=ATTESTATION_KIND, settings=settings, result=None, verdict="ATTESTED")  # fmt: skip
    after = verify_chain(session)
    if not after["ok"] or after.get("attested") != [row_id]:
        raise EvidenceError("the chain does not verify after the attestation: rolled back")
    return {
        "attestation_row": new.id,
        "row_hash": new.row_hash,
        "attested_row": row_id,
        "corrections": corrections,
        "artifact_sha256": sha,
        "chain_before": before,
        "chain_after": after,
    }


def _run_verdict(gates: dict[str, Any]) -> str:
    return "INCONCLUSIVE" if not gates["G5_trades"] else ("PASS" if all(gates.values()) else "FAIL")


def runs_fingerprint(trial: dict[str, Any]) -> str:
    """The evaluation itself (version, dataset, profile and every run's digests): the same
    evaluation under other file bytes has the same fingerprint (a duplicate)."""
    body = {"version": trial["version_id"], "dataset": trial["dataset"], "profile": trial["profile_sha256"],
            "runs": sorted((str(r["scenario"]), float(r["slippage"]), r["digest"]["in_sample"],
                            r["digest"]["out_of_sample"]) for r in trial["runs"])}  # fmt: skip
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


DERIVED_METHOD = "techi-aggregate/1"


def derived_settings(trial: dict[str, Any]) -> dict[str, Any]:
    """v03.4.7: what a recorded trial's settings keep of a derived-bar trial (empty for an M5 trial, whose
    settings are unchanged), so an audit can separate the timeframes without reading the result."""
    d = trial.get("derived")
    if not isinstance(d, dict):
        return {}
    return {"timeframe": d.get("timeframe"), "source_timeframe": d.get("source_timeframe"),
            "method": d.get("method"), "bars_sha256": d.get("bars_sha256"),
            "broker_verified": d.get("broker_verified")}  # fmt: skip


def _timeframe_problems(
    trial: dict[str, Any], dataset: FactoryDataset, row: FactoryStrategyVersion
) -> list[str]:
    """The dataset must be of the version's instrument and timeframe; v03.4.7: an M15/H1 version may use an
    M5 dataset only through a derived-bar trial (``backtest.trial_bars``: techi-aggregate/1, not
    broker-verified), and an M5 version never through one."""
    derived = trial.get("derived")
    if dataset.instrument != row.instrument:
        return [f"the dataset is {dataset.instrument}, the version {row.instrument}"]
    if derived is None:
        if dataset.timeframe != row.timeframe:
            return [f"the dataset is {dataset.instrument} {dataset.timeframe}, the version "
                    f"{row.instrument} {row.timeframe}"]  # fmt: skip
        return []
    ok = (isinstance(derived, dict) and dataset.timeframe == "M5" and row.timeframe in ("M15", "H1")
          and derived.get("method") == DERIVED_METHOD and derived.get("source_timeframe") == "M5"
          and derived.get("timeframe") == row.timeframe == trial.get("timeframe")
          and derived.get("broker_verified") is False
          and isinstance(derived.get("bars_sha256"), str) and len(derived["bars_sha256"]) == 64)  # fmt: skip
    if not ok:
        return [f"a derived-bar trial needs an M5 dataset, an M15/H1 version and {DERIVED_METHOD} provenance "
                f"(dataset {dataset.timeframe}, version {row.timeframe})"]  # fmt: skip
    return []


def _check_trial(session: Session, version_id: str, trial: dict[str, Any]) -> list[str]:
    """Every reason the trial cannot be recorded (empty: it can)."""
    problems = [f"missing {k}" for k in TRIAL_KEYS if k not in trial]
    if problems:
        return problems
    if not (trial["version_id"] == trial["spec_sha256"] == version_id):
        problems.append("the trial's version / spec hash is not --version")
    if not str(trial["holdout"]).startswith("not evaluated"):
        problems.append("a backtest trial never contains the hold-out (a hold-out run is separate)")
    row = session.get(FactoryStrategyVersion, version_id)
    server = str(trial["server"])
    dataset = session.get(FactoryDataset, str(trial["dataset"]))
    if dataset is None:
        problems.append("the trial's dataset is not registered")
    else:
        if dataset_server(dataset) != server:
            problems.append(f"the dataset is of server {dataset_server(dataset)!r}, not {server!r}")
        if row is not None:
            problems += _timeframe_problems(trial, dataset, row)
    used = (trial["inputs"] or {}).get("evidence_trials") or {}
    for name, (kind, verdicts) in TRIAL_EVIDENCE.items():
        ev = session.get(FactoryTrial, used.get(name)) if isinstance(used.get(name), int) else None
        if ev is None:
            problems.append(f"evidence {name}: row {used.get(name)!r} not found")
            continue
        if ev.strategy_version_id != version_id or ev.kind != kind or ev.verdict not in verdicts:
            problems.append(
                f"evidence {name}: row {ev.id} is {ev.kind} {ev.verdict} of another version or kind"
            )
        if trial_server(session, ev) != server:
            problems.append(
                f"evidence {name}: row {ev.id} belongs to server {trial_server(session, ev)!r}"
            )
        if name == "indicators" and ev.dataset_id != trial["dataset"]:
            problems.append("evidence indicators: recorded on another dataset than the trial's")
        if (
            name == "spread_profile"
            and (ev.result or {}).get("profile_sha256") != trial["profile_sha256"]
        ):
            problems.append("evidence spread_profile: another profile than the trial's")
        if name == "timezone" and (ev.settings or {}).get("rule") != trial["rule"]:
            problems.append("evidence timezone: another rule than the trial's")
    if not status(session, version_id, server)["backtest_ready"]:
        problems.append(f"the version is not backtest-ready on {server!r}")
    runs = trial["runs"]
    if not isinstance(runs, list) or not runs:
        return [*problems, "the trial has no runs"]
    for i, r in enumerate(runs, 1):
        gates = r.get("gates") or {}
        digest = r.get("digest") or {}
        if sorted(gates) != sorted(GATE_KEYS) or r.get("verdict") != _run_verdict(gates):
            problems.append(f"run {i}: its verdict does not follow its gates")
        if not all(
            isinstance(digest.get(k), str) and len(digest[k]) == 64
            for k in ("in_sample", "out_of_sample")
        ):
            problems.append(f"run {i}: digests missing")
        oos = r.get("out_of_sample") or {}
        if not all(
            isinstance(oos.get(k), int | float)
            for k in ("daily_sharpe", "days", "skew", "kurtosis")
        ):
            problems.append(f"run {i}: no out-of-sample daily Sharpe, days, skew or kurtosis")
    gated = [r for r in runs if r.get("gate")]
    expected = ("INCONCLUSIVE" if any(r.get("verdict") == "INCONCLUSIVE" for r in gated)
                else "PASS" if gated and all(r.get("verdict") == "PASS" for r in gated) else "FAIL")  # fmt: skip
    if trial["verdict"] != expected:
        problems.append(
            f"the trial verdict {trial['verdict']!r} does not follow its gate runs ({expected})"
        )
    if not isinstance(trial["trials_counted"], int) or trial["trials_counted"] < len(runs):
        problems.append("trials_counted is smaller than the number of runs")
    return problems


def _trial_verdict(runs: list[dict[str, Any]]) -> str:
    gated = [r for r in runs if r.get("gate")]
    return ("INCONCLUSIVE" if any(r["verdict"] == "INCONCLUSIVE" for r in gated)
            else "PASS" if gated and all(r["verdict"] == "PASS" for r in gated) else "FAIL")  # fmt: skip


def corrected_dsr(trial: dict[str, Any], prior: list[float]) -> dict[str, Any]:
    """E-1 evidence: every run deflated with N = ``prior`` (every earlier recorded backtest run of
    the strategy) + ALL runs of this trial; G4, each run verdict and the trial verdict follow. The
    trial file itself is never changed: this is stored beside it."""
    sharpes = [*prior, *(float(r["out_of_sample"]["daily_sharpe"]) for r in trial["runs"])]
    runs = []
    for r in trial["runs"]:
        o = r["out_of_sample"]
        dsr = deflated_sharpe(
            float(o["daily_sharpe"]),
            sharpes,
            int(o["days"]),
            float(o["skew"]),
            float(o["kurtosis"]),
        )
        gates = {**r["gates"], "G4_dsr": dsr >= MIN_DSR}
        runs.append({"scenario": r["scenario"], "slippage": r["slippage"], "gate": bool(r.get("gate")),
                     "recorded_dsr": r.get("dsr"), "recorded_n": r.get("trial_count"),
                     "dsr": round(dsr, 12), "G4_dsr": gates["G4_dsr"], "verdict": _run_verdict(gates)})  # fmt: skip
    return {"method": "deflated Sharpe (Bailey & Lopez de Prado), daily OOS Sharpe, skew, kurtosis; "
                      "N = every recorded backtest run of the strategy id before this trial + all runs of it",
            "n": len(sharpes), "prior_runs": len(prior), "min_dsr": MIN_DSR, "runs": runs,
            "trial_verdict": _trial_verdict(runs)}  # fmt: skip


def research_accounting(session: Session, strategy_id: str) -> dict[str, Any]:
    """Cumulative multiple-testing accounting of a strategy id: recorded backtest trials and runs."""
    ids = set(session.scalars(select(FactoryStrategyVersion.id).where(
        FactoryStrategyVersion.strategy_id == strategy_id)))  # fmt: skip
    rows = [t for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == BACKTEST_KIND))
            if t.strategy_version_id in ids]  # fmt: skip
    return {"strategy_id": strategy_id, "backtest_trials": len(rows),
            "backtest_runs": sum(len((t.result or {}).get("runs", [])) for t in rows),
            "verdicts": {v: sum(1 for t in rows if t.verdict == v) for v in sorted({t.verdict for t in rows})}}  # fmt: skip


def record_backtest_trial(session: Session, version_id: str, raw: bytes, *, expected_sha256: str,
                          source: str, operator: str | None) -> tuple[FactoryTrial, dict[str, Any]]:  # fmt: skip
    """Record one backtest trial file verbatim (kind ``backtest``), after the checks: the file's
    sha256 is the one the operator names; the version, dataset, server and evidence rows are the
    recorded ones; every verdict follows its gates; the chain is intact; and neither this file nor
    the same evaluation (``runs_fingerprint``) is recorded already. Refuses with every problem."""
    _version(session, version_id)
    sha = hashlib.sha256(raw).hexdigest()
    if sha != expected_sha256.strip().lower():
        raise EvidenceError(f"the file's sha256 is {sha}, not the one named (--trial-sha256)")
    try:
        trial = json.loads(raw)
    except ValueError:
        raise EvidenceError("the trial file is not JSON") from None
    if not isinstance(trial, dict):
        raise EvidenceError("the trial file is not a trial object")
    clean_source = _source(source, "trial approval")
    problems = _check_trial(session, version_id, trial)
    if problems:
        raise EvidenceError("; ".join(problems))
    fingerprint = runs_fingerprint(trial)
    for old in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == BACKTEST_KIND)):
        settings = old.settings or {}
        if settings.get("trial_sha256") == sha:
            raise EvidenceError(f"this trial file is already recorded (row {old.id})")
        if settings.get("runs_fingerprint") == fingerprint:
            raise EvidenceError(f"the same evaluation is already recorded (row {old.id})")
    chain = verify_chain(session)
    if not chain["ok"]:
        raise EvidenceError(
            f"the factory_trials chain is broken at row {chain['first_bad']}: nothing recorded"
        )
    strategy_id = _version(session, version_id).strategy_id
    prior = prior_backtest_sharpes(session, strategy_id)
    dsr = corrected_dsr(trial, prior)
    if dsr["trial_verdict"] != trial["verdict"]:
        raise EvidenceError(f"with N = {dsr['n']} the verdict would be {dsr['trial_verdict']}, not "
                            f"{trial['verdict']}: run the trial again with the corrected engine")  # fmt: skip
    per_run_n = sorted({r.get("trial_count") for r in trial["runs"]} - {None})
    settings = {"trial_sha256": sha, "runs_fingerprint": fingerprint, "server": trial["server"],
                "snapshot_sha256": trial["inputs"].get("snapshot_sha256"), "code_commit": trial["code_commit"],
                "profile_sha256": trial["profile_sha256"], "rule": trial["rule"], "split": trial["split"],
                "runs": len(trial["runs"]), "trials_counted": trial["trials_counted"],
                "dsr_basis": ("full trial N" if per_run_n == [trial["trials_counted"]]
                              else f"per-run N as recorded {per_run_n[0]}..{per_run_n[-1]} (E-1)"),
                "dsr_evidence": dsr, "operator_approval": trial["inputs"].get("operator_approval"),
                "source": clean_source, "recorded_by": operator, **derived_settings(trial)}  # fmt: skip
    row = append_trial(session, version_id=version_id, dataset_id=str(trial["dataset"]), kind=BACKTEST_KIND,
                       settings=settings, result=trial, verdict=str(trial["verdict"]))  # fmt: skip
    return row, {"trial": row.id, "verdict": row.verdict, "row_hash": row.row_hash, "chain_before": chain,
                 "runs": len(trial["runs"]), "trial_sha256": sha, "runs_fingerprint": fingerprint,
                 "dsr_basis": settings["dsr_basis"], "corrected_dsr_n": dsr["n"],
                 "corrected_dsr_max": max(r["dsr"] for r in dsr["runs"]),
                 "corrected_trial_verdict": dsr["trial_verdict"],
                 "accounting_after": research_accounting(session, strategy_id)}  # fmt: skip


def prior_backtest_sharpes(session: Session, strategy_id: str) -> list[float]:
    """N of the deflated Sharpe: the out-of-sample daily Sharpe of every run of every recorded
    backtest trial of ``strategy_id`` (all versions, all servers, failures included). v03.4.7: a program of
    a multi-timeframe family (``campaign.PROGRAM_FAMILIES``) counts the trials of every member program id
    (cumulative across timeframes); unchanged while no other member has trials."""
    from maq_api.factory.campaign import program_family

    members = program_family(strategy_id)[1]
    ids = set(session.scalars(select(FactoryStrategyVersion.id).where(
        FactoryStrategyVersion.strategy_id.in_(members))))  # fmt: skip
    out: list[float] = []
    for t in session.scalars(
        select(FactoryTrial).where(FactoryTrial.kind == BACKTEST_KIND).order_by(FactoryTrial.id)
    ):
        if t.strategy_version_id in ids:
            out += [
                float(r["out_of_sample"]["daily_sharpe"]) for r in (t.result or {}).get("runs", [])
            ]
    return out


# --------------------------------------------------------------------------- analysis artifacts
ANALYSIS_KIND = "analysis_reconstruction"
_SAME = (("trades", "trades", 1e-9), ("net_usd", "net", 0.006), ("max_dd_pct", "max_drawdown", 0.0006),
         ("win_rate_pct", "win_rate", 0.0006), ("sharpe_daily", "daily_sharpe", 6e-6),
         ("expectancy_usd", "expectancy", 0.0006))  # fmt: skip


def _consistent(analysis_run: dict[str, Any], trial_run: dict[str, Any]) -> list[str]:
    """The reconstruction must reproduce the trial's own metrics (it re-ran the same engine calls
    and checked both digests); scaled units: the analysis keeps % where the trial keeps fractions."""
    problems = []
    for seg in ("in_sample", "out_of_sample"):
        a, t = analysis_run.get(seg) or {}, trial_run.get(seg) or {}
        for ak, tk, tol in _SAME:
            av, tv = a.get(ak), t.get(tk)
            if av is None or tv is None:
                problems.append(f"{seg}.{ak} missing")
                continue
            scale = 100.0 if ak.endswith("_pct") else 1.0
            if abs(float(av) - float(tv) * scale) > tol * max(1.0, scale):
                problems.append(f"{seg}.{ak} {av} differs from the trial's {tv}")
    return problems


def record_analysis(session: Session, version_id: str, raw: bytes, *, expected_sha256: str,
                    trial_sha256: str, source: str, operator: str | None) -> tuple[FactoryTrial, dict[str, Any]]:  # fmt: skip
    """Record a verified analysis reconstruction of a recorded trial as a separate immutable row
    (kind ``analysis_reconstruction``), bound to the trial's sha256 and its run digests. It is
    never a trial: it does not count towards N and its metrics are labelled as reconstructed."""
    _version(session, version_id)
    sha = hashlib.sha256(raw).hexdigest()
    if sha != expected_sha256.strip().lower():
        raise EvidenceError(
            f"the analysis file's sha256 is {sha}, not the one named (--analysis-sha256)"
        )
    trial_row = next((t for t in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == BACKTEST_KIND))
                      if (t.settings or {}).get("trial_sha256") == trial_sha256.strip().lower()), None)  # fmt: skip
    if trial_row is None or trial_row.strategy_version_id != version_id:
        raise EvidenceError("no recorded backtest trial of this version has that sha256")
    try:
        analysis = json.loads(raw)
    except ValueError:
        raise EvidenceError("the analysis file is not JSON") from None
    runs, trial_runs = analysis.get("runs") or [], (trial_row.result or {}).get("runs") or []
    problems = []
    if len(runs) != len(trial_runs) or not trial_runs:
        problems.append(f"{len(runs)} analysed runs for {len(trial_runs)} trial runs")
    if analysis.get("verified_digests") != 2 * len(trial_runs):
        problems.append(
            f"verified_digests is {analysis.get('verified_digests')}, not {2 * len(trial_runs)}"
        )
    for i, (a, t) in enumerate(zip(runs, trial_runs, strict=False), 1):
        if (a.get("scenario"), a.get("slippage")) != (t.get("scenario"), t.get("slippage")):
            problems.append(f"run {i}: another scenario or slippage than the trial's")
            continue
        problems += [f"run {i}: {p}" for p in _consistent(a, t)]
    if problems:
        raise EvidenceError("; ".join(problems[:8]))
    for old in session.scalars(select(FactoryTrial).where(FactoryTrial.kind == ANALYSIS_KIND)):
        if (old.settings or {}).get("analysis_sha256") == sha:
            raise EvidenceError(f"this analysis file is already recorded (row {old.id})")
    chain = verify_chain(session)
    if not chain["ok"]:
        raise EvidenceError(
            f"the factory_trials chain is broken at row {chain['first_bad']}: nothing recorded"
        )
    settings = {"analysis_sha256": sha, "trial_sha256": trial_row.settings["trial_sha256"],
                "trial_row": trial_row.id, "verified_digests": analysis["verified_digests"],
                "digests": [t["digest"] for t in trial_runs],
                "label": "deterministic reconstruction of the recorded trial (all run digests reproduced): "
                         "metrics derived from it, never the original trial output",
                "source": _source(source, "analysis"), "recorded_by": operator}  # fmt: skip
    row = append_trial(session, version_id=version_id, dataset_id=trial_row.dataset_id, kind=ANALYSIS_KIND,
                       settings=settings, result=analysis, verdict="RECORDED")  # fmt: skip
    return row, {"row": row.id, "row_hash": row.row_hash, "bound_trial_row": trial_row.id,
                 "analysis_sha256": sha, "runs": len(runs), "chain_before": chain}  # fmt: skip

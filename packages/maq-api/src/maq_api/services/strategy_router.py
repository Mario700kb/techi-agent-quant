"""The single-MT5 Strategy Router (P4; docs/phase-3/SF_ROUTER_SINGLE_MT5.md, ADR-0020 Proposed).

The router is a *record*: which registered strategy version is assigned to the (single, existing)
MT5 gateway ``primary`` and in which mode (``disabled``, ``paper_shadow``, ``demo_manual``,
``demo_auto``). It never executes anything:

* nothing here imports a broker, calls the gateway or reads the terminal: the gateway view comes
  from the API's own cached market-monitor snapshot (``GatewayObservation``) and the broker account
  records (server only; never a login, a password or a credential);
* ``disabled`` can always be recorded; every other mode is refused, with ALL of its reasons, while
  any of these holds: the master lock ``maq_core.safety.BROKER_WRITES_LOCKED`` (read at call time),
  the mode's own lock (``MANUAL_DEMO_WRITES_ENABLED``, ``AUTO_DEMO_WRITES_ENABLED``, or
  ``PAPER_SHADOW_ENABLED`` below), the global kill switch, a version that is not qualified, or a
  broker that is not compatible with the version's evidence. Today the locks hold, so only
  ``disabled`` can ever be recorded;
* even an accepted non-disabled assignment (impossible today) would only be a row: no code reads
  ``strategy_assignments`` to trade.

Audit: an accepted assignment is a ``strategy_assignments`` row (append-only) AND a
``config_audit_events`` event ``router.assignment_recorded``; a refused request is only a
``config_audit_events`` event ``router.assignment_refused`` (hash-chained, append-only) with its
reason codes. Idempotency: a request whose outcome equals the version's latest one (same mode
already assigned, or the same refusal as the latest router event) records nothing new.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from maq_api import messages
from maq_api.db.models import (
    ROUTER_MODES,
    ConfigAuditEvent,
    FactoryDataset,
    FactoryStrategyVersion,
    FactoryTrial,
    StrategyAssignment,
)
from maq_api.factory import evidence
from maq_api.security import audit
from maq_api.services import engine_guard
from maq_api.settings import ApiSettings

GATEWAY_ID: Final = "primary"  # the single, existing MT5 gateway
MT5_ENGINE: Final = "agent_quant_mt5"
#: Shadow PAPER execution of a router assignment does not exist (no code would run it). A code
#: constant like the ``maq_core.safety`` locks: lifting it is a reviewed code change.
PAPER_SHADOW_ENABLED: Final = False
#: D-E2: forward PAPER before any DEMO mode (8 weeks and 100 trades).
FORWARD_PAPER_WEEKS: Final = 8
FORWARD_PAPER_TRADES: Final = 100
LOCKS_REASON: Final = "Execution locks are enabled"
AUDIT_TARGET: Final = "strategy_version"
ACTION_RECORDED: Final = "router.assignment_recorded"
ACTION_REFUSED: Final = "router.assignment_refused"
CONTRACT_FIELDS: Final = ("contract_size", "digits", "volume_min", "volume_step")
#: R-1: default age limit of a gateway snapshot (the API's ``stale_after_seconds`` default).
DEFAULT_MAX_AGE_SECONDS: Final = 120.0


class RouterError(ValueError):
    def __init__(self, code: str, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.code, self.status = code, status


@dataclass(frozen=True)
class GatewayObservation:
    """What the API already knows about the gateway (its cached snapshot); never a live call."""

    configured: bool
    connection: str = "unknown"
    account_server: str | None = None  # the server the terminal is logged into (live view)
    account_kind: str | None = None
    checked_at: datetime | None = None
    instruments: tuple[str, ...] = ()
    broker_symbols: dict[str, str | None] = field(default_factory=dict)
    specs: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: R-1: a snapshot older than this (or not ``connected``) is not the live terminal identity.
    max_age_seconds: float = DEFAULT_MAX_AGE_SECONDS

    @classmethod
    def from_monitor(cls, monitor: Any) -> GatewayObservation:
        """Read the monitor's in-memory snapshot (no poll, no broker call)."""
        snap = monitor.snapshot
        account = snap.account
        connected = snap.state.value == "connected"
        settings = getattr(monitor, "settings", None)
        return cls(
            configured=bool(monitor.configured),
            connection=str(snap.state.value),
            account_server=(account.server or None) if account is not None else None,
            account_kind=account.kind.value if account is not None else None,
            checked_at=snap.checked_at,
            instruments=tuple(monitor.instruments),
            broker_symbols={k: q.broker_symbol for k, q in snap.quotes.items()},
            specs=dict(snap.specs) if connected else {},
            max_age_seconds=float(
                getattr(settings, "stale_after_seconds", DEFAULT_MAX_AGE_SECONDS)
            ),
        )

    def not_live(self, now: datetime | None = None) -> messages.MessageRef | None:
        """Why this snapshot is NOT the live terminal identity (None: it is). R-1: only a
        ``connected`` snapshot checked within ``max_age_seconds`` counts; a disconnected,
        rejected, stale or undated one never does."""
        if not self.configured:
            return messages.ref("gateway.not_configured")
        if self.connection != "connected":
            return messages.ref("gateway.not_connected", connection=self.connection)
        if self.checked_at is None:
            return messages.ref("gateway.snapshot_undated")
        age = ((now or datetime.now(UTC)) - self.checked_at).total_seconds()
        if age > self.max_age_seconds:
            return messages.ref(
                "gateway.snapshot_stale", age=int(age), max_age=int(self.max_age_seconds)
            )
        return None

    @classmethod
    def from_settings(cls, settings: ApiSettings | None) -> GatewayObservation:
        if settings is None:
            return cls(configured=False)
        return cls(configured=settings.gateway_configured, instruments=tuple(settings.instruments))


# --------------------------------------------------------------------------- locks
def locks() -> dict[str, Any]:
    """The execution locks, read at call time (code constants; a test may lift them)."""
    from maq_core import safety

    switch = engine_guard.global_switch().state()  # an unreadable file counts as engaged
    return {
        "broker_writes_locked": bool(safety.BROKER_WRITES_LOCKED),
        "manual_demo_writes_enabled": bool(safety.MANUAL_DEMO_WRITES_ENABLED),
        "auto_demo_writes_enabled": bool(safety.AUTO_DEMO_WRITES_ENABLED),
        "paper_shadow_enabled": bool(PAPER_SHADOW_ENABLED),
        "kill_switch_engaged": switch is not None,
        "kill_switch_reason": switch.reason if switch is not None else None,
    }


def _mode_lock_open(mode: str, current: dict[str, Any]) -> bool:
    return bool(
        {
            "paper_shadow": current["paper_shadow_enabled"],
            "demo_manual": current["manual_demo_writes_enabled"],
            "demo_auto": current["auto_demo_writes_enabled"],
        }.get(mode, False)
    )


def _lock_reasons(mode: str, current: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if current["broker_writes_locked"]:
        out.append(
            {
                "code": "phase_lock",
                "message": "BROKER_WRITES_LOCKED is True (maq_core.safety): no mode but disabled "
                "can be assigned",
            }
        )
    if not _mode_lock_open(mode, current):
        constant = {
            "paper_shadow": "PAPER_SHADOW_ENABLED (services.strategy_router)",
            "demo_manual": "MANUAL_DEMO_WRITES_ENABLED (maq_core.safety)",
            "demo_auto": "AUTO_DEMO_WRITES_ENABLED (maq_core.safety)",
        }[mode]
        out.append(
            {"code": "mode_locked", "message": f"the {mode} lock is off: {constant} is False"}
        )
    if current["kill_switch_engaged"]:
        out.append(
            {
                "code": "kill_switch",
                "message": f"the global kill switch is engaged: {current['kill_switch_reason']}",
            }
        )
    return out


# --------------------------------------------------------------------------- gateway
def gateway_view(session: Session, observation: GatewayObservation) -> dict[str, Any]:
    """The single gateway: configured, connection, and the server of its DEMO account.

    R-1 (v03.4.7): the terminal's account counts as the gateway's identity only from a LIVE
    snapshot (``connected`` and checked within ``max_age_seconds``). A disconnected, rejected,
    stale or undated snapshot is never labelled ``terminal``: its server is reported as
    ``last_terminal_server`` (unconfirmed) and the identity falls back to the active account
    record, which the compatibility check never passes on its own."""
    record_server, activated_at = evidence.gateway_server(session)  # the active DEMO account row
    why_not_live = observation.not_live()
    live = why_not_live is None
    terminal_server = observation.account_server if live else None
    server = terminal_server or record_server
    mismatch = bool(terminal_server and record_server and terminal_server != record_server)
    reason = messages.render(why_not_live) if why_not_live is not None else None
    return {
        "id": GATEWAY_ID,
        "configured": observation.configured,
        "connection": observation.connection,
        "checked_at": observation.checked_at.isoformat() if observation.checked_at else None,
        "account_server": server,
        "account_server_source": (
            "terminal" if terminal_server else "broker_account" if record_server else None
        ),
        "account_kind": (observation.account_kind if live else None)
        or ("demo" if record_server else None),
        "terminal_server": terminal_server,
        "terminal_live": live,
        "terminal_reason": reason,
        "terminal_reason_msg": why_not_live,
        "last_terminal_server": None if live else observation.account_server,
        "active_account_server": record_server,
        "active_account_since": activated_at.isoformat() if activated_at else None,
        "server_mismatch": mismatch,
    }


# --------------------------------------------------------------------------- qualification
def _check(
    check_id: str, label: str, state: str, detail: str | messages.MessageRef
) -> dict[str, Any]:
    """One checklist row. ``detail`` is the English text; a coded detail also carries
    ``detail_msg`` (code + parameters) for the dashboard's translation (v03.4.7)."""
    if isinstance(detail, str):
        return {"id": check_id, "label": label, "state": state, "detail": detail,
                "detail_msg": None}  # fmt: skip
    return {"id": check_id, "label": label, "state": state,
            "detail": messages.render(detail), "detail_msg": detail}  # fmt: skip


def _backtests(session: Session, version_id: str) -> list[FactoryTrial]:
    return list(
        session.scalars(
            select(FactoryTrial)
            .where(
                FactoryTrial.strategy_version_id == version_id,
                FactoryTrial.kind == evidence.BACKTEST_KIND,
            )
            .order_by(FactoryTrial.id)
        )
    )


def _trial_server(trial: FactoryTrial) -> str | None:
    server = (trial.settings or {}).get("server")
    return str(server) if server else None


def qualification(session: Session, version_id: str) -> dict[str, Any]:
    """The checklist a version must pass before any mode but ``disabled``. Hold-out and forward
    PAPER have no record type today, so they are unmet (never assumed)."""
    ref = messages.ref
    trials = _backtests(session, version_id)
    passed = [t for t in trials if t.verdict == "PASS"]
    label = "Backtest PASS recorded"
    if passed:
        last = passed[-1]
        on = _trial_server(last)
        backtest = _check(
            "backtest_pass",
            label,
            "pass",
            ref("router.backtest_pass", trial=last.id, server=on)
            if on
            else ref("router.backtest_pass_unknown_server", trial=last.id),
        )
    elif trials:
        verdicts = sorted({t.verdict for t in trials})
        backtest = _check(
            "backtest_pass",
            label,
            "fail",
            ref("router.backtest_none_pass", count=len(trials), verdicts=", ".join(verdicts)),
        )
    else:
        backtest = _check("backtest_pass", label, "fail", ref("router.backtest_none"))
    holdout = _check(
        "holdout_pass",
        "Hold-out evaluated and passed",
        "fail",
        ref("router.holdout_unavailable"),
    )
    forward = _check(
        "forward_paper",
        f"Forward PAPER: {FORWARD_PAPER_WEEKS} weeks and {FORWARD_PAPER_TRADES} trades (D-E2)",
        "fail",
        ref("router.forward_paper_unavailable"),
    )
    checks = [backtest, holdout, forward]
    return {"qualified": all(c["state"] == "pass" for c in checks), "checks": checks}


# --------------------------------------------------------------------------- compatibility
def _evidence_symbol_spec(session: Session, server: str, instrument: str) -> dict[str, Any] | None:
    """The symbol specification of the latest registered export of ``server`` / ``instrument``."""
    rows = session.scalars(
        select(FactoryDataset)
        .where(FactoryDataset.instrument == instrument)
        .order_by(FactoryDataset.registered_at.desc())
    )
    for dataset in rows:
        if evidence.dataset_server(dataset) == server:
            spec = (dataset.quality or {}).get("symbol_spec")
            return spec if isinstance(spec, dict) else None
    return None


def _same(a: Any, b: Any) -> bool:
    try:
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)))
    except (TypeError, ValueError):
        return str(a) == str(b)


def _account_check(gateway: dict[str, Any]) -> dict[str, Any]:
    """R-1: the gateway's DEMO account is known only from a live terminal snapshot."""
    ref, label = messages.ref, "Gateway DEMO account known"
    if gateway["server_mismatch"]:
        return _check("gateway_account", label, "fail", ref(
            "router.account_mismatch", terminal_server=gateway["terminal_server"],
            record_server=gateway["active_account_server"]))  # fmt: skip
    if gateway["terminal_server"] is None:
        record = gateway["active_account_server"]
        if record is None:
            return _check("gateway_account", label, "unknown", ref("router.account_none"))
        why = gateway["terminal_reason_msg"] or ref("gateway.no_account")
        return _check("gateway_account", label, "unknown",
                      ref("router.account_unconfirmed", reason=why, server=record))  # fmt: skip
    if gateway["account_kind"] not in (None, "demo"):
        return _check("gateway_account", label, "fail", ref(
            "router.account_not_demo", kind=str(gateway["account_kind"]).upper()))  # fmt: skip
    return _check("gateway_account", label, "pass",
                  ref("router.account_demo", server=gateway["terminal_server"]))  # fmt: skip


def compatibility(
    session: Session,
    row: FactoryStrategyVersion,
    gateway: dict[str, Any],
    observation: GatewayObservation,
) -> dict[str, Any]:
    """Can this version's evidence be counted for the gateway's account? (IC-2a: evidence of one
    broker server is never counted for another.) F-03 (v03.4.7): while the gateway's server is
    not known, the server checks are ``unknown``, never ``incompatible`` (and never ``pass``)."""
    ref = messages.ref
    server = gateway["account_server"]
    checks: list[dict[str, Any]] = []
    checks.append(
        _check("engine", "MT5 strategy", "pass", ref("router.engine_mt5", engine=MT5_ENGINE))
        if row.engine == MT5_ENGINE
        else _check("engine", "MT5 strategy", "fail", ref("router.engine_other", engine=row.engine))
    )
    checks.append(_account_check(gateway))
    label = "Evidence of the gateway's server"
    try:
        ev = evidence.status(session, row.id)
        ready = list(ev["ready_servers"])
        evidence_servers = sorted(ev["by_server"])
    except evidence.EvidenceError as error:
        ready, evidence_servers = [], []
        checks.append(_check("evidence_server", label, "unknown", str(error)))
    else:
        if server is not None and server in ready:
            checks.append(_check("evidence_server", label, "pass",
                                 ref("router.evidence_complete", server=server)))  # fmt: skip
        elif not ready:
            checks.append(_check("evidence_server", label, "fail", (
                ref("router.evidence_none_rows", servers=", ".join(evidence_servers))
                if evidence_servers else ref("router.evidence_none"))))  # fmt: skip
        elif server is None:  # F-03: unknown until the server is known
            checks.append(_check("evidence_server", label, "unknown",
                                 ref("router.evidence_server_unknown", ready=", ".join(ready))))  # fmt: skip
        else:
            checks.append(_check("evidence_server", label, "fail", ref(
                "router.evidence_incompatible", ready=", ".join(ready), server=server)))  # fmt: skip
    backtests = [t for t in _backtests(session, row.id) if t.verdict == "PASS"]
    label = "Backtest PASS on the gateway's server"
    if server is not None and any(_trial_server(t) == server for t in backtests):
        checks.append(_check("backtest_server", label, "pass", server))
    elif server is not None:
        checks.append(_check("backtest_server", label, "fail",
                             ref("router.backtest_server_none", server=server)))  # fmt: skip
    elif backtests:  # F-03: PASS trials exist, the gateway's server is not known yet
        servers = sorted({_trial_server(t) or "?" for t in backtests})
        checks.append(_check("backtest_server", label, "unknown",
                             ref("router.backtest_server_unknown", servers=", ".join(servers))))  # fmt: skip
    else:
        checks.append(_check("backtest_server", label, "fail", ref("router.no_pass_trial")))
    instrument = row.instrument
    label = "Instrument served by the gateway"
    why_not_live = gateway["terminal_reason_msg"]
    if instrument not in observation.instruments:
        checks.append(_check("symbol", label, "fail",
                             ref("router.symbol_not_served", instrument=instrument)))  # fmt: skip
    elif why_not_live is not None and observation.configured:  # R-1: never pass on a stale view
        checks.append(_check("symbol", label, "unknown", ref(
            "router.symbol_unconfirmed", instrument=instrument, reason=why_not_live)))  # fmt: skip
    elif observation.broker_symbols.get(instrument):
        checks.append(_check("symbol", label, "pass",
                             f"{instrument} -> {observation.broker_symbols[instrument]}"))  # fmt: skip
    else:
        checks.append(_check("symbol", label, "unknown",
                             ref("router.symbol_unresolved", instrument=instrument)))  # fmt: skip
    live = observation.specs.get(instrument) if why_not_live is None else None
    recorded = _evidence_symbol_spec(session, server, instrument) if server in ready else None
    label = "Contract matches the evidence"
    if live is None or recorded is None:
        checks.append(_check("contract", label, "unknown", ref("router.contract_unknown")))
    else:
        differ = [
            f"{k} {recorded.get(k)} vs {live.get(k)}"
            for k in CONTRACT_FIELDS
            if recorded.get(k) is not None and not _same(recorded.get(k), live.get(k))
        ]
        checks.append(
            _check("contract", label, "fail", "; ".join(differ))
            if differ
            else _check(
                "contract",
                label,
                "pass",
                ", ".join(
                    f"{k} {recorded.get(k)}" for k in CONTRACT_FIELDS if recorded.get(k) is not None
                ),
            )
        )
    states = {c["state"] for c in checks}
    state = (
        "incompatible" if "fail" in states else "unknown" if "unknown" in states else "compatible"
    )
    return {
        "state": state,
        "compatible": state == "compatible",
        "gateway_server": server,
        "evidence_servers": evidence_servers,
        "ready_servers": ready,
        "checks": checks,
    }


# --------------------------------------------------------------------------- assignments
def _latest(
    session: Session, version_id: str, gateway_id: str = GATEWAY_ID
) -> StrategyAssignment | None:
    return session.scalars(
        select(StrategyAssignment)
        .where(
            StrategyAssignment.strategy_version_id == version_id,
            StrategyAssignment.gateway_id == gateway_id,
        )
        .order_by(StrategyAssignment.id.desc())
        .limit(1)
    ).first()


def _assignment_view(row: StrategyAssignment | None) -> dict[str, Any]:
    if row is None:  # never recorded: the default
        return {
            "mode": "disabled",
            "explicit": False,
            "id": None,
            "gateway_id": GATEWAY_ID,
            "requested_by": None,
            "reason": None,
            "created_at": None,
        }
    return {
        "mode": row.mode,
        "explicit": True,
        "id": row.id,
        "gateway_id": row.gateway_id,
        "requested_by": row.requested_by,
        "reason": row.reason,
        "created_at": row.created_at.isoformat(),
    }


def _blockers(
    mode: str, current: dict[str, Any], qual: dict[str, Any], compat: dict[str, Any]
) -> list[dict[str, str]]:
    """Every reason ``mode`` cannot be assigned (empty: it can)."""
    if mode == "disabled":
        return []
    out = _lock_reasons(mode, current)
    if not qual["qualified"]:
        unmet = [c["label"] for c in qual["checks"] if c["state"] != "pass"]
        out.append({"code": "not_qualified", "message": "not qualified: " + "; ".join(unmet)})
    if not compat["compatible"]:
        failed = [f"{c['label']}: {c['detail']}" for c in compat["checks"] if c["state"] != "pass"]
        out.append(
            {  # F-03: an unknown compatibility is its own reason, never "incompatible"
                "code": "broker_unknown" if compat["state"] == "unknown" else "broker_incompatible",
                "message": f"broker {compat['state']}: " + "; ".join(failed),
            }
        )
    return out


def _version(session: Session, version_id: str) -> FactoryStrategyVersion:
    row = session.get(FactoryStrategyVersion, version_id)
    if row is None:
        raise RouterError("unknown_version", "unknown strategy version (register it first)", 404)
    return row


def status(
    session: Session, settings: ApiSettings | None, gateway: GatewayObservation | None = None
) -> dict[str, Any]:
    """The router view (read-only): the gateway, the locks, and per registered version its
    current assignment, qualification checklist and broker compatibility."""
    observation = gateway or GatewayObservation.from_settings(settings)
    current = locks()
    gw = gateway_view(session, observation)
    strategies = []
    rows = session.scalars(
        select(FactoryStrategyVersion).order_by(FactoryStrategyVersion.registered_at.desc())
    )
    for row in rows:
        qual = qualification(session, row.id)
        compat = compatibility(session, row, gw, observation)
        strategies.append(
            {
                "version_id": row.id,
                "strategy_id": row.strategy_id,
                "version_label": row.version_label,
                "status": row.status,
                "engine": row.engine,
                "instrument": row.instrument,
                "timeframe": row.timeframe,
                "assignment": _assignment_view(_latest(session, row.id)),
                "qualification": qual,
                "compatibility": compat,
                "blocked": {
                    m: [r["code"] for r in _blockers(m, current, qual, compat)]
                    for m in ROUTER_MODES
                    if m != "disabled"
                },
            }
        )
    activation = not current["broker_writes_locked"] and any(
        _mode_lock_open(m, current) for m in ROUTER_MODES if m != "disabled"
    )
    history = [
        {**_assignment_view(r), "version_id": r.strategy_version_id}
        for r in session.scalars(
            select(StrategyAssignment)
            .where(StrategyAssignment.gateway_id == GATEWAY_ID)
            .order_by(StrategyAssignment.id.desc())
            .limit(20)
        )
    ]
    refusals = [
        {
            "id": e.id,
            "at": e.ts.isoformat(),
            "version_id": e.target_id,
            "mode": (e.details or {}).get("mode"),
            "reasons": (e.details or {}).get("reasons", []),
        }
        for e in session.scalars(
            select(ConfigAuditEvent)
            .where(ConfigAuditEvent.action == ACTION_REFUSED)
            .order_by(ConfigAuditEvent.id.desc())
            .limit(10)
        )
    ]
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "gateway": gw,
        "locks": {
            **current,
            "activation_available": activation,
            "activation_blocked_reason": None if activation else LOCKS_REASON,
        },
        "modes": list(ROUTER_MODES),
        "strategies": strategies,
        "history": history,
        "recent_refusals": refusals,
        "notice": (
            "The router records which strategy version the MT5 gateway is assigned and in which "
            "mode. It never sends an order: while the execution locks hold, only 'disabled' can "
            "be recorded."
        ),
    }


@dataclass(frozen=True)
class AssignmentOutcome:
    accepted: bool
    created: bool  # a new row / audit event was written
    mode: str
    version_id: str
    reasons: list[dict[str, str]]
    assignment: dict[str, Any]
    audit_event_id: int | None

    def body(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "created": self.created,
            "mode": self.mode,
            "version_id": self.version_id,
            "gateway_id": GATEWAY_ID,
            "reasons": self.reasons,
            "assignment": self.assignment,
            "audit_event_id": self.audit_event_id,
        }


def _latest_router_event(session: Session, version_id: str) -> ConfigAuditEvent | None:
    return session.scalars(
        select(ConfigAuditEvent)
        .where(
            ConfigAuditEvent.target_type == AUDIT_TARGET,
            ConfigAuditEvent.target_id == version_id,
            ConfigAuditEvent.action.in_((ACTION_RECORDED, ACTION_REFUSED)),
        )
        .order_by(ConfigAuditEvent.id.desc())
        .limit(1)
    ).first()


def request_assignment(
    session: Session,
    version_id: str,
    mode: str,
    actor: str | None,
    reason: str,
    *,
    settings: ApiSettings | None = None,
    gateway: GatewayObservation | None = None,
    ip: str | None = None,
) -> AssignmentOutcome:
    """Record ``mode`` for ``version_id`` on the gateway, or refuse with every reason. Never calls
    a broker. ``disabled`` is always accepted; nothing is written when the outcome repeats the
    version's latest one."""
    if mode not in ROUTER_MODES:
        raise RouterError("invalid_mode", f"mode must be one of {', '.join(ROUTER_MODES)}")
    text = reason.strip()
    if not 3 <= len(text) <= 500:
        raise RouterError("invalid_reason", "give a reason (3-500 characters)")
    row = _version(session, version_id)
    observation = gateway or GatewayObservation.from_settings(settings)
    current = locks()  # read now, never cached
    qual = qualification(session, row.id)
    compat = compatibility(session, row, gateway_view(session, observation), observation)
    reasons = _blockers(mode, current, qual, compat)
    audit.lock_chain(session)  # F-4: the dedup reads below and the writes after them are one step
    latest = _latest(session, row.id)
    details: dict[str, Any] = {
        "gateway_id": GATEWAY_ID,
        "mode": mode,
        "version_id": row.id,
        "strategy_id": row.strategy_id,
        "version_label": row.version_label,
        "previous_mode": latest.mode if latest is not None else "disabled",
        "qualified": qual["qualified"],
        "compatibility": compat["state"],
        "gateway_server": compat["gateway_server"],
        "locks": {
            k: current[k]
            for k in (
                "broker_writes_locked",
                "manual_demo_writes_enabled",
                "auto_demo_writes_enabled",
                "paper_shadow_enabled",
                "kill_switch_engaged",
            )
        },
    }
    if reasons:
        codes = [r["code"] for r in reasons]
        last = _latest_router_event(session, row.id)
        if (
            last is not None
            and last.action == ACTION_REFUSED
            and (last.details or {}).get("mode") == mode
            and (last.details or {}).get("reasons") == codes
            and last.actor_operator_id == actor  # F-5: another operator's or address's
            and last.actor_ip == ip  # attempt is always attributable (its own event)
        ):
            return AssignmentOutcome(
                False, False, mode, row.id, reasons, _assignment_view(latest), last.id
            )
        event = audit.append(
            session,
            action=ACTION_REFUSED,
            target_type=AUDIT_TARGET,
            target_id=row.id,
            summary=f"router: {mode} refused for {row.strategy_id} {row.version_label} "
            f"({', '.join(codes)})",
            details={
                **details,
                "refused": True,
                "reasons": codes,
                "messages": [r["message"][:300] for r in reasons],
                "reason": text,
            },
            actor=actor,
            ip=ip,
            severity="warning",
        )
        return AssignmentOutcome(
            False, True, mode, row.id, reasons, _assignment_view(latest), event.id
        )
    if latest is not None and latest.mode == mode:  # unchanged: nothing new to record
        return AssignmentOutcome(True, False, mode, row.id, [], _assignment_view(latest), None)
    new = StrategyAssignment(
        strategy_version_id=row.id,
        gateway_id=GATEWAY_ID,
        mode=mode,
        requested_by=actor,
        reason=text,
        details={
            k: details[k]
            for k in ("previous_mode", "qualified", "compatibility", "gateway_server", "locks")
        },
    )
    session.add(new)
    session.flush()
    event = audit.append(
        session,
        action=ACTION_RECORDED,
        target_type=AUDIT_TARGET,
        target_id=row.id,
        summary=f"router: {row.strategy_id} {row.version_label} assigned {mode} on {GATEWAY_ID}",
        details={**details, "refused": False, "assignment_id": new.id, "reason": text},
        actor=actor,
        ip=ip,
    )
    return AssignmentOutcome(True, True, mode, row.id, [], _assignment_view(new), event.id)

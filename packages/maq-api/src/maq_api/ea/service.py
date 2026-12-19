"""EA portfolios, assignments and control actions (v03.5.0; TECHI_EA_PROTOCOL_V1 §7, §8).

Mode rules (backend; the dashboard only mirrors them):

* ``experimental_paper``: any REGISTERED, readable ``agent_quant_mt5`` version, qualified or not. Its
  results are flagged ``not_qualification``: they never touch DSR, trials, qualification or hold-out
  (nothing here writes a ``factory_*`` table).
* ``qualified_paper``: only a version whose lifecycle state is ``qualified_paper_eligible``
  (``ea.lifecycle.lifecycle_state``; ``unknown`` refuses). Re-checked at every start, where the version also needs
  native acceptance (F2: ``research.native.accepted``; missing = ``native_acceptance_missing``).
* ``demo``: refused while any ``maq_core.safety`` lock holds (read at call time). ``real`` does not exist.
* ``AI_FUSION`` never runs in the EA (it stays ``signal_paper``); ``HYBRID`` needs a valid AI context
  in the EA and its results never count as the version's STRATEGY_ONLY results.

Control actions map onto protocol files: ``start`` delivers a manifest (new entries allowed);
``pause``/``resume``/``stop``/``emergency_stop`` deliver commands. Stopping NEW ENTRIES (pause, stop)
is kept apart from CLOSING POSITIONS (only ``emergency_stop`` closes the virtual positions now).
Every action and its delivery outcome is an append-only ``ea_events`` row plus an audit event.

``restore_prev_state`` (D-DUR-1, wave-4 G3) is not a control action: it has its own function and route, needs a FRESH
password + TOTP, is refused for a demo portfolio while the locks hold, and delivers a ``techi-ea-command/2`` bound to
the ``prev_sha256`` the operator read from the EA's ``.prev`` file. Its effect is always PAUSED (never running): the
operator resumes separately (``resume``, reauth).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from maq_api.db.models import (
    EA_PORTFOLIO_KINDS,
    EA_TRADING_MODES,
    EaAssignment,
    EaEvent,
    EaPortfolio,
    EaTrade,
    FactoryStrategyVersion,
)
from maq_api.ea import compile as build
from maq_api.ea.gateway import EaGateway, GatewayAnswer
from maq_api.ea.lifecycle import PAPER_ACTIVE, QUALIFIED_PAPER_ELIGIBLE, lifecycle_state
from maq_api.factory.registry import readable
from maq_api.market_source import EA_SCALPING, bound_account
from maq_api.security import audit
from maq_core import ea_protocol as protocol

AUDIT_TARGET: Final = "ea_portfolio"
MT5_ENGINE: Final = "agent_quant_mt5"
NOT_QUALIFICATION: Final = "not_qualification"
HEARTBEAT_STALE_SECONDS: Final = 30
ACTIONS: Final = ("start", "pause", "resume", "stop", "emergency_stop")
#: What each action does to new entries and to open (virtual) positions.
EFFECTS: Final = {
    "start": {"new_entries": "allowed", "positions": "managed"},
    "pause": {"new_entries": "blocked", "positions": "managed"},
    "resume": {"new_entries": "allowed", "positions": "managed"},
    "stop": {"new_entries": "blocked", "positions": "managed_until_closed"},
    "emergency_stop": {"new_entries": "blocked", "positions": "closed_now"},
    "revoke": {"new_entries": "blocked", "positions": "managed_until_closed"},
}
#: States after which only a new ``start`` (a new manifest) can allow entries again.
TERMINAL_ACTIONS: Final = ("stop", "emergency_stop", "revoke")
#: D-DUR-1: the EA restores its ``.prev`` state generation, always to PAUSED (techi-ea-command/2)
RESTORE_ACTION: Final = "restore_prev_state"
RESTORE_EFFECTS: Final = {
    "new_entries": "blocked",
    "positions": "managed",
    "state": protocol.RESTORE_EFFECT,
}
#: a restore only makes sense on a started manifest that was not stopped, revoked or expired
RESTORE_FROM_STATES: Final = ("running", "paused")


def _effects(action: str | None) -> dict[str, str] | None:
    if action == RESTORE_ACTION:
        return RESTORE_EFFECTS
    return EFFECTS.get(action) if action is not None else None


class EaError(ValueError):
    def __init__(
        self, code: str, message: str, status: int = 422, reasons: list[str] | None = None
    ) -> None:
        super().__init__(message)
        self.code, self.status, self.reasons = code, status, reasons or []

    def body(self) -> dict[str, Any]:
        return {"error": self.code, "detail": str(self), "reasons": self.reasons}


# --------------------------------------------------------------------------- locks
def locks() -> dict[str, Any]:
    """The execution locks, read at call time (code constants)."""
    from maq_core import safety

    locked = bool(safety.BROKER_WRITES_LOCKED)
    manual, auto = bool(safety.MANUAL_DEMO_WRITES_ENABLED), bool(safety.AUTO_DEMO_WRITES_ENABLED)
    demo = not locked and (manual or auto)
    return {"broker_writes_locked": locked, "manual_demo_writes_enabled": manual,
            "auto_demo_writes_enabled": auto, "demo_available": demo,
            "demo_blocked_reason": None if demo else "Execution locks are enabled",
            "real_available": False}  # fmt: skip


def _demo_refused() -> EaError | None:
    current = locks()
    if current["demo_available"]:
        return None
    return EaError("demo_locked", "DEMO is refused while the execution locks hold "
                   "(BROKER_WRITES_LOCKED / DEMO write modes)", 423, ["phase_lock"])  # fmt: skip


# --------------------------------------------------------------------------- reads
def portfolio(session: Session, portfolio_id: str) -> EaPortfolio:
    row = session.get(EaPortfolio, portfolio_id)
    if row is None:
        raise EaError("unknown_portfolio", "no such EA portfolio", 404)
    return row


def archive_event(session: Session, portfolio_id: str) -> EaEvent | None:
    return session.scalars(select(EaEvent).where(EaEvent.portfolio_id == portfolio_id,
                                                 EaEvent.kind == "archive").limit(1)).first()  # fmt: skip


def current_assignment(session: Session, portfolio_id: str) -> EaAssignment | None:
    return session.scalars(select(EaAssignment).where(EaAssignment.portfolio_id == portfolio_id)
                           .order_by(EaAssignment.id.desc()).limit(1)).first()  # fmt: skip


def active_assignment(session: Session, portfolio_id: str) -> EaAssignment | None:
    row = current_assignment(session, portfolio_id)
    return row if row is not None and row.status == "active" else None


def _delivered(session: Session, portfolio_id: str) -> list[EaEvent]:
    return list(session.scalars(select(EaEvent).where(EaEvent.portfolio_id == portfolio_id,
                                                      EaEvent.kind == "control",
                                                      EaEvent.outcome == "delivered")
                                .order_by(EaEvent.id.desc()).limit(50)))  # fmt: skip


def control_state(
    session: Session, portfolio_id: str, now: datetime | None = None
) -> dict[str, Any]:
    """What the api last delivered: the running manifest (if any) and the last command."""
    now = now or datetime.now(UTC)
    delivered = _delivered(session, portfolio_id)
    start = next((e for e in delivered if e.action == "start"), None)
    after = [e for e in delivered if start is not None and e.id > start.id]
    last = delivered[0] if delivered else None
    if start is None:
        state = "not_started"
    elif any(e.action in TERMINAL_ACTIONS for e in after):
        state = next(e.action for e in after if e.action in TERMINAL_ACTIONS)
        state = {"stop": "stopped", "emergency_stop": "emergency_stopped", "revoke": "revoked"}[
            state
        ]
    elif start.valid_until is not None and start.valid_until <= now:
        state = "expired"
    else:
        # a delivered restore leaves the EA paused, like a pause: only a later resume runs it again
        pauses = [e for e in after if e.action in ("pause", "resume", RESTORE_ACTION)]
        state = "paused" if pauses and pauses[0].action != "resume" else "running"
    return {
        "state": state,
        "manifest": _event_view(start) if start is not None else None,
        "last_action": _event_view(last) if last is not None else None,
        "effects": _effects(last.action) if last is not None else None,
    }


def _event_view(row: EaEvent) -> dict[str, Any]:
    return {"id": row.id, "action": row.action, "outcome": row.outcome, "seq": row.seq,
            "digest": row.digest, "file_id": row.file_id, "assignment_id": row.assignment_id,
            "valid_until": row.valid_until.isoformat() if row.valid_until else None,
            "requested_by": row.requested_by, "reason": row.reason,
            "created_at": row.created_at.isoformat(), "details": row.details or {}}  # fmt: skip


def assignment_view(
    row: EaAssignment | None, version: FactoryStrategyVersion | None = None
) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"id": row.id, "status": row.status, "mode": row.mode, "trading_mode": row.trading_mode,
            "version_id": row.strategy_version_id,
            "strategy_id": version.strategy_id if version is not None else None,
            "version_label": version.version_label if version is not None else None,
            "timeframe": version.timeframe if version is not None else None,
            "symbol": row.symbol, "risk": row.risk_policy, "sessions": row.sessions, "costs": row.costs,
            "manifest_hours": row.manifest_hours,
            "valid_until": row.valid_until.isoformat() if row.valid_until else None,
            "qualification": row.qualification, "counts_as_qualification": row.qualification != NOT_QUALIFICATION
            and row.trading_mode == "STRATEGY_ONLY",
            "magic": row.magic, "terminal_id": row.terminal_id,
            "requested_by": row.requested_by, "reason": row.reason,
            "created_at": row.created_at.isoformat(), "details": row.details or {}}  # fmt: skip


# --------------------------------------------------------------------------- portfolios
def create_portfolio(session: Session, *, portfolio_id: str, name: str, kind: str, initial_capital: float,
                     currency: str, actor: str | None, ip: str | None, reason: str) -> EaPortfolio:  # fmt: skip
    try:
        protocol.check_portfolio_id(portfolio_id)
    except protocol.ProtocolError:
        raise EaError(
            "invalid_portfolio_id", "the id must match ^[a-z0-9][a-z0-9-]{2,47}$"
        ) from None
    if kind not in EA_PORTFOLIO_KINDS:
        raise EaError("invalid_kind", f"kind must be one of {', '.join(EA_PORTFOLIO_KINDS)}")
    if kind == "demo" and (refused := _demo_refused()) is not None:
        _audit_refusal(session, portfolio_id, "create", refused, actor, ip)
        raise refused
    if not 100 <= initial_capital <= 1e9:
        raise EaError("invalid_capital", "the virtual capital must be 100 .. 1e9")
    if not (len(currency) == 3 and currency.isalpha() and currency.isupper()):
        raise EaError("invalid_currency", "the currency is a three-letter ISO code")
    if session.get(EaPortfolio, portfolio_id) is not None:
        raise EaError(
            "portfolio_exists", "an EA portfolio with this id exists (ids are never reused)", 409
        )
    row = EaPortfolio(id=portfolio_id, name=name.strip(), kind=kind, initial_capital=float(initial_capital),
                      currency=currency, created_by=actor,
                      details={"reason": reason.strip(), "virtual": True})  # fmt: skip
    session.add(row)
    session.flush()
    audit.append(session, action="ea.portfolio_created", target_type=AUDIT_TARGET, target_id=portfolio_id,
                 summary=f"EA portfolio {portfolio_id} ({kind}, {initial_capital:g} {currency}) created",
                 details={"kind": kind, "initial_capital": initial_capital, "currency": currency,
                          "reason": reason.strip()}, actor=actor, ip=ip)  # fmt: skip
    return row


def archive_portfolio(session: Session, portfolio_id: str, *, actor: str | None, ip: str | None,
                      reason: str) -> EaEvent:  # fmt: skip
    portfolio(session, portfolio_id)
    if archive_event(session, portfolio_id) is not None:
        raise EaError("archived", "the portfolio is archived", 409)
    if active_assignment(session, portfolio_id) is not None:
        raise EaError(
            "active_assignment", "withdraw the assignment first (it revokes the EA manifest)", 409
        )
    row = EaEvent(portfolio_id=portfolio_id, kind="archive", action="archive", outcome="recorded",
                  requested_by=actor, reason=reason.strip())  # fmt: skip
    session.add(row)
    session.flush()
    audit.append(session, action="ea.portfolio_archived", target_type=AUDIT_TARGET, target_id=portfolio_id,
                 summary=f"EA portfolio {portfolio_id} archived", details={"reason": reason.strip()},
                 actor=actor, ip=ip)  # fmt: skip
    return row


def _audit_refusal(session: Session, portfolio_id: str, action: str, error: EaError,
                   actor: str | None, ip: str | None) -> None:  # fmt: skip
    audit.append(session, action="ea.refused", target_type=AUDIT_TARGET, target_id=portfolio_id,
                 summary=f"EA {action} refused for {portfolio_id} ({error.code})",
                 details={"action": action, "code": error.code, "reasons": error.reasons},
                 actor=actor, ip=ip, severity="warning")  # fmt: skip


# --------------------------------------------------------------------------- assignments
def _version(session: Session, version_id: str) -> tuple[FactoryStrategyVersion, dict[str, Any]]:
    row = session.get(FactoryStrategyVersion, version_id)
    if row is None:
        raise EaError("unknown_version", "the strategy version is not registered", 404)
    spec = readable(row)
    if spec is None:
        raise EaError("unreadable_version", "this build cannot read the strategy version", 409)
    if row.engine != MT5_ENGINE:
        raise EaError("wrong_engine", f"only {MT5_ENGINE} versions run in the MT5 EA", 409)
    if (row.source_file or "").startswith("generated:"):
        # v03.9.5: a generated version may use research-engine-only capabilities (techi-generator/6); the EA runs
        # only what is verified for MQL5 (format 1 + the parity allow-list, D-C1). Research in Docker stays allowed.
        from maq_api.factory import campaign as factory_campaign
        from maq_api.factory import candidates

        parity = candidates.mql5_parity(row.spec or {}, factory_campaign.PARITY_INDICATORS)
        if not parity["verified"]:
            raise EaError("no_mql5_parity", "this generated version uses research-engine-only capabilities: "
                          + "; ".join(parity["reasons"]), 409, list(parity["reasons"]))  # fmt: skip
    canonical = protocol.strict_loads(spec.canonical())
    assert isinstance(canonical, dict)
    return row, canonical


def mode_rule(session: Session, kind: str, version_id: str, *, starting: bool = False) -> str:
    """The qualification flag for ``kind`` (raises when the mode is refused for the version)."""
    if kind == "experimental_paper":
        return NOT_QUALIFICATION
    if kind == "qualified_paper":
        state = lifecycle_state(session, version_id)
        accepted = (
            (QUALIFIED_PAPER_ELIGIBLE, PAPER_ACTIVE) if starting else (QUALIFIED_PAPER_ELIGIBLE,)
        )
        if state not in accepted:
            raise EaError("not_qualified_paper_eligible",
                          f"qualified PAPER needs lifecycle state {QUALIFIED_PAPER_ELIGIBLE} "
                          f"(this version: {state})", 409, [f"lifecycle_state:{state}"])  # fmt: skip
        if starting:  # F2: every qualified PAPER start needs native acceptance (derived on read, never inferred)
            from maq_api.research import native

            found = native.accepted(session, version_id)
            if found["accepted"] is not True:
                raise EaError("native_acceptance_missing",
                              "a qualified PAPER start needs native acceptance (imported Windows Strategy Tester "
                              f"evidence within the declared tolerances; this version: {found['status']})", 409,
                              [f"native_acceptance:{found['status']}", f"reason:{found['reason']}"])  # fmt: skip
        return QUALIFIED_PAPER_ELIGIBLE
    if kind == "demo":
        refused = _demo_refused()
        if refused is not None:
            raise refused
        raise EaError("demo_unavailable", "DEMO execution through the EA is not implemented", 423)
    raise EaError("invalid_kind", "unknown portfolio kind")


@dataclass
class AssignOutcome:
    row: EaAssignment
    created: bool
    replaced: int | None = None


def assign(session: Session, portfolio_id: str, *, version_id: str, trading_mode: str,
           risk: dict[str, Any] | None, sessions: dict[str, Any] | None, costs: dict[str, Any] | None,
           manifest_hours: int, valid_until: datetime | None, actor: str | None, ip: str | None,
           reason: str, now: datetime | None = None,
           confirm_risk_increase: bool = False, magic: int | None = None) -> AssignOutcome:  # fmt: skip
    now = now or datetime.now(UTC)
    owner = portfolio(session, portfolio_id)
    if archive_event(session, portfolio_id) is not None:
        raise EaError("archived", "the portfolio is archived", 409)
    if trading_mode not in EA_TRADING_MODES:
        raise EaError("invalid_trading_mode", "trading_mode is STRATEGY_ONLY or HYBRID (AI_FUSION never "
                      "runs in the EA)")  # fmt: skip
    version, spec = _version(session, version_id)
    try:
        qualification = mode_rule(session, owner.kind, version.id)
        experimental = owner.kind == "experimental_paper"
        policy = build.risk_policy(spec, risk, experimental=experimental,
                                   confirm_risk_increase=confirm_risk_increase)  # fmt: skip
        session_block = build.sessions(spec, sessions)
        cost_block = build.costs(costs)
    except build.CompileError as error:
        refused = EaError(error.code, str(error), 422, error.reasons)
        if error.code == "risk_increase_unconfirmed":
            _audit_refusal(session, portfolio_id, "assign", refused, actor, ip)
        raise refused from None
    except EaError as error:
        _audit_refusal(session, portfolio_id, "assign", error, actor, ip)
        raise
    if not 1 <= manifest_hours <= build.MAX_MANIFEST_HOURS:
        raise EaError("validity_invalid", f"manifest_hours must be 1..{build.MAX_MANIFEST_HOURS}")
    if valid_until is not None and valid_until <= now:
        raise EaError("validity_invalid", "valid_until must lie in the future")
    current = current_assignment(session, portfolio_id)
    values = {"strategy_version_id": version.id, "trading_mode": trading_mode, "symbol": version.instrument,
              "risk_policy": policy, "sessions": session_block, "costs": cost_block,
              "manifest_hours": manifest_hours, "valid_until": valid_until, **_place(session, magic, portfolio_id)}  # fmt: skip
    if current is not None and current.status == "active" and all(
            getattr(current, k) == v for k, v in values.items()):  # fmt: skip
        return AssignOutcome(current, False)
    replaced = current.id if current is not None and current.status == "active" else None
    increase = build.risk_increase(policy) if experimental else None
    row = EaAssignment(portfolio_id=portfolio_id, mode=owner.kind, status="active", qualification=qualification,
                       requested_by=actor, reason=reason.strip(),
                       details={"replaces": replaced, "strategy_id": version.strategy_id,
                                "version_label": version.version_label,
                                "hybrid_results_separate": trading_mode == "HYBRID",
                                "risk_loosened_vs_version": build.loosened_keys(spec, policy),
                                "risk_increase_confirmed": increase},
                       **values)  # fmt: skip
    session.add(row)
    session.flush()
    audit.append(session, action="ea.assignment_recorded", target_type=AUDIT_TARGET, target_id=portfolio_id,
                 summary=f"EA {portfolio_id}: {version.strategy_id} {version.version_label} "
                 f"{owner.kind} {trading_mode}" + (f" (replaces #{replaced})" if replaced else ""),
                 details={"assignment_id": row.id, "version_id": version.id, "mode": owner.kind,
                          "trading_mode": trading_mode, "qualification": qualification, "risk": policy,
                          "risk_loosened_vs_version": build.loosened_keys(spec, policy),
                          "risk_increase_confirmed": increase,
                          "replaces": replaced, "reason": reason.strip()}, actor=actor, ip=ip)  # fmt: skip
    return AssignOutcome(row, True, replaced)


def _place(session: Session, magic: int | None, portfolio_id: str) -> dict[str, Any]:
    """Where the Gold Bot runs (OD-47): its own terminal and the account bound to it now. Nothing without a magic number."""
    if magic is None:
        return {}
    bound = bound_account(session, EA_SCALPING)
    if bound is None:
        raise EaError("terminal_not_bound", f"no account is bound to terminal {EA_SCALPING}", 409)
    taken = session.scalar(select(EaAssignment.portfolio_id).where(
        EaAssignment.terminal_id == EA_SCALPING, EaAssignment.magic == magic, EaAssignment.status == "active",
        EaAssignment.portfolio_id != portfolio_id, EaAssignment.id.in_(
            select(func.max(EaAssignment.id)).group_by(EaAssignment.portfolio_id))).limit(1))  # fmt: skip
    if taken is not None:  # the database trigger refuses it too, also for a writer that is faster
        raise EaError("magic_in_use", f"this magic number is live in portfolio {taken}", 409)
    return {"magic": magic, "terminal_id": EA_SCALPING, "account_id": bound.id}


def withdraw(session: Session, portfolio_id: str, *, actor: str | None, ip: str | None,
             reason: str) -> EaAssignment:  # fmt: skip
    current = active_assignment(session, portfolio_id)
    if current is None:
        raise EaError("no_active_assignment", "the portfolio has no active assignment", 409)
    row = EaAssignment(portfolio_id=portfolio_id, strategy_version_id=current.strategy_version_id,
                       mode=current.mode, trading_mode=current.trading_mode, status="withdrawn",
                       symbol=current.symbol, risk_policy=current.risk_policy, sessions=current.sessions,
                       costs=current.costs, manifest_hours=current.manifest_hours,
                       valid_until=current.valid_until, qualification=current.qualification,
                       requested_by=actor, reason=reason.strip(), magic=current.magic, terminal_id=current.terminal_id,
                       account_id=current.account_id, details={"withdraws": current.id})  # fmt: skip
    session.add(row)
    session.flush()
    audit.append(session, action="ea.assignment_withdrawn", target_type=AUDIT_TARGET, target_id=portfolio_id,
                 summary=f"EA {portfolio_id}: assignment #{current.id} withdrawn",
                 details={"assignment_id": row.id, "withdraws": current.id, "reason": reason.strip()},
                 actor=actor, ip=ip)  # fmt: skip
    return row


# --------------------------------------------------------------------------- live terminal
@dataclass(frozen=True)
class LiveTerminal:
    """The account and symbol specs from the API's cached monitor snapshot (never a broker call)."""

    account: dict[str, Any] | None
    specs: dict[str, dict[str, Any]] = field(default_factory=dict)
    problem: str | None = None

    @classmethod
    def from_monitor(cls, monitor: Any) -> LiveTerminal:
        from maq_api.services.strategy_router import GatewayObservation

        observation = GatewayObservation.from_monitor(monitor)
        why = observation.not_live()
        snap = monitor.snapshot
        identity = snap.identity
        if why is not None:
            from maq_api.messages import render

            return cls(None, {}, render(why))
        if (
            identity is None
            or identity.account_kind != "demo"
            or not identity.server
            or not identity.login_masked
        ):
            return cls(None, {}, "the terminal's DEMO account identity is not known")
        account = {"server": identity.server, "login_masked": identity.login_masked,
                   "company": identity.company, "kind": identity.account_kind}  # fmt: skip
        return cls(account, dict(snap.specs))


# --------------------------------------------------------------------------- control
@dataclass
class ControlOutcome:
    event: EaEvent
    answer: GatewayAnswer | None

    @property
    def delivered(self) -> bool:
        return self.event.outcome == "delivered"

    def body(self) -> dict[str, Any]:
        return {"action": self.event.action, "delivered": self.delivered, "event": _event_view(self.event),
                "effects": _effects(self.event.action),
                "gateway": {"status": self.answer.status, "error": self.answer.body.get("error"),
                            "code": self.answer.body.get("code"),
                            "detail": self.answer.body.get("detail")} if self.answer else None}  # fmt: skip


def _config_version(session: Session, portfolio_id: str) -> int:
    count = session.scalar(select(func.count()).select_from(EaAssignment)
                           .where(EaAssignment.portfolio_id == portfolio_id))  # fmt: skip
    return max(int(count or 0), 1)


def control(session: Session, portfolio_id: str, action: str, *, gateway: EaGateway, live: LiveTerminal,
            environment: str, actor: str | None, ip: str | None, reason: str,
            now: datetime | None = None) -> ControlOutcome:  # fmt: skip
    """Compile and deliver one control action; the outcome (delivered or failed) is recorded."""
    now = now or datetime.now(UTC)
    if action not in (*ACTIONS, "revoke"):
        raise EaError("invalid_action", f"action must be one of {', '.join(ACTIONS)}")
    owner = portfolio(session, portfolio_id)
    if action in ("start", "resume") and archive_event(session, portfolio_id) is not None:
        raise EaError("archived", "the portfolio is archived", 409)
    state = control_state(session, portfolio_id, now)
    assignment = active_assignment(session, portfolio_id)
    try:
        if action == "start":
            kind, body, valid_until = "manifest", *_start_manifest(session, owner, assignment, live,
                                                                  environment, now)  # fmt: skip
        else:
            if state["manifest"] is None:
                raise EaError("not_started", "nothing was started on this portfolio", 409)
            if action == "resume":
                if state["state"] != "paused":
                    raise EaError("not_paused", f"resume needs a paused portfolio (now: {state['state']}); "
                                  "after a stop or an expiry use start", 409)  # fmt: skip
                if assignment is None:
                    raise EaError("no_active_assignment", "the assignment was withdrawn", 409)
                mode_rule(session, owner.kind, assignment.strategy_version_id, starting=True)
            kind, body, valid_until = (
                "command",
                build.command_body(portfolio_id, action, reason),
                None,
            )
    except build.CompileError as error:
        refused = EaError(error.code, str(error), 409, error.reasons)
        _audit_refusal(session, portfolio_id, action, refused, actor, ip)
        raise refused from None
    except EaError as error:
        _audit_refusal(session, portfolio_id, action, error, actor, ip)
        raise
    return _deliver(session, portfolio_id, action, kind, body, gateway=gateway, assignment=assignment,
                    valid_until=valid_until, actor=actor, ip=ip, reason=reason)  # fmt: skip


def _deliver(session: Session, portfolio_id: str, action: str, kind: str, body: dict[str, Any], *,
             gateway: EaGateway, assignment: EaAssignment | None, valid_until: datetime | None,
             actor: str | None, ip: str | None, reason: str) -> ControlOutcome:  # fmt: skip
    """Hand one compiled body to the gateway and record the outcome (delivered or failed) plus an audit event."""
    answer = gateway.deliver(kind, body)
    delivered = answer.ok and isinstance(answer.body.get("seq"), int)
    event = EaEvent(portfolio_id=portfolio_id, assignment_id=assignment.id if assignment else None,
                    kind="control", action=action, outcome="delivered" if delivered else "failed",
                    seq=answer.body.get("seq") if delivered else None,
                    digest=answer.body.get("digest") if delivered else None,
                    file_id=body.get("manifest_id") or body.get("command_id"), valid_until=valid_until,
                    requested_by=actor, reason=reason.strip(),
                    details={"effects": _effects(action), "gateway_status": answer.status,
                             "gateway_error": answer.body.get("error"), "gateway_code": answer.body.get("code"),
                             "issued_at": answer.body.get("issued_at"),
                             **({"mode": body["mode"], "trading_mode": body["trading_mode"],
                                 "config_version": body["config_version"], "valid_from": body["valid_from"],
                                 "account_server": body["account"]["server"]} if kind == "manifest" else {}),
                             **({"format": body["format"], "prev_sha256": body["prev_sha256"]}
                                if action == RESTORE_ACTION else {})})  # fmt: skip
    session.add(event)
    session.flush()
    audit.append(session, action=f"ea.control_{'delivered' if delivered else 'failed'}", target_type=AUDIT_TARGET,
                 target_id=portfolio_id, summary=f"EA {portfolio_id}: {action} "
                 f"{'delivered (seq ' + str(event.seq) + ')' if delivered else 'NOT delivered'}",
                 details={"event_id": event.id, "action": action, "seq": event.seq, "digest": event.digest,
                          "gateway_status": answer.status, "reason": reason.strip()},
                 actor=actor, ip=ip, severity="info" if delivered else "warning")  # fmt: skip
    return ControlOutcome(event, answer)


def restore_prev_state(session: Session, portfolio_id: str, *, prev_sha256: str, gateway: EaGateway,
                       actor: str | None, ip: str | None, reason: str,
                       now: datetime | None = None) -> ControlOutcome:  # fmt: skip
    """D-DUR-1: deliver the operator-signed restore of the EA's ``.prev`` state generation (techi-ea-command/2).

    The caller has checked a FRESH password + TOTP. Refused for a demo portfolio while the locks hold, for an
    archived portfolio and unless the delivered manifest is running or paused. The EA's result is always PAUSED;
    the EA itself also needs a frozen portfolio, a valid ``.prev`` whose digest line is ``prev_sha256`` and a seq
    above the ``.prev``'s last seq (the gateway numbers it on the portfolio's one stream).
    """
    now = now or datetime.now(UTC)
    owner = portfolio(session, portfolio_id)
    try:
        if owner.kind == "demo" and (refused := _demo_refused()) is not None:
            raise refused
        if archive_event(session, portfolio_id) is not None:
            raise EaError("archived", "the portfolio is archived", 409)
        state = control_state(session, portfolio_id, now)
        if state["manifest"] is None:
            raise EaError("not_started", "nothing was started on this portfolio", 409)
        if state["state"] not in RESTORE_FROM_STATES:
            raise EaError("restore_not_allowed", f"a restore needs a running or paused portfolio (now: "
                          f"{state['state']}); after a stop, a revoke or an expiry use start", 409)  # fmt: skip
        body = build.restore_command_body(portfolio_id, prev_sha256, reason)
    except build.CompileError as error:
        failure = EaError(error.code, str(error), 422, error.reasons)
        _audit_refusal(session, portfolio_id, RESTORE_ACTION, failure, actor, ip)
        raise failure from None
    except EaError as error:
        _audit_refusal(session, portfolio_id, RESTORE_ACTION, error, actor, ip)
        raise
    return _deliver(session, portfolio_id, RESTORE_ACTION, "command", body, gateway=gateway,
                    assignment=active_assignment(session, portfolio_id), valid_until=None, actor=actor, ip=ip,
                    reason=reason)  # fmt: skip


def _start_manifest(session: Session, owner: EaPortfolio, assignment: EaAssignment | None, live: LiveTerminal,
                    environment: str, now: datetime) -> tuple[dict[str, Any], datetime]:  # fmt: skip
    if assignment is None:
        raise EaError("no_active_assignment", "assign a strategy version first", 409)
    mode_rule(session, owner.kind, assignment.strategy_version_id, starting=True)  # at every start
    version, spec = _version(session, assignment.strategy_version_id)
    if live.account is None:
        raise EaError(
            "terminal_not_live", f"the terminal identity is not live: {live.problem}", 409
        )
    spec_dump = live.specs.get(assignment.symbol)
    if spec_dump is None:
        raise EaError("symbol_spec_unavailable", f"no live symbol spec for {assignment.symbol} "
                      "(is it a monitored instrument?)", 409)  # fmt: skip
    body = build.manifest_body(
        portfolio_id=owner.id, assignment_id=assignment.id, environment=environment, mode=owner.kind,
        trading_mode=assignment.trading_mode, account=live.account, symbol=build.symbol_block(spec_dump),
        version_id=version.id, spec=spec, risk=assignment.risk_policy, initial_capital=owner.initial_capital,
        currency=owner.currency, cost_block=assignment.costs, session_block=assignment.sessions,
        config_version=_config_version(session, owner.id), now=now, hours=assignment.manifest_hours,
        valid_until=assignment.valid_until,
    )  # fmt: skip
    return body, protocol.parse_stamp(body["valid_until"])


def deliver_context(gateway: EaGateway, body: dict[str, Any]) -> GatewayAnswer:
    """Transport for ``techi-ai-context/1`` (HYBRID): the analysis scheduler produces the body; it is
    validated unchanged and handed to the gateway, which numbers and signs it per symbol."""
    try:
        checked = build.context_body(body)
    except build.CompileError as error:
        raise EaError(error.code, str(error), 422, error.reasons) from None
    return gateway.deliver("context", checked)


# --------------------------------------------------------------------------- views
def _age(value: Any, now: datetime) -> float | None:
    try:
        return round((now - protocol.parse_stamp(value)).total_seconds(), 1)
    except protocol.ProtocolError:
        return None


def ea_view(latest: dict[str, Any] | None, now: datetime) -> dict[str, Any]:
    """The EA's live telemetry for one portfolio (from the importer's last read), with health."""
    if latest is None:
        return {"health": "no_telemetry", "status": None}
    status = latest.get("status")
    if not isinstance(status, dict):
        return {"health": "unreadable", "status": None, "status_error": latest.get("status_error"),
                "received_at": latest.get("received_at")}  # fmt: skip
    age = _age(status.get("heartbeat_at"), now)
    health = "ok" if age is not None and age <= HEARTBEAT_STALE_SECONDS else "stale"
    return {"health": health, "heartbeat_age_seconds": age, "received_at": latest.get("received_at"),
            "status": status, "gateway_manifest": latest.get("manifest"),
            "gateway_command": latest.get("command")}  # fmt: skip


def realized(session: Session, portfolio_id: str) -> dict[str, Any]:
    count, net = session.execute(select(func.count(), func.coalesce(func.sum(EaTrade.net), 0.0))
                                 .where(EaTrade.portfolio_id == portfolio_id)).one()  # fmt: skip
    return {"closed_trades": int(count or 0), "realized_pnl": round(float(net or 0.0), 2)}


def portfolio_view(session: Session, row: EaPortfolio, latest: dict[str, Any] | None,
                   now: datetime) -> dict[str, Any]:  # fmt: skip
    current = current_assignment(session, row.id)
    version = session.get(FactoryStrategyVersion, current.strategy_version_id) if current else None
    archived = archive_event(session, row.id)
    return {"id": row.id, "name": row.name, "kind": row.kind, "initial_capital": row.initial_capital,
            "currency": row.currency, "virtual": True, "created_by": row.created_by,
            "created_at": row.created_at.isoformat(),
            "archived_at": archived.created_at.isoformat() if archived else None,
            "assignment": assignment_view(current, version), "control": control_state(session, row.id, now),
            "ea": ea_view(latest, now), "ledger": realized(session, row.id)}  # fmt: skip


def trades(session: Session, portfolio_id: str, limit: int = 200) -> list[dict[str, Any]]:
    rows = session.scalars(select(EaTrade).where(EaTrade.portfolio_id == portfolio_id)
                           .order_by(EaTrade.trade_seq.desc()).limit(limit))  # fmt: skip
    return [{"trade_seq": t.trade_seq, "ticket": t.ticket, "side": t.side, "volume": t.volume,
             "entry_price": t.entry_price, "entry_time": t.entry_time.isoformat(), "exit_price": t.exit_price,
             "exit_time": t.exit_time.isoformat(), "exit_reason": t.exit_reason, "gross": t.gross,
             "commission": t.commission, "swap": t.swap, "slippage_cost": t.slippage_cost, "net": t.net,
             "balance_after": t.balance_after, "manifest_id": t.manifest_id, "version_id": t.version_id,
             "bar_open_time": t.bar_open_time.isoformat()} for t in rows]  # fmt: skip


def equity(session: Session, row: EaPortfolio, latest: dict[str, Any] | None) -> dict[str, Any]:
    """Realized balance after every closed virtual trade, its drawdown from the running peak, and the
    EA's current (live, unrealized-inclusive) equity as the last point when telemetry is present."""
    points = [{"t": row.created_at.isoformat(), "balance": row.initial_capital, "drawdown": 0.0,
               "kind": "initial"}]  # fmt: skip
    peak = row.initial_capital
    max_dd = 0.0
    for trade in session.scalars(select(EaTrade).where(EaTrade.portfolio_id == row.id)
                                 .order_by(EaTrade.trade_seq)):  # fmt: skip
        peak = max(peak, trade.balance_after)
        dd = (peak - trade.balance_after) / peak if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
        points.append({"t": trade.exit_time.isoformat(), "balance": trade.balance_after,
                       "drawdown": round(dd, 6), "kind": "closed_trade", "trade_seq": trade.trade_seq})  # fmt: skip
    live = None
    status = (latest or {}).get("status")
    ledger = status.get("ledger") if isinstance(status, dict) else None
    if (
        isinstance(status, dict)
        and isinstance(ledger, dict)
        and isinstance(ledger.get("equity"), (int, float))
    ):
        live = {"t": status.get("heartbeat_at"), "equity": float(ledger["equity"]),
                "balance": ledger.get("balance"), "unrealized_pnl": ledger.get("unrealized_pnl")}  # fmt: skip
    return {"portfolio_id": row.id, "currency": row.currency, "initial_capital": row.initial_capital,
            "basis": "virtual_ledger_closed_trades", "points": points, "max_drawdown": round(max_dd, 6),
            "current_drawdown": points[-1]["drawdown"], "live": live}  # fmt: skip


def overview(session: Session, latest: dict[str, dict[str, Any]], *, environment: str,
             gateway: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:  # fmt: skip
    now = now or datetime.now(UTC)
    rows = list(
        session.scalars(select(EaPortfolio).order_by(EaPortfolio.created_at, EaPortfolio.id))
    )
    return {"environment": environment, "locks": locks(), "gateway": gateway,
            "kinds": list(EA_PORTFOLIO_KINDS), "trading_modes": list(EA_TRADING_MODES),
            "actions": list(ACTIONS), "effects": EFFECTS,
            "heartbeat_stale_seconds": HEARTBEAT_STALE_SECONDS,
            "portfolios": [portfolio_view(session, r, latest.get(r.id), now) for r in rows],
            "generated_at": now.isoformat()}  # fmt: skip


def detail(session: Session, portfolio_id: str, latest: dict[str, Any] | None,
           now: datetime | None = None) -> dict[str, Any]:  # fmt: skip
    now = now or datetime.now(UTC)
    row = portfolio(session, portfolio_id)
    history = list(session.scalars(select(EaAssignment).where(EaAssignment.portfolio_id == portfolio_id)
                                   .order_by(EaAssignment.id.desc()).limit(50)))  # fmt: skip
    events = list(session.scalars(select(EaEvent).where(EaEvent.portfolio_id == portfolio_id)
                                  .order_by(EaEvent.id.desc()).limit(50)))  # fmt: skip
    versions = {v.id: v for v in session.scalars(select(FactoryStrategyVersion).where(
        FactoryStrategyVersion.id.in_({h.strategy_version_id for h in history})))}  # fmt: skip
    return {**portfolio_view(session, row, latest, now),
            "assignments": [assignment_view(h, versions.get(h.strategy_version_id)) for h in history],
            "events": [_event_view(e) for e in events]}  # fmt: skip


def eligible_versions(session: Session) -> list[dict[str, Any]]:
    """Registered MT5 versions with their lifecycle state (what each portfolio kind may run)."""
    out = []
    for row in session.scalars(select(FactoryStrategyVersion).where(FactoryStrategyVersion.engine == MT5_ENGINE)
                               .order_by(FactoryStrategyVersion.registered_at.desc())):  # fmt: skip
        state = lifecycle_state(session, row.id)
        out.append({"version_id": row.id, "strategy_id": row.strategy_id, "version_label": row.version_label,
                    "instrument": row.instrument, "timeframe": row.timeframe, "status": row.status,
                    "readable": readable(row) is not None, "lifecycle_state": state,
                    "allowed": {"experimental_paper": readable(row) is not None,
                                "qualified_paper": state == QUALIFIED_PAPER_ELIGIBLE and readable(row) is not None,
                                "demo": False}})  # fmt: skip
    return out


STALE_AFTER: Final = timedelta(seconds=HEARTBEAT_STALE_SECONDS)


# --------------------------------------------------------------------------- integration hooks
def qualified_trade_count(
    session: Session, version_id: str, *, since: datetime | None = None
) -> int:
    """Closed virtual trades of ``version_id`` that may count towards its qualified PAPER (for the
    lifecycle's 100-trade rule): only ``qualified_paper`` portfolios and only trades of manifests that
    ran STRATEGY_ONLY (HYBRID and experimental results never count)."""
    started = select(EaEvent.file_id).where(
        EaEvent.kind == "control",
        EaEvent.action == "start",
        EaEvent.outcome == "delivered",
        EaEvent.details["trading_mode"].as_string() == "STRATEGY_ONLY",
    )
    query = (
        select(func.count())
        .select_from(EaTrade)
        .join(EaPortfolio, EaPortfolio.id == EaTrade.portfolio_id)
        .where(EaTrade.version_id == version_id, EaPortfolio.kind == "qualified_paper")
        .where(EaTrade.manifest_id.in_(started))
    )
    if since is not None:
        query = query.where(EaTrade.exit_time >= since)
    return int(session.scalar(query) or 0)


def hybrid_symbols(session: Session) -> set[str]:
    """Symbols with an active HYBRID assignment (an AI context is only sent for these)."""
    out: set[str] = set()
    for row in session.scalars(select(EaPortfolio)):
        current = active_assignment(session, row.id)
        if (
            current is not None
            and current.trading_mode == "HYBRID"
            and archive_event(session, row.id) is None
        ):
            out.add(current.symbol)
    return out


# ------------------------------------------------------------------ v03.5.0 integration: lifecycle hooks
def lifecycle_assignments(session: Session, version_id: str) -> list[dict[str, Any]]:
    """The version's ACTIVE EA assignments, for ``factory.lifecycle.active_assignments`` (an archive is
    refused while one exists)."""
    out: list[dict[str, Any]] = []
    for portfolio in session.scalars(select(EaPortfolio).order_by(EaPortfolio.id)):
        current = active_assignment(session, portfolio.id)
        if current is not None and current.strategy_version_id == version_id:
            out.append({"source": "ea_bridge", "portfolio_id": portfolio.id,
                        "mode": current.mode, "id": current.id})  # fmt: skip
    return out


def lifecycle_trade_count(session: Session, version_id: str, since: datetime) -> int | None:
    """``factory.lifecycle`` trade counter: closed STRATEGY_ONLY qualified-PAPER trades since ``since``."""
    return qualified_trade_count(session, version_id, since=since)


def register_lifecycle_hooks() -> None:
    """Register the EA bridge with the strategy lifecycle (idempotent)."""
    from maq_api.factory import lifecycle as factory_lifecycle  # local: avoids an import cycle

    factory_lifecycle.register_assignment_provider(lifecycle_assignments)
    factory_lifecycle.register_trade_counter(lifecycle_trade_count)

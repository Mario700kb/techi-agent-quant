"""Operator actions on Scalping Experimental PAPER. The routes did the authentication; every other condition is here.

Starting and changing the configuration need a reauthentication. Stopping never does: it only reduces risk. None of these
actions touches the Intraday PAPER engine, the global kill switch or an execution lock.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import ScalpAccount, ScalpExperiment
from maq_api.scalping import config as cfg
from maq_api.scalping import ledger, protocol
from maq_api.services import config_versions as cv
from maq_api.services import market_status
from maq_api.services.ai_accounts import ConfigError


def _audit(db: Session, action: str, actor: str | None, summary: str, details: dict[str, Any]) -> None:
    from maq_api.security import audit

    audit.append(db, action=f"scalping.{action}", target_type="scalping_paper", target_id=ledger.ACCOUNT, actor=actor,
                 severity="warning", summary=summary[:250], details=details)  # fmt: skip


def save_config(db: Session, ctx: Any, actor: str, values: dict[str, Any], base_version: int) -> dict[str, Any]:
    """A new version of the configuration of the NEXT activation (operator 2026-12-21: it may be prepared while an
    experiment runs). A running experiment never reads it: the engine, its positions and its limits use the
    configuration stored with the experiment itself (``ScalpExperiment.config``, bound by its sha256), and only
    ``activate`` reads the saved one. Nothing here touches the ledger, a position, a gate or a lock."""
    row = ledger.account(db)
    exp = ledger.experiment(db, row) if row is not None else None
    running = exp is not None and row is not None and (row.status == "running" or bool(ledger.active_positions(db)))
    note = (f"Scalping Experimental PAPER · next activation (experiment {exp.id} keeps its own configuration)"
            if running and exp is not None else "Scalping Experimental PAPER")  # fmt: skip
    try:
        limits = protocol.offered(ctx.settings).body["hard_limits"]
        beyond = cfg.outside(cfg.validated(values), limits)
        if beyond:  # valid values, but not under the protocol an activation would start
            first = beyond[0]
            raise cv.VersionError(422, "invalid_scalping_config",
                                  f"{first}: the offered protocol allows {limits[first]['min']:g} to {limits[first]['max']:g}", first)  # fmt: skip
        version = cv.propose(db, actor, cfg.KIND, cfg.KEY, values, base_version=base_version, note=note)
        cv.activate(db, actor, cfg.KIND, cfg.KEY, version.version)
    except cv.VersionError as error:
        raise ConfigError(error.status, error.code, error.message, error.field) from None
    return {"version": version.version, "sha256": version.content_sha256}


def _coverage(ctx: Any) -> dict[str, Any] | None:
    """What the hours before this activation measured, required or not (``protocol.gates`` has just measured it)."""
    kept = ctx.scalping.coverage
    return dict(kept[1]) if kept is not None else None


def activate(db: Session, ctx: Any, *, actor: str, protocol_sha256: str, config_sha256: str, data_use_reference: str,
             now: datetime | None = None) -> ScalpExperiment:  # fmt: skip
    """Start one experiment under exactly the protocol and configuration the operator confirmed."""
    now = now or datetime.now(UTC)
    row = ledger.lock(db)
    if row is None:
        try:
            with db.begin_nested():
                row = ledger.create_account(db, now)
        except IntegrityError:
            raise ConfigError(409, "already_running", "another activation was faster; reload the page") from None
    if row.status == "running":
        raise ConfigError(409, "already_running", "the engine is already running")
    offer = protocol.offered(ctx.settings)
    if protocol_sha256 != offer.sha256:
        raise ConfigError(409, "protocol_changed", "the protocol is not the one you confirmed", "protocol_sha256")
    measured = protocol.gates(db, ctx, now)
    open_gates = [g for g in measured if not g["ok"]]
    if open_gates:
        raise ConfigError(409, "gates_open", "; ".join(f"{g['label']}: {g['note']}" for g in open_gates)[:500])
    config = cfg.stored(db)
    if config_sha256 != cfg.sha256(config):
        raise ConfigError(409, "config_changed", "the configuration is not the one you confirmed", "config_sha256")
    beyond = cfg.outside(config, offer.body["hard_limits"])
    if beyond:
        raise ConfigError(409, "config_outside_protocol", f"this protocol does not allow the saved value of: {', '.join(beyond)}", beyond[0])
    source = protocol.source_now(db, ctx)  # what the experiment is bound to: another account, server or type opens nothing
    if source is None or not source.complete:
        raise ConfigError(409, "gates_open", "the terminal's account is not known")
    # OD-66: approved together with the protocol whose holiday clause it replaces
    policy = {"market_policy": market_status.policy_mark()} if offer.sha256 in protocol.SESSIONED else {}
    made = ScalpExperiment(protocol=offer.body, protocol_sha256=protocol_sha256, config=cfg.content(config),
                           config_sha256=config_sha256, eligibility={"gates": measured, "source": source.as_dict(), "coverage": _coverage(ctx), **policy},
                           data_use_reference=data_use_reference.strip()[:255], activated_by=actor, activated_at=now)  # fmt: skip
    db.add(made)
    db.flush()
    row.experiment_id = made.id
    ledger.set_status(db, row, "running", "activated by the operator", now, flatten=False, actor=actor)
    _audit(db, "activated", actor, "Scalping Experimental PAPER activated (virtual account only, no broker order)",
           {"experiment": made.id, "protocol_sha256": protocol_sha256, "config_sha256": config_sha256})  # fmt: skip
    return made


def stop(db: Session, actor: str | None, reason: str, *, emergency: bool, now: datetime | None = None) -> bool:
    """Stop the entries; ``emergency`` also closes every open virtual position at the next observed price.

    A stop is final for this activation: only a new activation starts the engine again."""
    now = now or datetime.now(UTC)
    row: ScalpAccount | None = ledger.lock(db)
    if row is None:
        return False
    active = ledger.active_positions(db)
    for p in active:
        if p.status == "reserved":
            ledger.cancel(db, p, "emergency_stop" if emergency else "stopped", now)
    still_open = any(p.status == "open" for p in active)
    if row.status != "running" and not (emergency and still_open and not row.flatten_requested):
        return False
    status = "halted" if row.status == "halted" else "stopped"
    ledger.set_status(db, row, status, reason, now, flatten=(emergency and still_open) or row.flatten_requested,
                      actor=actor)  # fmt: skip
    _audit(db, "emergency_stop" if emergency else "stopped", actor, f"Scalping Experimental PAPER stopped: {reason}",
           {"emergency": emergency, "open_positions": sum(p.status == "open" for p in active)})  # fmt: skip
    return True

"""Operator authentication (Phase 3.2a / M5; ADR-0015 §1-3; closes B1, CSRF part of B3).

Flow::

    POST /auth/login {username, password}
        -> operator with TOTP:     pre-auth token (body only; 5 min; single use; 5 attempts)
        -> operator without TOTP:  enrolment-only session (loopback / admin network only,
                                   within 24 h of `admin create` / `reset-mfa`)
    POST /auth/totp {pre_auth_token, code | recovery_code}
        -> full session: a NEW token in ``__Host-techi_session`` (rotation), CSRF token in body

* Sessions: DB rows store only SHA-256(token); idle 30 min, absolute 12 h; logout deletes.
* CSRF: ``HMAC-SHA256(session_key, session_token)``, sent as ``X-CSRF-Token`` on every
  non-GET, compared in constant time; never stored by the SPA outside memory.
* Lockout: 10 failures (password, TOTP or passkey) → 15 min, doubling per repeat up to 24 h. Responses
  never reveal whether a username exists (dummy-hash verification, one generic error).
* KEK unavailable → TOTP verification and enrolment fail closed (503); recovery codes still
  work and are audited CRITICAL. No bypass flag exists.
* Passkeys (OD-36 A): a user-verified WebAuthn assertion is a full sign-in on the passkey origin only
  (``POST /auth/passkey/options`` + ``/auth/passkey/verify``). Registration and removal need a FRESH
  password + TOTP. The lockout guards the guessable factors (password, TOTP, recovery code): a valid
  passkey still signs in while it runs and ends it (safe recovery: wrong passwords typed by anyone
  cannot shut the operator out); failed passkey assertions count towards it like any failure.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import secrets
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from maq_api.db.models import (
    Credential,
    Operator,
    OperatorPasskey,
    OperatorRecoveryCode,
    OperatorSession,
)
from maq_api.security import audit, passwords, totp, webauthn
from maq_api.security.envelope import CredentialError, SecretStore
from maq_api.security.kek import KekUnavailable, KeyRing, load_keyring
from maq_api.security.ratelimit import RateLimiter
from maq_api.security.rotation import sealed_of

log = logging.getLogger(__name__)

COOKIE = "__Host-techi_session"
IDLE = timedelta(minutes=30)
# AQ #16 / A0 A2-06: refresh the session row at most this often, so concurrent requests do not queue on one
# row lock; the idle window can therefore end up to this much earlier (never later).
TOUCH_INTERVAL = timedelta(seconds=60)
ABSOLUTE = timedelta(hours=12)
PRE_AUTH = timedelta(minutes=5)
PRE_AUTH_ATTEMPTS = 5
# Operator decision 2026-11-30 (was 5); TOTP stays mandatory and the per-IP limit is unchanged.
LOCK_THRESHOLD = 10
LOCK_BASE = timedelta(minutes=15)
LOCK_MAX = timedelta(hours=24)
ENROLMENT_WINDOW = timedelta(hours=24)
REAUTH_WINDOW = timedelta(minutes=5)
MAX_PASSKEYS = 5
PASSKEY_TRANSPORTS = frozenset({"usb", "nfc", "ble", "internal", "hybrid", "smart-card"})


class AuthError(Exception):
    """A refusal with an HTTP status and a stable error code (never a secret or a hint)."""

    def __init__(self, status: int, code: str, *, retry_after: int | None = None,
                 delay: float = 0.0) -> None:  # fmt: skip
        super().__init__(code)
        self.status, self.code, self.retry_after = status, code, retry_after
        # Global failure delay (failure storm). The route waits it out AFTER the database
        # session has committed, so a sleeping request never holds the write lock (R3 A-4).
        self.delay = delay


@dataclass(frozen=True)
class Issued:
    stage: str  # pre_auth | enrolment | full
    token: str
    session_id: str
    operator_id: str


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def canonical_username(username: str) -> str:
    return username.strip().casefold()


def _now() -> datetime:
    return datetime.now(UTC)


class AuthService:
    def __init__(
        self,
        *,
        kek_file: Any,
        session_key: bytes | None,
        admin_networks: Iterable[str] = (),
        clock: Callable[[], datetime] = _now,
        limiter: RateLimiter | None = None,
        loopback_is_local: bool = True,
        passkey_rp: tuple[str, str] | None = None,
    ) -> None:
        self._kek_file = kek_file
        # OD-36 A: (RP ID, origin) when passkeys can work on this deployment, else None.
        self.passkey_rp = webauthn.RelyingParty(*passkey_rp) if passkey_rp else None
        self.passkey_challenges = webauthn.ChallengeStore()
        # R5-D P1-3: behind the reverse proxy no genuine client is on loopback (the api is
        # reachable only through the proxy), so a loopback address can only have come from a
        # forwarded header. It must then never count as the admin network.
        self._loopback_is_local = loopback_is_local
        if session_key is None:
            # Loopback development without MAQ_API_SESSION_KEY_FILE: a per-process key. CSRF
            # tokens change at restart (the SPA re-reads /auth/session). `--behind-proxy`
            # refuses to start without the file.
            session_key = secrets.token_bytes(32)
            self.ephemeral_session_key = True
        else:
            self.ephemeral_session_key = False
        self._session_key = session_key
        self._admin_networks = tuple(ipaddress.ip_network(n, strict=False) for n in admin_networks)
        self._clock = clock
        self.limiter = limiter or RateLimiter()
        self._ring: KeyRing | None = None
        self.store_reason: str | None = "not_loaded"
        self._ring_lock = threading.Lock()

    # ------------------------------------------------------------------ credential store
    def store(self) -> SecretStore | None:
        """The secret store, or None when the KEK is unavailable (re-checked on each use)."""
        with self._ring_lock:
            if self._ring is None:
                try:
                    self._ring = load_keyring(self._kek_file)
                    self.store_reason = None
                except KekUnavailable as error:
                    self.store_reason = error.reason
                    return None
            return SecretStore(self._ring)

    def close(self) -> None:
        with self._ring_lock:
            if self._ring is not None:
                self._ring.close()
                self._ring = None

    # ------------------------------------------------------------------ tokens
    def csrf_token(self, session_token: str) -> str:
        return hmac.new(self._session_key, session_token.encode(), hashlib.sha256).hexdigest()

    def csrf_ok(self, session_token: str, header: str | None) -> bool:
        return bool(header) and hmac.compare_digest(self.csrf_token(session_token), header or "")

    def _issue(self, db: Session, operator: Operator, stage: str, ip: str | None,
               user_agent: str | None, *, mfa: bool = False) -> Issued:  # fmt: skip
        now = self._clock()
        token = secrets.token_urlsafe(32)
        lifetime = PRE_AUTH if stage == "pre_auth" else IDLE
        absolute = PRE_AUTH if stage == "pre_auth" else ABSOLUTE
        row = OperatorSession(
            operator_id=operator.id, token_hash=token_hash(token), stage=stage, totp_attempts=0,
            mfa_at=now if mfa else None, created_at=now, last_seen_at=now,
            expires_at=now + lifetime, absolute_expires_at=now + absolute, ip=ip,
            user_agent=(user_agent or "")[:255] or None,
        )  # fmt: skip
        db.add(row)
        db.flush()
        return Issued(stage, token, row.id, operator.id)

    def resolve(self, db: Session, token: str | None, *, stages: Iterable[str] = ("full",),
                touch: bool = True) -> OperatorSession | None:  # fmt: skip
        if not token:
            return None
        row = db.scalars(
            select(OperatorSession).where(OperatorSession.token_hash == token_hash(token))
        ).first()
        now = self._clock()
        if row is None or row.revoked_at is not None or row.stage not in set(stages):
            return None
        if now >= row.expires_at or now >= row.absolute_expires_at:
            return None
        operator = db.get(Operator, row.operator_id)
        if operator is None or operator.disabled_at is not None:
            return None
        if touch and row.stage != "pre_auth" and now - row.last_seen_at >= TOUCH_INTERVAL:
            expires = min(now + IDLE, row.absolute_expires_at)
            # Conditional, non-blocking UPDATE: only the first request after the interval writes, and a
            # row locked by another transaction is skipped (SKIP LOCKED) instead of waited for (QA #16-2).
            target = (
                select(OperatorSession.id)
                .where(
                    OperatorSession.id == row.id, OperatorSession.last_seen_at == row.last_seen_at
                )
                .with_for_update(skip_locked=True)
                .scalar_subquery()
            )
            result = db.execute(
                update(OperatorSession)
                .where(OperatorSession.id == target)
                .values(last_seen_at=now, expires_at=expires)
                .execution_options(synchronize_session=False)
            )
            if getattr(result, "rowcount", 0):
                set_committed_value(row, "last_seen_at", now)
                set_committed_value(row, "expires_at", expires)
        return row

    # ------------------------------------------------------------------ helpers
    def configured(self, db: Session) -> bool:
        return bool(db.scalar(select(func.count()).select_from(Operator)))

    def _admin_network(self, ip: str | None) -> bool:
        if not ip:
            return False
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if address.is_loopback:
            return self._loopback_is_local
        return any(address in net for net in self._admin_networks)

    def _rate(self, ip: str | None) -> None:
        retry = self.limiter.check(ip or "unknown")
        if retry is not None:
            raise AuthError(429, "rate_limited", retry_after=retry)

    def _fail(self, db: Session, operator: Operator | None, ip: str | None, action: str,
              *, reason: str) -> float:  # fmt: skip
        """Count and audit a failure; returns the global delay for the caller's AuthError."""
        now = self._clock()
        details: dict[str, Any] = {"reason": reason}
        severity = "warning"
        if operator is not None:
            # atomic in SQL: concurrent failures must each count (a read-modify-write lost increments)
            db.flush()
            count = db.execute(update(Operator).where(Operator.id == operator.id)
                               .values(failed_logins=Operator.failed_logins + 1)
                               .returning(Operator.failed_logins)).scalar_one()  # fmt: skip
            set_committed_value(operator, "failed_logins", count)
            if operator.failed_logins >= LOCK_THRESHOLD:
                duration = min(LOCK_BASE * (2**operator.lockouts), LOCK_MAX)
                operator.locked_until = now + duration
                operator.lockouts += 1
                operator.failed_logins = 0
                details["locked_minutes"] = int(duration.total_seconds() // 60)
                severity = "critical" if duration >= LOCK_MAX else "warning"
                audit.append(db, action="auth.lockout", target_type="operator",
                             target_id=operator.id, summary="operator locked after failures",
                             details=details, ip=ip, severity=severity)  # fmt: skip
        audit.append(db, action=action, target_type="operator",
                     target_id=operator.id if operator else None,
                     summary="authentication failed", details=details, ip=ip,
                     severity="warning")  # fmt: skip
        delay, alert = self.limiter.failure()
        if alert:
            log.critical("login failures exceed %s per hour", 100)
            audit.append(db, action="auth.failure_storm", target_type="system",
                         summary="login failures above the global limit", ip=ip,
                         severity="critical")  # fmt: skip
        return delay

    def _locked(self, operator: Operator) -> bool:
        return operator.locked_until is not None and self._clock() < operator.locked_until

    # ------------------------------------------------------------------ password step
    def login(self, db: Session, username: str, password: str, *, ip: str | None,
              user_agent: str | None) -> Issued:  # fmt: skip
        self._rate(ip)
        if not self.configured(db):
            raise AuthError(401, "auth_not_configured")
        name = canonical_username(username)[:64]
        operator = db.scalars(select(Operator).where(Operator.username == name)).first()
        valid = passwords.verify_secret(operator.password_hash if operator else None, password)
        if (
            operator is None
            or not valid
            or operator.disabled_at is not None
            or self._locked(operator)
        ):
            reason = ("unknown_user" if operator is None else "disabled" if operator.disabled_at
                      else "locked" if self._locked(operator) else "bad_password")  # fmt: skip
            delay = self._fail(db, operator if operator and reason == "bad_password" else None, ip,
                       "auth.login_failed", reason=reason)  # fmt: skip
            raise AuthError(401, "invalid_credentials", delay=delay)
        if passwords.needs_rehash(operator.password_hash):
            operator.password_hash = passwords.hash_secret(password)
        self._purge(db, operator.id)
        if operator.totp_enabled_at is None:
            now = self._clock()
            window_open = (
                operator.enrolment_expires_at is not None and now < operator.enrolment_expires_at
            )
            from_admin_network = self._admin_network(ip)
            if not window_open or not from_admin_network:
                audit.append(db, action="auth.enrolment_refused", target_type="operator",
                             target_id=operator.id, ip=ip, severity="warning",
                             summary="enrolment refused (window closed or not from the admin network)",
                             details={"window_open": window_open,
                                      "admin_network": from_admin_network})  # fmt: skip
                if not from_admin_network:
                    # Outside loopback/admin network a correct password must look exactly like a
                    # wrong one: a distinct answer would be a password oracle (review R3-2).
                    raise AuthError(401, "invalid_credentials")
                raise AuthError(403, "enrolment_not_allowed")
            issued = self._issue(db, operator, "enrolment", ip, user_agent)
            audit.append(db, action="auth.enrolment_session", target_type="operator",
                         target_id=operator.id, ip=ip, summary="password ok; enrolment-only session",
                         severity="info", actor=operator.id)  # fmt: skip
            return issued
        return self._issue(db, operator, "pre_auth", ip, user_agent)

    # ------------------------------------------------------------------ second factor
    def second_factor(self, db: Session, pre_auth_token: str, *, code: str | None,
                      recovery_code: str | None, ip: str | None, user_agent: str | None) -> Issued:  # fmt: skip
        self._rate(ip)
        row = self.resolve(db, pre_auth_token, stages=("pre_auth",), touch=False)
        if row is None:
            raise AuthError(401, "invalid_pre_auth")
        operator = db.get(Operator, row.operator_id)
        assert operator is not None
        db.flush()
        now = self._clock()
        # F-5a: the conditional UPDATE re-checks that the pre-auth session is still usable (a
        # concurrent revoke, expiry or delete in between refuses it with 401, never a 500).
        attempts = db.execute(update(OperatorSession)
                              .where(OperatorSession.id == row.id,
                                     OperatorSession.revoked_at.is_(None),
                                     OperatorSession.stage == "pre_auth",
                                     OperatorSession.expires_at > now,
                                     OperatorSession.absolute_expires_at > now)
                              .values(totp_attempts=OperatorSession.totp_attempts + 1)
                              .returning(OperatorSession.totp_attempts)).scalar_one_or_none()  # fmt: skip
        if attempts is None:
            raise AuthError(401, "invalid_pre_auth")
        set_committed_value(row, "totp_attempts", attempts)  # atomic: concurrent tries all count
        if row.totp_attempts > PRE_AUTH_ATTEMPTS or self._locked(operator):
            row.revoked_at = self._clock()
            raise AuthError(401, "invalid_pre_auth")
        if bool(code) == bool(recovery_code):
            raise AuthError(400, "one_factor_required")
        used_recovery = False
        if code:
            store = self.store()
            if store is None:
                audit.append(db, action="auth.totp_unavailable", target_type="operator",
                             target_id=operator.id, ip=ip, severity="critical",
                             summary="TOTP refused: credential store unavailable",
                             details={"reason": self.store_reason})  # fmt: skip
                raise AuthError(503, "credential_store_unavailable")
            step = self._verify_totp(db, store, operator, code)
            if step is None or not self._claim_step(db, operator, step):
                delay = self._fail(db, operator, ip, "auth.totp_failed", reason="bad_code")
                if row.totp_attempts >= PRE_AUTH_ATTEMPTS:
                    row.revoked_at = self._clock()
                raise AuthError(401, "invalid_code", delay=delay)
        else:
            if not self._use_recovery_code(db, operator, recovery_code or ""):
                delay = self._fail(
                    db, operator, ip, "auth.recovery_failed", reason="bad_recovery_code"
                )
                if row.totp_attempts >= PRE_AUTH_ATTEMPTS:
                    row.revoked_at = self._clock()
                raise AuthError(401, "invalid_code", delay=delay)
            used_recovery = True
        row.revoked_at = self._clock()  # the pre-auth token is single-use
        operator.failed_logins = 0
        operator.lockouts = 0
        operator.locked_until = None
        issued = self._issue(db, operator, "full", ip, user_agent, mfa=True)
        if used_recovery:
            unavailable = self.store() is None
            remaining = self.recovery_codes_left(db, operator.id)
            audit.append(db, action="auth.recovery_code_used", target_type="operator",
                         target_id=operator.id, actor=operator.id, ip=ip,
                         severity="critical" if unavailable else "warning",
                         summary="signed in with a recovery code",
                         details={"remaining": remaining, "store_unavailable": unavailable})  # fmt: skip
        audit.append(db, action="auth.login_succeeded", target_type="operator",
                     target_id=operator.id, actor=operator.id, ip=ip, severity="info",
                     summary="signed in", details={"factor": "recovery" if used_recovery else "totp"})  # fmt: skip
        return issued

    def _totp_row(self, db: Session, operator_id: str) -> Credential | None:
        return db.scalars(select(Credential).where(
            Credential.owner_type == "operator", Credential.owner_id == operator_id,
            Credential.kind == "totp_secret", Credential.deleted_at.is_(None),
        )).first()  # fmt: skip

    def _verify_totp(
        self, db: Session, store: SecretStore, operator: Operator, code: str
    ) -> int | None:
        row = self._totp_row(db, operator.id)
        if row is None:
            return None
        try:
            with store.use(sealed_of(row)) as secret:
                step = totp.verify(secret, code, last_step=operator.totp_last_step,
                                   now=self._clock().timestamp())  # fmt: skip
        except CredentialError as error:
            log.critical(
                "TOTP secret of operator %s cannot be decrypted: %s", operator.id, error.code
            )
            audit.append(db, action="auth.totp_secret_invalid", target_type="operator",
                         target_id=operator.id, severity="critical",
                         summary="TOTP secret cannot be decrypted", details={"code": error.code})  # fmt: skip
            raise AuthError(503, "credential_store_unavailable") from error
        if step is not None:
            row.last_used_at = self._clock()
        return step

    def _claim_step(self, db: Session, operator: Operator, step: int) -> bool:
        """Record ``step`` as the last accepted TOTP step, at most once (review R3-3).

        A conditional UPDATE, so two concurrent requests that verified the same code against
        the same old ``totp_last_step`` cannot both succeed: the second matches no row (on
        PostgreSQL the WHERE is re-evaluated after the first commit releases the row lock).
        """
        result = db.execute(
            update(Operator)
            .where(
                Operator.id == operator.id,
                or_(Operator.totp_last_step.is_(None), Operator.totp_last_step < step),
            )
            .values(totp_last_step=step)
            .execution_options(synchronize_session=False)
        )
        if int(getattr(result, "rowcount", 0) or 0) != 1:
            return False
        set_committed_value(operator, "totp_last_step", step)
        return True

    def _use_recovery_code(self, db: Session, operator: Operator, value: str) -> bool:
        candidate = passwords.normalize_recovery_code(value)
        if len(candidate) != 11:
            passwords.verify_secret(None, candidate)  # similar work either way
            return False
        rows = db.scalars(select(OperatorRecoveryCode).where(
            OperatorRecoveryCode.operator_id == operator.id, OperatorRecoveryCode.used_at.is_(None),
        )).all()  # fmt: skip
        for row in rows:
            if passwords.verify_secret(row.code_hash, candidate):
                claimed = db.execute(
                    update(OperatorRecoveryCode)
                    .where(
                        OperatorRecoveryCode.id == row.id, OperatorRecoveryCode.used_at.is_(None)
                    )
                    .values(used_at=self._clock())
                )  # single use, even under a concurrent request
                return bool(getattr(claimed, "rowcount", 0) == 1)
        return False

    def recovery_codes_left(self, db: Session, operator_id: str) -> int:
        return int(db.scalar(select(func.count()).select_from(OperatorRecoveryCode).where(
            OperatorRecoveryCode.operator_id == operator_id, OperatorRecoveryCode.used_at.is_(None),
        )) or 0)  # fmt: skip

    def _new_recovery_codes(self, db: Session, operator_id: str) -> list[str]:
        db.execute(
            delete(OperatorRecoveryCode).where(OperatorRecoveryCode.operator_id == operator_id)
        )
        codes = [passwords.new_recovery_code() for _ in range(passwords.RECOVERY_CODES)]
        for code in codes:
            db.add(OperatorRecoveryCode(operator_id=operator_id, code_hash=passwords.hash_secret(code),
                                        created_at=self._clock()))  # fmt: skip
        db.flush()
        return codes

    # ------------------------------------------------------------------ enrolment
    def enrol_start(self, db: Session, row: OperatorSession, ip: str | None) -> tuple[str, str]:
        operator = self._enrolment_operator(db, row, ip)
        store = self.store()
        if store is None:
            raise AuthError(503, "credential_store_unavailable")
        existing = self._totp_row(db, operator.id)
        if existing is not None:
            existing.deleted_at = self._clock()  # a pending secret is replaced, never reused
            db.flush()
        secret = bytearray(totp.new_secret())
        try:
            sealed = store.seal(
                secret, kind="totp_secret", owner_type="operator", owner_id=operator.id
            )
            db.add(Credential(**sealed.__dict__, created_by=operator.id, created_at=self._clock()))
            db.flush()
            uri, b32 = totp.provisioning_uri(secret, operator.username), totp.b32(secret)
        finally:
            for i in range(len(secret)):
                secret[i] = 0
        audit.append(db, action="auth.totp_enrolment_started", target_type="operator",
                     target_id=operator.id, actor=operator.id, ip=ip, severity="info",
                     summary="TOTP secret generated (shown once)")  # fmt: skip
        return uri, b32

    def enrol_confirm(self, db: Session, row: OperatorSession, code: str, *, ip: str | None,
                      user_agent: str | None) -> tuple[Issued, list[str]]:  # fmt: skip
        operator = self._enrolment_operator(db, row, ip)
        store = self.store()
        if store is None:
            raise AuthError(503, "credential_store_unavailable")
        step = self._verify_totp(db, store, operator, code)
        if step is None or not self._claim_step(db, operator, step):
            delay = self._fail(db, operator, ip, "auth.enrolment_failed", reason="bad_code")
            raise AuthError(401, "invalid_code", delay=delay)
        now = self._clock()
        operator.totp_enabled_at = now
        operator.enrolment_expires_at = None
        operator.failed_logins = 0
        codes = self._new_recovery_codes(db, operator.id)
        row.revoked_at = now  # privilege change: rotate the session token
        issued = self._issue(db, operator, "full", ip, user_agent, mfa=True)
        audit.append(db, action="auth.totp_enrolled", target_type="operator", target_id=operator.id,
                     actor=operator.id, ip=ip, severity="warning",
                     summary="TOTP enrolment completed; recovery codes issued")  # fmt: skip
        return issued, codes

    def _enrolment_operator(self, db: Session, row: OperatorSession, ip: str | None) -> Operator:
        operator = db.get(Operator, row.operator_id)
        if row.stage != "enrolment" or operator is None or operator.totp_enabled_at is not None:
            raise AuthError(403, "enrolment_not_allowed")
        now = self._clock()
        if operator.enrolment_expires_at is None or now >= operator.enrolment_expires_at:
            raise AuthError(403, "enrolment_not_allowed")
        if not self._admin_network(ip):
            raise AuthError(403, "enrolment_not_allowed")
        return operator

    # ------------------------------------------------------------------ session management
    def logout(self, db: Session, token: str) -> None:
        row = db.scalars(
            select(OperatorSession).where(OperatorSession.token_hash == token_hash(token))
        ).first()
        if row is not None:
            audit.append(db, action="auth.logout", target_type="operator", target_id=row.operator_id,
                         actor=row.operator_id, summary="signed out", severity="info")  # fmt: skip
            db.delete(row)

    def revoke_all(self, db: Session, operator_id: str, *, actor: str | None, reason: str) -> int:
        result = db.execute(
            delete(OperatorSession).where(OperatorSession.operator_id == operator_id)
        )
        count = int(getattr(result, "rowcount", 0) or 0)
        audit.append(db, action="auth.sessions_revoked", target_type="operator", target_id=operator_id,
                     actor=actor, summary=f"all sessions revoked ({reason})", severity="warning",
                     details={"count": count, "reason": reason})  # fmt: skip
        return count

    def reauth(
        self, db: Session, row: OperatorSession, password: str, code: str, ip: str | None
    ) -> Operator:
        """Password + TOTP within the request (CLOUD_SECURITY §2.2) for sensitive actions.

        Honours the per-operator lockout, and answers one generic error whichever factor was
        wrong: a stolen session must not become an unlimited password/TOTP oracle (R3-1).
        """
        self._rate(ip)
        operator = db.get(Operator, row.operator_id)
        assert operator is not None
        store = self.store()
        if store is None:
            raise AuthError(503, "credential_store_unavailable")
        password_ok = passwords.verify_secret(operator.password_hash, password)
        if self._locked(operator):
            delay = self._fail(db, None, ip, "auth.reauth_failed", reason="locked")
            raise AuthError(401, "invalid_credentials", delay=delay)
        if not password_ok:
            delay = self._fail(db, operator, ip, "auth.reauth_failed", reason="bad_password")
            raise AuthError(401, "invalid_credentials", delay=delay)
        step = self._verify_totp(db, store, operator, code)
        if step is None or not self._claim_step(db, operator, step):
            delay = self._fail(db, operator, ip, "auth.reauth_failed", reason="bad_code")
            raise AuthError(401, "invalid_credentials", delay=delay)
        row.reauth_at = self._clock()
        return operator

    def recent_reauth(
        self, db: Session, row: OperatorSession, window: timedelta
    ) -> Operator | None:
        """The operator when *this* session passed ``reauth`` less than ``window`` ago, else None.

        Used only by the AI-provider settings (ADR-0018 Amendment 1): one password + TOTP check
        opens a short, fixed window for further writes in the same session. Using it does not
        extend it, it never applies to another session, and a locked operator gets nothing.
        """
        if row.reauth_at is None or self._clock() - row.reauth_at >= window:
            return None
        operator = db.get(Operator, row.operator_id)
        if operator is None or self._locked(operator):
            return None
        return operator

    def regenerate_recovery_codes(self, db: Session, row: OperatorSession, password: str, code: str,
                                  ip: str | None) -> list[str]:  # fmt: skip
        operator = self.reauth(db, row, password, code, ip)
        codes = self._new_recovery_codes(db, operator.id)
        audit.append(db, action="auth.recovery_codes_regenerated", target_type="operator",
                     target_id=operator.id, actor=operator.id, ip=ip, severity="warning",
                     summary="recovery codes regenerated (old set invalidated)")  # fmt: skip
        return codes

    def _purge(self, db: Session, operator_id: str) -> None:
        now = self._clock()
        db.execute(delete(OperatorSession).where(
            OperatorSession.operator_id == operator_id,
            or_(OperatorSession.expires_at <= now, OperatorSession.absolute_expires_at <= now,
                OperatorSession.revoked_at.is_not(None)),
        ))  # fmt: skip

    # ------------------------------------------------------------------ host administration
    def create_admin(self, db: Session, username: str, password: str) -> Operator:
        if self.store() is None:
            raise AuthError(503, "credential_store_unavailable")
        name = canonical_username(username)
        if (
            not name
            or len(name) > 64
            or not name.replace("-", "").replace("_", "").replace(".", "").isalnum()
        ):
            raise ValueError("the username must be 1-64 letters, digits, '.', '-' or '_'")
        passwords.check_password_policy(password)
        if db.scalars(select(Operator).where(Operator.username == name)).first() is not None:
            raise ValueError("that username already exists")
        now = self._clock()
        operator = Operator(username=name, password_hash=passwords.hash_secret(password), role="admin",
                            password_changed_at=now, enrolment_expires_at=now + ENROLMENT_WINDOW,
                            created_at=now, updated_at=now)  # fmt: skip
        db.add(operator)
        db.flush()
        audit.append(db, action="operator.created", target_type="operator", target_id=operator.id,
                     summary=f"admin {name} created on the host", severity="warning")  # fmt: skip
        return operator

    def reset_mfa(self, db: Session, username: str) -> Operator:
        operator = self._by_name(db, username)
        now = self._clock()
        row = self._totp_row(db, operator.id)
        if row is not None:
            row.deleted_at = now
        db.execute(
            delete(OperatorRecoveryCode).where(OperatorRecoveryCode.operator_id == operator.id)
        )
        operator.totp_enabled_at, operator.totp_last_step = None, None
        operator.enrolment_expires_at = now + ENROLMENT_WINDOW
        self._revoke_passkeys(db, operator.id, reason="reset-mfa")
        self.revoke_all(db, operator.id, actor=None, reason="reset-mfa")
        audit.append(db, action="operator.mfa_reset", target_type="operator", target_id=operator.id,
                     summary="TOTP and recovery codes reset on the host", severity="critical")  # fmt: skip
        return operator

    def reset_password(self, db: Session, username: str, password: str) -> Operator:
        operator = self._by_name(db, username)
        passwords.check_password_policy(password)
        operator.password_hash = passwords.hash_secret(password)
        operator.password_changed_at = self._clock()
        operator.failed_logins, operator.lockouts, operator.locked_until = 0, 0, None
        self.revoke_all(db, operator.id, actor=None, reason="reset-password")
        audit.append(db, action="operator.password_reset", target_type="operator",
                     target_id=operator.id, summary="password reset on the host", severity="critical")  # fmt: skip
        return operator

    def unlock(self, db: Session, username: str) -> Operator:
        """Host-only: end a running lockout (safe recovery). Changes no password, factor or session."""
        operator = self._by_name(db, username)
        was = {"locked_until": operator.locked_until.isoformat() if operator.locked_until else None,
               "lockouts": operator.lockouts, "failed_logins": operator.failed_logins}  # fmt: skip
        operator.failed_logins, operator.lockouts, operator.locked_until = 0, 0, None
        audit.append(db, action="operator.unlocked", target_type="operator", target_id=operator.id,
                     summary="lockout cleared on the host", details=was, severity="warning")  # fmt: skip
        return operator

    def revoke_passkeys_host(self, db: Session, username: str) -> int:
        """Host-only: revoke every passkey of an operator (a lost or compromised device)."""
        operator = self._by_name(db, username)
        return self._revoke_passkeys(db, operator.id, reason="host")

    def _revoke_passkeys(self, db: Session, operator_id: str, *, reason: str) -> int:
        now = self._clock()
        result = db.execute(
            update(OperatorPasskey)
            .where(OperatorPasskey.operator_id == operator_id, OperatorPasskey.revoked_at.is_(None))
            .values(revoked_at=now)
            .execution_options(synchronize_session=False)
        )
        count = int(getattr(result, "rowcount", 0) or 0)
        if count:
            audit.append(db, action="auth.passkeys_revoked", target_type="operator",
                         target_id=operator_id, summary=f"all passkeys revoked ({reason})",
                         details={"count": count, "reason": reason}, severity="critical")  # fmt: skip
        return count

    # ------------------------------------------------------------------ passkeys (OD-36 A)
    def _rp(self) -> webauthn.RelyingParty:
        if self.passkey_rp is None:
            raise AuthError(404, "passkeys_unavailable")
        return self.passkey_rp

    def active_passkeys(self, db: Session, operator_id: str) -> list[OperatorPasskey]:
        return list(db.scalars(
            select(OperatorPasskey)
            .where(OperatorPasskey.operator_id == operator_id, OperatorPasskey.revoked_at.is_(None))
            .order_by(OperatorPasskey.created_at)
        ).all())  # fmt: skip

    def passkey_login_options(self, ip: str | None) -> tuple[str, dict[str, Any]]:
        """-> (browser handle for the challenge cookie, ``PublicKeyCredentialRequestOptions``).

        No username: discoverable credentials, so the answer never says whether a user exists.
        """
        rp = self._rp()
        self._rate(ip)
        handle, challenge = self.passkey_challenges.issue("login", "browser")
        return handle, {
            "challenge": webauthn.b64url(challenge), "rpId": rp.rp_id,
            "timeout": int(webauthn.CHALLENGE_TTL_S * 1000), "userVerification": "required",
            "allowCredentials": [],
        }  # fmt: skip

    def passkey_login(self, db: Session, handle: str | None, credential: Any, *, ip: str | None,
                      user_agent: str | None) -> Issued:  # fmt: skip
        rp = self._rp()
        self._rate(ip)
        pending = self.passkey_challenges.take("login", handle, "browser")
        if pending is None:  # expired, already used (a replay) or another browser's challenge
            raise AuthError(401, "passkey_challenge_expired")
        try:
            raw_id = webauthn.from_b64url(
                credential.get("rawId") if isinstance(credential, dict) else None,
                limit=webauthn.MAX_CREDENTIAL_ID,
            )
        except webauthn.WebAuthnError:
            raw_id = b""
        row = db.scalars(
            select(OperatorPasskey).where(OperatorPasskey.credential_id == raw_id)
        ).first()
        operator = db.get(Operator, row.operator_id) if row is not None else None
        if row is None or operator is None or row.revoked_at is not None or operator.disabled_at:
            reason = ("unknown_credential" if row is None else "revoked" if row.revoked_at
                      else "disabled")  # fmt: skip
            delay = self._fail(db, None, ip, "auth.passkey_failed", reason=reason)
            raise AuthError(401, "invalid_credentials", delay=delay)
        try:
            parsed = rp.verify_assertion(credential, pending.challenge, row.public_key,
                                         operator.id.encode())  # fmt: skip
        except webauthn.WebAuthnError as error:
            delay = self._fail(db, operator, ip, "auth.passkey_failed", reason=error.code)
            raise AuthError(401, "invalid_credentials", delay=delay) from error
        if not webauthn.counter_ok(row.sign_count, parsed.sign_count):
            audit.append(db, action="auth.passkey_clone_suspected", target_type="operator",
                         target_id=operator.id, ip=ip, severity="critical",
                         summary="passkey signature counter did not increase (possible cloned key)",
                         details={"passkey": row.id[:8], "stored": row.sign_count,
                                  "received": parsed.sign_count})  # fmt: skip
            delay = self._fail(db, operator, ip, "auth.passkey_failed", reason="counter")
            raise AuthError(401, "invalid_credentials", delay=delay)
        now = self._clock()
        claimed = db.execute(
            update(OperatorPasskey)
            .where(OperatorPasskey.id == row.id, OperatorPasskey.revoked_at.is_(None),
                   OperatorPasskey.sign_count == row.sign_count)
            .values(sign_count=parsed.sign_count, backed_up=parsed.backed_up, last_used_at=now)
            .execution_options(synchronize_session=False)
        )  # fmt: skip
        if int(getattr(claimed, "rowcount", 0) or 0) != 1:  # revoked or used concurrently
            raise AuthError(401, "invalid_credentials")
        was_locked = self._locked(operator)
        operator.failed_logins, operator.lockouts, operator.locked_until = 0, 0, None
        self._purge(db, operator.id)
        issued = self._issue(db, operator, "full", ip, user_agent, mfa=True)
        audit.append(db, action="auth.login_succeeded", target_type="operator",
                     target_id=operator.id, actor=operator.id, ip=ip,
                     severity="warning" if was_locked else "info", summary="signed in",
                     details={"factor": "passkey", "passkey": row.id[:8], "synced": parsed.backed_up,
                              "lockout_ended": was_locked})  # fmt: skip
        return issued

    def passkey_registration_options(self, db: Session, row: OperatorSession, password: str,
                                     code: str, ip: str | None) -> dict[str, Any]:  # fmt: skip
        """Fresh password + TOTP (the reauth window never counts), then a challenge bound to the session."""
        rp = self._rp()
        operator = self.reauth(db, row, password, code, ip)
        existing = self.active_passkeys(db, operator.id)
        if len(existing) >= MAX_PASSKEYS:
            raise AuthError(409, "passkey_limit")
        handle, challenge = self.passkey_challenges.issue("register", row.id)
        return {
            "handle": handle,
            "publicKey": {
                "challenge": webauthn.b64url(challenge),
                "rp": {"id": rp.rp_id, "name": rp.name},
                "user": {"id": webauthn.b64url(operator.id.encode()), "name": operator.username,
                         "displayName": operator.username},
                "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in webauthn.ALGORITHMS],
                "timeout": int(webauthn.CHALLENGE_TTL_S * 1000),
                "attestation": "none",
                "authenticatorSelection": {"residentKey": "required", "requireResidentKey": True,
                                           "userVerification": "required"},
                "excludeCredentials": [
                    {"type": "public-key", "id": webauthn.b64url(p.credential_id),
                     **({"transports": p.transports.split(",")} if p.transports else {})}
                    for p in existing
                ],
            },
        }  # fmt: skip

    def passkey_register(self, db: Session, row: OperatorSession, handle: str, label: str,
                         credential: Any, ip: str | None) -> OperatorPasskey:  # fmt: skip
        rp = self._rp()
        pending = self.passkey_challenges.take("register", handle, row.id)
        if pending is None:
            raise AuthError(400, "passkey_challenge_expired")
        operator = db.get(Operator, row.operator_id)
        assert operator is not None
        try:
            parsed = rp.verify_registration(credential, pending.challenge)
        except webauthn.WebAuthnError as error:
            audit.append(db, action="auth.passkey_registration_failed", target_type="operator",
                         target_id=operator.id, actor=operator.id, ip=ip, severity="warning",
                         summary="passkey registration refused", details={"reason": error.code})  # fmt: skip
            raise AuthError(400, "passkey_rejected") from error
        assert parsed.credential_id is not None and parsed.public_key is not None
        exists = db.scalars(
            select(OperatorPasskey.id).where(OperatorPasskey.credential_id == parsed.credential_id)
        ).first()
        if exists is not None:
            raise AuthError(409, "passkey_exists")
        if len(self.active_passkeys(db, operator.id)) >= MAX_PASSKEYS:
            raise AuthError(409, "passkey_limit")
        alg, _ = webauthn.load_cose_key(parsed.public_key)
        response = credential.get("response") if isinstance(credential, dict) else None
        offered = response.get("transports") if isinstance(response, dict) else None
        transports = (
            sorted({t for t in offered if t in PASSKEY_TRANSPORTS})
            if isinstance(offered, list)
            else []
        )
        aaguid = parsed.aaguid.hex() if parsed.aaguid and any(parsed.aaguid) else None
        passkey = OperatorPasskey(
            operator_id=operator.id, credential_id=parsed.credential_id, public_key=parsed.public_key,
            alg=alg, sign_count=parsed.sign_count, backup_eligible=parsed.backup_eligible,
            backed_up=parsed.backed_up, aaguid=aaguid, transports=",".join(transports) or None,
            label=clean_label(label), created_at=self._clock(),
        )  # fmt: skip
        db.add(passkey)
        db.flush()
        audit.append(db, action="auth.passkey_registered", target_type="operator",
                     target_id=operator.id, actor=operator.id, ip=ip, severity="warning",
                     summary="passkey registered",
                     details={"passkey": passkey.id[:8], "label": passkey.label, "alg": alg,
                              "aaguid": aaguid, "backup_eligible": parsed.backup_eligible})  # fmt: skip
        return passkey

    def passkey_revoke(self, db: Session, row: OperatorSession, passkey_id: str, password: str,
                       code: str, ip: str | None) -> OperatorPasskey:  # fmt: skip
        operator = self.reauth(db, row, password, code, ip)
        passkey = db.get(OperatorPasskey, passkey_id)
        if passkey is None or passkey.operator_id != operator.id or passkey.revoked_at is not None:
            raise AuthError(404, "passkey_not_found")
        passkey.revoked_at = self._clock()
        audit.append(db, action="auth.passkey_revoked", target_type="operator",
                     target_id=operator.id, actor=operator.id, ip=ip, severity="warning",
                     summary="passkey revoked",
                     details={"passkey": passkey.id[:8], "label": passkey.label})  # fmt: skip
        return passkey

    def passkey_rename(
        self, db: Session, operator_id: str, passkey_id: str, label: str
    ) -> OperatorPasskey:
        passkey = db.get(OperatorPasskey, passkey_id)
        if passkey is None or passkey.operator_id != operator_id or passkey.revoked_at is not None:
            raise AuthError(404, "passkey_not_found")
        old, passkey.label = passkey.label, clean_label(label)
        audit.append(db, action="auth.passkey_renamed", target_type="operator", target_id=operator_id,
                     actor=operator_id, severity="info", summary="passkey renamed",
                     details={"passkey": passkey.id[:8], "from": old, "to": passkey.label})  # fmt: skip
        return passkey

    # ------------------------------------------------------------------ host TOTP enrolment
    # R5-D P1-3. The channel is the host itself (`maq-api admin enrol-totp`, run by an operator
    # who already controls the host): no client address, forwarded header or web session is
    # involved. The password is checked with the same lockout and failure accounting as a web
    # sign-in; the confirmation code is claimed with `_claim_step` (no replay). Activation of
    # the CLI command is gated in `admin_cli` (ADR-0015 amendment pending).
    def enrol_host_start(self, db: Session, username: str, password: str) -> tuple[str, str, str]:
        """-> (operator id, otpauth URI, base32 secret). The secret is shown once."""
        store = self.store()
        if store is None:
            raise AuthError(503, "credential_store_unavailable")
        operator = self._host_enrolment_operator(db, username, password)
        existing = self._totp_row(db, operator.id)
        if existing is not None:
            existing.deleted_at = self._clock()  # a pending secret is replaced, never reused
            db.flush()
        secret = bytearray(totp.new_secret())
        try:
            sealed = store.seal(
                secret, kind="totp_secret", owner_type="operator", owner_id=operator.id
            )
            db.add(Credential(**sealed.__dict__, created_by=operator.id, created_at=self._clock()))
            db.flush()
            uri, b32 = totp.provisioning_uri(secret, operator.username), totp.b32(secret)
        finally:
            for i in range(len(secret)):
                secret[i] = 0
        audit.append(db, action="auth.totp_enrolment_started", target_type="operator",
                     target_id=operator.id, actor=operator.id, severity="info",
                     summary="TOTP secret generated on the host (shown once)",
                     details={"channel": "host_cli"})  # fmt: skip
        return operator.id, uri, b32

    def enrol_host_confirm(self, db: Session, operator_id: str, code: str) -> list[str]:
        """Confirm with a current code; enables TOTP, issues recovery codes, revokes sessions."""
        store = self.store()
        if store is None:
            raise AuthError(503, "credential_store_unavailable")
        operator = db.get(Operator, operator_id)
        if operator is None or operator.disabled_at is not None or self._locked(operator):
            raise AuthError(403, "enrolment_not_allowed")
        self._enrolment_open(operator)
        step = self._verify_totp(db, store, operator, code)
        if step is None or not self._claim_step(db, operator, step):
            delay = self._fail(db, operator, None, "auth.enrolment_failed", reason="bad_code")
            raise AuthError(401, "invalid_code", delay=delay)
        operator.totp_enabled_at = self._clock()
        operator.enrolment_expires_at = None
        operator.failed_logins = 0
        codes = self._new_recovery_codes(db, operator.id)
        self.revoke_all(db, operator.id, actor=operator.id, reason="host-enrolment")
        audit.append(db, action="auth.totp_enrolled", target_type="operator", target_id=operator.id,
                     actor=operator.id, severity="warning",
                     summary="TOTP enrolment completed on the host; recovery codes issued",
                     details={"channel": "host_cli"})  # fmt: skip
        return codes

    def _host_enrolment_operator(self, db: Session, username: str, password: str) -> Operator:
        name = canonical_username(username)[:64]
        operator = db.scalars(select(Operator).where(Operator.username == name)).first()
        valid = passwords.verify_secret(operator.password_hash if operator else None, password)
        if (
            operator is None
            or not valid
            or operator.disabled_at is not None
            or self._locked(operator)
        ):
            reason = ("unknown_user" if operator is None else "disabled" if operator.disabled_at
                      else "locked" if self._locked(operator) else "bad_password")  # fmt: skip
            delay = self._fail(db, operator if operator and reason == "bad_password" else None,
                               None, "auth.enrolment_failed", reason=reason)  # fmt: skip
            raise AuthError(401, "invalid_credentials", delay=delay)
        self._enrolment_open(operator)
        return operator

    def _enrolment_open(self, operator: Operator) -> None:
        if operator.totp_enabled_at is not None:
            raise AuthError(409, "already_enrolled")
        if operator.enrolment_expires_at is None or self._clock() >= operator.enrolment_expires_at:
            raise AuthError(403, "enrolment_not_allowed")

    def _by_name(self, db: Session, username: str) -> Operator:
        operator = db.scalars(
            select(Operator).where(Operator.username == canonical_username(username))
        ).first()
        if operator is None:
            raise ValueError("no such operator")
        return operator


def clean_label(label: str) -> str:
    """A display name for a passkey: printable, 1-64 characters, default "Passkey"."""
    text = "".join(ch for ch in (label or "") if ch.isprintable()).strip()[:64]
    return text or "Passkey"

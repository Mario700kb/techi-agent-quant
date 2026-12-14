"""MCI (2026-12-14): least-privilege SERVICE IDENTITIES for authorized administrative automation, ``techi-service-id/1``.

Why: the FS-1 study of 2026-12-14 was created by a host script writing as the operator account. That is impersonation;
it is replaced by a named service identity with explicit permissions and its own audit records.

Rules (fail closed):
* A service identity is a ``config_versions`` document (kind ``service_identity``, library; immutable versions, never
  deleted): name, purpose, an explicit permission list from the CLOSED catalog ``PERMISSIONS``, the sha256 of its
  token (the token itself is shown once and never stored), status ``active`` / ``disabled`` (a disabled identity is
  never re-enabled: a new identity is a new name).
* It is NOT an operator: it has no password, no TOTP, no session, no web route and no reauth window. It cannot sign
  in to the dashboard and no ``/api/v1`` route accepts its token. It acts only through host commands
  (``maq-api service-identity ...``, ``maq-api research-admin ...``) that read the token from a file.
* No trading authority: the catalog holds research-administration permissions only; a permission containing a
  trading, broker, account, credential, promotion, lock or authentication word is refused by construction
  (``FORBIDDEN_WORDS``), and ``maq_core.safety`` locks are never read or changed here.
* Every authentication and authorization (allowed or refused) appends a ``config_audit_events`` row (hash-chained,
  append-only) with ``actor_operator_id`` NULL and ``details.service_identity`` = the identity: independent of every
  operator record. Documents written for a service carry ``created_by`` NULL plus the identity's name.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy.orm import Session

from maq_api.permissions import Permission
from maq_api.security import audit
from maq_api.services import config_versions as cv

FORMAT: Final = "techi-service-id/1"
KIND: Final = "service_identity"
TOKEN_PREFIX: Final = "techi-svc_"  # noqa: S105 (a public prefix, not a secret)
#: the closed catalog (research administration only)
PERMISSIONS: Final[dict[str, str]] = {
    "research.factor_study.create": "create a DRAFT factor study (frozen catalog and protocol, D spans only)",
    "research.factor_study.start": "start a draft factor study (its looks count in N_sel from the start)",
    "research.factor_study.cancel": "cancel a draft or running factor study (started looks stay counted)",
    "research.ledger.snapshot": "write the append-only trial-ledger snapshot line (read-only on the ledger)",
    "research.acquisition.status": "read the historical acquisition store status",
}
FORBIDDEN_WORDS: Final = ("trade", "trading", "order", "broker", "demo", "real", "paper", "account", "credential",
                          "promot", "lock", "auth", "totp", "password", "secret", "mt5", "terminal")  # fmt: skip
_NAME: Final = re.compile(r"[a-z][a-z0-9-]{2,40}")


class ServiceRefused(cv.VersionError):
    pass


def _refuse(code: str, message: str, status: int = 403) -> ServiceRefused:
    return ServiceRefused(status, code, message, None)


def _validate(content: dict[str, Any], _session: Session) -> dict[str, Any]:
    if content.get("format") != FORMAT or content.get("status") not in ("active", "disabled"):
        raise _refuse("invalid_identity", "format and status", 422)
    bad = [p for p in content.get("permissions") or [] if p not in PERMISSIONS]
    if bad or not content.get("permissions"):
        raise _refuse("invalid_permission", f"unknown permissions {bad} (closed catalog)", 422)
    if not re.fullmatch(r"[0-9a-f]{64}", str(content.get("token_sha256") or "")):
        raise _refuse("invalid_identity", "token sha256", 422)
    return dict(content)


SPEC = cv.register(cv.KindSpec(KIND, mode="library", validate=_validate, label="Service identities",
                               permission=Permission.CONFIGURE))  # fmt: skip


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _audit(session: Session, action: str, name: str, *, severity: str = "info", **details: Any) -> None:
    audit.append(session, action=action, target_type="service_identity", target_id=name, actor=None,
                 severity=severity, summary=f"{action} {name}"[:255],
                 details={"service_identity": name, **details})  # fmt: skip


def get(session: Session, name: str) -> dict[str, Any] | None:
    version = cv.latest_version(session, KIND, name)
    return None if version == 0 else dict(cv.get_version(session, KIND, name, version).content)


def listing(session: Session) -> list[dict[str, Any]]:
    out = []
    for d in cv.documents(session, KIND):
        c = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        out.append({k: c[k] for k in ("name", "purpose", "permissions", "status", "created_via", "created_at")})
    return out


def create(session: Session, name: str, permissions: list[str], *, purpose: str, created_via: str) -> str:
    """A new identity; returns its token ONCE (only the sha256 is stored)."""
    if not _NAME.fullmatch(name):
        raise _refuse("invalid_name", "name: [a-z][a-z0-9-]{2,40}", 422)
    if any(w in name for w in FORBIDDEN_WORDS) or any(w in p for p in permissions for w in FORBIDDEN_WORDS):
        raise _refuse("forbidden_permission", "service identities never hold trading or authentication authority")
    if get(session, name) is not None:
        raise _refuse("identity_exists", f"{name} exists (a disabled name is never reused)", 409)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    content = {"format": FORMAT, "name": name, "purpose": purpose[:300], "permissions": sorted(set(permissions)),
               "token_sha256": _sha(token), "status": "active", "created_via": created_via,
               "created_at": datetime.now(UTC).isoformat(), "trading_authority": False}  # fmt: skip
    cv.propose(session, None, KIND, name, content, system=True, note="service identity created")
    _audit(session, "service.identity_created", name, severity="warning", permissions=content["permissions"],
           created_via=created_via)  # fmt: skip
    return token


def disable(session: Session, name: str, *, reason: str, via: str) -> dict[str, Any]:
    content = get(session, name)
    if content is None or content["status"] != "active":
        raise _refuse("unknown_identity", f"{name} is not an active identity", 404)
    content.update(status="disabled", disabled_at=datetime.now(UTC).isoformat(), disabled_reason=reason[:300])
    cv.propose(session, None, KIND, name, content, system=True, note="service identity disabled")
    _audit(session, "service.identity_disabled", name, severity="warning", reason=reason[:300], via=via)
    return content


def authenticate(session: Session, token: str) -> dict[str, Any]:
    """The ACTIVE identity of a token (constant-time compare of the sha256); refusals are audited."""
    digest = _sha(token.strip())
    for d in cv.documents(session, KIND):
        c = cv.get_version(session, KIND, d["key"], d["latest_version"]).content
        if secrets.compare_digest(c["token_sha256"], digest):
            if c["status"] != "active":
                _audit(session, "service.refused", c["name"], severity="warning", reason="identity_disabled")
                raise _refuse("identity_disabled", f"{c['name']} is disabled")
            return dict(c)
    _audit(session, "service.refused", "unknown", severity="warning", reason="unknown_token")
    raise _refuse("unknown_token", "no active service identity has this token")


def authorize(session: Session, identity: dict[str, Any], permission: str, *, target: str | None = None) -> None:
    """Explicit permission or refusal; both are audited."""
    if permission not in PERMISSIONS or permission not in identity["permissions"]:
        _audit(session, "service.refused", identity["name"], severity="warning", permission=permission,
               target=target, reason="permission_missing")  # fmt: skip
        raise _refuse("permission_missing", f"{identity['name']} lacks {permission}")
    _audit(session, "service.authorized", identity["name"], permission=permission, target=target)

"""Generic configuration versioning (v03.5.0, migration ``0016_ai_model_registry``).

A *document* is ``(kind, key)``; each change is a new immutable *version* row in
``config_versions`` (content + sha256 + author + time). Nothing is edited in place and nothing
is deleted: only a version's ``status`` moves.

Two modes, chosen per kind (``KindSpec.mode``):

* ``single`` (one current value, e.g. a model registry entry, the live profile selection):
  ``propose`` writes a ``pending`` version; ``activate`` makes it ``active`` and the previous
  active one ``superseded`` in the same transaction (atomic apply: the partial unique index
  ``uq_config_versions_one_active`` refuses two active versions); ``discard`` closes a pending
  one; ``rollback`` writes a NEW version whose content is a previously applied version's
  (re-validated against today's rules) and activates it. History stays linear.
* ``library`` (immutable versions referenced by number, e.g. prompt texts, profiles): every
  version is ``published`` at once and stays usable; there is no "current" one.

Every write: validated first (a refused request changes nothing), permission-checked, audited
(``config.version_*`` in the hash-chained ``config_audit_events``, with the diff), attributed to
the operator. Callers (routes) add the reauth (password + TOTP or the 5-minute window).

Interface for other services (adopt a new kind in three lines)::

    from maq_api.services import config_versions as cv
    cv.register(cv.KindSpec("my_kind", mode="single", validate=my_validator,
                            label="My settings"))
    current = cv.active_content(session, "my_kind", "default")     # None until one is applied
    row = cv.propose(session, actor, "my_kind", "default", content, base_version=n)
    cv.activate(session, actor, "my_kind", "default", row.version)
    cv.rollback(session, actor, "my_kind", "default", to_version=n - 1)

``validate(content, session) -> dict`` returns the normalised content or raises
``VersionError``; it must refuse anything secret-shaped (documents are shown in the UI and
audited). Content is JSON (dicts, lists, str, int, float, bool, None).
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import ConfigVersion, Operator
from maq_api.permissions import Permission
from maq_api.redaction import _SECRET_VALUES
from maq_api.security import audit

KEY_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
KIND_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
MAX_CONTENT_BYTES = 256_000
MAX_DIFF_ENTRIES = 200
SECRET_KEYS = re.compile(
    r"(api[_-]?key|password|passphrase|secret|bearer|credential|access[_-]?token|auth[_-]?token)",
    re.IGNORECASE,
)

Validator = Callable[[dict[str, Any], Session], dict[str, Any]]


class VersionError(Exception):
    def __init__(self, status: int, code: str, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.field = status, code, message, field

    def body(self) -> dict[str, Any]:
        return {"error": self.code, "field": self.field, "message": self.message}


@dataclass(frozen=True)
class KindSpec:
    kind: str
    mode: Literal["single", "library"]
    validate: Validator
    label: str = ""
    permission: Permission = Permission.MANAGE_CREDENTIALS
    # called after a version became active (same transaction), e.g. to refresh a cache
    on_activate: Callable[[Session, ConfigVersion], None] | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    #: False: the audit entry names the changed paths without their values (the document itself keeps them)
    audit_values: bool = True


_KINDS: dict[str, KindSpec] = {}


def register(spec: KindSpec) -> KindSpec:
    if not KIND_PATTERN.match(spec.kind):
        raise ValueError(f"invalid kind {spec.kind!r}")
    _KINDS[spec.kind] = spec
    return spec


def spec(kind: str) -> KindSpec:
    found = _KINDS.get(kind)
    if found is None:
        raise VersionError(404, "unknown_kind", f"no configuration kind {kind!r}")
    return found


def kinds() -> list[KindSpec]:
    return sorted(_KINDS.values(), key=lambda s: s.kind)


# --------------------------------------------------------------------------- helpers
def _now() -> datetime:
    return datetime.now(UTC)


def canonical(content: Any) -> str:
    return json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(content: Any) -> str:
    return hashlib.sha256(canonical(content).encode()).hexdigest()


def check_key(key: str) -> str:
    if not KEY_PATTERN.match(key):
        raise VersionError(422, "invalid_key", "1-64 of a-z 0-9 . _ - (starting with a-z/0-9)",
                           "key")  # fmt: skip
    return key


def _no_secrets(value: Any, path: str = "") -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if SECRET_KEYS.search(str(k)):
                raise VersionError(422, "secret_field",
                                   f"configuration documents never hold secrets ({path}{k})", k)  # fmt: skip
            _no_secrets(v, f"{path}{k}.")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _no_secrets(v, f"{path}{i}.")
    elif isinstance(value, str) and _SECRET_VALUES.search(value):
        raise VersionError(422, "secret_value",
                           f"configuration documents never hold secrets ({path.rstrip('.') or 'value'} "
                           "looks like a key)", path.rstrip(".") or None)  # fmt: skip


def check_permission(session: Session, actor: str | None, kind_spec: KindSpec) -> None:
    """Only an existing, enabled, TOTP-enrolled operator may change configuration.

    Every route is classified in ``maq_api.permissions`` (one ``admin`` role, D-03); this is the
    service-level check, so a non-route caller cannot write without an operator either."""
    operator = session.get(Operator, actor) if actor else None
    if operator is None or operator.disabled_at is not None or operator.totp_enabled_at is None:
        raise VersionError(403, "forbidden", "an enrolled operator must make this change")
    if operator.role != "admin":  # every permission maps to admin today (D-03)
        raise VersionError(403, "forbidden", f"needs the {kind_spec.permission} permission")


def _rows(session: Session, kind: str, key: str) -> list[ConfigVersion]:
    return list(session.scalars(select(ConfigVersion).where(
        ConfigVersion.kind == kind, ConfigVersion.doc_key == key).order_by(ConfigVersion.version)))  # fmt: skip


def get_version(session: Session, kind: str, key: str, version: int) -> ConfigVersion:
    row = session.scalars(select(ConfigVersion).where(
        ConfigVersion.kind == kind, ConfigVersion.doc_key == key,
        ConfigVersion.version == version)).first()  # fmt: skip
    if row is None:
        raise VersionError(404, "not_found", f"{kind}/{key} has no version {version}")
    return row


def active(session: Session, kind: str, key: str) -> ConfigVersion | None:
    return session.scalars(select(ConfigVersion).where(
        ConfigVersion.kind == kind, ConfigVersion.doc_key == key,
        ConfigVersion.status == "active")).first()  # fmt: skip


def active_content(session: Session, kind: str, key: str) -> dict[str, Any] | None:
    row = active(session, kind, key)
    return dict(row.content) if row is not None else None


def active_documents(session: Session, kind: str) -> dict[str, ConfigVersion]:
    """key -> active version (``single`` kinds) or latest published version (``library``)."""
    rows = session.scalars(select(ConfigVersion).where(
        ConfigVersion.kind == kind, ConfigVersion.status.in_(("active", "published")))
        .order_by(ConfigVersion.doc_key, ConfigVersion.version)).all()  # fmt: skip
    out: dict[str, ConfigVersion] = {}
    for row in rows:
        out[row.doc_key] = row  # the last (highest) wins for library kinds
    return out


def latest_version(session: Session, kind: str, key: str) -> int:
    value = session.scalar(select(func.max(ConfigVersion.version)).where(
        ConfigVersion.kind == kind, ConfigVersion.doc_key == key))  # fmt: skip
    return int(value or 0)


def view(row: ConfigVersion, *, with_content: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": row.kind, "key": row.doc_key, "version": row.version, "status": row.status,
        "sha256": row.content_sha256, "parent_version": row.parent_version, "note": row.note,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "created_by": row.created_by,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "decided_by": row.decided_by,
    }  # fmt: skip
    if with_content:
        out["content"] = row.content
    return out


def history(session: Session, kind: str, key: str) -> list[dict[str, Any]]:
    spec(kind)
    return [view(r, with_content=False) for r in reversed(_rows(session, kind, key))]


def document_count(session: Session, kind: str) -> int:
    """How many documents of a kind exist (= ``len(documents(session, kind))``) without loading any content: one
    ``count(distinct doc_key)``. Used where only the count matters, e.g. the next campaign key under the audit lock."""
    from sqlalchemy import func

    spec(kind)
    return int(session.scalar(select(func.count(func.distinct(ConfigVersion.doc_key)))
                              .where(ConfigVersion.kind == kind)) or 0)  # fmt: skip


def documents(session: Session, kind: str) -> list[dict[str, Any]]:
    """Every document of a kind: its active/latest version and how many are pending."""
    spec(kind)
    # AF21-05: the identity columns only; the content of every version of a kind is tens of megabytes
    rows = session.execute(select(ConfigVersion.doc_key, ConfigVersion.version, ConfigVersion.status,
                                  ConfigVersion.created_at).where(ConfigVersion.kind == kind)
                           .order_by(ConfigVersion.doc_key, ConfigVersion.version)).all()  # fmt: skip
    grouped: dict[str, list[Any]] = {}
    for row in rows:
        grouped.setdefault(row.doc_key, []).append(row)
    out = []
    for key, versions in grouped.items():
        current = next((r for r in versions if r.status == "active"), None)
        out.append({
            "key": key, "versions": len(versions), "latest_version": versions[-1].version,
            "active_version": current.version if current else None,
            "pending_versions": [r.version for r in versions if r.status == "pending"],
            "updated_at": versions[-1].created_at.isoformat() if versions[-1].created_at else None,
        })  # fmt: skip
    return out


def latest_rows(session: Session, kind: str) -> list[ConfigVersion]:
    """The LATEST version row of every document of ``kind``, ordered by key: one query, never every version (the
    rows ``documents`` reports as ``latest_version``, whatever their status). Read only."""
    spec(kind)
    newest = (select(ConfigVersion.doc_key, func.max(ConfigVersion.version).label("v"))
              .where(ConfigVersion.kind == kind).group_by(ConfigVersion.doc_key).subquery())  # fmt: skip
    return list(session.scalars(select(ConfigVersion).join(newest, and_(
        ConfigVersion.doc_key == newest.c.doc_key, ConfigVersion.version == newest.c.v))
        .where(ConfigVersion.kind == kind).order_by(ConfigVersion.doc_key)).all())  # fmt: skip


# --------------------------------------------------------------------------- diff
def diff(old: Any, new: Any, path: str = "") -> list[dict[str, Any]]:
    """A readable structural diff: ``[{path, op: added|removed|changed, old, new, lines?}]``.

    Multi-line strings (prompt texts) also get ``lines``: a unified line diff."""
    out: list[dict[str, Any]] = []
    if isinstance(old, dict) and isinstance(new, dict):
        for key in sorted(set(old) | set(new), key=str):
            sub = f"{path}.{key}" if path else str(key)
            if key not in old:
                out.append({"path": sub, "op": "added", "old": None, "new": new[key]})
            elif key not in new:
                out.append({"path": sub, "op": "removed", "old": old[key], "new": None})
            else:
                out.extend(diff(old[key], new[key], sub))
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for i, (a, b) in enumerate(zip(old, new, strict=True)):
            out.extend(diff(a, b, f"{path}[{i}]"))
    elif old != new:
        entry: dict[str, Any] = {"path": path or "(root)", "op": "changed", "old": old, "new": new}
        if isinstance(old, str) and isinstance(new, str) and ("\n" in old or "\n" in new):
            entry["lines"] = list(difflib.unified_diff(old.splitlines(), new.splitlines(),
                                                       "before", "after", lineterm="", n=2))  # fmt: skip
            entry["old"] = entry["new"] = None  # the line diff says it; no 2x full text
        out.append(entry)
    return out[:MAX_DIFF_ENTRIES]


def diff_versions(session: Session, kind: str, key: str, a: int, b: int) -> dict[str, Any]:
    spec(kind)
    old, new = get_version(session, kind, key, a), get_version(session, kind, key, b)
    return {"kind": kind, "key": key, "from": view(old, with_content=False),
            "to": view(new, with_content=False), "changes": diff(old.content, new.content)}  # fmt: skip


def _audit_diff(changes: list[dict[str, Any]], values: bool = True) -> list[dict[str, Any]]:
    """The diff as it goes into the audit entry: paths and short values only."""

    def short(value: Any) -> Any:
        text = canonical(value) if not isinstance(value, str) else value
        return value if len(text) <= 120 else f"{text[:117]}..."

    if not values:
        return [{"path": c["path"], "op": c["op"]} for c in changes[:40]]
    return [{"path": c["path"], "op": c["op"], "old": short(c["old"]), "new": short(c["new"])}
            for c in changes[:40]]  # fmt: skip


# --------------------------------------------------------------------------- writes
def _validated(session: Session, kind_spec: KindSpec, content: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(content, dict):
        raise VersionError(422, "invalid_content", "the document must be a JSON object")
    _no_secrets(content)
    clean = kind_spec.validate(content, session)
    _no_secrets(clean)
    if len(canonical(clean).encode()) > MAX_CONTENT_BYTES:
        raise VersionError(422, "too_large", f"documents are at most {MAX_CONTENT_BYTES} bytes")
    return clean


def propose(session: Session, actor: str | None, kind: str, key: str, content: dict[str, Any], *,
            base_version: int | None = None, note: str | None = None,
            system: bool = False) -> ConfigVersion:  # fmt: skip
    """Write a new version (``pending`` for single kinds, ``published`` for library kinds).

    ``base_version``: the version the editor started from (optimistic concurrency): it must be
    the document's latest version, else 409. ``system=True`` is the start-up import only (no
    operator: ``created_by`` NULL, no permission check)."""
    kind_spec = spec(kind)
    check_key(key)
    if not system:
        check_permission(session, actor, kind_spec)
    clean = _validated(session, kind_spec, content)
    latest = latest_version(session, kind, key)
    if base_version is not None and base_version != latest:
        raise VersionError(409, "version_conflict",
                           f"{kind}/{key} is at version {latest}, not {base_version}; reload it")  # fmt: skip
    current = active(session, kind, key) if kind_spec.mode == "single" else None
    previous = current or (get_version(session, kind, key, latest) if latest else None)
    if (
        previous is not None
        and previous.content_sha256 == sha256(clean)
        and kind_spec.mode == "library"
    ):
        raise VersionError(409, "unchanged", "this version is identical to the latest one")
    row = ConfigVersion(kind=kind, doc_key=key, version=latest + 1,
                        status="published" if kind_spec.mode == "library" else "pending",
                        content=clean, content_sha256=sha256(clean),
                        parent_version=previous.version if previous else None,
                        note=(note or "")[:255] or None, created_at=_now(),
                        created_by=None if system else actor)  # fmt: skip
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        raise VersionError(
            409, "version_conflict", f"{kind}/{key} changed meanwhile; reload it"
        ) from None
    if system:  # the start-up import writes one summary entry (``record_import``)
        return row
    changes = diff(previous.content if previous else {}, clean)
    audit.append(session, action="config.version_proposed" if kind_spec.mode == "single"
                 else "config.version_published", target_type=kind, target_id=key,
                 actor=None if system else actor,
                 summary=f"{kind}/{key} v{row.version} {'imported' if system else 'saved'}"
                 + (" (pending)" if kind_spec.mode == "single" else ""),
                 details={"version": row.version, "sha256": row.content_sha256,
                          "parent_version": row.parent_version, "note": row.note,
                          "diff": _audit_diff(changes, kind_spec.audit_values)})  # fmt: skip
    return row


def activate(session: Session, actor: str | None, kind: str, key: str, version: int, *,
             system: bool = False, action: str = "config.version_activated") -> ConfigVersion:  # fmt: skip
    """Apply a pending version atomically (the previous active one becomes ``superseded``)."""
    kind_spec = spec(kind)
    if kind_spec.mode != "single":
        raise VersionError(409, "not_activatable", f"{kind} versions are published, not activated")
    if not system:
        check_permission(session, actor, kind_spec)
    row = get_version(session, kind, key, version)
    if row.status != "pending":
        raise VersionError(409, "not_pending", f"{kind}/{key} v{version} is {row.status}")
    # the rules may have changed since it was proposed: check again before it takes effect
    _validated(session, kind_spec, dict(row.content))
    current = active(session, kind, key)
    now = _now()
    try:
        with session.begin_nested():
            if current is not None:
                current.status, current.decided_at = "superseded", now
                current.decided_by = None if system else actor
                session.flush()
            row.status, row.decided_at, row.decided_by = "active", now, None if system else actor
            session.flush()
    except IntegrityError:
        raise VersionError(
            409, "version_conflict", f"{kind}/{key} changed meanwhile; reload it"
        ) from None
    if kind_spec.on_activate is not None:
        kind_spec.on_activate(session, row)
    if system:
        return row
    changes = diff(current.content if current else {}, row.content)
    audit.append(session, action=action, target_type=kind, target_id=key,
                 actor=None if system else actor, severity="warning",
                 summary=f"{kind}/{key} v{version} applied"
                 + (f" (was v{current.version})" if current else ""),
                 details={"version": version, "previous_version": current.version if current else None,
                          "sha256": row.content_sha256, "diff": _audit_diff(changes, kind_spec.audit_values)})  # fmt: skip
    return row


def discard(
    session: Session, actor: str | None, kind: str, key: str, version: int
) -> ConfigVersion:
    kind_spec = spec(kind)
    check_permission(session, actor, kind_spec)
    row = get_version(session, kind, key, version)
    if row.status != "pending":
        raise VersionError(409, "not_pending", f"{kind}/{key} v{version} is {row.status}")
    row.status, row.decided_at, row.decided_by = "discarded", _now(), actor
    audit.append(session, action="config.version_discarded", target_type=kind, target_id=key,
                 actor=actor, summary=f"{kind}/{key} v{version} discarded",
                 details={"version": version, "sha256": row.content_sha256})  # fmt: skip
    return row


def rollback(session: Session, actor: str | None, kind: str, key: str, *, to_version: int,
             note: str | None = None) -> ConfigVersion:  # fmt: skip
    """Re-apply a previously applied version as a NEW version (linear, audited history).

    Only a version that was applied before (``superseded``) can be the target; its content is
    validated against today's rules, so a rollback can never restore something now refused."""
    kind_spec = spec(kind)
    if kind_spec.mode != "single":
        raise VersionError(409, "not_activatable", f"{kind} versions are published, not activated")
    check_permission(session, actor, kind_spec)
    target = get_version(session, kind, key, to_version)
    if target.status != "superseded":
        raise VersionError(409, "not_rollback_target",
                           f"v{to_version} is {target.status}: only a previously applied version")  # fmt: skip
    current = active(session, kind, key)
    if current is not None and current.content_sha256 == target.content_sha256:
        raise VersionError(409, "unchanged", f"the active version already equals v{to_version}")
    row = propose(session, actor, kind, key, dict(target.content),
                  note=note or f"rollback to v{to_version}")  # fmt: skip
    return activate(session, actor, kind, key, row.version, action="config.version_rolled_back")


def record_import(session: Session, rows: list[ConfigVersion], source: str) -> None:
    """One audit entry for a start-up import (no operator): every key, version and sha256."""
    if not rows:
        return
    audit.append(session, action="config.versions_imported", target_type="config_versions",
                 target_id=rows[0].kind, summary=f"{len(rows)} configuration version(s) imported ({source})",
                 details={"source": source, "versions": [
                     {"kind": r.kind, "key": r.doc_key, "version": r.version, "sha256": r.content_sha256}
                     for r in rows][:100]})  # fmt: skip

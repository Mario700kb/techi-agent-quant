"""KEK rotation, retirement and row verification over ``credentials`` (ADR-0015 §10; T-KEK-03).

* ``rotate-kek --new <file>``: decrypt every row (soft-deleted ones too) with its version,
  re-encrypt it with the new KEK, then decrypt every row again with the new keyring. All in
  **one transaction**: any failure rolls everything back, and the old KEK stays authoritative.
* ``retire-kek N``: refused while any row still uses version N or N is current. Removing the
  file is an explicit operator step (``--delete`` removes it after the check).
* ``status`` verifies that every active row decrypts.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from maq_api.db.models import Credential
from maq_api.security import audit
from maq_api.security.envelope import CredentialError, SealedSecret, SecretStore
from maq_api.security.kek import KekUnavailable, KeyRing, load_keyring, parse_version


def sealed_of(row: Credential) -> SealedSecret:
    return SealedSecret(
        id=row.id, kind=row.kind, owner_type=row.owner_type, owner_id=row.owner_id,
        kek_provider=row.kek_provider, key_version=row.key_version, nonce=row.nonce,
        ciphertext=row.ciphertext, fingerprint=row.fingerprint,
    )  # fmt: skip


def _has_table(settings: Any) -> bool:
    from maq_api.db.session import Database

    database = Database(settings.database_url)
    try:
        return "credentials" in inspect(database.engine).get_table_names()
    finally:
        database.dispose()


def check_rows(session: Session, ring: KeyRing, *, include_deleted: bool = False) -> dict[str, Any]:
    store = SecretStore(ring)
    query = select(Credential)
    if not include_deleted:
        query = query.where(Credential.deleted_at.is_(None))
    failed: Counter[str] = Counter()
    versions: Counter[int] = Counter()
    total = 0
    for row in session.scalars(query):
        total += 1
        versions[row.key_version] += 1
        try:
            with store.use(sealed_of(row)):
                pass
        except CredentialError as error:
            failed[error.code] += 1
    return {"total": total, "ok": total - sum(failed.values()), "failed": dict(failed),
            "by_version": {f"v{k}": v for k, v in sorted(versions.items())}}  # fmt: skip


def verify_rows(settings: Any) -> dict[str, Any]:
    if not _has_table(settings):
        return {"table": "absent"}
    from maq_api.db.session import Database

    ring = load_keyring(settings.kek_file)
    database = Database(settings.database_url)
    try:
        with database.session() as session:
            return check_rows(session, ring)
    finally:
        ring.close()
        database.dispose()


def rotate(session: Session, old: KeyRing, new: KeyRing) -> int:
    """Re-encrypt every row with ``new.current``; verify; raise (caller rolls back) on failure."""
    if new.current_version <= old.current_version:
        raise KekUnavailable(f"the new KEK must be newer than v{old.current_version}")
    source, target = SecretStore(old), SecretStore(new)
    now = datetime.now(UTC)
    rows = list(session.scalars(select(Credential)))
    for row in rows:
        fresh = source.reseal(sealed_of(row), target)
        row.nonce, row.ciphertext = fresh.nonce, fresh.ciphertext
        row.key_version, row.fingerprint, row.kek_provider = (
            fresh.key_version, fresh.fingerprint, fresh.kek_provider,
        )  # fmt: skip
        row.rotated_at = now
    session.flush()
    report = check_rows(session, new, include_deleted=True)
    if report["failed"] or report["total"] != len(rows):
        raise CredentialError("credential_invalid", f"verification after rotation failed: {report}")
    if any(row.key_version != new.current_version for row in rows):
        raise CredentialError("credential_invalid", "a row was not moved to the new key version")
    return len(rows)


def rotate_command(settings: Any, new_path: Path, out: Callable[[str], None]) -> int:
    if not _has_table(settings):
        raise KekUnavailable("the credentials table does not exist (apply migration 0004)")
    from maq_api.db.session import Database

    old = load_keyring(settings.kek_file)
    new = load_keyring(new_path)
    database = Database(settings.database_url)
    try:
        with database.session() as session:  # one transaction: commit only if all verified
            count = rotate(session, old, new)
            audit.append(session, action="kek.rotated", target_type="credential_store",
                         summary=f"KEK v{old.current_version} -> v{new.current_version}",
                         details={"rows": count, "from": old.current_version,
                                  "to": new.current_version}, severity="warning")  # fmt: skip
    except CredentialError as error:
        print(f"rotation rolled back: {error}")
        return 1
    finally:
        old.close()
        new.close()
        database.dispose()
    out(f"re-encrypted and verified {count} credential row(s) with KEK v{new.current_version}.")
    out(f"Now set MAQ_API_KEK_FILE={new_path}, restart the api, run `maq-api secrets status`, "
        "then `maq-api secrets export-recovery` for the new key and retire the old version.")  # fmt: skip
    return 0


def retire_command(settings: Any, version: int, out: Callable[[str], None],
                   *, delete: bool = False) -> int:  # fmt: skip
    ring = load_keyring(settings.kek_file)
    try:
        if version >= ring.current_version:
            raise KekUnavailable(
                f"v{version} is the current (or a future) KEK; it cannot be retired"
            )
        prefix, _ = parse_version(ring.path)
    finally:
        ring.close()
    if _has_table(settings):
        from maq_api.db.session import Database

        database = Database(settings.database_url)
        try:
            with database.session() as session:
                using = session.scalar(
                    select(func.count()).select_from(Credential)
                    .where(Credential.key_version == version)
                )  # fmt: skip
                if using:
                    raise KekUnavailable(
                        f"{using} credential row(s) still use v{version}; rotate first"
                    )
                audit.append(session, action="kek.retired", target_type="credential_store",
                             summary=f"KEK v{version} retired", details={"version": version},
                             severity="warning")  # fmt: skip
        finally:
            database.dispose()
    old_file = _version_file(Path(settings.kek_file), prefix, version)
    if old_file is None:
        out(f"KEK v{version} is no longer used, and no file for it was found next to the KEK.")
        return 0
    if delete:
        os.remove(old_file)
        out(f"retired KEK v{version} and deleted {old_file}.")
    else:
        out(f"KEK v{version} is no longer used. Delete {old_file} (and its offline recovery file "
            "once newer backups exist).")  # fmt: skip
    return 0


def _version_file(current: Path, prefix: str, version: int) -> Path | None:
    for candidate in sorted(current.parent.iterdir()):
        try:
            if parse_version(candidate) == (prefix, version):
                return candidate
        except KekUnavailable:
            continue
    return None

"""A4-1: the research evidence importer (``research_*`` tables, migration 0020).

Three entry points, each one transaction and idempotent:

* ``register_package``  a ``techi-windows-test-package/1`` (re-checked by ``windows_package.check_package``) becomes a
                        ``research_package_issues`` row: its one-time nonce is the only key native evidence is
                        accepted for.
* ``import_bundle``     a ``techi-research-evidence/1`` bundle (``docker_engine`` or ``mt5_native_tester``) is
                        re-validated by ``evidence.validate`` against the issued and consumed nonces, the known
                        duplicate keys and the research EX5 allow-list. The hold-out is checked again (window,
                        trades, tester ToDate; native: the run's tick range and every deal). The raw bundle is stored
                        content-addressed and one ``research_evidence`` row and its ``research_evidence_trades`` rows
                        are inserted. The same bytes again: ``unchanged``.
* ``register_legacy``   an archive that predates the contract (W8 S01/S02) is stored unchanged and recorded as
                        ``LEGACY_UNVERIFIED``: never learning- or promotion-eligible, never in ``research_evidence``.
                        Nothing is extracted to disk and no provenance is inferred.

Verdicts are separate: ``engineering_verdict`` (the contract and its provenance hold: PASS, else nothing is stored),
``financial_verdict`` (positive / negative / flat / no_trades: never a qualification) and ``eligibility_status``
(the bundle's own). ``promotion_eligible`` is always false (database constraint): evidence is a record, never a
permission. ``learning_eligible`` is true only for non-synthetic evidence with trades.

The importer runs as the application role: every table is append-only (UPDATE, DELETE, TRUNCATE refused by trigger).
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import secrets
import sys
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from maq_api.db.models import (
    ResearchEvidence,
    ResearchEvidenceTrade,
    ResearchLegacyEvidence,
    ResearchPackageIssue,
)
from maq_api.research import evidence, windows_package
from maq_api.research.evidence import EvidenceError, sha256
from maq_api.research.jobs import PROTECTED_FROM

LEGACY: Final = "LEGACY_UNVERIFIED"
MAX_LEGACY_BYTES: Final = 64 * 1024 * 1024
MAX_LEGACY_ENTRIES: Final = 64
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_STRATEGY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_REF = re.compile(r"(bundles|legacy|packages)/[0-9a-f]{2}/[0-9a-f]{64}\.zip")


class ImportRefused(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Outcome:
    status: str  # imported | unchanged | registered
    key: str
    details: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------- content-addressed store
class EvidenceStore:
    """Raw files under ``<root>/<kind>/<aa>/<sha256>.zip``: written once (no overwrite), verified on read."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def put(self, kind: str, data: bytes) -> str:
        digest = sha256(data)
        ref = f"{kind}/{digest[:2]}/{digest}.zip"
        if not _REF.fullmatch(ref):
            raise ImportRefused("invalid_store_kind", kind)
        target = self.root / ref
        if target.exists():
            if sha256(target.read_bytes()) != digest:
                raise ImportRefused("store_corrupt", ref)
            return ref
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
        temporary = target.with_name(f".{digest}.{os.getpid()}.{secrets.token_hex(8)}.tmp")
        with open(temporary, "xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o440)
        try:
            os.link(temporary, target)  # never replaces an existing file
        except FileExistsError:
            if sha256(target.read_bytes()) != digest:
                raise ImportRefused("store_corrupt", ref) from None
        finally:
            temporary.unlink()
        return ref

    def get(self, ref: str) -> bytes:
        if not _REF.fullmatch(ref):
            raise ImportRefused("invalid_store_ref", ref)
        data = (self.root / ref).read_bytes()
        if sha256(data) != ref.rsplit("/", 1)[1].removesuffix(".zip"):
            raise ImportRefused("store_corrupt", ref)
        return data


# ---------------------------------------------------------------------------- verdicts
def financial_verdict(metrics: evidence.Metrics) -> str:
    if metrics.trades == 0:
        return "no_trades"
    if metrics.net > 0:
        return "positive"
    return "negative" if metrics.net < 0 else "flat"


def learning_eligible(manifest: evidence.Manifest) -> bool:
    return (
        manifest.eligibility.status != "not_eligible"
        and manifest.dataset.authorization != "synthetic"
        and manifest.metrics.trades > 0
    )


# ---------------------------------------------------------------------------- packages
def package_ref(package_sha256: str) -> str:
    return f"packages/{package_sha256[:2]}/{package_sha256}.zip"


def register_package(session: Session, package_zip: bytes, *, ex5_allowlist: frozenset[str],
                     actor: str | None = None, store: EvidenceStore | None = None) -> Outcome:  # fmt: skip
    """Record an issued native package (re-checked first). The same package again: ``unchanged``.

    With a ``store`` the package itself is kept (content-addressed) so its collection can be sealed later."""
    try:
        manifest = windows_package.check_package(package_zip, ex5_allowlist=ex5_allowlist)
    except windows_package.PackageError as error:
        raise ImportRefused(error.code, str(error)) from error
    package_sha = sha256(package_zip)
    existing = session.get(ResearchPackageIssue, manifest["package_id"])
    if existing is not None:
        if existing.package_sha256 != package_sha:
            raise ImportRefused("package_conflict", "another package was registered under this id")
        return Outcome("unchanged", existing.package_id)
    files = evidence._read_zip(package_zip)
    if store is not None:
        store.put("packages", package_zip)
    issue = ResearchPackageIssue(
        package_id=manifest["package_id"], nonce=manifest["nonce"], package_sha256=package_sha,
        manifest_sha256=sha256(files[windows_package.PACKAGE_MANIFEST]),
        revision=int(manifest["spec"].get("revision", 1)), ex5_sha256=manifest["ex5_sha256"],
        holdout_boundary=datetime.fromisoformat(manifest["holdout_boundary"]), manifest=manifest,
        created_at=datetime.fromisoformat(manifest["created_at"]), registered_by=actor,
    )  # fmt: skip
    session.add(issue)
    _flush(session, "package_conflict")
    return Outcome("registered", issue.package_id, {"nonce": issue.nonce})


def seal_and_import(session: Session, package_id: str, collection_zip: bytes, *, store: EvidenceStore,
                    ex5_allowlist: frozenset[str], actor: str | None = None) -> tuple[Outcome, dict[str, Any]]:  # fmt: skip
    """The native workflow's last step: seal the operator's collection against its stored package, then import."""
    issue = session.get(ResearchPackageIssue, package_id)
    if issue is None:
        raise ImportRefused("unknown_package", package_id)
    try:
        package_zip = store.get(package_ref(issue.package_sha256))
    except FileNotFoundError as error:
        raise ImportRefused(
            "package_not_stored", "register the package with a store first"
        ) from error
    try:
        bundle, report = windows_package.seal_collection(
            collection_zip, package_zip, ex5_allowlist=ex5_allowlist
        )
    except (EvidenceError, windows_package.PackageError) as error:
        raise ImportRefused(error.code, str(error)) from error
    try:
        outcome = import_bundle(
            session, bundle, store=store, ex5_allowlist=ex5_allowlist, actor=actor
        )
    except ImportRefused as error:
        # the seal stamps its time, so a re-sealed collection differs in bytes: the same trades under the same
        # package and nonce (same duplicate key) are the evidence already imported; anything else stays refused
        if error.code not in _RACE_CODES:
            raise
        sealed_key = json.loads(evidence._read_zip(bundle)[evidence.MANIFEST])["duplicate_key"]
        existing = session.scalar(
            select(ResearchEvidence).where(ResearchEvidence.nonce == issue.nonce)
        )
        if existing is None or existing.duplicate_key != sealed_key:
            raise
        outcome = Outcome("unchanged", existing.evidence_id, _verdicts(existing))
    return outcome, report


# ---------------------------------------------------------------------------- evidence bundles
def _native_holdout(files: Mapping[str, bytes], rows: list[dict[str, str]]) -> None:
    """The seal's run / deal / trade checks again (defence in depth: the bundle may come from anywhere)."""
    run = evidence._strict_json(files["run.json"], "run.json")
    try:
        windows_package._holdout(files, run, rows)
    except EvidenceError as error:
        raise ImportRefused(error.code, str(error)) from error


_RACE_CODES: Final = frozenset({"duplicate", "reused_nonce", "evidence_conflict"})


def _already(session: Session, bundle_sha: str) -> Outcome | None:
    existing = session.scalar(
        select(ResearchEvidence).where(ResearchEvidence.bundle_sha256 == bundle_sha)
    )
    return (
        None
        if existing is None
        else Outcome("unchanged", existing.evidence_id, _verdicts(existing))
    )


def import_bundle(session: Session, data: bytes, *, store: EvidenceStore, ex5_allowlist: frozenset[str],
                  actor: str | None = None) -> Outcome:  # fmt: skip
    """Validate and record one evidence bundle; the same bytes again: ``unchanged``. Refusals raise.

    Idempotent under concurrency too: when another import of the same bytes commits first, a duplicate-type
    refusal (duplicate, reused nonce, unique violation) is answered ``unchanged``; different bytes stay refused.
    """
    bundle_sha = sha256(data)
    try:
        return _import(session, data, bundle_sha, store, ex5_allowlist, actor)
    except ImportRefused as error:
        if error.code in _RACE_CODES:
            outcome = _already(session, bundle_sha)
            if outcome is not None:
                return outcome
        raise


def _import(session: Session, data: bytes, bundle_sha: str, store: EvidenceStore, ex5_allowlist: frozenset[str],
            actor: str | None) -> Outcome:  # fmt: skip
    outcome = _already(session, bundle_sha)
    if outcome is not None:
        return outcome
    issues = {row.nonce: row for row in session.scalars(select(ResearchPackageIssue))}
    used = frozenset(n for n in session.scalars(select(ResearchEvidence.nonce)) if n)
    duplicates = frozenset(session.scalars(select(ResearchEvidence.duplicate_key)))
    try:
        manifest = evidence.validate(data, issued_nonces=frozenset(issues), used_nonces=used,
                                     ex5_allowlist=ex5_allowlist, known_duplicates=duplicates)  # fmt: skip
    except EvidenceError as error:
        raise ImportRefused(error.code, str(error)) from error
    if session.get(ResearchEvidence, manifest.evidence_id) is not None:
        raise ImportRefused(
            "evidence_conflict", "this evidence id was imported from different bytes"
        )
    files = evidence._read_zip(data)
    rows = evidence.read_trades(files[evidence.TRADES])
    if manifest.source == "mt5_native_tester":
        issue = issues[manifest.identity.nonce or ""]
        if (
            issue.package_id != manifest.identity.package_id
            or issue.ex5_sha256 != manifest.engine.ex5_sha256
        ):
            raise ImportRefused(
                "tampered", "the bundle names another package or EX5 than the issued one"
            )
        if sha256(files[windows_package.PACKAGE_MANIFEST]) != issue.manifest_sha256:
            raise ImportRefused("tampered", "package_manifest.json differs from the issued package")
        _native_holdout(files, rows)
    ref = store.put("bundles", data)
    record = ResearchEvidence(
        evidence_id=manifest.evidence_id, format=manifest.format, source=manifest.source,
        duplicate_key=manifest.duplicate_key, package_id=manifest.identity.package_id, nonce=manifest.identity.nonce,
        job_spec_sha256=manifest.identity.job_spec_sha256, strategy_version=manifest.identity.strategy_version,
        cost_model_sha256=manifest.identity.cost_model_sha256, config_sha256=manifest.identity.config_sha256,
        engine_kind=manifest.engine.kind, ex5_sha256=manifest.engine.ex5_sha256,
        terminal_build=manifest.engine.terminal_build, tester_model=manifest.engine.tester_model,
        engine_image=manifest.engine.image, engine_sha256=manifest.engine.engine_sha256,
        instrument=manifest.dataset.instrument, timeframe=manifest.dataset.timeframe,
        dataset_sha256=manifest.dataset.sha256, window_start=manifest.dataset.window_start,
        window_end=manifest.dataset.window_end, data_authorization=manifest.dataset.authorization,
        holdout_boundary=manifest.holdout_boundary, trades=manifest.metrics.trades, net=manifest.metrics.net,
        metrics=manifest.metrics.model_dump(mode="json"), eligibility=manifest.eligibility.model_dump(mode="json"),
        eligibility_status=manifest.eligibility.status, engineering_verdict="PASS",
        financial_verdict=financial_verdict(manifest.metrics), learning_eligible=learning_eligible(manifest),
        promotion_eligible=False, manifest=json.loads(files[evidence.MANIFEST]), bundle_sha256=bundle_sha,
        bundle_bytes=len(data), storage_ref=ref, generated_at=manifest.identity.generated_at, imported_by=actor,
    )  # fmt: skip
    session.add(record)
    _flush(session, "duplicate")
    for seq, row in enumerate(rows, start=1):
        session.add(ResearchEvidenceTrade(
            evidence_id=manifest.evidence_id, seq=seq, **{c: row[c] for c in evidence.TRADE_COLUMNS},
            entry_at=evidence._time(row["entry_time"]) if row["entry_time"] else None,
            exit_at=evidence._time(row["exit_time"]) if row["exit_time"] else None,
            net_value=evidence._num(row["net"]),
        ))  # fmt: skip
    _flush(session, "duplicate")
    return Outcome("imported", record.evidence_id, _verdicts(record))


def _verdicts(record: ResearchEvidence) -> dict[str, Any]:
    return {
        "source": record.source, "engineering_verdict": record.engineering_verdict,
        "financial_verdict": record.financial_verdict, "eligibility_status": record.eligibility_status,
        "learning_eligible": record.learning_eligible, "promotion_eligible": record.promotion_eligible,
        "trades": record.trades, "net": record.net, "storage_ref": record.storage_ref,
    }  # fmt: skip


def _flush(session: Session, code: str) -> None:
    try:
        session.flush()
    except IntegrityError as error:
        session.rollback()
        raise ImportRefused(code, "a concurrent or earlier import holds this record") from error


# ---------------------------------------------------------------------------- legacy archives
_TIME_COLUMNS = re.compile(r"(?i)^(time_utc|entry_utc|exit_utc|.*_time_utc)$")


def _legacy_entries(data: bytes) -> dict[str, bytes]:
    if len(data) > MAX_LEGACY_BYTES:
        raise ImportRefused("too_large")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        infos = archive.infolist()
    except zipfile.BadZipFile as error:
        raise ImportRefused("not_a_zip") from error
    if len(infos) > MAX_LEGACY_ENTRIES:
        raise ImportRefused("too_many_entries")
    entries: dict[str, bytes] = {}
    for info in infos:
        if info.is_dir():
            continue
        if info.file_size > MAX_LEGACY_BYTES or (
            info.compress_size and info.file_size / info.compress_size > 200
        ):
            raise ImportRefused("too_large", info.filename)
        entries[info.filename] = archive.read(
            info
        )  # in memory only; names kept as written (backslashes too)
    return entries


def _legacy_checks(entries: Mapping[str, bytes]) -> dict[str, Any]:
    """Credentials and the hold-out are refused; the summary is diagnostic only (never a verdict)."""
    trades, net, last_exit = 0, 0.0, None
    for name, content in entries.items():
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        if base == evidence.MANIFEST:
            raise ImportRefused(
                "use_import", "a techi-research-evidence bundle goes through import_bundle"
            )
        if evidence.FORBIDDEN_NAME.search(name.replace("\\", "/")):
            raise ImportRefused("forbidden_file", name)
        text = windows_package._text(content)
        for marker in evidence.FORBIDDEN_CONTENT:
            if marker in content or marker.decode() in text:
                raise ImportRefused("forbidden_content", name)
        if base.endswith(".csv"):
            reader = csv.DictReader(io.StringIO(text))
            for row in reader:
                for column, value in row.items():
                    if column and value and _TIME_COLUMNS.match(column):
                        if evidence._time(value) >= PROTECTED_FROM:
                            raise ImportRefused(
                                "holdout_refused", f"{name} {column} is in the protected window"
                            )
                if base == "trades.csv":
                    trades += 1
                    net += evidence._num(row.get("native_net") or "") or 0.0
                    last_exit = max(last_exit or "", row.get("exit_utc") or "")
        if base == "run.json":
            run = json.loads(text)
            if True in windows_package._find(run, "holdout_boundary_reached"):
                raise ImportRefused(
                    "holdout_refused", f"{name}: the run reached its hold-out boundary"
                )
            for key in windows_package.RUN_TIMES:
                for value in windows_package._find(run, key):
                    if value and evidence._time(str(value)) >= PROTECTED_FROM:
                        raise ImportRefused(
                            "holdout_refused", f"{name} {key} is in the protected window"
                        )
    return {"trades_rows": trades, "native_net_sum": round(net, 2), "last_exit_utc": last_exit or None,
            "note": "diagnostic only: computed from the archive's own files, unverified"}  # fmt: skip


def register_legacy(session: Session, data: bytes, *, label: str, original_name: str, note: str,
                    store: EvidenceStore, strategy_id: str | None = None, actor: str | None = None) -> Outcome:  # fmt: skip
    """Keep an unverifiable archive as LEGACY_UNVERIFIED (historical reference and diagnostics only)."""
    if not _LABEL.fullmatch(label) or (
        strategy_id is not None and not _STRATEGY.fullmatch(strategy_id)
    ):
        raise ImportRefused("invalid_label")
    digest = sha256(data)
    existing = session.get(ResearchLegacyEvidence, digest)
    if existing is not None:
        return Outcome(
            "unchanged",
            existing.id,
            {"label": existing.label, "classification": existing.classification},
        )
    entries = _legacy_entries(data)
    summary = _legacy_checks(entries)
    ref = store.put("legacy", data)
    record = ResearchLegacyEvidence(
        id=digest, label=label, strategy_id=strategy_id, original_name=original_name[:255], archive_bytes=len(data),
        storage_ref=ref, summary=summary, classification=LEGACY, learning_eligible=False, promotion_eligible=False,
        entries=[{"name": n, "sha256": sha256(c), "bytes": len(c)} for n, c in sorted(entries.items())],
        note=note, registered_by=actor,
    )  # fmt: skip
    session.add(record)
    _flush(session, "legacy_conflict")
    return Outcome(
        "registered", digest, {"label": label, "classification": LEGACY, "storage_ref": ref}
    )


# ---------------------------------------------------------------------------- host command
def main(argv: list[str] | None = None) -> int:
    """``python -m maq_api.research.importer package|import|legacy`` (one transaction each; exit 3 on a refusal)."""
    import argparse

    from maq_api.db.session import Database
    from maq_api.research import ex5_allowlist

    parser = argparse.ArgumentParser(prog="maq_api.research.importer")
    parser.add_argument("--database-url", default=os.environ.get("MAQ_IMPORTER_DATABASE_URL", ""))
    parser.add_argument(
        "--store", type=Path, required=True, help="content-addressed evidence directory"
    )
    parser.add_argument(
        "--allowlist", type=Path, default=Path("config/research/ex5_allowlist.json")
    )
    parser.add_argument("--actor", default=None)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("package").add_argument("path", type=Path)
    sub.add_parser("import").add_argument("path", type=Path)
    legacy = sub.add_parser("legacy")
    legacy.add_argument("path", type=Path)
    legacy.add_argument("--label", required=True)
    legacy.add_argument("--strategy-id")
    legacy.add_argument("--note", required=True)
    args = parser.parse_args(argv)
    if not args.database_url:
        parser.error("--database-url or MAQ_IMPORTER_DATABASE_URL is required")
    allow = ex5_allowlist.hashes(args.allowlist, role="research")
    store = EvidenceStore(args.store)
    database = Database(args.database_url)
    try:
        with database.session() as session:
            data = args.path.read_bytes()
            if args.command == "package":
                outcome = register_package(session, data, ex5_allowlist=allow, actor=args.actor)
            elif args.command == "import":
                outcome = import_bundle(
                    session, data, store=store, ex5_allowlist=allow, actor=args.actor
                )
            else:
                outcome = register_legacy(session, data, label=args.label, original_name=args.path.name,
                                          note=args.note, store=store, strategy_id=args.strategy_id,
                                          actor=args.actor)  # fmt: skip
        print(
            json.dumps(
                {"status": outcome.status, "key": outcome.key, **outcome.details},
                indent=1,
                default=str,
            )
        )
    except ImportRefused as error:
        print(json.dumps({"refused": error.code, "detail": str(error)}), file=sys.stderr)
        return 3
    finally:
        database.dispose()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
